"""
Flask 链路追踪中间件

为每个HTTP请求自动生成trace_id，贯穿整个请求生命周期：
- 前端传入 X-Request-ID 时复用（支持分布式追踪）
- 无则自动生成 UUID
- 请求结束后自动清理
- 在响应头中返回 X-Request-ID

使用方式（在web_main.py中注册）：
    from src.base.logger.trace_middleware import TraceMiddleware
    TraceMiddleware(app)
"""

import uuid
import time
import logging
from flask import Flask, request, g

from src.base.logger.structured_logger import (
    set_trace_id, clear_trace_id,
    set_log_context, clear_log_context
)

_log = logging.getLogger('trace_middleware')


class TraceMiddleware:
    """Flask链路追踪中间件"""

    def __init__(self, app: Flask = None):
        self.app = app
        if app is not None:
            self.init_app(app)

    def init_app(self, app: Flask):
        """注册到Flask应用"""

        @app.before_request
        def _before_request():
            # 1. 生成或获取trace_id
            trace_id = request.headers.get('X-Request-ID', '') or \
                       request.headers.get('X-Trace-ID', '') or \
                       str(uuid.uuid4())
            g.trace_id = trace_id
            set_trace_id(trace_id)

            # 2. 设置日志上下文
            set_log_context(
                path=request.path,
                method=request.method,
                ip=request.remote_addr or '',
                user_agent=request.headers.get('User-Agent', '')[:100],
            )

            # 3. 记录请求开始时间
            g._request_start_time = time.time()

            _log.debug("[Trace] 请求开始 %s %s (trace_id=%s)",
                       request.method, request.path, trace_id[:8])

        @app.after_request
        def _after_request(response):
            # 1. 计算耗时
            duration_ms = 0.0
            if hasattr(g, '_request_start_time'):
                duration_ms = round((time.time() - g._request_start_time) * 1000, 2)
                response.headers['X-Response-Time'] = f"{duration_ms}ms"

            # 2. 在响应头中返回trace_id
            if hasattr(g, 'trace_id'):
                response.headers['X-Request-ID'] = g.trace_id

            # 3. 记录请求日志（带耗时）
            status_code = response.status_code
            trace_id = getattr(g, 'trace_id', '')[:8]

            # 根据状态码选择日志级别
            if status_code >= 500:
                log_func = _log.error
            elif status_code >= 400:
                log_func = _log.warning
            else:
                log_func = _log.info

            log_func("[Trace] 请求结束 %s %s -> %d (%.2fms) [trace=%s]",
                     request.method, request.path, status_code, duration_ms, trace_id,
                     extra={'status_code': status_code, 'duration_ms': duration_ms})

            # 4. 清理线程本地存储
            clear_trace_id()
            clear_log_context()

            return response

        @app.teardown_request
        def _teardown_request(exception=None):
            """确保异常情况下也能清理"""
            clear_trace_id()
            clear_log_context()
            if exception:
                trace_id = getattr(g, 'trace_id', '')[:8]
                _log.error("[Trace] 请求异常 %s %s [trace=%s]: %s",
                           request.method, request.path, trace_id, exception,
                           exc_info=True)
