"""subtitle_manager.py — re-export shim

本文件为兼容性 re-export shim，实际实现已拆分到：
- subtitle_task_model.py        : SubtitleTask 数据类
- subtitle_engine_factory.py    : 引擎初始化与模型管理（_EngineFactoryMixin）
- subtitle_task_queue.py        : 任务队列管理与执行（_TaskQueueMixin）
- subtitle_format.py            : 字幕格式化与解析（_FormatMixin）
- subtitle_translate.py         : 翻译与繁简转换（_TranslateMixin）
- subtitle_task_status.py       : 任务状态查询（_TaskStatusMixin）
- subtitle_finder.py            : 字幕文件查找（_FinderMixin）

旧的 `from src.core.task.subtitle_manager import SubtitleTask, SubtitleManager` 等引用保持兼容。
"""
from .subtitle_task_model import SubtitleTask
from .subtitle_engine_factory import _EngineFactoryMixin
from .subtitle_task_queue import _TaskQueueMixin
from .subtitle_format import _FormatMixin
from .subtitle_translate import _TranslateMixin
from .subtitle_task_status import _TaskStatusMixin
from .subtitle_finder import _FinderMixin


class SubtitleManager(
    _EngineFactoryMixin,
    _TaskQueueMixin,
    _FormatMixin,
    _TranslateMixin,
    _TaskStatusMixin,
    _FinderMixin,
):
    """字幕任务管理器：任务队列 + 引擎初始化 + 翻译 + 格式化 + 状态查询 + 字幕查找

    通过组合多个职责单一的混入类实现，各混入类定义于同目录的子模块中。
    _EngineFactoryMixin 提供 __init__，其余混入类仅提供方法。
    """
    pass


__all__ = ['SubtitleTask', 'SubtitleManager']
