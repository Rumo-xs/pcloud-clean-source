from flask import Blueprint, request, jsonify, current_app, session
from src.core.file.download_manager import DownloadManager
from src.core.file.file_manager import FileManager
from src.control.security.decorators import require_permission
from werkzeug.utils import secure_filename
import os
import uuid

download_bp = Blueprint('download', __name__)
fm = FileManager()


def _get_download_manager():
    dm = current_app.config.get('DOWNLOAD_MANAGER')
    if dm is None:
        dm = DownloadManager()
        current_app.config['DOWNLOAD_MANAGER'] = dm
    return dm


def _get_user_info():
    username = session.get('username')
    if not username:
        return None
    from src.control.access.user_manager import UserManager
    um = UserManager()
    return um.get_user_info(username)


def _resolve_save_dir(save_dir):
    """将前端传来的 save_dir（如 @0/subdir）解析为绝对路径，并检查是否在允许范围内"""
    user_info = _get_user_info()
    if not user_info:
        return None
    if not save_dir:
        return None
    abs_path = fm.resolve_path(user_info, save_dir)
    if abs_path and os.path.isdir(abs_path):
        return abs_path
    return None


def _validate_and_add_uris(uris, save_dir):
    dm = _get_download_manager()
    results = []
    resolved = _resolve_save_dir(save_dir) if save_dir else None
    for uri in uris:
        if not isinstance(uri, str) or not uri.strip():
            results.append({'success': False, 'error': '无效的链接', 'uri': uri})
            continue
        result = dm.add_download(uri.strip(), resolved)
        result['uri'] = uri.strip()
        results.append(result)
        if result['success']:
            current_app.logger.info(f"[下载添加] URI: {uri.strip()[:60]} | 类型: {result.get('type')} | GID: {result.get('gid')}")
        else:
            current_app.logger.warning(f"[下载失败] URI: {uri.strip()[:60]} | 原因: {result.get('error')}")
    return results


@download_bp.route('/add', methods=['POST'])
@require_permission('torrent')
def add_download():
    data = request.get_json(silent=True)
    if not data:
        return jsonify({'error': '请求体不能为空'}), 400

    uris = data.get('uris') or (data.get('uri') and [data.get('uri')])
    save_dir = data.get('save_dir')

    if not uris:
        return jsonify({'error': '缺少 uri 或 uris 参数'}), 400

    results = _validate_and_add_uris(uris, save_dir)
    return jsonify({'results': results})


@download_bp.route('/list')
@require_permission('torrent')
def list_downloads():
    dm = _get_download_manager()
    tasks = dm.list_tasks()
    current_app.logger.info(f"[下载列表] Aria2: {len(tasks.get('aria2', []))} 个任务, eMule: {len(tasks.get('emule', []))} 个任务")
    return jsonify(tasks)


@download_bp.route('/stats')
@require_permission('torrent')
def get_stats():
    dm = _get_download_manager()
    stats = dm.get_global_stats()
    return jsonify(stats)


@download_bp.route('/pause', methods=['POST'])
@require_permission('torrent')
def pause_download():
    data = request.get_json(silent=True) or {}
    gid = data.get('gid')
    if not gid:
        return jsonify({'error': '缺少 gid 参数'}), 400

    dm = _get_download_manager()
    success = dm.pause(gid)
    if success:
        current_app.logger.info(f"[下载暂停] GID: {gid}")
        return jsonify({'success': True, 'gid': gid})
    else:
        return jsonify({'success': False, 'error': '暂停失败，Aria2 可能未运行或任务不存在'}), 400


@download_bp.route('/resume', methods=['POST'])
@require_permission('torrent')
def resume_download():
    data = request.get_json(silent=True) or {}
    gid = data.get('gid')
    if not gid:
        return jsonify({'error': '缺少 gid 参数'}), 400

    dm = _get_download_manager()
    success = dm.resume(gid)
    if success:
        current_app.logger.info(f"[下载恢复] GID: {gid}")
        return jsonify({'success': True, 'gid': gid})
    else:
        return jsonify({'success': False, 'error': '恢复失败，Aria2 可能未运行或任务不存在'}), 400


@download_bp.route('/remove', methods=['POST'])
@require_permission('torrent')
def remove_download():
    data = request.get_json(silent=True) or {}
    gid = data.get('gid')
    delete_files = data.get('delete_files', False)

    if not gid:
        return jsonify({'error': '缺少 gid 参数'}), 400

    dm = _get_download_manager()
    success = dm.remove(gid, delete_files)
    if success:
        current_app.logger.info(f"[下载删除] GID: {gid} | 删除文件: {delete_files}")
        return jsonify({'success': True, 'gid': gid})
    else:
        return jsonify({'success': False, 'error': '删除失败，Aria2 可能未运行或任务不存在'}), 400


@download_bp.route('/pause_all', methods=['POST'])
@require_permission('torrent')
def pause_all_downloads():
    dm = _get_download_manager()
    dm.pause_all()
    current_app.logger.info("[下载暂停] 全部暂停")
    return jsonify({'success': True})


@download_bp.route('/resume_all', methods=['POST'])
@require_permission('torrent')
def resume_all_downloads():
    dm = _get_download_manager()
    dm.resume_all()
    current_app.logger.info("[下载恢复] 全部恢复")
    return jsonify({'success': True})


@download_bp.route('/upload_torrent', methods=['POST'])
@require_permission('torrent')
def upload_torrent():
    file = request.files.get('file')
    save_dir = request.form.get('save_dir')

    if not file:
        return jsonify({'error': '没有上传文件'}), 400

    if not file.filename.endswith('.torrent'):
        return jsonify({'error': '仅支持 .torrent 文件'}), 400

    safe_name = secure_filename(file.filename)
    temp_dir = os.path.join(current_app.config.get('UPLOAD_FOLDER', 'huanchun/uploads'), '.torrent_temp')
    os.makedirs(temp_dir, exist_ok=True)

    torrent_path = os.path.join(temp_dir, f'{uuid.uuid4().hex}_{safe_name}')
    try:
        file.save(torrent_path)

        dm = _get_download_manager()
        resolved = _resolve_save_dir(save_dir) if save_dir else None
        result = dm.add_download(torrent_path, resolved)

        if result['success']:
            current_app.logger.info(f"[Torrent上传] 文件: {safe_name} | GID: {result.get('gid')}")
            return jsonify({'success': True, 'gid': result['gid'], 'type': 'torrent'})
        else:
            current_app.logger.warning(f"[Torrent上传失败] 文件: {safe_name} | 原因: {result.get('error')}")
            return jsonify({'success': False, 'error': result.get('error')}), 400
    except Exception as e:
        current_app.logger.error(f"[Torrent上传异常] 文件: {safe_name} | 错误: {str(e)}")
        return jsonify({'success': False, 'error': str(e)}), 500
    finally:
        try:
            if os.path.isfile(torrent_path):
                os.remove(torrent_path)
        except Exception:
            pass


@download_bp.route('/start', methods=['POST'])
@require_permission('torrent')
def start_engines():
    dm = _get_download_manager()
    try:
        dm.start_all()
        current_app.logger.info("[下载引擎] 启动完成")
        return jsonify({'success': True, 'aria2': dm.is_aria2_running(), 'emule': dm.is_emule_running()})
    except Exception as e:
        current_app.logger.error(f"[下载引擎] 启动失败: {e}")
        return jsonify({'success': False, 'error': str(e)}), 500


@download_bp.route('/stop', methods=['POST'])
@require_permission('torrent')
def stop_engines():
    dm = _get_download_manager()
    try:
        dm.stop_all()
        current_app.logger.info("[下载引擎] 已停止")
        return jsonify({'success': True})
    except Exception as e:
        current_app.logger.error(f"[下载引擎] 停止失败: {e}")
        return jsonify({'success': False, 'error': str(e)}), 500


@download_bp.route('/status')
@require_permission('torrent')
def engine_status():
    dm = _get_download_manager()
    return jsonify({
        'aria2_running': dm.is_aria2_running(),
        'emule_running': dm.is_emule_running()
    })
