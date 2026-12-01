from functools import wraps
from flask import session, jsonify, current_app
from src.control.access.user_manager import UserManager

def require_login(f):
    """要求用户已登录"""
    @wraps(f)
    def wrapper(*args, **kwargs):
        if 'username' not in session:
            return jsonify({'error': '未登录', 'code': 'ERR_UNAUTHORIZED'}), 401
        return f(*args, **kwargs)
    return wrapper

def require_permission(action):
    """要求用户有指定权限"""
    def decorator(f):
        @wraps(f)
        @require_login
        def wrapper(*args, **kwargs):
            um = current_app.config.get('USER_MANAGER') or UserManager()
            if not um.check_permission(session['username'], action):
                return jsonify({'error': '无权限', 'code': 'ERR_FORBIDDEN'}), 403
            return f(*args, **kwargs)
        return wrapper
    return decorator

def require_admin(f):
    """要求管理员权限"""
    @wraps(f)
    @require_login
    def wrapper(*args, **kwargs):
        if session.get('role') != 'admin':
            return jsonify({'error': '需要管理员权限', 'code': 'ERR_FORBIDDEN'}), 403
        return f(*args, **kwargs)
    return wrapper
