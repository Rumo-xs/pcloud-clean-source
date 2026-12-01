"""
Flask 统一异常处理中间件

目标：
1. 捕获所有未处理的异常，避免返回500 HTML页面
2. 统一API错误响应格式
3. 使用 error_codes.py 中定义的标准错误码
4. 自动记录异常日志（含trace_id和堆栈）
5. 区分生产环境（隐藏细节）和开发环境（返回堆栈）

使用方式（在web_main.py中注册）：
    from src.base.logger.error_handler import ErrorHandlerMiddleware
    ErrorHandlerMiddleware(app)
"""

import os
import sys
import json
import traceback
import logging
from flask import Flask, request, jsonify
from werkzeug.exceptions import HTTPException

from src.base.logger.structured_logger import get_trace_id

_log = logging.getLogger('error_handler')

# 环境判断：生产环境隐藏敏感信息
IS_PRODUCTION = os.environ.get('FLASK_ENV', 'development') == 'production'

# 内联错误码定义（避免mod包重定向问题）
_ERROR_CODES = {
    'ERR_UNAUTHORIZED': {'message': '未登录', 'status': 401},
    'ERR_FORBIDDEN': {'message': '无权限', 'status': 403},
    'ERR_NOT_FOUND': {'message': '资源不存在', 'status': 404},
    'ERR_BAD_REQUEST': {'message': '请求参数错误', 'status': 400},
    'ERR_USER_EXISTS': {'message': '用户已存在', 'status': 409},
    'ERR_WEAK_PASSWORD': {'message': '密码强度不足', 'status': 400},
    'ERR_CSRF': {'message': 'CSRF 验证失败', 'status': 403},
    'ERR_FILE_NOT_FOUND': {'message': '文件不存在', 'status': 404},
    'ERR_PATH_NOT_ALLOWED': {'message': '路径不在允许范围内', 'status': 403},
    'ERR_SERVICE_UNAVAILABLE': {'message': '服务不可用', 'status': 503},
    'ERR_INTERNAL': {'message': '服务器内部错误', 'status': 500},
    'INTERNAL_ERROR': {'message': '服务器内部错误', 'status': 500},
    'USER_NOT_FOUND': {'message': '用户不存在', 'status': 404},
    'PARAM_REQUIRED': {'message': '缺少必要参数', 'status': 400},
    'PASSWORD_TOO_SHORT': {'message': '密码长度不足', 'status': 400},
    'BAD_REQUEST': {'message': '请求参数错误', 'status': 400},
    'UNAUTHORIZED': {'message': '未登录', 'status': 401},
    'FORBIDDEN': {'message': '无权限', 'status': 403},
    'NOT_FOUND': {'message': '资源不存在', 'status': 404},
    'METHOD_NOT_ALLOWED': {'message': '请求方法不允许', 'status': 405},
    'TOO_MANY_REQUESTS': {'message': '请求过于频繁', 'status': 429},
}


def _get_error_info(code: str):
    """获取错误码信息"""
    return _ERROR_CODES.get(code, _ERROR_CODES.get('ERR_INTERNAL', {'message': '服务器内部错误', 'status': 500}))


class AppException(Exception):
    """
    应用自定义异常

    业务代码主动抛出的异常，携带标准错误码。
    """
    def __init__(self, code: str, message: str = None, status_code: int = None, extra: dict = None):
        self.code = code
        info = _get_error_info(code)
        self.message = message or info.get('message', '未知错误')
        self.status_code = status_code or info.get('status', 500)
        self.extra = extra or {}
        super().__init__(self.message)


class ErrorHandlerMiddleware:
    """Flask统一异常处理中间件"""

    def __init__(self, app: Flask = None):
        self.app = app
        if app is not None:
            self.init_app(app)

    def init_app(self, app: Flask):
        """注册到Flask应用"""

        # ===== 1. 处理自定义 AppException =====
        @app.errorhandler(AppException)
        def handle_app_exception(exc: AppException):
            trace_id = get_trace_id()
            _log.warning(
                "[AppException] %s | %s | path=%s | trace=%s",
                exc.code, exc.message, request.path, trace_id[:8] if trace_id else None,
                extra={'error_code': exc.code, 'path': request.path}
            )
            response = {
                'success': False,
                'code': exc.code,
                'message': exc.message,
            }
            if exc.extra:
                response['extra'] = exc.extra
            return jsonify(response), exc.status_code

        # ===== 2. 处理 Flask HTTPException (如 404, 405) =====
        @app.errorhandler(HTTPException)
        def handle_http_exception(exc: HTTPException):
            trace_id = get_trace_id()
            code_map = {
                400: 'BAD_REQUEST',
                401: 'UNAUTHORIZED',
                403: 'FORBIDDEN',
                404: 'NOT_FOUND',
                405: 'METHOD_NOT_ALLOWED',
                429: 'TOO_MANY_REQUESTS',
            }
            err_code = code_map.get(exc.code, 'INTERNAL_ERROR')
            _log.warning(
                "[HTTPException] %d %s | path=%s | trace=%s",
                exc.code, exc.description, request.path, trace_id[:8] if trace_id else None
            )
            return jsonify({
                'success': False,
                'code': err_code,
                'message': exc.description or _get_error_info(err_code).get('message', '未知错误'),
            }), exc.code

        # ===== 3. 处理所有其他未捕获异常 =====
        @app.errorhandler(Exception)
        def handle_generic_exception(exc: Exception):
            trace_id = get_trace_id()
            tb_str = traceback.format_exc()

            _log.error(
                "[UnhandledException] %s: %s | path=%s | trace=%s\n%s",
                type(exc).__name__, str(exc), request.path,
                trace_id[:8] if trace_id else None, tb_str,
                extra={'path': request.path}
            )

            response = {
                'success': False,
                'code': 'INTERNAL_ERROR',
                'message': '服务器内部错误' if IS_PRODUCTION else str(exc),
            }

            # 开发环境返回堆栈信息
            if not IS_PRODUCTION:
                response['exception_type'] = type(exc).__name__
                response['traceback'] = tb_str.split('\n')

            return jsonify(response), 500

        # ===== 4. 注册请求前钩子：记录错误上下文 =====
        @app.before_request
        def _before_request():
            pass  # trace_middleware已处理

        _log.info("[ErrorHandler] 异常处理中间件已注册 (production=%s)", IS_PRODUCTION)


# ========== 便捷函数：供业务代码使用 ==========

def api_error(code: str, message: str = None, status_code: int = None, extra: dict = None):
    """
    便捷函数：抛出一个API错误

    使用示例：
        if not user:
            raise api_error('USER_NOT_FOUND', '用户不存在')
    """
    raise AppException(code, message, status_code, extra)


def api_validate(condition: bool, code: str, message: str = None):
    """
    便捷函数：条件不满足时抛出错误

    使用示例：
        api_validate(username, 'PARAM_REQUIRED', '用户名不能为空')
        api_validate(len(password) >= 6, 'PASSWORD_TOO_SHORT', '密码至少6位')
    """
    if not condition:
        raise AppException(code, message)


def success_response(data: dict = None, message: str = None) -> dict:
    """
    生成标准成功响应

    使用示例：
        return jsonify(success_response({'user': user.to_dict()}))
    """
    resp = {'success': True}
    if data is not None:
        resp['data'] = data
    if message is not None:
        resp['message'] = message
    return resp
