"""归档管理器 - 兼容性 re-export shim

实际实现已拆分到:
- archive_extract: 解压逻辑 + ArchiveManager 核心类 + ArchiveTask
- archive_create: 压缩逻辑 (ArchiveCreateMixin)

本文件保持原有 import 路径兼容，不修改任何外部引用。
"""
from .archive_extract import (
    ArchiveTask,
    ArchiveManager,
    ArchiveExtractMixin,
    SUPPORTED_ARCHIVE_EXTS,
    logger,
)
from .archive_create import ArchiveCreateMixin

__all__ = [
    'ArchiveTask',
    'ArchiveManager',
    'ArchiveExtractMixin',
    'ArchiveCreateMixin',
    'SUPPORTED_ARCHIVE_EXTS',
    'logger',
]
