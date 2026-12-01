"""下载流式播放路由：启动播放会话 + HLS 播放列表 + 进度查询 + Seek。

定义唯一 download_stream_bp Blueprint。FR-8 合规：routes 层禁 subprocess/sqlite3/open('w')。
FFmpeg/ffprobe 调用、文件写入已下沉 services/stream_service.py。
"""
import os
import time
import logging

from flask import Blueprint, request, session, jsonify, Response

from backend.api.download.services.stream_service import (
    DownloadStreamManager,
    _query_gopeed_task,
    _get_task_video_file,
    start_cleanup_thread,
)

logger = logging.getLogger('download_stream')

download_stream_bp = Blueprint('download_stream', __name__)


@download_stream_bp.route('/<task_id>/start', methods=['POST'])
def start_stream(task_id):
    """启动播放会话"""
    if 'username' not in session:
        return jsonify({'error': '未登录'}), 401

    username = session.get('username')
    file_path, task, video_format = _get_task_video_file(task_id)

    if not file_path:
        return jsonify({'error': '未找到任务的视频文件'}), 404

    if not os.path.exists(file_path):
        return jsonify({'error': f'视频文件不存在: {file_path}'}), 404

    if not video_format:
        video_format = 'mkv'

    session_obj = DownloadStreamManager.create_session(task_id, file_path, video_format, username)
    if not session_obj:
        return jsonify({'error': '启动播放会话失败'}), 500

    m3u8_url = f'/api/dl_stream/{task_id}/m3u8?sid={session_obj.session_id}'

    return jsonify({
        'session_id': session_obj.session_id,
        'm3u8_url': m3u8_url,
        'video_format': video_format,
        'transcode': session_obj._transcode,
        'file_path': file_path
    })


@download_stream_bp.route('/<task_id>/m3u8', methods=['GET'])
def get_m3u8(task_id):
    """返回 HLS 播放列表"""
    if 'username' not in session:
        return Response('#EXTM3U\n', mimetype='application/vnd.apple.mpegurl'), 401

    session_obj = DownloadStreamManager.get_by_task(task_id)
    if not session_obj:
        return Response('#EXTM3U\n', mimetype='application/vnd.apple.mpegurl'), 404

    content = session_obj.get_m3u8()
    return Response(content, mimetype='application/vnd.apple.mpegurl')


@download_stream_bp.route('/<task_id>/segment/<seg_name>', methods=['GET'])
def get_segment(task_id, seg_name):
    """返回 HLS 片段"""
    if 'username' not in session:
        return Response('', status=401)

    session_obj = DownloadStreamManager.get_by_task(task_id)
    if not session_obj or not session_obj.segment_dir:
        return Response('', status=404)

    seg_name = os.path.basename(seg_name)
    seg_path = os.path.join(session_obj.segment_dir, seg_name)

    if not os.path.exists(seg_path):
        return Response('', status=404)

    try:
        with open(seg_path, 'rb') as f:
            content = f.read()
        return Response(content, mimetype='video/mp2t')
    except Exception:
        return Response('', status=500)


@download_stream_bp.route('/<task_id>/progress', methods=['GET'])
def get_progress(task_id):
    """返回下载进度"""
    if 'username' not in session:
        return jsonify({'error': '未登录'}), 401

    session_obj = DownloadStreamManager.get_by_task(task_id)
    if not session_obj:
        task = _query_gopeed_task(task_id)
        if task:
            progress = task.get('progress', {}) or {}
            meta = task.get('meta', {}) or {}
            res = meta.get('res', {}) or {}
            return jsonify({
                'downloaded_bytes': progress.get('downloaded', 0),
                'total_bytes': res.get('size', 0),
                'progress_percent': task.get('progress_percent', 0),
                'download_speed': progress.get('speed', 0),
                'is_complete': (task.get('status') or '').lower() == 'done',
                'total_duration': 0,
                'playable_duration': 0,
            })
        return jsonify({'error': '任务不存在'}), 404

    return jsonify(session_obj.get_progress())


@download_stream_bp.route('/<task_id>/seek_check', methods=['POST'])
def seek_check(task_id):
    """检查 seek 位置是否已下载（只读，不修改状态）"""
    if 'username' not in session:
        return jsonify({'error': '未登录'}), 401

    data = request.get_json(silent=True) or {}
    seek_time = float(data.get('time', 0))

    session_obj = DownloadStreamManager.get_by_task(task_id)
    if not session_obj:
        return jsonify({'error': '无活动播放会话'}), 404

    result = session_obj.check_seek(seek_time)
    return jsonify(result)


@download_stream_bp.route('/<task_id>/seek', methods=['POST'])
def do_seek(task_id):
    """执行 seek：重启 FFmpeg，生成新的 HLS 流"""
    if 'username' not in session:
        return jsonify({'error': '未登录'}), 401

    data = request.get_json(silent=True) or {}
    seek_time = float(data.get('time', 0))

    session_obj = DownloadStreamManager.get_by_task(task_id)
    if not session_obj:
        return jsonify({'error': '无活动播放会话'}), 404

    check = session_obj.check_seek(seek_time)
    if not check.get('can_seek'):
        return jsonify({
            'success': False,
            'error': check.get('message', '该区域尚未下载'),
            'estimated_wait': check.get('estimated_wait', 0)
        }), 400

    if session_obj.seek(seek_time):
        cache_bust = int(time.time())
        return jsonify({
            'success': True,
            'seek_time': seek_time,
            'm3u8_url': f'/api/dl_stream/{task_id}/m3u8?sid={session_obj.session_id}&v={cache_bust}'
        })
    else:
        return jsonify({'success': False, 'error': 'seek 操作失败'}), 500


@download_stream_bp.route('/<session_id>/stop', methods=['POST'])
def stop_stream(session_id):
    """停止播放会话"""
    if 'username' not in session:
        return jsonify({'error': '未登录'}), 401

    session_obj = DownloadStreamManager.get_session(session_id)
    if not session_obj:
        return jsonify({'success': False, 'error': '会话不存在'}), 404

    session_obj.stop()
    with DownloadStreamManager._lock:
        DownloadStreamManager._sessions.pop(session_id, None)

    return jsonify({'success': True})
