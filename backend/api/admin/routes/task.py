"""任务管理路由：字幕/HLS 任务查询与提交。

所有子路由文件共用 user.py 中定义的 admin_bp 实例。
FR-8 合规：routes 层禁 subprocess/ffmpeg/sqlite3/open('w'/'a')。
"""
import logging

from flask import request, jsonify, current_app

from src.control.security.csrf import validate_csrf
from src.control.security.decorators import require_admin

from backend.api.admin.routes.user import admin_bp

logger = logging.getLogger('admin')


def _get_subtitle_manager():
    """获取字幕管理器（兼容懒加载与直注两种注入方式）。"""
    if current_app.config.get('_get_subtitle_manager'):
        return current_app.config['_get_subtitle_manager']()
    return current_app.config.get('SUBTITLE_MANAGER')


@admin_bp.route('/tasks')
@require_admin
def tasks():
    subtitle_mgr = _get_subtitle_manager()
    hls_mgr = current_app.config.get('HLS_MANAGER')
    subtitle_tasks = {}
    hls_tasks = {}
    if subtitle_mgr and hasattr(subtitle_mgr, 'tasks'):
        subtitle_tasks = {tid: {
            'id': tid, 'video_path': t.video_path, 'status': t.status,
            'progress': t.progress, 'current_time': t.current_time,
            'total_duration': t.total_duration, 'speed': t.speed,
            'error': t.error
        } for tid, t in subtitle_mgr.tasks.items()}
    if hls_mgr and hasattr(hls_mgr, 'tasks'):
        hls_tasks = {tid: {
            'id': tid, 'video_path': getattr(t, 'video_path', ''),
            'status': getattr(t, 'status', 'unknown'),
            'progress': getattr(t, 'progress', 0.0),
            'speed': getattr(t, 'speed', 0.0)
        } for tid, t in hls_mgr.tasks.items()}
    return jsonify({
        'subtitle_tasks': subtitle_tasks,
        'hls_tasks': hls_tasks,
    })


@admin_bp.route('/subtitle/submit_folder', methods=['POST'])
@validate_csrf
@require_admin
def submit_subtitle_folder():
    folder = request.get_json().get('folder')
    mgr = _get_subtitle_manager()
    if not mgr:
        return jsonify({'error': '字幕管理器未初始化'}), 500
    ids = mgr.submit_folder(folder)
    return jsonify({'success': True, 'task_ids': ids})


@admin_bp.route('/subtitle/submit_single', methods=['POST'])
@validate_csrf
@require_admin
def submit_subtitle_single():
    path = request.get_json().get('video_path')
    mgr = _get_subtitle_manager()
    if not mgr:
        return jsonify({'error': '字幕管理器未初始化'}), 500
    tid = mgr.submit_task(path)
    return jsonify({'success': True, 'task_id': tid})


@admin_bp.route('/hls/submit_single', methods=['POST'])
@validate_csrf
@require_admin
def submit_hls_single():
    data = request.get_json()
    path = data.get('video_path')
    out_dir = data.get('output_dir', 'huanchun/hls')
    gpu = data.get('gpu', False)
    mgr = current_app.config.get('HLS_MANAGER')
    if not mgr:
        return jsonify({'error': 'HLS 管理器未初始化'}), 500
    tid = mgr.submit_single_file(path, out_dir, gpu=gpu)
    return jsonify({'success': True, 'task_id': tid})


@admin_bp.route('/hls/submit_folder', methods=['POST'])
@validate_csrf
@require_admin
def submit_hls_folder():
    data = request.get_json()
    folder = data.get('folder')
    out_dir = data.get('output_dir', 'huanchun/hls')
    gpu = data.get('gpu', False)
    recursive = data.get('recursive', True)
    mgr = current_app.config.get('HLS_MANAGER')
    if not mgr:
        return jsonify({'error': 'HLS 管理器未初始化'}), 500
    ids = mgr.submit_folder(folder, out_dir, gpu=gpu, recursive=recursive)
    return jsonify({'success': True, 'task_ids': ids})
