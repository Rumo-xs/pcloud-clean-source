import os
import hmac
import hashlib
from functools import wraps
from flask import request, session, jsonify


def generate_csrf_token():
    if 'csrf_token' not in session:
        session['csrf_token'] = os.urandom(32).hex()
    return session['csrf_token']


def validate_csrf(f):
    @wraps(f)
    def decorated(*args, **kwargs):
        if request.method in ['GET', 'HEAD', 'OPTIONS']:
            return f(*args, **kwargs)
        token = request.headers.get('X-CSRF-Token') or request.form.get('csrf_token')
        if not token or token != session.get('csrf_token'):
            return jsonify({'error': 'CSRF 验证失败', 'code': 'ERR_CSRF'}), 403
        return f(*args, **kwargs)
    return decorated


# navigator.sendBeacon 无法携带自定义 header 的端点（页面卸载时机不可延迟取 token）
CSRF_EXEMPT_PATHS = {
    '/api/video/history/record',
    '/api/video/hls_end',
}


def register_csrf_guard(app):
    """全域 CSRF 守卫：对已登录会话的写请求（POST/PUT/PATCH/DELETE）强制校验 token。

    - 未登录请求不拦截：保持原 401 语义；CSRF 攻击本就依赖受害者的会话 cookie，未登录无可乘之机
    - token 取 X-CSRF-Token header 或 csrf_token form 字段（与 validate_csrf 口径一致）
    - sendBeacon 进度上报端点在 CSRF_EXEMPT_PATHS 豁免
    """
    @app.before_request
    def _csrf_guard():
        if request.method in ('GET', 'HEAD', 'OPTIONS'):
            return None
        if not session.get('username'):
            return None
        if request.path in CSRF_EXEMPT_PATHS:
            return None
        token = request.headers.get('X-CSRF-Token') or request.form.get('csrf_token')
        if not token or token != session.get('csrf_token'):
            return jsonify({'error': 'CSRF 验证失败', 'code': 'ERR_CSRF'}), 403
        return None
