"""超分模型管理：预设目录 + 自定义；检测 / 下载（程序内国内加速源）/ 卸载。

单一职责：
  - 维护模型目录（MODS_DIR/espcn_models/<id>）
  - 提供预设目录 + 自定义两种来源
  - detect：目录存在且含权重文件即视为已安装
  - download：HF 仓库走 huggingface_hub + 镜像 endpoint（auto=国内镜像优先）；
              普通 URL 走 requests 直链下载；均落 mods/espcn_models/<id>
  - uninstall：删除模型目录

注意：torch / av / huggingface_hub / requests 一律延迟导入，
确保本模块在缺少这些依赖的环境（如沙箱）下仍可被 discover_blueprints 安全导入。
"""
from __future__ import annotations

import os
import shutil
import threading
import logging

logger = logging.getLogger('superres.model')

# routes.py 位于 backend/api/superres/routes.py，向上 4 级为仓库根
_REPO_ROOT = os.path.dirname(os.path.dirname(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
MODS_DIR = os.path.join(_REPO_ROOT, 'mods')
MODEL_ROOT = os.path.join(MODS_DIR, 'espcn_models')

# 程序内「国内加速源」：HuggingFace 镜像站（auto 时优先尝试国内镜像）
MIRROR_DICT = {
    "auto": "自动选择（国内镜像优先）",
    "https://hf-mirror.com": "国内镜像 (hf-mirror.com)",
    "https://hf.xeduapi.com": "学术镜像 (hf.xeduapi.com)",
    "https://hf-api.mirror.ink": "镜像站 (hf-api.mirror.ink)",
    "https://hf.lixk.com": "个人镜像 (hf.lixk.com)",
    "https://huggingface-mirror.com": "备用镜像 (huggingface-mirror.com)",
    "https://huggingface.co": "官方源 (huggingface.co)",
}
MIRROR_CHOICES = list(MIRROR_DICT.keys())

# 预设目录：可在此增删。type=hf 表示 HuggingFace 仓库（走镜像下载），
# type=url 表示直链文件（走 requests 直链，不经 HF 镜像）。
# 下方为结构兼容（单通道 Y、conv5×5-64 / conv3×3-32 / conv3×3-r² / PixelShuffle）
# 的真实公开权重；scale 为模型固定倍率，加载时由后端强制使用，勿与设置页 scale 混淆。
PRESET_MODELS = [
    {
        "id": "espcn_x3_anujdutt9",
        "name": "ESPCN x3 (anujdutt9 真实权重)",
        "type": "url",
        "repo_id": "https://raw.githubusercontent.com/anujdutt9/ESPCN/main/assets/models/best_model.pth",
        "scale": 3,
        "note": "真实训练权重（DIV2K，固定 x3）；直链下载，不经 HF 镜像",
    },
]

# 权重文件扩展名（用于 detect 与解析实际加载文件）
_WEIGHT_EXTS = ('.onnx', '.pth', '.pt')


def _model_dir(model_id: str) -> str:
    # 防止路径穿越：仅允许纯 id
    safe = os.path.basename(str(model_id))
    return os.path.join(MODEL_ROOT, safe)


def _resolve_weight_file(model_id: str):
    """在模型目录内找第一个权重文件（.onnx 优先，其次 .pth/.pt）。"""
    d = _model_dir(model_id)
    if not os.path.isdir(d):
        return None
    for ext in ('.onnx', '.pth', '.pt'):
        for name in sorted(os.listdir(d)):
            if name.lower().endswith(ext):
                return os.path.join(d, name)
    return None


def detect_model(model_id: str) -> bool:
    """模型是否已安装：目录存在且内含权重文件。"""
    return _resolve_weight_file(model_id) is not None


def list_models() -> list[dict]:
    """合并预设目录 + 已实际安装的模型目录（含自定义下载 / 手动放置）。

    关键：不仅返回静态 PRESET_MODELS，还扫描 mods/espcn_models 下所有含权重文件
    的真实目录，使通过「自定义仓库 / 自定义直链」下载或手动放入的模型也能出现在
    选择器里，可被真正选用。
    """
    result = []
    seen = set()
    # 1. 静态预设目录
    for m in PRESET_MODELS:
        mid = m["id"]
        seen.add(mid)
        result.append({
            **m,
            "installed": detect_model(mid),
            "weight_file": _resolve_weight_file(mid),
        })
    # 2. 扫描 mods/espcn_models 下所有真实存在的权重目录
    if os.path.isdir(MODEL_ROOT):
        for name in sorted(os.listdir(MODEL_ROOT)):
            if name in seen:
                continue
            if not os.path.isdir(os.path.join(MODEL_ROOT, name)):
                continue
            wf = _resolve_weight_file(name)
            if wf:
                result.append({
                    "id": name,
                    "name": "自定义模型 (" + name + ")",
                    "type": "local",
                    "scale": None,
                    "note": "已放置到 mods/espcn_models/" + name,
                    "installed": True,
                    "weight_file": wf,
                })
    return result


def _download_hf(repo_id: str, local_dir: str, source: str):
    try:
        from huggingface_hub import snapshot_download
    except ImportError:
        raise RuntimeError("未安装 huggingface_hub，无法下载 HF 模型（pip install huggingface_hub）")

    if source == 'auto':
        mirrors = [m for m in MIRROR_CHOICES[1:] if m != 'https://huggingface.co']
    else:
        mirrors = [source]

    os.makedirs(local_dir, exist_ok=True)
    last_err = None
    for mirror in mirrors:
        friendly = MIRROR_DICT.get(mirror, mirror)
        logger.info("超分模型下载源: %s", friendly)
        try:
            snapshot_download(
                repo_id,
                local_dir=local_dir,
                endpoint=None if mirror == 'https://huggingface.co' else mirror,
                local_files_only=False,
                etag_timeout=30,
            )
            return True
        except Exception as e:  # noqa: BLE001
            last_err = str(e)[:200]
            logger.warning("镜像 %s 下载失败: %s", friendly, last_err)
    raise RuntimeError(f"所有镜像下载失败: {last_err}")


def _download_url(url: str, local_dir: str):
    try:
        import requests
    except ImportError:
        raise RuntimeError("未安装 requests，无法下载直链模型（pip install requests）")
    os.makedirs(local_dir, exist_ok=True)
    fname = os.path.basename(url.split('?')[0]) or 'model.bin'
    dest = os.path.join(local_dir, fname)
    resp = requests.get(url, stream=True, timeout=30)
    resp.raise_for_status()
    total = int(resp.headers.get('content-length', 0))
    done = 0
    with open(dest, 'wb') as f:
        for chunk in resp.iter_content(chunk_size=1 << 16):
            if not chunk:
                continue
            f.write(chunk)
            done += len(chunk)
            if total:
                _active["progress"] = f"{done * 100 // total}%"
    return dest


# 后台下载状态（供前端轮询）
_active = {"running": False, "model_id": None, "status": "", "progress": ""}


def download_model(model_id: str, source: str = 'auto',
                   custom_repo: str = None, custom_url: str = None) -> dict:
    """启动模型下载（后台线程）。返回是否已开始。"""
    if _active["running"]:
        return {"started": False, "error": "已有下载任务进行中"}

    # 解析目标
    target = None
    scale = None
    if custom_repo:
        target = {"id": model_id or "custom_hf", "type": "hf", "repo_id": custom_repo}
    elif custom_url:
        target = {"id": model_id or "custom_url", "type": "url", "repo_id": custom_url}
    else:
        for m in PRESET_MODELS:
            if m["id"] == model_id:
                target = m
                scale = m.get("scale")
                break
    if not target:
        return {"started": False, "error": f"未知模型: {model_id}"}

    mid = target["id"]
    local_dir = _model_dir(mid)

    def _run():
        _active["running"] = True
        _active["model_id"] = mid
        _active["status"] = "下载中"
        _active["progress"] = "0%"
        try:
            if target["type"] == "hf":
                _download_hf(target["repo_id"], local_dir, source)
            else:
                _download_url(target["repo_id"], local_dir)
            if not detect_model(mid):
                raise RuntimeError("下载完成但未找到权重文件(.onnx/.pth/.pt)")
            _active["status"] = "完成"
        except Exception as e:  # noqa: BLE001
            _active["status"] = f"失败: {str(e)[:160]}"
            logger.error("超分模型下载失败: %s", e)
        finally:
            _active["running"] = False

    threading.Thread(target=_run, name="sr-model-dl", daemon=True).start()
    return {"started": True, "model_id": mid}


def download_status() -> dict:
    return dict(_active)


def uninstall_model(model_id: str) -> dict:
    d = _model_dir(model_id)
    if not os.path.exists(d):
        return {"success": False, "error": "模型目录不存在"}
    try:
        shutil.rmtree(d)
        return {"success": True}
    except Exception as e:  # noqa: BLE001
        return {"success": False, "error": str(e)[:160]}


def resolve_weight_file(model_id: str):
    """供 superres_service 解析实际加载文件。"""
    return _resolve_weight_file(model_id)
