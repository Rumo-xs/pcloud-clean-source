import os
from flask import Blueprint, request, session, jsonify, send_file, current_app
from src.core.file.share_manager import ShareManager
from src.control.security.decorators import require_login, require_permission
from src.core.file.file_manager import FileManager

share_bp = Blueprint('share', __name__)


def _get_share_manager():
    return current_app.config.get('SHARE_MANAGER') or ShareManager()


@share_bp.route('/create', methods=['POST'])
@require_permission('upload')
def create_share():
    data = request.get_json(silent=True) or {}
    path = data.get('path', '')
    expiration = int(data.get('expiration', 24))
    password = data.get('password', '')
    if not path:
        return jsonify({'error': '缺少路径参数'}), 400
    um = current_app.config['USER_MANAGER']
    user = um.get_user_info(session['username'])
    real_path = FileManager.resolve_path(user, path)
    if not real_path or not os.path.isfile(real_path):
        return jsonify({'error': '文件不存在'}), 404
    if expiration < 1:
        expiration = 1
    if expiration > 720:
        expiration = 720
    sm = _get_share_manager()
    token = sm.create_share(real_path, expiration_hours=expiration, password=password)
    return jsonify({
        'success': True,
        'token': token,
        'url': '/share/' + token
    })


@share_bp.route('/info/<token>')
def share_info(token):
    sm = _get_share_manager()
    share = sm.get_share(token)
    if not share:
        return jsonify({'error': '分享链接不存在或已过期'}), 404
    return jsonify({
        'success': True,
        'share': {
            'file_name': share['file_name'],
            'file_size': share['file_size'],
            'has_password': share['has_password'],
            'created_at': share['created_at'],
            'expires_at': share['expires_at'],
            'download_count': share['download_count'],
        }
    })


@share_bp.route('/verify/<token>', methods=['POST'])
def verify_password(token):
    data = request.get_json(silent=True) or {}
    password = data.get('password', '')
    sm = _get_share_manager()
    share = sm.get_share(token)
    if not share:
        return jsonify({'error': '分享链接不存在或已过期'}), 404
    if not share.get('has_password'):
        return jsonify({'success': True, 'verified': True})
    if sm.verify_password(token, password):
        session['share_verified_' + token] = True
        return jsonify({'success': True, 'verified': True})
    return jsonify({'success': True, 'verified': False})


@share_bp.route('/download/<token>', methods=['POST', 'GET'])
def download_share(token):
    sm = _get_share_manager()
    share = sm.get_share(token)
    if not share:
        return jsonify({'error': '分享链接不存在或已过期'}), 404
    if share.get('has_password'):
        if not session.get('share_verified_' + token):
            return jsonify({'error': '需要密码验证'}), 403
    real_path = share['file_path']
    if not os.path.isfile(real_path):
        return jsonify({'error': '原始文件已不存在'}), 404
    sm.increment_download_count(token)
    filename = share['file_name']
    return send_file(real_path, as_attachment=True, download_name=filename)


@share_bp.route('/list')
@require_login
def list_shares():
    sm = _get_share_manager()
    all_shares = sm.list_shares()
    return jsonify({'success': True, 'shares': all_shares})


@share_bp.route('/delete', methods=['POST'])
@require_login
def delete_share():
    data = request.get_json(silent=True) or {}
    token = data.get('token', '')
    if not token:
        return jsonify({'error': '缺少token参数'}), 400
    sm = _get_share_manager()
    if sm.delete_share(token):
        return jsonify({'success': True})
    return jsonify({'error': '分享记录不存在'}), 404
