"""文件安全系统 - 兼容性 re-export shim

实际实现已拆分到:
- security_scanner: ClamAV 扫描逻辑 (ScanResult, FileSecurityDB, FileSecurityScanner)
- security_quarantine: 隔离区管理 (SecurityQuarantineMixin)

本文件保持原有 import 路径兼容，不修改任何外部引用。
"""
import threading

from .security_scanner import (
    ScanResult,
    FileSecurityDB,
    FileSecurityScanner,
    QUARANTINE_DIR,
    SECURITY_DB_PATH,
    logger,
)
from .security_quarantine import SecurityQuarantineMixin

# 全局扫描器实例（懒加载）
# 保留在 shim 中以维持原模块级全局状态语义
_scanner_instance = None
_scanner_lock = threading.Lock()


def get_scanner(clamav_path='', quarantine_dir=None):
    """获取全局扫描器实例"""
    global _scanner_instance
    if _scanner_instance is None:
        with _scanner_lock:
            if _scanner_instance is None:
                _scanner_instance = FileSecurityScanner(
                    clamav_path=clamav_path,
                    quarantine_dir=quarantine_dir
                )
    return _scanner_instance


__all__ = [
    'ScanResult',
    'FileSecurityDB',
    'FileSecurityScanner',
    'SecurityQuarantineMixin',
    'get_scanner',
    'QUARANTINE_DIR',
    'SECURITY_DB_PATH',
    'logger',
    '_scanner_instance',
    '_scanner_lock',
]
