"""subtitle_engine.py — re-export shim

本文件为兼容性 re-export shim，实际实现已拆分到：
- _subtitle_info.py        : _InfoWrapper 类
- subtitle_model.py         : 模型加载与初始化（_ModelMixin）
- subtitle_language.py      : 语言检测（_LanguageMixin）
- subtitle_postprocess.py   : 后处理（_PostProcessMixin）
- subtitle_t2s.py           : 繁简转换（_T2SMixin）
- subtitle_transcribe.py    : 主转录逻辑（_TranscribeMixin）

旧的 `from src.core.engine.subtitle_engine import SubtitleEngine` 等引用保持兼容。
"""
from ._subtitle_info import _InfoWrapper
from .subtitle_model import (
    _ModelMixin,
    FASTER_WHISPER_AVAILABLE,
    WhisperModel,
    TORCH_AVAILABLE,
    torch,
    FUNASR_AVAILABLE,
    funasr,
)
from .subtitle_language import _LanguageMixin
from .subtitle_postprocess import _PostProcessMixin
from .subtitle_t2s import _T2SMixin
from .subtitle_transcribe import _TranscribeMixin


class SubtitleEngine(_ModelMixin, _LanguageMixin, _PostProcessMixin, _T2SMixin, _TranscribeMixin):
    """字幕引擎：ASR 语音识别 + 智能后处理 + 繁简转换

    通过组合多个职责单一的混入类实现，各混入类定义于同目录的子模块中。
    """
    pass


__all__ = [
    '_InfoWrapper',
    'SubtitleEngine',
    'FASTER_WHISPER_AVAILABLE',
    'WhisperModel',
    'TORCH_AVAILABLE',
    'torch',
    'FUNASR_AVAILABLE',
    'funasr',
]
