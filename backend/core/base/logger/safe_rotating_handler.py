"""
安全的日志轮转处理器（Windows 兼容）

解决 Windows 上 RotatingFileHandler 轮转时 PermissionError 问题：
- 文件被其他进程占用时，重试多次
- 重试失败后跳过轮转，继续写入当前文件
- 确保日志系统不会因轮转失败而崩溃
"""

import os
import time
import logging
from logging.handlers import RotatingFileHandler


class SafeRotatingFileHandler(RotatingFileHandler):
    """
    安全的轮转文件处理器，兼容 Windows 文件锁

    标准 RotatingFileHandler 在 Windows 上当日志文件被其他进程
    （如日志查看器、杀毒软件、多个程序实例）占用时，
    doRollover() 会抛出 PermissionError 导致日志系统报错。

    本类通过以下方式解决：
    1. 轮转失败时重试最多 5 次，每次间隔递增
    2. 所有重试失败后，跳过本次轮转，继续写入当前文件
    3. 追加写入时也捕获异常，避免日志系统崩溃
    """

    def __init__(self, filename, maxBytes=0, backupCount=0,
                 encoding=None, delay=False, errors=None,
                 max_retries=5, retry_delay=0.1):
        """
        Args:
            max_retries: 轮转失败时的最大重试次数
            retry_delay: 首次重试等待时间（秒），后续重试递增
        """
        self.max_retries = max_retries
        self.retry_delay = retry_delay
        super().__init__(
            filename, maxBytes=maxBytes, backupCount=backupCount,
            encoding=encoding, delay=delay, errors=errors
        )

    def doRollover(self):
        """执行日志轮转，失败时重试，最终失败则跳过"""
        if self.backupCount <= 0:
            self.stream.close()
            self.stream = self._open()
            return

        for attempt in range(self.max_retries):
            try:
                super().doRollover()
                return
            except PermissionError:
                if attempt < self.max_retries - 1:
                    wait_time = self.retry_delay * (2 ** attempt)
                    time.sleep(wait_time)
                else:
                    if self.stream:
                        try:
                            self.stream.flush()
                        except Exception:
                            pass
                    return
            except Exception:
                return

    def emit(self, record):
        """发出日志记录，捕获所有异常避免影响主程序"""
        try:
            super().emit(record)
        except Exception:
            pass
