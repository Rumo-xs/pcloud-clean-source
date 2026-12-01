from flask import Blueprint, request, session, jsonify, current_app
from src.control.security.csrf import generate_csrf_token
from backend.api.misc.services.auth_service import (
    verify_login,
    verify_admin_login,
    build_user_session_info,
    build_captcha_config,
    build_current_user_info,
)
from backend.api.misc.services.device_token import (
    issue_token,
    issue_or_get_token,
    verify_token,
    revoke_token,
)
import logging

logger = logging.getLogger(__name__)

auth_bp = Blueprint('auth', __name__)


@auth_bp.route('/csrf_token')
def csrf_token():
    token = generate_csrf_token()
    return jsonify({'csrf_token': token})


@auth_bp.route('/captcha_config')
def captcha_config():
    cfg = current_app.config.get('CONFIG_MANAGER')
    result = build_captcha_config(cfg)
    return jsonify(result)


@auth_bp.route('/login', methods=['POST'])
def login():
    data = request.get_json(silent=True)
    if not data:
        return jsonify({'success': False, 'message': '请求数据格式错误'}), 400
    username = data.get('username')
    password = data.get('password')
    um = current_app.config['USER_MANAGER']
    user_info = verify_login(username, password, um)
    if user_info:
        session.clear()
        session.permanent = True
        sess_info = build_user_session_info(user_info)
        session.update(sess_info)
        generate_csrf_token()
        # 同时签发设备令牌：移动壳把它写进 localStorage，
        # 下次启动即使 WebView 的 HttpOnly cookie 丢了也能直接换回会话。
        token = issue_token(user_info['username'])
        return jsonify({
            'success': True,
            'role': user_info['role'],
            'device_token': token,
        })
    return jsonify({'success': False, 'message': '用户名或密码错误'}), 401


@auth_bp.route('/device_token')
def device_token():
    """已登录时领取设备令牌（移动壳靠它做免登录）。"""
    username = session.get('username')
    if not username:
        return jsonify({'success': False, 'message': '未登录'}), 401
    return jsonify({
        'success': True,
        'device_token': issue_or_get_token(username),
    })


@auth_bp.route('/token_login', methods=['POST'])
def token_login():
    """用设备令牌换会话（移动端免登录入口）。"""
    data = request.get_json(silent=True) or {}
    token = (data.get('token') or '').strip()
    username = verify_token(token)
    if not username:
        return jsonify({'success': False, 'message': '令牌无效或已过期'}), 401

    um = current_app.config['USER_MANAGER']
    user_info = um.get_user_info(username)
    if not user_info:
        revoke_token(token)
        return jsonify({'success': False, 'message': '用户不存在'}), 401

    session.clear()
    session.permanent = True
    session.update(build_user_session_info(user_info))
    generate_csrf_token()
    return jsonify({'success': True, 'role': user_info.get('role')})


@auth_bp.route('/admin_login', methods=['POST'])
def admin_login():
    data = request.get_json()
    username = data.get('username')
    password = data.get('password')
    um = current_app.config['USER_MANAGER']
    user_info = verify_admin_login(username, password, um)
    if user_info:
        session.clear()
        session.permanent = True
        sess_info = build_user_session_info(user_info)
        session.update(sess_info)
        generate_csrf_token()
        return jsonify({'success': True, 'role': 'admin'})
    return jsonify({'success': False, 'message': '管理员用户名或密码错误'}), 401


@auth_bp.route('/logout', methods=['POST'])
def logout():
    session.clear()
    return jsonify({'success': True})


@auth_bp.route('/current_user')
def current_user():
    resp_body, status = build_current_user_info(
        session.get('username'),
        session.get('role'),
    )
    return jsonify(resp_body), status


__all__ = [
    'auth_bp',
    'csrf_token',
    'captcha_config',
    'login',
    'admin_login',
    'logout',
    'current_user',
]
