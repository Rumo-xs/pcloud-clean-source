"""Gopeed 下载路由：任务管理 + 配置 + 服务控制 + 种子解析。

定义唯一 gopeed_bp Blueprint。FR-8 合规：routes 层禁 subprocess/sqlite3/open('w')。
subprocess/HTTP 调用已下沉 services/gopeed_service.py，种子解析下沉 services/torrent_service.py。
"""
import os
import uuid
import logging

from flask import Blueprint, request, session, jsonify, current_app, send_file

from src.base.paths import BIN_DIR
from backend.api.download.services.gopeed_service import (
    _get_app_dir,
    _get_base_url,
    _reset_base_url,
    _is_gopeed_running,
    _ensure_gopeed_running,
    _apply_seed_config,
    _gopeed_api,
    _ensure_gopeed_monitor_running,
    _stop_gopeed_monitor,
    _DEFAULT_TRACKERS,
    stop_gopeed,
    apply_optimize_config,
)
from backend.api.download.services.torrent_service import _parse_torrent_file

logger = logging.getLogger('gopeed')

gopeed_bp = Blueprint('gopeed', __name__)


# ========== Flask 依赖辅助函数 ==========

def _check_gopeed_enabled():
    """检查离线下载功能是否启用（向后兼容 cili_* 配置）"""
    try:
        cfg = current_app.config['CONFIG_MANAGER']
        srv = cfg.get_server_config()
        gopeed_on = srv.get('gopeed_downloader_enabled', False)
        cili_on = srv.get('cili_downloader_enabled', False)
        return bool(gopeed_on or cili_on)
    except Exception:
        return False


def _get_download_dir():
    """获取用户隔离区路径（在用户 allowed_paths 内的 .quarantine 子目录）"""
    app_dir = _get_app_dir()
    username = session.get('username', 'default')

    try:
        um = current_app.config.get('USER_MANAGER')
        if um:
            user_info = um.get_user_info(username)
            if user_info and user_info.get('allowed_paths'):
                base = user_info['allowed_paths'][0]
                quarantine_dir = os.path.join(base, '.quarantine')
                os.makedirs(quarantine_dir, exist_ok=True)
                return quarantine_dir
    except Exception as e:
        logger.debug(f'读取用户 allowed_paths 失败: {e}')

    quarantine_dir = os.path.join(app_dir, 'huanchun', 'users', username, 'downloads', '.quarantine')
    os.makedirs(quarantine_dir, exist_ok=True)
    return quarantine_dir


def _get_user_allowed_paths(username):
    """获取用户 allowed_paths（供下载完成后归档使用）"""
    try:
        um = current_app.config.get('USER_MANAGER')
        if um:
            user_info = um.get_user_info(username)
            if user_info:
                return user_info.get('allowed_paths', [])
    except Exception as e:
        logger.debug(f'获取用户 allowed_paths 失败: {e}')
    return []


def _ensure_gopeed_ready():
    """确保 Gopeed 服务就绪（自动启动）"""
    try:
        cfg = current_app.config['CONFIG_MANAGER']
        srv = cfg.get_server_config()
        if srv.get('gopeed_auto_start', srv.get('cili_auto_start', True)):
            if _ensure_gopeed_running():
                _ensure_gopeed_monitor_running()
    except Exception:
        pass


def _find_video_file(task):
    """从任务中找到第一个视频文件及其完整路径"""
    meta = task.get('meta') or {}
    res = meta.get('res') or {}
    files = res.get('files') or []
    video_exts = ('.mp4', '.mkv', '.avi', '.mov', '.webm', '.flv', '.ts', '.wmv', '.m4v')

    download_dir = (meta.get('opts') or {}).get('path', _get_download_dir())
    res_name = res.get('name', '')

    for idx, f in enumerate(files):
        name = f.get('name', '')
        if name.lower().endswith(video_exts):
            parts = [download_dir]
            if res_name:
                parts.append(res_name)
            rel = f.get('path', '')
            if rel:
                parts.append(rel)
            parts.append(name)
            full_path = os.path.join(*parts)
            return idx, name, full_path
    return -1, '', ''


# ========== 服务状态接口 ==========

@gopeed_bp.route('/status')
def get_gopeed_status():
    """获取 Gopeed 服务状态"""
    if 'username' not in session:
        return jsonify({'error': '未登录'}), 401
    try:
        cfg = current_app.config['CONFIG_MANAGER']
        srv = cfg.get_server_config()
        enabled = srv.get('gopeed_downloader_enabled', srv.get('cili_downloader_enabled', False))

        is_running = _is_gopeed_running()

        return jsonify({
            'ok': True,
            'status': 'running' if is_running else 'stopped',
            'enabled': enabled,
            'running': is_running,
        })
    except Exception as e:
        return jsonify({'error': str(e)}), 500


# ========== 配置接口 ==========

@gopeed_bp.route('/config', methods=['GET'])
def get_gopeed_config():
    """获取 Gopeed 下载配置"""
    if 'username' not in session:
        return jsonify({'error': '未登录'}), 401
    try:
        cfg = current_app.config['CONFIG_MANAGER']
        srv = cfg.get_server_config()

        enabled = srv.get('gopeed_downloader_enabled', srv.get('cili_downloader_enabled', False))
        auto_start = srv.get('gopeed_auto_start', srv.get('cili_auto_start', True))
        max_concurrent = srv.get('gopeed_max_concurrent', srv.get('cili_max_concurrent', 3))
        download_dir = srv.get('gopeed_download_dir', srv.get('cili_default_save_dir', 'huanchun/downloads'))
        scan_after = srv.get('scan_after_download', srv.get('cili_scan_after_download', False))
        auto_move = srv.get('auto_move_to_library', srv.get('cili_auto_move_to_library', False))
        library_dir = srv.get('library_dir', srv.get('cili_library_dir', ''))
        port = srv.get('gopeed_port', 9999)
        security_scan = srv.get('security_scan_enabled', True)
        security_scan_after = srv.get('security_scan_after_download', False)
        security_notify = srv.get('security_notify_on_threat', False)
        clamav_path = srv.get('clamav_path', '')
        quarantine_days = srv.get('quarantine_retention_days', 30)
        seed_enabled = srv.get('gopeed_seed_enabled', False)

        return jsonify({
            'enabled': enabled,
            'auto_start': auto_start,
            'max_concurrent': max_concurrent,
            'download_dir': download_dir,
            'default_save_dir': download_dir,
            'port': port,
            'scan_after_download': scan_after,
            'security_scan_enabled': security_scan,
            'security_scan_after_download': security_scan_after,
            'security_notify_on_threat': security_notify,
            'clamav_path': clamav_path,
            'quarantine_retention_days': quarantine_days,
            'auto_move_to_library': auto_move,
            'library_dir': library_dir,
            'gopeed_downloader_enabled': enabled,
            'gopeed_auto_start': auto_start,
            'gopeed_max_concurrent': max_concurrent,
            'seed_enabled': seed_enabled,
        })
    except Exception as e:
        return jsonify({'error': str(e)}), 500


@gopeed_bp.route('/config', methods=['POST'])
def save_gopeed_config():
    """保存 Gopeed 下载配置"""
    if 'username' not in session:
        return jsonify({'error': '未登录'}), 401
    um = current_app.config['USER_MANAGER']
    if not um.check_permission(session['username'], 'manage'):
        return jsonify({'error': '无管理权限'}), 403

    try:
        data = request.get_json(silent=True) or {}
        cfg = current_app.config['CONFIG_MANAGER']
        srv = cfg.get_server_config()

        srv['gopeed_downloader_enabled'] = data.get('enabled', data.get('gopeed_downloader_enabled', srv.get('gopeed_downloader_enabled', False)))
        srv['gopeed_auto_start'] = data.get('auto_start', data.get('gopeed_auto_start', srv.get('gopeed_auto_start', True)))
        srv['gopeed_max_concurrent'] = int(data.get('max_concurrent', data.get('gopeed_max_concurrent', srv.get('gopeed_max_concurrent', 3))))
        srv['gopeed_download_dir'] = data.get('download_dir', data.get('default_save_dir', srv.get('gopeed_download_dir', 'huanchun/downloads')))
        srv['gopeed_port'] = int(data.get('port', srv.get('gopeed_port', 9999)))
        srv['scan_after_download'] = data.get('scan_after_download', srv.get('scan_after_download', False))
        srv['security_scan_enabled'] = data.get('security_scan_enabled', srv.get('security_scan_enabled', True))
        srv['security_scan_after_download'] = data.get('security_scan_after_download', srv.get('security_scan_after_download', False))
        srv['security_notify_on_threat'] = data.get('security_notify_on_threat', srv.get('security_notify_on_threat', False))
        srv['clamav_path'] = data.get('clamav_path', srv.get('clamav_path', ''))
        srv['quarantine_retention_days'] = int(data.get('quarantine_retention_days', srv.get('quarantine_retention_days', 30)))
        srv['auto_move_to_library'] = data.get('auto_move_to_library', srv.get('auto_move_to_library', False))
        srv['library_dir'] = data.get('library_dir', srv.get('library_dir', ''))
        srv['gopeed_seed_enabled'] = bool(data.get('seed_enabled', srv.get('gopeed_seed_enabled', False)))

        cfg.save_server_config(srv)
        _reset_base_url()

        try:
            _apply_seed_config(srv['gopeed_seed_enabled'])
        except Exception as e:
            logger.warning(f'应用做种配置到 Gopeed 失败: {e}')

        return jsonify({'success': True})
    except Exception as e:
        return jsonify({'error': str(e)}), 500


# ========== 任务管理接口 ==========

@gopeed_bp.route('/tasks')
def get_gopeed_tasks():
    """获取任务列表"""
    if 'username' not in session:
        return jsonify({'error': '未登录'}), 401
    if not _check_gopeed_enabled():
        return jsonify({'error': '离线下载功能未启用'}), 403

    result = _gopeed_api('GET', '/api/v1/tasks')
    if isinstance(result, list):
        return jsonify({'ok': True, 'tasks': result})
    if isinstance(result, dict) and result.get('ok') is None and 'error' not in result:
        return jsonify({'ok': True, 'tasks': result.get('tasks', result.get('list', [result]))})
    return jsonify(result)


@gopeed_bp.route('/download', methods=['POST'])
def add_gopeed_download():
    """添加下载任务（支持文件选择和顺序下载）"""
    if 'username' not in session:
        return jsonify({'error': '未登录'}), 401
    if not _check_gopeed_enabled():
        return jsonify({'error': '离线下载功能未启用'}), 403

    data = request.get_json(silent=True) or {}
    source = data.get('source', '').strip()
    if not source:
        return jsonify({'error': '下载源不能为空'}), 400

    _ensure_gopeed_running()

    download_dir = _get_download_dir()
    opts = {'path': download_dir}

    select_files = data.get('selectFiles')
    if select_files and isinstance(select_files, list):
        try:
            opts['selectFiles'] = [int(i) for i in select_files]
        except ValueError:
            pass

    req_data = {'url': source}
    if source.startswith('magnet:') or source.lower().endswith('.torrent'):
        req_data['extra'] = {'trackers': _DEFAULT_TRACKERS}

    result = _gopeed_api('POST', '/api/v1/tasks', {
        'req': req_data,
        'opts': opts
    })
    return jsonify(result)


@gopeed_bp.route('/resolve', methods=['POST'])
def resolve_gopeed_task():
    """解析种子文件或磁力链接，获取文件列表（不开始下载）

    种子文件：使用本地 bencode 解析（绕过 Gopeed resolve 端点的 nil pointer bug）
    磁力链接：使用 Gopeed resolve 端点
    """
    if 'username' not in session:
        return jsonify({'error': '未登录'}), 401
    if not _check_gopeed_enabled():
        return jsonify({'error': '离线下载功能未启用'}), 403

    _ensure_gopeed_running()

    if request.files and 'file' in request.files:
        file = request.files['file']
        if file.filename == '' or not file.filename.lower().endswith('.torrent'):
            return jsonify({'error': '请上传 .torrent 种子文件'}), 400

        torrents_dir = os.path.join(BIN_DIR, 'gopeed', 'data', 'torrents')
        os.makedirs(torrents_dir, exist_ok=True)
        safe_name = f'{uuid.uuid4().hex}_{file.filename}'
        torrent_path = os.path.join(torrents_dir, safe_name)
        file.save(torrent_path)
        source = 'file:///' + torrent_path.replace('\\', '/')

        parsed = _parse_torrent_file(torrent_path)
        if parsed is None:
            return jsonify({'error': '种子文件解析失败，可能已损坏'}), 400

        return jsonify({
            'ok': True,
            'source': source,
            'name': parsed['name'],
            'size': parsed['size'],
            'files': parsed['files']
        })

    data = request.get_json(silent=True) or {}
    source = data.get('source', '').strip()
    if not source or not source.startswith('magnet:'):
        return jsonify({'error': '无效的磁力链接'}), 400

    result = _gopeed_api('POST', '/api/v1/resolve', {
        'req': {'url': source}
    }, timeout=120)

    if isinstance(result, dict) and result.get('ok'):
        res = result.get('res') or {}
        return jsonify({
            'ok': True,
            'source': source,
            'name': res.get('name', ''),
            'size': res.get('size', 0),
            'files': res.get('files', [])
        })

    error_msg = result.get('error', '解析失败') if isinstance(result, dict) else '解析失败'
    return jsonify({'error': error_msg}), 500


@gopeed_bp.route('/stream/<task_id>')
def stream_task_file(task_id):
    """流式播放正在下载的视频文件（边下边播）"""
    if 'username' not in session:
        return jsonify({'error': '未登录'}), 401

    result = _gopeed_api('GET', f'/api/v1/tasks/{task_id}')
    if not isinstance(result, dict) or not result.get('ok'):
        return jsonify({'error': '任务不存在'}), 404

    idx, name, file_path = _find_video_file(result)
    if not name:
        return jsonify({'error': '未找到视频文件'}), 404

    if not os.path.exists(file_path):
        return jsonify({'error': '文件尚未创建，请等待下载开始'}), 404

    ext = os.path.splitext(name)[1].lower()
    mime_map = {
        '.mp4': 'video/mp4', '.mkv': 'video/x-matroska',
        '.avi': 'video/x-msvideo', '.mov': 'video/quicktime',
        '.webm': 'video/webm', '.flv': 'video/x-flv',
        '.ts': 'video/mp2t', '.wmv': 'video/x-ms-wmv',
        '.m4v': 'video/x-m4v'
    }
    mimetype = mime_map.get(ext, 'application/octet-stream')
    return send_file(file_path, conditional=True, mimetype=mimetype)


@gopeed_bp.route('/upload', methods=['POST'])
def upload_gopeed_torrent():
    """上传种子文件并添加下载任务"""
    if 'username' not in session:
        return jsonify({'error': '未登录'}), 401
    if not _check_gopeed_enabled():
        return jsonify({'error': '离线下载功能未启用'}), 403

    if 'file' not in request.files:
        return jsonify({'error': '未选择文件'}), 400

    file = request.files['file']
    if file.filename == '':
        return jsonify({'error': '未选择文件'}), 400
    if not file.filename.lower().endswith('.torrent'):
        return jsonify({'error': '仅支持 .torrent 种子文件'}), 400

    torrents_dir = os.path.join(BIN_DIR, 'gopeed', 'data', 'torrents')
    os.makedirs(torrents_dir, exist_ok=True)
    safe_name = f'{uuid.uuid4().hex}_{file.filename}'
    torrent_path = os.path.join(torrents_dir, safe_name)
    try:
        file.save(torrent_path)
        logger.info(f'种子文件已保存: {torrent_path}')
    except Exception as e:
        return jsonify({'error': f'保存文件失败: {e}'}), 500

    _ensure_gopeed_running()

    file_url = 'file:///' + torrent_path.replace('\\', '/')
    download_dir = _get_download_dir()

    result = _gopeed_api('POST', '/api/v1/tasks', {
        'req': {
            'url': file_url,
            'extra': {'trackers': _DEFAULT_TRACKERS}
        },
        'opts': {'path': download_dir}
    })

    if isinstance(result, dict) and result.get('ok'):
        task_id = result.get('data') or result.get('id')
        return jsonify({'ok': True, 'id': task_id})
    return jsonify(result)


@gopeed_bp.route('/pause', methods=['POST'])
def pause_gopeed_task():
    """暂停任务"""
    if 'username' not in session:
        return jsonify({'error': '未登录'}), 401
    if not _check_gopeed_enabled():
        return jsonify({'error': '离线下载功能未启用'}), 403

    data = request.get_json(silent=True) or {}
    task_id = data.get('id')
    if not task_id:
        return jsonify({'error': '缺少任务ID'}), 400

    result = _gopeed_api('PUT', f'/api/v1/tasks/{task_id}/pause')
    return jsonify(result)


@gopeed_bp.route('/resume', methods=['POST'])
def resume_gopeed_task():
    """恢复任务"""
    if 'username' not in session:
        return jsonify({'error': '未登录'}), 401
    if not _check_gopeed_enabled():
        return jsonify({'error': '离线下载功能未启用'}), 403

    data = request.get_json(silent=True) or {}
    task_id = data.get('id')
    if not task_id:
        return jsonify({'error': '缺少任务ID'}), 400

    result = _gopeed_api('PUT', f'/api/v1/tasks/{task_id}/continue')
    return jsonify(result)


@gopeed_bp.route('/delete', methods=['POST'])
def delete_gopeed_task():
    """删除任务"""
    if 'username' not in session:
        return jsonify({'error': '未登录'}), 401
    if not _check_gopeed_enabled():
        return jsonify({'error': '离线下载功能未启用'}), 403

    data = request.get_json(silent=True) or {}
    task_id = data.get('id')
    if not task_id:
        return jsonify({'error': '缺少任务ID'}), 400

    force = data.get('force', True)
    result = _gopeed_api('DELETE', f'/api/v1/tasks/{task_id}', {
        'force': 'true' if force else 'false'
    })
    return jsonify(result)


# ========== 服务控制 ==========

@gopeed_bp.route('/service/start', methods=['POST'])
def start_gopeed_service():
    """手动启动 Gopeed 服务"""
    if 'username' not in session:
        return jsonify({'error': '未登录'}), 401
    um = current_app.config['USER_MANAGER']
    if not um.check_permission(session['username'], 'manage'):
        return jsonify({'error': '无管理权限'}), 403

    if _ensure_gopeed_running():
        _ensure_gopeed_monitor_running()
        return jsonify({'ok': True, 'message': '服务已启动'})
    return jsonify({'ok': False, 'error': '服务启动失败'}), 500


@gopeed_bp.route('/service/stop', methods=['POST'])
def stop_gopeed_service():
    """停止 Gopeed 服务"""
    if 'username' not in session:
        return jsonify({'error': '未登录'}), 401
    um = current_app.config['USER_MANAGER']
    if not um.check_permission(session['username'], 'manage'):
        return jsonify({'error': '无管理权限'}), 403

    stop_gopeed()
    return jsonify({'ok': True, 'message': '服务已停止'})


# ========== Tracker 与优化 ==========

@gopeed_bp.route('/trackers', methods=['GET'])
def get_trackers():
    """获取内置 Tracker 列表"""
    if 'username' not in session:
        return jsonify({'error': '未登录'}), 401
    return jsonify({'ok': True, 'trackers': _DEFAULT_TRACKERS, 'count': len(_DEFAULT_TRACKERS)})


@gopeed_bp.route('/optimize_config', methods=['POST'])
def optimize_gopeed_config():
    """优化 Gopeed 全局下载配置以加速下载"""
    if 'username' not in session:
        return jsonify({'error': '未登录'}), 401
    if not _check_gopeed_enabled():
        return jsonify({'error': '离线下载功能未启用'}), 403
    if session.get('role') != 'admin':
        return jsonify({'error': '仅管理员可优化全局配置'}), 403

    cfg_mgr = current_app.config.get('CONFIG_MANAGER')
    srv_cfg = cfg_mgr.get_server_config() if cfg_mgr else {}
    seed_enabled = srv_cfg.get('gopeed_seed_enabled', False)

    success, changes, message = apply_optimize_config(seed_enabled)

    if success:
        return jsonify({'ok': True, 'message': message, 'changes': changes})
    if not changes:
        return jsonify({'ok': True, 'message': message})
    return jsonify({'error': message, 'detail': changes}), 500
