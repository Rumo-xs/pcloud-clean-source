"""src.core.task 包入口 —— 惰性导出（PEP 562）

⚠ 本包只要被任何语句引用（例如 `from src.core.task.hls_manager import HLSManager`），
Python 就会**先执行本 __init__**。所以这里绝不能 eager import 子模块：

  `from .subtitle_manager import ...` 会级联拉起整条 ASR 模型栈
  （subtitle_engine_factory → subtitle_engine → subtitle_model →
    faster_whisper / ctranslate2 / transformers / torch / funasr / sklearn），
  实测把 web_main 的启动 import 从 ~0.8s 顶到 ~27s（占总启动时间 97%）。

注意：web_main.py 里 `app.config['SUBTITLE_MANAGER'] = None` 那套懒加载
只挡住了 **SubtitleManager 的实例化**，挡不住模块级 import —— 包 __init__
是 eager 的，import 链照样跑满。

因此改为按需加载：只有真正访问 `SubtitleManager` 等名字时才 import 对应模块。
现有代码全部直接 `from src.core.task.xxx import ...`（无 `from src.core.task import *`），
不依赖本包导出，故本改动对调用方完全透明。
"""
from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:  # 仅供类型检查 / IDE 跳转，运行时不执行
    from .hls_manager import StreamingSession, HLSManager
    from .subtitle_manager import SubtitleTask, SubtitleManager
    from .auto_subtitle import AutoSubtitleMonitor

# 导出名 -> (子模块相对名, 该模块内的属性名)
_EXPORTS = {
    'StreamingSession': ('.hls_manager', 'StreamingSession'),
    'HLSManager': ('.hls_manager', 'HLSManager'),
    'SubtitleTask': ('.subtitle_manager', 'SubtitleTask'),
    'SubtitleManager': ('.subtitle_manager', 'SubtitleManager'),
    'AutoSubtitleMonitor': ('.auto_subtitle', 'AutoSubtitleMonitor'),
}

__all__ = list(_EXPORTS)


def __getattr__(name):
    """按需加载导出名（PEP 562）。"""
    target = _EXPORTS.get(name)
    if target is None:
        raise AttributeError('module %r has no attribute %r' % (__name__, name))
    import importlib
    mod_name, attr = target
    value = getattr(importlib.import_module(mod_name, __name__), attr)
    globals()[name] = value  # 缓存：后续访问不再走 __getattr__
    return value


def __dir__():
    return sorted(__all__)
