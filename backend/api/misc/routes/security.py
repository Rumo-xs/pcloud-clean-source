import os
import logging
from flask import Blueprint, request, session, jsonify, current_app
from src.core.file.file_security import get_scanner, FileSecurityDB
from src.control.security.decorators import require_login, require_permission

logger = logging.getLogger('file_security')

security_bp = Blueprint('security', __name__)


def _normalize_path(file_path):
    """规范化文件路径"""
    if not file_path:
        return ''
    return os.path.normpath(os.path.abspath(file_path))


def _get_scanner():
    """获取配置化的扫描器实例"""
    clamav_path = ''
    quarantine_dir = None
    try:
        cfg = current_app.config.get('CONFIG_MANAGER')
        if cfg:
            srv_cfg = cfg.get_server_config()
            clamav_path = srv_cfg.get('clamav_path', '')
            quarantine_dir = srv_cfg.get('quarantine_dir')
    except Exception as e:
        logger.warning(f'读取安全扫描配置失败: {e}')
    return get_scanner(clamav_path=clamav_path, quarantine_dir=quarantine_dir)


def _get_default_dest_dir():
    """获取默认放行目标目录"""
    try:
        cfg = current_app.config.get('CONFIG_MANAGER')
        if cfg:
            srv_cfg = cfg.get_server_config()
            dest = srv_cfg.get('gopeed_download_dir')
            if dest:
                return dest
    except Exception:
        pass
    return os.path.join('huanchun', 'downloads')


@security_bp.route('/quarantine', methods=['GET'])
@require_login
def quarantine_list():
    """隔离区文件列表（普通用户仅看自己的，admin 看全部）"""
    scanner = _get_scanner()
    username = session.get('username')
    is_admin = session.get('role') == 'admin'

    if is_admin:
        items = scanner.get_quarantine_list()
    else:
        items = scanner.get_quarantine_list(username=username)

    status_filter = request.args.get('status')
    if status_filter:
        items = [item for item in items if item.get('status') == status_filter]

    items.sort(key=lambda x: x.get('quarantined_at', ''), reverse=True)

    return jsonify({'items': items, 'is_admin': is_admin})


@security_bp.route('/allowed_dirs', methods=['GET'])
@require_login
def allowed_dirs():
    """获取当前用户可放行的目录列表（allowed_paths）"""
    username = session.get('username')
    is_admin = session.get('role') == 'admin'
    um = current_app.config.get('USER_MANAGER')

    if is_admin:
        # admin 返回默认下载目录
        return jsonify({
            'dirs': [_get_default_dest_dir()],
            'is_admin': True
        })

    user_info = um.get_user_info(username) if um else None
    dirs = (user_info or {}).get('allowed_paths', [])
    return jsonify({'dirs': dirs, 'is_admin': False})


@security_bp.route('/scan', methods=['POST'])
@require_login
def scan_file():
    """手动扫描指定文件（普通用户仅能扫描自己的文件）"""
    data = request.get_json(silent=True) or {}
    file_path = data.get('path', '')
    if not file_path:
        return jsonify({'success': False, 'error': '缺少文件路径'}), 400

    file_path = _normalize_path(file_path)
    scanner = _get_scanner()

    # 权限校验：普通用户只能扫描自己的文件
    username = session.get('username')
    is_admin = session.get('role') == 'admin'
    record = scanner.db.get(file_path)
    if not is_admin:
        if not record:
            return jsonify({'success': False, 'error': '文件不在隔离区'}), 404
        if record.get('username') != username:
            return jsonify({'success': False, 'error': '无权操作他人文件'}), 403

    if not scanner.is_clamav_available():
        return jsonify({'success': False, 'error': 'ClamAV 未安装'})

    result = scanner.scan_file(file_path)
    return jsonify({
        'success': True,
        'result': {
            'clean': result.clean,
            'threat_name': result.threat_name,
            'scanned_at': result.scanned_at,
        }
    })


@security_bp.route('/approve', methods=['POST'])
@require_login
def approve_file():
    """放行文件（普通用户可放行自己的文件，但目录必须在 allowed_paths 内，且状态为 safe）"""
    data = request.get_json(silent=True) or {}
    file_path = data.get('path', '')
    if not file_path:
        return jsonify({'success': False, 'error': '缺少文件路径'}), 400

    file_path = _normalize_path(file_path)
    dest_dir = _normalize_path(data.get('dest_dir', ''))
    username = session.get('username')
    is_admin = session.get('role') == 'admin'

    scanner = _get_scanner()

    # 1. 校验文件归属
    record = scanner.db.get(file_path)
    if not record:
        return jsonify({'success': False, 'error': '文件不在隔离区'}), 404
    if not is_admin and record.get('username') != username:
        return jsonify({'success': False, 'error': '无权操作他人文件'}), 403

    # 2. 校验文件状态必须为 safe
    if record.get('status') != 'safe':
        return jsonify({'success': False, 'error': f'文件未通过安全扫描（当前状态: {record.get("status", "unknown")}），无法放行'}), 403

    # 3. 校验放行目录
    um = current_app.config.get('USER_MANAGER')
    if is_admin:
        # admin 放行也需指定有效目录
        if not dest_dir:
            return jsonify({'success': False, 'error': '缺少放行目录'}), 400
        user_allowed_paths = None  # admin 不受限制
    else:
        # 普通用户：dest_dir 必须在 allowed_paths 内
        if not dest_dir:
            return jsonify({'success': False, 'error': '缺少放行目录'}), 400
        user_info = um.get_user_info(username) if um else None
        user_allowed_paths = (user_info or {}).get('allowed_paths', [])
        if not user_allowed_paths:
            return jsonify({'success': False, 'error': '用户未配置可放行目录'}), 403

    # 4. 执行放行
    success, error = scanner.approve_file(
        file_path, dest_dir,
        approved_by=username,
        username=username,
        user_allowed_paths=user_allowed_paths
    )
    if not success:
        return jsonify({'success': False, 'error': error}), 500

    dest_path = os.path.join(dest_dir, os.path.basename(file_path))
    return jsonify({'success': True, 'dest_path': dest_path})


@security_bp.route('/delete', methods=['POST'])
@require_login
def delete_quarantine():
    """删除隔离区文件（普通用户仅能删除自己的文件，dangerous 状态仅 admin 可删）"""
    data = request.get_json(silent=True) or {}
    file_path = data.get('path', '')
    if not file_path:
        return jsonify({'success': False, 'error': '缺少文件路径'}), 400

    file_path = _normalize_path(file_path)
    scanner = _get_scanner()

    # 权限校验
    username = session.get('username')
    is_admin = session.get('role') == 'admin'
    record = scanner.db.get(file_path)
    if not is_admin:
        if not record:
            return jsonify({'success': False, 'error': '文件不在隔离区'}), 404
        if record.get('username') != username:
            return jsonify({'success': False, 'error': '无权操作他人文件'}), 403
        # dangerous 状态仅 admin 可删
        if record.get('status') == 'dangerous':
            return jsonify({'success': False, 'error': '危险文件仅管理员可删除'}), 403

    success = scanner.delete_quarantine_file(file_path)
    if not success:
        return jsonify({'success': False, 'error': '删除文件失败'}), 500

    return jsonify({'success': True})


@security_bp.route('/status', methods=['GET'])
@require_login
def file_status():
    """获取指定文件的安全状态"""
    file_path = request.args.get('path', '')
    if not file_path:
        return jsonify({'error': '缺少文件路径'}), 400

    file_path = _normalize_path(file_path)
    scanner = _get_scanner()
    record = scanner.db.get(file_path)

    if not record:
        return jsonify({
            'status': 'unknown',
            'threat_name': '',
            'scanned_at': '',
        })

    return jsonify({
        'status': record.get('status', 'unknown'),
        'threat_name': record.get('threat_name', ''),
        'scanned_at': record.get('scanned_at', ''),
        'quarantined_at': record.get('quarantined_at', ''),
        'updated_at': record.get('updated_at', ''),
        'source': record.get('source', ''),
        'task_id': record.get('task_id', ''),
    })


@security_bp.route('/cleanup', methods=['POST'])
@require_permission('manage')
def cleanup_expired():
    """手动触发清理超期隔离文件"""
    retention_days = 30
    try:
        cfg = current_app.config.get('CONFIG_MANAGER')
        if cfg:
            srv_cfg = cfg.get_server_config()
            retention_days = int(srv_cfg.get('quarantine_retention_days', 30))
    except Exception as e:
        logger.warning(f'读取隔离保留天数配置失败: {e}')

    scanner = _get_scanner()
    removed = scanner.cleanup_expired(retention_days=retention_days)
    return jsonify({'success': True, 'removed': removed})
