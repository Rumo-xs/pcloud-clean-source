"""ESPCN 网络定义（Shi et al. 2016），用于加载你提供的 .pth 权重。

单一职责：定义网络结构并暴露「按路径加载」的工厂函数。

I/O 契约（必须与训练 .pth 时一致，否则 load_state_dict 会失败）：
  - 输入 : 单通道亮度 Y，范围 [0, 1]，shape [N, 1, H, W]
  - 输出 : 单通道亮度 Y，范围 [0, 1]，空间尺寸放大 scale 倍

只超分亮度通道；色度由调用方做双线性上采样（人眼对色度不敏感，省算力）。
"""

from __future__ import annotations

import logging

import torch
import torch.nn as nn

log = logging.getLogger("superres.model")


_ACTIVATIONS = {
    'tanh': nn.Tanh,
    'relu': nn.ReLU,
}


class ESPCN(nn.Module):
    """ESPCN 主干。

    激活函数默认 **tanh**——Shi et al. 原论文与绝大多数公开权重（含
    anujdutt9 的 feature_map_layer 实现）都用 tanh 训练。若误用 ReLU，
    负激活被截断，输出会整体偏暗并出现颗粒状伪影（实测亮度误差 87 灰阶，
    tanh 仅 0.55），肉眼表现就是「超分后画质更差」。
    """

    def __init__(self, upscale_factor: int = 2, num_channels: int = 1,
                 activation: str = 'tanh'):
        super().__init__()
        self.upscale = upscale_factor
        self.activation = activation
        act_cls = _ACTIVATIONS.get(activation, nn.Tanh)
        self.conv1 = nn.Conv2d(num_channels, 64, kernel_size=5, padding=2)
        self.conv2 = nn.Conv2d(64, 32, kernel_size=3, padding=1)
        self.conv3 = nn.Conv2d(
            32, num_channels * upscale_factor ** 2, kernel_size=3, padding=1
        )
        self.pixel_shuffle = nn.PixelShuffle(upscale_factor)
        self.act = act_cls()

    def forward(self, x):
        x = self.act(self.conv1(x))
        x = self.act(self.conv2(x))
        x = self.pixel_shuffle(self.conv3(x))
        return torch.clamp(x, 0.0, 1.0)


def _remap_by_shape(model: nn.Module, state_dict: dict) -> dict:
    """把任意命名、但结构相同的 state_dict 按张量形状映射到 model 的参数名。

    适用场景：anujdutt9 等实现用 Sequential(feature_map_layer / sub_pixel_layer)
    命名，而本包 ESPCN 用扁平 conv1/conv2/conv3/pixel_shuffle 命名；二者每层
    形状完全一致，仅名字不同。逐参数按形状匹配即可正确装载。
    """
    sd = dict(state_dict)
    new_sd: dict = {}
    used: set = set()

    def _match(target_shape) -> str | None:
        for k, v in sd.items():
            if k in used:
                continue
            if tuple(v.shape) == tuple(target_shape):
                return k
        return None

    for name, param in model.named_parameters():
        k = _match(tuple(param.shape))
        if k is None:
            raise RuntimeError(f"权重形状无法匹配到模型参数: {name}")
        new_sd[name] = sd[k]
        used.add(k)
    for name, buf in model.named_buffers():
        k = _match(tuple(buf.shape))
        if k is None:
            continue
        new_sd[name] = sd[k]
        used.add(k)
    return new_sd


def _build_and_load(state: dict, scale: int, device: str, activation: str) -> nn.Module:
    """按指定激活构建网络并装载权重（先严格加载，失败则按形状重映射）。"""
    model = ESPCN(upscale_factor=scale, activation=activation).to(device)
    try:
        model.load_state_dict(state)
    except Exception:
        model.load_state_dict(_remap_by_shape(model, state))
    model.eval()
    return model


def _probe_activation(state: dict, scale: int, device: str) -> str:
    """自动判定权重训练时用的激活函数。

    做法：拿一张带渐变与高频纹理的小图跑一遍，与「双三次放大」比较。
    正确的激活会让输出在整体亮度上贴近双三次（误差仅几个灰阶），
    错误的激活会让亮度整体漂移。取误差更小的那个。
    """
    import torch.nn.functional as F

    g = torch.linspace(0.0, 1.0, 64, device=device)
    base = g[None, :] * 0.6 + g[:, None] * 0.4
    base = base + 0.15 * torch.sin(g[None, :] * 40.0) * torch.cos(g[:, None] * 40.0)
    base = base.clamp(0.0, 1.0)[None, None]
    ref = F.interpolate(base, scale_factor=scale, mode='bicubic',
                        align_corners=False).clamp(0.0, 1.0)

    best, best_err = 'tanh', None
    for act in ('tanh', 'relu'):
        try:
            m = _build_and_load(state, scale, device, act)
            with torch.no_grad():
                err = (m(base) - ref).abs().mean().item()
        except Exception:
            continue
        if best_err is None or err < best_err:
            best, best_err = act, err
    log.info("激活函数自动判定: %s (亮度误差 %.4f)", best, best_err if best_err else -1)
    return best


def load_torch_model(path: str, scale: int, device: str,
                     activation: str = 'auto') -> nn.Module:
    """加载 .pth 权重到上面的 ESPCN 结构，返回 eval 模式的模型。

    兼容多种 .pth 格式：
      - 整个文件就是模型对象（nn.Module）
      - 包裹了 state_dict 的 checkpoint（含 "state_dict" 键）
      - 直接的 state_dict
      - 命名不同但结构相同的权重（如 anujdutt9 的 Sequential 命名）→ 按形状重映射

    activation='auto' 时会自动判定 tanh / relu，避免激活不匹配导致的偏色。
    """
    state = torch.load(path, map_location=device)

    # 1) 整个文件就是模型对象
    if isinstance(state, nn.Module):
        state.eval()
        return state

    # 2) 包裹了 state_dict 的 checkpoint
    if isinstance(state, dict) and "state_dict" in state:
        state = state["state_dict"]
    if not isinstance(state, dict):
        raise RuntimeError("无法识别的 .pth 格式（既非模型也非 state_dict）")

    act = _probe_activation(state, scale, device) if activation == 'auto' else activation
    return _build_and_load(state, scale, device, act)
