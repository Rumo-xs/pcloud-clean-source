"""本地翻译器 - 兼容性 re-export shim

实际实现已拆分到:
- local_translation_engine: 翻译引擎核心 (LocalTranslator, TranslatorEngineMixin)
- local_translation_downloader: 模型下载与加载 (TranslatorDownloadMixin, 常量)

本文件保持原有 import 路径兼容，不修改任何外部引用。
"""
from .local_translation_engine import (
    LocalTranslator,
    TranslatorEngineMixin,
)
from .local_translation_downloader import (
    TranslatorDownloadMixin,
    SPECIALIZED_MODEL_MAP,
    MULTILINGUAL_MODEL,
    NLLB_MODEL,
    MIRROR_DICT,
    MIRROR_CHOICES,
)

# platform_utils 符号重新导出（原文件导入这些符号，保持兼容）
from .platform_utils import (
    detect_platform,
    detect_cpu_count,
    detect_memory_gb,
    is_wsl,
    get_optimal_batch_size,
    get_optimal_beam_size,
    get_optimal_max_length,
    get_platform_info,
)

__all__ = [
    'LocalTranslator',
    'TranslatorEngineMixin',
    'TranslatorDownloadMixin',
    'SPECIALIZED_MODEL_MAP',
    'MULTILINGUAL_MODEL',
    'NLLB_MODEL',
    'MIRROR_DICT',
    'MIRROR_CHOICES',
    'detect_platform',
    'detect_cpu_count',
    'detect_memory_gb',
    'is_wsl',
    'get_optimal_batch_size',
    'get_optimal_beam_size',
    'get_optimal_max_length',
    'get_platform_info',
]
