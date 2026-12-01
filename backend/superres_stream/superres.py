"""超分引擎：加载 ESPCN 模型并对单帧 RGB 做超分辨率。

单一职责：拿到一帧解码后的 RGB，只对亮度通道做模型推理，
色度做双线性上采样，最后合回 RGB 返回。不碰解码、不碰推流。

支持两种权重来源（按扩展名或 --backend 自动选择）：
  - .onnx : 走 onnxruntime（无需本文件里的网络定义）
  - .pth  : 走 torch + espcn_model.ESPCN（需本文件定义的同款结构）
"""

from __future__ import annotations

import logging

import cv2
import numpy as np

from .espcn_model import load_torch_model

log = logging.getLogger("superres.engine")

try:
    import torch
except Exception:  # pragma: no cover - 未装 torch 时给出清晰报错
    torch = None

try:
    import onnxruntime as ort
except Exception:  # pragma: no cover
    ort = None


class SuperResEngine:
    def __init__(self, model_path: str, scale: int = 2,
                 device: str = "cuda", backend: str = "auto"):
        self.scale = scale
        self.device = device
        self._backend, self._model = self._load(model_path, scale, device, backend)

    # ---- 加载 -----------------------------------------------------------
    def _load(self, path, scale, device, backend):
        lowered = path.lower()
        if backend == "onnx" or (backend == "auto" and lowered.endswith(".onnx")):
            if ort is None:
                raise RuntimeError("未安装 onnxruntime，无法加载 .onnx 模型")
            sess = ort.InferenceSession(
                path, providers=["CUDAExecutionProvider", "CPUExecutionProvider"]
            )
            log.info("加载 ONNX 模型: %s (providers=%s)", path, sess.get_providers())
            return "onnx", sess
        if backend == "torch" or (backend == "auto" and lowered.endswith(".pth")):
            if torch is None:
                raise RuntimeError("未安装 torch，无法加载 .pth 模型")
            if device == "cuda" and not torch.cuda.is_available():
                log.warning("请求 cuda 但当前不可用，自动回退到 cpu")
                device = "cpu"
            model = load_torch_model(path, scale, device)
            log.info("加载 PyTorch 模型: %s (device=%s)", path, device)
            return "torch", model
        raise ValueError(f"无法识别的模型类型: {path} (backend={backend})")

    # ---- 推理 -----------------------------------------------------------
    def _infer(self, y_norm: np.ndarray) -> np.ndarray:
        """y_norm: float32 [H,W] in [0,1] -> 返回 float32 [H*,W*] in [0,1]"""
        if self._backend == "onnx":
            inp = self._model.get_inputs()[0].name
            out = self._model.run(None, {inp: y_norm[None, None, :, :].astype(np.float32)})
            return np.clip(out[0][0, 0], 0.0, 1.0)
        with torch.no_grad():
            t = torch.from_numpy(y_norm)[None, None].to(self.device)
            out = self._model(t)[0, 0].cpu().numpy()
        return np.clip(out, 0.0, 1.0)

    # ---- 对外单帧接口 ---------------------------------------------------
    def run_frame(self, rgb: np.ndarray) -> np.ndarray:
        """单帧 RGB -> 超分后 RGB。

        torch 后端走全 GPU 流水线（色彩转换/色度上采样都在显存里做，
        只在最后回传一次 uint8），比 numpy+cv2 路径快 3~5 倍。
        """
        if self._backend == "torch":
            try:
                return self._run_frame_torch(rgb)
            except Exception as e:  # 显存不足等异常时退回 CPU 路径
                log.warning("GPU 流水线失败，回退 CPU 路径: %s", e)
        return self._run_frame_numpy(rgb)

    def _run_frame_torch(self, rgb: np.ndarray) -> np.ndarray:
        import torch.nn.functional as F

        with torch.no_grad():
            t = torch.from_numpy(np.ascontiguousarray(rgb)).to(self.device)
            t = t.permute(2, 0, 1).float().div_(255.0)      # (3,h,w) in [0,1]
            r, g, b = t[0], t[1], t[2]
            # BT.601 全范围，与 cv2.COLOR_RGB2YCrCb 同系数
            y = 0.299 * r + 0.587 * g + 0.114 * b
            cr = (r - y) * 0.713 + 0.5
            cb = (b - y) * 0.564 + 0.5

            y_up = self._model(y[None, None])[0, 0].clamp_(0.0, 1.0)
            oh, ow = int(y_up.shape[0]), int(y_up.shape[1])

            chroma = torch.stack([cr, cb], 0)[None]         # (1,2,h,w)
            chroma_up = F.interpolate(chroma, size=(oh, ow),
                                      mode='bicubic', align_corners=False)[0]
            cru = chroma_up[0] - 0.5
            cbu = chroma_up[1] - 0.5

            out = torch.stack([
                y_up + 1.403 * cru,
                y_up - 0.714 * cru - 0.344 * cbu,
                y_up + 1.773 * cbu,
            ], 0).clamp_(0.0, 1.0).mul_(255.0)
            out = out.to(torch.uint8).permute(1, 2, 0).contiguous()
            return out.cpu().numpy()

    # 亮度/色度系数：(kr, kg, kb, cb_scale, cr_scale)
    _MATRIX = {
        'bt601': (0.299, 0.587, 0.114, 0.564, 0.713),
        'bt709': (0.2126, 0.7152, 0.0722, 0.5389, 0.6350),
    }

    def run_frame_yuv420(self, rgb: np.ndarray,
                         out_w: int | None = None,
                         out_h: int | None = None,
                         matrix: str = 'bt709') -> np.ndarray | None:
        """单帧 RGB -> 超分后的 yuv420p 平面裸数据（一维 uint8，有限范围 TV）。

        直接产出编码器要的像素格式，省掉「回 RGB 再让 ffmpeg 转回 YUV」两道
        全分辨率转换，同时把管道流量从 3 字节/像素降到 1.5 字节/像素。
        默认使用 BT.709 系数——超分输出是 HD/2K，播放器默认按 709 解读，
        用 601 会出现明显偏色（绿/品红漂移）。调用方需给输出打 709 标记。
        仅 torch 后端可用；不可用时返回 None，调用方退回 run_frame。
        """
        if self._backend != "torch" or torch is None:
            return None
        try:
            import torch.nn.functional as F

            kr, kg, kb, cbs, crs = self._MATRIX.get(matrix, self._MATRIX['bt709'])
            with torch.no_grad():
                t = torch.from_numpy(np.ascontiguousarray(rgb)).to(self.device)
                t = t.permute(2, 0, 1).float().div_(255.0)
                r, g, b = t[0], t[1], t[2]
                y = kr * r + kg * g + kb * b
                cr = (r - y) * crs + 0.5
                cb = (b - y) * cbs + 0.5

                y_up = self._model(y[None, None]).clamp_(0.0, 1.0)   # (1,1,H,W)
                sh, sw = int(y_up.shape[-2]), int(y_up.shape[-1])
                tw = int(out_w) if out_w else sw
                th = int(out_h) if out_h else sh
                tw -= tw % 2
                th -= th % 2
                if (tw, th) != (sw, sh):
                    y_up = F.interpolate(y_up, size=(th, tw), mode='bicubic',
                                         align_corners=False).clamp_(0.0, 1.0)

                # 全范围 -> 有限范围(TV)，ffmpeg rawvideo yuv420p 默认按 TV 解读
                y_plane = (y_up[0, 0] * 219.0 + 16.0).round_().to(torch.uint8)
                chroma = torch.stack([cb, cr], 0)[None]              # U=Cb, V=Cr
                cu = F.interpolate(chroma, size=(th // 2, tw // 2), mode='bicubic',
                                   align_corners=False)[0]
                cu = ((cu - 0.5) * 224.0 + 128.0).clamp_(0.0, 255.0).round_().to(torch.uint8)

                buf = torch.cat([y_plane.reshape(-1), cu[0].reshape(-1), cu[1].reshape(-1)])
                return buf.cpu().numpy()
        except Exception as e:
            log.warning("YUV 流水线失败，回退 RGB 路径: %s", e)
            return None

    def _run_frame_numpy(self, rgb: np.ndarray) -> np.ndarray:
        h, w = rgb.shape[:2]
        oh, ow = h * self.scale, w * self.scale

        ycrcb = cv2.cvtColor(rgb, cv2.COLOR_RGB2YCrCb)
        y = ycrcb[:, :, 0].astype(np.float32) / 255.0
        y_up = self._infer(y)
        y_up = (np.clip(y_up, 0.0, 1.0) * 255.0).round().astype(np.uint8)

        # 色度双三次上采样到目标尺寸（轻量，不进模型）
        cr = cv2.resize(ycrcb[:, :, 1], (ow, oh), interpolation=cv2.INTER_CUBIC)
        cb = cv2.resize(ycrcb[:, :, 2], (ow, oh), interpolation=cv2.INTER_CUBIC)

        out = np.stack([y_up, cr, cb], axis=2)
        return cv2.cvtColor(out, cv2.COLOR_YCrCb2RGB)

    # ---- 辅助 -----------------------------------------------------------
    def target_size(self, h: int, w: int):
        return h * self.scale, w * self.scale

    def warmup(self, h: int = 64, w: int = 64):
        """用一张小图跑一次推理，触发 CUDA 上下文/内存分配。"""
        dummy = np.zeros((h, w), dtype=np.float32)
        _ = self._infer(dummy)
        log.info("warmup 完成")
