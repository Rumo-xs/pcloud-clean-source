"""播放历史路由：记录/查询/清空/删除。

依赖 UserDataManager + PlaybackHistory 双写兼容。
"""
from flask import request, session, jsonify, current_app

from src.control.security.decorators import require_login

from backend.api.video.routes.playback import video_bp


@video_bp.route('/history/record', methods=['POST'])
@require_login
def record_playback():
    """记录播放进度"""
    data = request.get_json(silent=True) or {}
    video_path = data.get('video_path')
    video_name = data.get('video_name', '')
    progress = data.get('progress', 0)
    duration = data.get('duration', 0)
    if not video_path:
        return jsonify({'error': '缺少视频路径'}), 400
    username = session['username']
    # 优先使用 UserDataManager，兼容旧 PlaybackHistory
    udm = current_app.config.get('USER_DATA_MANAGER')
    if udm:
        udm.record_progress(username, video_path, video_name, progress, duration)
    history = current_app.config.get('PLAYBACK_HISTORY')
    if history:
        history.record(username, video_path, video_name, progress, duration)
    return jsonify({'success': True})


@video_bp.route('/history/progress', methods=['POST'])
@require_login
def get_video_progress():
    """获取单个视频的播放进度（用于恢复播放）"""
    data = request.get_json(silent=True) or {}
    video_path = data.get('video_path')
    if not video_path:
        return jsonify({'error': '缺少视频路径'}), 400
    username = session['username']
    # 优先使用 UserDataManager
    udm = current_app.config.get('USER_DATA_MANAGER')
    if udm:
        prog = udm.get_single_progress(username, video_path)
        if prog:
            return jsonify({'success': True, **prog})
    # 兼容旧数据
    history = current_app.config.get('PLAYBACK_HISTORY')
    if history:
        try:
            history_list = history.get_history(username, limit=50)
            for item in history_list:
                if item.get('video_path') == video_path:
                    return jsonify({'success': True, **item})
        except Exception:
            pass
    return jsonify({'success': True, 'progress': 0, 'duration': 0, 'continue_watch': False})


@video_bp.route('/history', methods=['GET'])
@require_login
def get_playback_history():
    """获取播放历史"""
    history = current_app.config.get('PLAYBACK_HISTORY')
    if not history:
        return jsonify({'error': '播放历史服务未启用'}), 503
    username = session['username']
    limit = request.args.get('limit', 20, type=int)
    records = history.get_history(username, limit=limit)
    return jsonify({'success': True, 'history': records})


@video_bp.route('/history', methods=['DELETE'])
@require_login
def clear_playback_history():
    """清空播放历史"""
    history = current_app.config.get('PLAYBACK_HISTORY')
    if not history:
        return jsonify({'error': '播放历史服务未启用'}), 503
    username = session['username']
    history.clear_history(username)
    return jsonify({'success': True})


@video_bp.route('/history/<path:video_path>', methods=['DELETE'])
@require_login
def delete_playback_record(video_path):
    """删除单条播放记录"""
    history = current_app.config.get('PLAYBACK_HISTORY')
    if not history:
        return jsonify({'error': '播放历史服务未启用'}), 503
    username = session['username']
    history.delete_record(username, video_path)
    return jsonify({'success': True})
