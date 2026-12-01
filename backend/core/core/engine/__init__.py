"""src.core.engine 包入口 —— 惰性导出（PEP 562）

⚠ 与 src/core/core/task/__init__.py 同一个病：本包只要被任何语句引用
（例如 `from src.core.engine.ai_translator import AITranslator`），
Python 就会**先执行本 __init__**。原实现在此 eager import 了 7 个子模块，
其中 `from .subtitle_engine import ...` 会级联拉起整条 ASR 模型栈
（subtitle_engine → subtitle_model → faster_whisper / ctranslate2 /
  transformers / torch / funasr / sklearn），实测 **22s**。

触发点极不起眼：`backend/api/books/routes/metadata.py:20`
只想拿一个 AITranslator，却让整个服务启动时加载了全套语音识别依赖。

故改为按需加载。全项目无 `from src.core.engine import X` 用法
（一律 `from src.core.engine.<子模块> import X`），改动对调用方透明。
"""
from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:  # 仅供类型检查 / IDE 跳转，运行时不执行
    from .asr_engine import _ASRInfoWrapper, ASRCloudEngine
    from .subtitle_engine import _InfoWrapper, SubtitleEngine
    from .engine_downloader import EngineDownloader
    from .model_manager import ModelInfo, EngineInfo, ModelRegistry, ModelManager
    from .smart_engine import HardwareInfo, SmartEngine
    from .ai_translator import AITranslator
    from .local_translator import LocalTranslator
    from .translator_adapter import VideoTransTranslator

# 导出名 -> (子模块相对名, 该模块内的属性名)
_EXPORTS = {
    '_ASRInfoWrapper': ('.asr_engine', '_ASRInfoWrapper'),
    'ASRCloudEngine': ('.asr_engine', 'ASRCloudEngine'),
    '_InfoWrapper': ('.subtitle_engine', '_InfoWrapper'),
    'SubtitleEngine': ('.subtitle_engine', 'SubtitleEngine'),
    'EngineDownloader': ('.engine_downloader', 'EngineDownloader'),
    'ModelInfo': ('.model_manager', 'ModelInfo'),
    'EngineInfo': ('.model_manager', 'EngineInfo'),
    'ModelRegistry': ('.model_manager', 'ModelRegistry'),
    'ModelManager': ('.model_manager', 'ModelManager'),
    'HardwareInfo': ('.smart_engine', 'HardwareInfo'),
    'SmartEngine': ('.smart_engine', 'SmartEngine'),
    'AITranslator': ('.ai_translator', 'AITranslator'),
    'LocalTranslator': ('.local_translator', 'LocalTranslator'),
    'VideoTransTranslator': ('.translator_adapter', 'VideoTransTranslator'),
}

# 可选依赖：加载失败不抛错，返回 None（保持原 try/except ImportError 语义）
_OPTIONAL = {'VideoTransTranslator'}

__all__ = list(_EXPORTS)


def __getattr__(name):
    """按需加载导出名（PEP 562）。"""
    target = _EXPORTS.get(name)
    if target is None:
        raise AttributeError('module %r has no attribute %r' % (__name__, name))
    import importlib
    mod_name, attr = target
    try:
        value = getattr(importlib.import_module(mod_name, __name__), attr)
    except ImportError:
        if name not in _OPTIONAL:
            raise
        value = None
    globals()[name] = value  # 缓存：后续访问不再走 __getattr__
    return value


def __dir__():
    return sorted(__all__)
