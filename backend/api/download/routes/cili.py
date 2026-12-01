"""Cili 磁力下载路由（旧版兼容）：配置 + 任务管理 + 服务控制。

定义唯一 cili_bp Blueprint。FR-8 合规：routes 层禁 subprocess/sqlite3/open('w')。
subprocess（进程启动/停止）和 HTTP API 已下沉 services/gopeed_service.py。
后台监控的 _process_completed_task 依赖 current_app.config（MEDIA_SCANNER），
按约束保留在 routes 层，监控线程内调用通过 try/except 容错。
"""
from src.base.paths import CX_TEMP_DIR
import os
import time
import shutil
import logging
import threading

from flask import Blueprint, request, session, jsonify, current_app
from werkzeug.utils import secure_filename

from backend.api.download.services.gopeed_service import (
    _get_app_dir,
    _is_downloader_running,
    _ensure_downloader_running,
    _downloader_api,
    stop_downloader,
)

logger = logging.getLogger('cili_downloader')

cili_bp = Blueprint('cili', __name__)

# 后台监控线程状态（监控循环调用 service 的 HTTP 函数 + 本地的 _process_completed_task）
_cili_monitor_thread = None
_cili_monitor_stop = threading.Event()
_cili_known_tasks = {}
_cili_monitor_lock = threading.Lock()


def _check_cili_enabled():
    """检查离线下载功能是否启用"""
    try:
        cfg = current_app.config['CONFIG_MANAGER']
        return cfg.get_server_config().get('cili_downloader_enabled', False)
    except Exception:
        return False


def _ensure_downloader_ready():
    """确保下载器服务就绪（自动启动）"""
    try:
        cfg = current_app.config['CONFIG_MANAGER']
        srv = cfg.get_server_config()
        if srv.get('cili_auto_start', True):
            if _ensure_downloader_running():
                _ensure_cili_monitor_running()
    except Exception:
        pass


# ========== 配置接口 ==========

@cili_bp.route('/config', methods=['GET'])
def get_cili_config():
    """获取磁力下载配置"""
    if 'username' not in session:
        return jsonify({'error': '未登录'}), 401
    try:
        cfg = current_app.config['CONFIG_MANAGER']
        srv = cfg.get_server_config()
        return jsonify({
            'enabled': srv.get('cili_downloader_enabled', False),
            'auto_start': srv.get('cili_auto_start', True),
            'max_concurrent': srv.get('cili_max_concurrent', 3),
            'default_save_dir': srv.get('cili_default_save_dir', ''),
            'scan_after_download': srv.get('cili_scan_after_download', False),
            'auto_move_to_library': srv.get('cili_auto_move_to_library', False),
            'library_dir': srv.get('cili_library_dir', ''),
        })
    except Exception as e:
        return jsonify({'error': str(e)}), 500


@cili_bp.route('/config', methods=['POST'])
def save_cili_config():
    """保存磁力下载配置"""
    if 'username' not in session:
        return jsonify({'error': '未登录'}), 401
    um = current_app.config['USER_MANAGER']
    if not um.check_permission(session['username'], 'manage'):
        return jsonify({'error': '无管理权限'}), 403

    try:
        data = request.get_json(silent=True) or {}
        cfg = current_app.config['CONFIG_MANAGER']
        srv = cfg.get_server_config()

        srv['cili_downloader_enabled'] = data.get('enabled', srv.get('cili_downloader_enabled', False))
        srv['cili_auto_start'] = data.get('auto_start', srv.get('cili_auto_start', True))
        srv['cili_max_concurrent'] = int(data.get('max_concurrent', srv.get('cili_max_concurrent', 3)))
        srv['cili_default_save_dir'] = data.get('default_save_dir', srv.get('cili_default_save_dir', ''))
        srv['cili_scan_after_download'] = data.get('scan_after_download', srv.get('cili_scan_after_download', False))
        srv['cili_auto_move_to_library'] = data.get('auto_move_to_library', srv.get('cili_auto_move_to_library', False))
        srv['cili_library_dir'] = data.get('library_dir', srv.get('cili_library_dir', ''))

        cfg.save_server_config(srv)
        return jsonify({'success': True})
    except Exception as e:
        return jsonify({'error': str(e)}), 500


# ========== 任务管理接口 ==========

@cili_bp.route('/status')
def get_cili_status():
    """获取下载器全局状态"""
    if 'username' not in session:
        return jsonify({'error': '未登录'}), 401
    if not _check_cili_enabled():
        return jsonify({'error': '离线下载功能未启用'}), 403

    result = _downloader_api('GET', '/api/status')
    return jsonify(result)


@cili_bp.route('/tasks')
def get_cili_tasks():
    """获取任务列表"""
    if 'username' not in session:
        return jsonify({'error': '未登录'}), 401
    if not _check_cili_enabled():
        return jsonify({'error': '离线下载功能未启用'}), 403

    result = _downloader_api('GET', '/api/tasks')
    return jsonify(result)


@cili_bp.route('/download', methods=['POST'])
def add_cili_download():
    """添加下载任务（磁力链接）"""
    if 'username' not in session:
        return jsonify({'error': '未登录'}), 401
    if not _check_cili_enabled():
        return jsonify({'error': '离线下载功能未启用'}), 403

    data = request.get_json(silent=True) or {}
    source = data.get('source', '').strip()

    if not source:
        return jsonify({'error': '下载源不能为空'}), 400

    if not source.startswith('magnet:'):
        return jsonify({'error': '无效的磁力链接'}), 400

    _ensure_downloader_ready()

    result = _downloader_api('POST', '/api/download', {
        'type': 'magnet',
        'source': source,
        'scanner': 'none'
    })
    return jsonify(result)


@cili_bp.route('/upload', methods=['POST'])
def upload_torrent_file():
    """上传种子文件并添加下载任务"""
    if 'username' not in session:
        return jsonify({'error': '未登录'}), 401
    if not _check_cili_enabled():
        return jsonify({'error': '离线下载功能未启用'}), 403

    if 'file' not in request.files:
        return jsonify({'error': '未选择文件'}), 400

    file = request.files['file']
    if file.filename == '':
        return jsonify({'error': '未选择文件'}), 400

    if not file.filename.lower().endswith('.torrent'):
        return jsonify({'error': '仅支持 .torrent 种子文件'}), 400

    app_dir = _get_app_dir()
    temp_dir = CX_TEMP_DIR
    os.makedirs(temp_dir, exist_ok=True)

    # secure_filename 剥离路径分隔符与 ..，防上传文件名穿越写到任意位置
    safe_name = secure_filename(file.filename)
    if not safe_name.lower().endswith('.torrent'):
        return jsonify({'error': '仅支持 .torrent 种子文件'}), 400
    torrent_path = os.path.join(temp_dir, safe_name)
    try:
        file.save(torrent_path)
        logger.info(f'种子文件已保存: {torrent_path}')
    except Exception as e:
        return jsonify({'error': f'保存文件失败: {e}'}), 500

    _ensure_downloader_ready()

    result = _downloader_api('POST', '/api/download', {
        'type': 'torrent',
        'source': torrent_path,
        'scanner': 'none'
    })

    try:
        os.remove(torrent_path)
    except Exception:
        pass

    return jsonify(result)


@cili_bp.route('/pause', methods=['POST'])
def pause_cili_task():
    """暂停任务"""
    if 'username' not in session:
        return jsonify({'error': '未登录'}), 401
    if not _check_cili_enabled():
        return jsonify({'error': '离线下载功能未启用'}), 403

    data = request.get_json(silent=True) or {}
    gid = data.get('gid')
    if not gid:
        return jsonify({'error': '缺少任务ID'}), 400

    result = _downloader_api('POST', '/api/pause', {'gid': gid})
    return jsonify(result)


@cili_bp.route('/resume', methods=['POST'])
def resume_cili_task():
    """恢复任务"""
    if 'username' not in session:
        return jsonify({'error': '未登录'}), 401
    if not _check_cili_enabled():
        return jsonify({'error': '离线下载功能未启用'}), 403

    data = request.get_json(silent=True) or {}
    gid = data.get('gid')
    if not gid:
        return jsonify({'error': '缺少任务ID'}), 400

    result = _downloader_api('POST', '/api/resume', {'gid': gid})
    return jsonify(result)


@cili_bp.route('/delete', methods=['POST'])
def delete_cili_task():
    """删除任务"""
    if 'username' not in session:
        return jsonify({'error': '未登录'}), 401
    if not _check_cili_enabled():
        return jsonify({'error': '离线下载功能未启用'}), 403

    data = request.get_json(silent=True) or {}
    gid = data.get('gid')
    remove_files = data.get('remove_files', False)
    if not gid:
        return jsonify({'error': '缺少任务ID'}), 400

    result = _downloader_api('POST', '/api/delete', {
        'gid': gid,
        'remove_files': remove_files
    })
    return jsonify(result)


@cili_bp.route('/service/start', methods=['POST'])
def start_cili_service():
    """手动启动下载器服务"""
    if 'username' not in session:
        return jsonify({'error': '未登录'}), 401
    um = current_app.config['USER_MANAGER']
    if not um.check_permission(session['username'], 'manage'):
        return jsonify({'error': '无管理权限'}), 403
    if not _check_cili_enabled():
        return jsonify({'error': '离线下载功能未启用'}), 403

    if _ensure_downloader_running():
        _ensure_cili_monitor_running()
        return jsonify({'ok': True, 'message': '服务已启动'})
    else:
        return jsonify({'ok': False, 'error': '服务启动失败'}), 500


@cili_bp.route('/service/stop', methods=['POST'])
def stop_cili_service():
    """停止下载器服务"""
    if 'username' not in session:
        return jsonify({'error': '未登录'}), 401
    um = current_app.config['USER_MANAGER']
    if not um.check_permission(session['username'], 'manage'):
        return jsonify({'error': '无管理权限'}), 403

    stop_downloader()
    _stop_cili_monitor()
    return jsonify({'ok': True, 'message': '服务已停止'})


# ========== 后台监控与自动归档 ==========

def _start_cili_monitor():
    """启动下载任务监控线程"""
    global _cili_monitor_thread
    if _cili_monitor_thread and _cili_monitor_thread.is_alive():
        return
    _cili_monitor_stop.clear()
    _cili_monitor_thread = threading.Thread(target=_cili_monitor_loop, daemon=True, name='CiliMonitor')
    _cili_monitor_thread.start()
    logger.info('磁力下载监控线程已启动')


def _stop_cili_monitor():
    """停止下载任务监控线程"""
    _cili_monitor_stop.set()
    if _cili_monitor_thread:
        _cili_monitor_thread.join(timeout=3)
    logger.info('磁力下载监控线程已停止')


def _ensure_cili_monitor_running():
    """确保监控线程已启动"""
    if _cili_monitor_thread is None or not _cili_monitor_thread.is_alive():
        _start_cili_monitor()


def _cili_monitor_loop():
    """监控循环：定期检查任务状态，处理已完成任务

    调用 service 层的 _is_downloader_running / _downloader_api（无 Flask 依赖），
    以及本模块的 _process_completed_task（依赖 current_app，通过 try/except 容错）。
    """
    while not _cili_monitor_stop.is_set():
        try:
            if _is_downloader_running():
                _check_and_process_completed_tasks()
        except Exception as e:
            logger.error(f'监控循环异常: {e}')
        _cili_monitor_stop.wait(10)


def _check_and_process_completed_tasks():
    """检查并处理已完成的任务"""
    result = _downloader_api('GET', '/api/tasks', timeout=10)
    if not result.get('ok') and 'error' in result:
        return

    tasks = result.get('tasks', result.get('list', []))
    with _cili_monitor_lock:
        for task in tasks:
            gid = task.get('gid')
            status = (task.get('status') or '').lower()
            if not gid:
                continue
            prev_status = _cili_known_tasks.get(gid, {}).get('status', '')
            _cili_known_tasks[gid] = task
            if status == 'complete' and prev_status != 'complete':
                _process_completed_task(task)


def _process_completed_task(task):
    """处理单个已完成的任务：自动归档、扫描媒体库

    依赖 current_app.config（CONFIG_MANAGER / MEDIA_SCANNER），在监控线程中
    通过 try/except 容错（无 Flask 上下文时静默跳过，与原行为一致）。
    """
    try:
        cfg = current_app.config['CONFIG_MANAGER']
        srv = cfg.get_server_config()
        if not srv.get('cili_downloader_enabled', False):
            return

        save_path = task.get('save_path') or task.get('dir') or ''
        files = task.get('files', [])
        if not files and save_path:
            files = [save_path]

        if srv.get('cili_auto_move_to_library', False):
            library_dir = srv.get('cili_library_dir', '')
            if library_dir and os.path.isdir(library_dir) and save_path:
                _move_task_files_to_library(files, save_path, library_dir)

        if srv.get('cili_scan_after_download', False):
            scanner = current_app.config.get('MEDIA_SCANNER')
            if scanner:
                threading.Thread(target=scanner.scan_now, daemon=True).start()
                logger.info('已触发媒体库扫描')
    except Exception as e:
        logger.error(f'处理完成任务失败: {e}')


def _move_task_files_to_library(files, save_path, library_dir):
    """将下载完成的文件移动到归档目录"""
    try:
        os.makedirs(library_dir, exist_ok=True)
        moved = 0
        for f in files:
            src = f if os.path.isabs(f) else os.path.join(save_path, os.path.basename(f))
            if not os.path.exists(src):
                continue
            dest = os.path.join(library_dir, os.path.basename(src))
            if os.path.exists(dest):
                base, ext = os.path.splitext(dest)
                dest = base + '_' + str(int(time.time())) + ext
            shutil.move(src, dest)
            moved += 1
            logger.info(f'归档文件: {src} -> {dest}')
        if moved > 0 and os.path.isdir(save_path) and not os.listdir(save_path):
            try:
                os.rmdir(save_path)
                logger.info(f'清理空目录: {save_path}')
            except Exception:
                pass
    except Exception as e:
        logger.error(f'归档文件失败: {e}')
