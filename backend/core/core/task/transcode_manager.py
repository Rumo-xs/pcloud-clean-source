"""视频转码管理器（re-export shim）

原实现已按职责拆分到以下模块，本文件仅做 re-export 以保持向后兼容：
- transcode_settings.py：TranscodeSettings 数据类 + 设置管理
- transcode_job.py：TranscodeJob 数据类
- transcode_gpu.py：GPU 检测与并发调整
- transcode_ffmpeg.py：ffmpeg 执行与路径工具
- transcode_bitrate.py：码率/CRF 计算
- transcode_metadata.py：元数据探测与更新
- transcode_worker.py：任务管理、工作线程、TranscodeManager 类定义

旧引用保持兼容：
    from src.core.task.transcode_manager import TranscodeManager, TranscodeJob, TranscodeSettings
"""
from .transcode_settings import TranscodeSettings, APP_DIR, _log
from .transcode_job import TranscodeJob
from .transcode_worker import TranscodeManager

__all__ = [
    'TranscodeSettings',
    'TranscodeJob',
    'TranscodeManager',
    'APP_DIR',
    '_log',
]
