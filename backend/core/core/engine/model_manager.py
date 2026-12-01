"""统一模型管理器 - 兼容性 re-export shim

实际实现已拆分到:
- model_registry: 模型注册/验证/列表 (ModelInfo, EngineInfo, ModelRegistry, ModelManager)
- model_downloader: 模型下载逻辑 (ModelDownloaderMixin, MIRROR_DICT, MIRROR_CHOICES)

本文件保持原有 import 路径兼容，不修改任何外部引用。
"""
from .model_registry import (
    ModelInfo,
    EngineInfo,
    ModelRegistry,
    ModelManager,
    SIZE_MAPPING,
)
from .model_downloader import (
    ModelDownloaderMixin,
    MIRROR_DICT,
    MIRROR_CHOICES,
    HAS_HF,
)

__all__ = [
    'ModelInfo',
    'EngineInfo',
    'ModelRegistry',
    'ModelManager',
    'ModelDownloaderMixin',
    'SIZE_MAPPING',
    'MIRROR_DICT',
    'MIRROR_CHOICES',
    'HAS_HF',
]
