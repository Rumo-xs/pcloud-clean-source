"""
结构化JSON日志系统

将标准Python日志转换为结构化JSON格式，便于：
- 日志聚合（ELK/Loki/Grafana）
- 链路追踪（trace_id贯穿请求生命周期）
- 按字段过滤和搜索
- 性能分析（记录耗时）

使用示例：
    from src.base.logger.structured_logger import get_logger

    log = get_logger('my_module')
    log.info("用户登录", extra={
        'user_id': 123,
        'ip': '192.168.1.1',
        'duration_ms': 45.2
    })

输出：
    {"timestamp":"2026-07-15T10:30:00","level":"INFO","logger":"my_module",
     "message":"用户登录","user_id":123,"ip":"192.168.1.1","duration_ms":45.2}
"""

import os
import sys
import json
import time
import logging
import threading
import traceback
from datetime import datetime
from typing import Optional, Dict, Any

try:
    from .safe_rotating_handler import SafeRotatingFileHandler as RotatingFileHandler
except Exception:
    from logging.handlers import RotatingFileHandler

from src.base.paths import LOG_DIR, LOG_APP_FILE, LOG_APP_JSON_FILE
os.makedirs(LOG_DIR, exist_ok=True)

# 线程本地存储：存储当前请求的trace_id和上下文
_thread_local = threading.local()


def set_trace_id(trace_id: str):
    """设置当前线程的trace_id"""
    _thread_local.trace_id = trace_id


def get_trace_id() -> Optional[str]:
    """获取当前线程的trace_id"""
    return getattr(_thread_local, 'trace_id', None)


def clear_trace_id():
    """清除当前线程的trace_id"""
    if hasattr(_thread_local, 'trace_id'):
        delattr(_thread_local, 'trace_id')


def set_log_context(**kwargs):
    """设置当前线程的日志上下文（会附加到每条日志中）"""
    if not hasattr(_thread_local, 'context'):
        _thread_local.context = {}
    _thread_local.context.update(kwargs)


def get_log_context() -> Dict[str, Any]:
    """获取当前线程的日志上下文"""
    return getattr(_thread_local, 'context', {})


def clear_log_context():
    """清除当前线程的日志上下文"""
    if hasattr(_thread_local, 'context'):
        delattr(_thread_local, 'context')


class JSONFormatter(logging.Formatter):
    """JSON格式日志格式化器"""

    def format(self, record: logging.LogRecord) -> str:
        log_obj = {
            'timestamp': datetime.fromtimestamp(record.created).isoformat(),
            'level': record.levelname,
            'logger': record.name,
            'message': record.getMessage(),
        }

        # 添加trace_id（如果存在）
        trace_id = get_trace_id()
        if trace_id:
            log_obj['trace_id'] = trace_id

        # 添加线程日志上下文
        context = get_log_context()
        if context:
            log_obj.update(context)

        # 添加extra字段
        for key in ['user_id', 'ip', 'duration_ms', 'path', 'method', 'status_code',
                    'task_type', 'token_id', 'error_code', 'extra']:
            if hasattr(record, key):
                log_obj[key] = getattr(record, key)

        # 异常信息
        if record.exc_info:
            log_obj['exception'] = {
                'type': record.exc_info[0].__name__ if record.exc_info[0] else None,
                'message': str(record.exc_info[1]) if record.exc_info[1] else None,
                'traceback': traceback.format_exception(*record.exc_info) if record.exc_info else None,
            }

        # 源码位置（DEBUG级别时记录）
        if record.levelno <= logging.DEBUG:
            log_obj['source'] = {
                'file': record.pathname,
                'line': record.lineno,
                'function': record.funcName,
            }

        return json.dumps(log_obj, ensure_ascii=False, default=str)


class TextFormatter(logging.Formatter):
    """人类可读的文本格式（保留向后兼容）"""

    def format(self, record: logging.LogRecord) -> str:
        trace = get_trace_id()
        trace_prefix = f"[{trace[:8]}] " if trace else ""
        msg = record.getMessage()
        if record.exc_info:
            msg += "\n" + "".join(traceback.format_exception(*record.exc_info))
        return f"{datetime.fromtimestamp(record.created).strftime('%Y-%m-%d %H:%M:%S')} [{record.levelname}] {trace_prefix}{record.name}: {msg}"


class LoggerManager:
    """日志管理器（单例）"""

    _instance = None
    _lock = threading.Lock()

    def __new__(cls):
        with cls._lock:
            if cls._instance is None:
                cls._instance = super().__new__(cls)
                cls._instance._initialized = False
            return cls._instance

    def __init__(self):
        if self._initialized:
            return
        self._initialized = True

        self._json_handler = None
        self._text_handler = None
        self._console_handler = None
        self._current_level = logging.INFO
        self._use_json = False  # 默认文本格式，可通过配置切换

        self._setup_handlers()

    def _setup_handlers(self):
        """初始化日志处理器"""
        root = logging.getLogger()
        root.setLevel(self._current_level)

        # 清除旧的handler（避免重复），并关闭文件句柄
        for h in list(root.handlers):
            root.removeHandler(h)
            try:
                h.close()
            except Exception:
                pass

        # 控制台输出（文本格式，便于开发时阅读）
        self._console_handler = logging.StreamHandler(sys.stdout)
        self._console_handler.setLevel(self._current_level)
        self._console_handler.setFormatter(TextFormatter())
        root.addHandler(self._console_handler)

        # 文本格式文件日志（向后兼容）
        self._text_handler = RotatingFileHandler(
            LOG_APP_FILE,
            maxBytes=10 * 1024 * 1024,
            backupCount=5,
            encoding='utf-8'
        )
        self._text_handler.setLevel(self._current_level)
        self._text_handler.setFormatter(TextFormatter())
        root.addHandler(self._text_handler)

        # JSON格式文件日志（结构化，用于分析）
        self._json_handler = RotatingFileHandler(
            LOG_APP_JSON_FILE,
            maxBytes=20 * 1024 * 1024,
            backupCount=10,
            encoding='utf-8'
        )
        self._json_handler.setLevel(self._current_level)
        self._json_handler.setFormatter(JSONFormatter())
        root.addHandler(self._json_handler)

    def set_level(self, level: int):
        """动态调整日志级别"""
        self._current_level = level
        root = logging.getLogger()
        root.setLevel(level)
        for handler in root.handlers:
            handler.setLevel(level)

    def get_level(self) -> int:
        return self._current_level

    def enable_json_console(self, enable: bool = True):
        """切换控制台输出为JSON格式（生产环境用）"""
        if enable:
            self._console_handler.setFormatter(JSONFormatter())
        else:
            self._console_handler.setFormatter(TextFormatter())


# 全局日志管理器实例
_logger_manager = LoggerManager()


def get_logger(name: str) -> logging.Logger:
    """获取指定名称的logger"""
    return logging.getLogger(name)


def set_log_level(level: int):
    """动态设置全局日志级别"""
    _logger_manager.set_level(level)


def get_log_level() -> int:
    """获取当前全局日志级别"""
    return _logger_manager.get_level()


# 兼容旧代码：将现有的根logger配置迁移到LoggerManager
# 确保web_main.py中初始化的logger不会冲突
def ensure_initialized():
    """确保日志系统已初始化（在web_main.py中调用）"""
    pass  # LoggerManager单例在导入时已初始化
