"""用户管理路由：用户增删改查、批量导入/删除 + 访问审计。

定义唯一的 admin_bp Blueprint 实例（其他子路由文件 from .user import admin_bp）。
FR-8 合规：routes 层禁 subprocess/ffmpeg/sqlite3/open('w'/'a')。
"""
import logging

from flask import Blueprint, request, jsonify, current_app, session

from src.control.security.csrf import validate_csrf
from src.control.security.decorators import require_admin

from backend.api.admin.services.user_service import (
    parse_paths, build_user_list, build_user_detail,
)
from backend.api.admin.services.system_service import log_access

logger = logging.getLogger('admin')

# ===== 唯一 admin_bp 实例（其他子路由文件 from .user import admin_bp）=====
admin_bp = Blueprint('admin', __name__)


@admin_bp.route('/users')
@require_admin
def list_users():
    cfg = current_app.config['CONFIG_MANAGER']
    users = cfg.get_users()
    return jsonify(build_user_list(users))


@admin_bp.route('/users/<username>')
@require_admin
def get_user(username):
    cfg = current_app.config['CONFIG_MANAGER']
    user = cfg.get_user(username)
    if user:
        return jsonify(build_user_detail(username, user))
    return jsonify({'error': '用户不存在'}), 404


@admin_bp.route('/users/add', methods=['POST'])
@validate_csrf
@require_admin
def add_user():
    um = current_app.config['USER_MANAGER']
    data = request.get_json(silent=True)
    if not data:
        return jsonify({'error': '请求数据无效'}), 400
    username = data.get('username', '').strip()
    password = data.get('password', '')
    perms = data.get('permissions', {})
    paths = parse_paths(data.get('paths', ''))
    if not username:
        return jsonify({'error': '用户名不能为空'}), 400
    if not password:
        return jsonify({'error': '密码不能为空'}), 400
    try:
        um.add_user(username, password, perms, paths)
    except ValueError as e:
        return jsonify({'error': str(e)}), 400
    except Exception as e:
        return jsonify({'error': f'添加失败: {str(e)}'}), 500
    log_access(session.get('username', 'admin'), f'添加用户 {username}', request.remote_addr)
    return jsonify({'success': True})


@admin_bp.route('/users/edit', methods=['POST'])
@validate_csrf
@require_admin
def edit_user():
    um = current_app.config['USER_MANAGER']
    data = request.get_json(silent=True)
    if not data:
        return jsonify({'error': '请求数据无效'}), 400
    username = data.get('username', '').strip()
    if not username:
        return jsonify({'error': '用户名不能为空'}), 400
    perms = data.get('permissions', {})
    paths = parse_paths(data.get('paths', ''))
    try:
        ok = um.update_user(username, permissions=perms, allowed_paths=paths)
    except ValueError as e:
        return jsonify({'error': str(e)}), 400
    except Exception as e:
        return jsonify({'error': f'更新失败: {str(e)}'}), 500
    if not ok:
        return jsonify({'error': '用户不存在'}), 404
    log_access(session.get('username', 'admin'), f'编辑用户 {username}', request.remote_addr)
    return jsonify({'success': True})


@admin_bp.route('/users/delete', methods=['POST'])
@validate_csrf
@require_admin
def delete_user():
    um = current_app.config['USER_MANAGER']
    username = request.get_json().get('username')
    um.delete_user(username)
    log_access(session.get('username', 'admin'), f'删除用户 {username}', request.remote_addr)
    return jsonify({'success': True})


@admin_bp.route('/users/batch_delete', methods=['POST'])
@validate_csrf
@require_admin
def batch_delete_users():
    um = current_app.config['USER_MANAGER']
    data = request.get_json() or {}
    usernames = data.get('usernames', [])
    if not usernames:
        return jsonify({'error': '缺少用户名列表'}), 400

    deleted = 0
    failed = 0
    errors = []
    for username in usernames:
        try:
            if um.delete_user(username):
                deleted += 1
                log_access(session.get('username', 'admin'), f'批量删除用户 {username}', request.remote_addr)
            else:
                failed += 1
                errors.append({'username': username, 'error': '用户不存在'})
        except Exception as e:
            failed += 1
            errors.append({'username': username, 'error': str(e)})

    return jsonify({
        'success': True,
        'deleted': deleted,
        'failed': failed,
        'errors': errors,
    })


@admin_bp.route('/users/import', methods=['POST'])
@validate_csrf
@require_admin
def import_users():
    um = current_app.config['USER_MANAGER']
    data = request.get_json() or {}
    users_list = data.get('users', [])
    if not users_list:
        return jsonify({'error': '缺少用户数据'}), 400

    imported = 0
    failed = 0
    errors = []
    for u in users_list:
        username = u.get('username', '').strip()
        password = u.get('password', '')
        permissions = u.get('permissions', {})
        paths = u.get('paths', [])
        if not username:
            failed += 1
            errors.append({'username': '', 'error': '用户名不能为空'})
            continue
        try:
            um.add_user(username, password, permissions, paths)
            imported += 1
            log_access(session.get('username', 'admin'), f'导入用户 {username}', request.remote_addr)
        except Exception as e:
            failed += 1
            errors.append({'username': username, 'error': str(e)})

    return jsonify({
        'success': True,
        'imported': imported,
        'failed': failed,
        'errors': errors,
    })
