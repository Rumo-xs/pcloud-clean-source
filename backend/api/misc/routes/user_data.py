"""
用户数据 API
统一管理用户级别的设置、预设、播放数据等
所有数据存储在服务端 join/user_data/{username}/，前端 localStorage 作为缓存
"""
from flask import Blueprint, request, jsonify, session, current_app
from functools import wraps

user_data_bp = Blueprint('user_data', __name__, url_prefix='/api/user')


def require_login(f):
    @wraps(f)
    def decorated(*args, **kwargs):
        if 'username' not in session:
            return jsonify({'error': '未登录'}), 401
        return f(*args, **kwargs)
    return decorated


def _get_udm():
    return current_app.config.get('USER_DATA_MANAGER')


# ===== 全量读取（页面初始化时调用一次） =====
@user_data_bp.route('/data', methods=['GET'])
@require_login
def get_all_data():
    """一次性获取当前用户的所有数据"""
    udm = _get_udm()
    if not udm:
        return jsonify({'error': '服务未启用'}), 503
    username = session['username']
    return jsonify({'success': True, 'data': udm.get_all_user_data(username)})


# ===== 滤镜设置 =====
@user_data_bp.route('/filter/settings', methods=['GET', 'POST'])
@require_login
def filter_settings():
    udm = _get_udm()
    if not udm:
        return jsonify({'error': '服务未启用'}), 503
    username = session['username']
    if request.method == 'GET':
        return jsonify({'success': True, 'settings': udm.get_filter_settings(username)})
    data = request.get_json(silent=True) or {}
    udm.save_filter_settings(username, data)
    return jsonify({'success': True})


@user_data_bp.route('/filter/presets', methods=['GET', 'POST'])
@require_login
def filter_custom_presets():
    udm = _get_udm()
    if not udm:
        return jsonify({'error': '服务未启用'}), 503
    username = session['username']
    if request.method == 'GET':
        return jsonify({'success': True, 'presets': udm.get_filter_custom_presets(username)})
    data = request.get_json(silent=True) or []
    udm.save_filter_custom_presets(username, data)
    return jsonify({'success': True})


# ===== 音效设置 =====
@user_data_bp.route('/audio_fx/<key>', methods=['GET', 'POST'])
@require_login
def audio_fx(key):
    udm = _get_udm()
    if not udm:
        return jsonify({'error': '服务未启用'}), 503
    username = session['username']
    # 限制 key 只允许合法值
    if key not in ('pc', 'mobile', 'music', 'default', 'pc_xg', 'mobile_xg', 'reader_tts'):
        return jsonify({'error': '无效的 key'}), 400
    if request.method == 'GET':
        return jsonify({'success': True, 'settings': udm.get_audio_fx(username, key)})
    data = request.get_json(silent=True) or {}
    udm.save_audio_fx(username, key, data)
    return jsonify({'success': True})


# ===== 有声小说阅读器外观设置（跨设备同步） =====
@user_data_bp.route('/mtxt_reader_settings', methods=['GET', 'POST'])
@require_login
def mtxt_reader_settings():
    udm = _get_udm()
    if not udm:
        return jsonify({'error': '服务未启用'}), 503
    username = session['username']
    if request.method == 'GET':
        return jsonify({'success': True, 'settings': udm.get_mtxt_reader_settings(username)})
    data = request.get_json(silent=True) or {}
    udm.save_mtxt_reader_settings(username, data)
    return jsonify({'success': True})


# ===== 有声小说音效设置（跨设备同步） =====
@user_data_bp.route('/mtxt_audio_fx', methods=['GET', 'POST'])
@require_login
def mtxt_audio_fx():
    udm = _get_udm()
    if not udm:
        return jsonify({'error': '服务未启用'}), 503
    username = session['username']
    if request.method == 'GET':
        return jsonify({'success': True, 'settings': udm.get_mtxt_audio_fx(username)})
    data = request.get_json(silent=True) or {}
    udm.save_mtxt_audio_fx(username, data)
    return jsonify({'success': True})


# ===== 播放列表 =====
@user_data_bp.route('/playlists', methods=['GET'])
@require_login
def list_playlists():
    udm = _get_udm()
    if not udm:
        return jsonify({'error': '服务未启用'}), 503
    username = session['username']
    playlists = udm.get_playlists(username)

    # 加载当前用户刮削元数据（SQLite 唯一事实源，按用户隔离）
    guaxiao_data = {}
    try:
        from backend.core.core.guaxiao import store as _gstore
        guaxiao_data = _gstore.load_all(username).get('videos', {})
    except Exception:
        pass

    result = []
    for pl_id, pl in playlists.items():
        videos = pl.get('videos', [])
        enriched_videos = []
        for v in videos:
            enriched_videos.append({
                'path': v.get('path', ''),
                'name': v.get('name', ''),
                'title': guaxiao_data.get(v.get('path', ''), {}).get('title') or v.get('name', '')
            })
        result.append({
            'id': pl_id,
            'name': pl.get('name', ''),
            'video_count': len(videos),
            'videos': enriched_videos,
            'created_at': pl.get('created_at', 0),
            'updated_at': pl.get('updated_at', 0)
        })
    return jsonify({'success': True, 'playlists': result})


@user_data_bp.route('/playlists/detail/<pl_id>', methods=['GET'])
@require_login
def playlist_detail(pl_id):
    udm = _get_udm()
    if not udm:
        return jsonify({'error': '服务未启用'}), 503
    username = session['username']
    playlists = udm.get_playlists(username)
    if pl_id not in playlists:
        return jsonify({'error': '播放列表不存在'}), 404
    return jsonify({'success': True, 'playlist': playlists[pl_id]})


@user_data_bp.route('/playlists/create', methods=['POST'])
@require_login
def create_playlist():
    udm = _get_udm()
    if not udm:
        return jsonify({'error': '服务未启用'}), 503
    username = session['username']
    data = request.get_json(silent=True) or {}
    name = (data.get('name') or '').strip()
    if not name:
        return jsonify({'error': '名称不能为空'}), 400
    pl_id, pl = udm.create_playlist(username, name)
    return jsonify({'success': True, 'id': pl_id, 'playlist': pl})


@user_data_bp.route('/playlists/delete', methods=['POST'])
@require_login
def delete_playlist():
    udm = _get_udm()
    if not udm:
        return jsonify({'error': '服务未启用'}), 503
    username = session['username']
    data = request.get_json(silent=True) or {}
    pl_id = data.get('id')
    if not pl_id:
        return jsonify({'error': '缺少ID'}), 400
    if udm.delete_playlist(username, pl_id):
        return jsonify({'success': True})
    return jsonify({'error': '播放列表不存在'}), 404


@user_data_bp.route('/playlists/add_video', methods=['POST'])
@require_login
def add_video_to_playlist():
    udm = _get_udm()
    if not udm:
        return jsonify({'error': '服务未启用'}), 503
    username = session['username']
    data = request.get_json(silent=True) or {}
    pl_id = data.get('id')
    video_path = data.get('video_path')
    video_name = data.get('video_name', '')
    if not pl_id or not video_path:
        return jsonify({'error': '参数不完整'}), 400
    if udm.add_video_to_playlist(username, pl_id, video_path, video_name):
        return jsonify({'success': True})
    return jsonify({'error': '播放列表不存在'}), 404


@user_data_bp.route('/playlists/remove_video', methods=['POST'])
@require_login
def remove_video_from_playlist():
    udm = _get_udm()
    if not udm:
        return jsonify({'error': '服务未启用'}), 503
    username = session['username']
    data = request.get_json(silent=True) or {}
    pl_id = data.get('id')
    video_path = data.get('video_path')
    if not pl_id or not video_path:
        return jsonify({'error': '参数不完整'}), 400
    if udm.remove_video_from_playlist(username, pl_id, video_path):
        return jsonify({'success': True})
    return jsonify({'error': '播放列表不存在'}), 404


@user_data_bp.route('/playlists/update', methods=['POST'])
@require_login
def update_playlist():
    udm = _get_udm()
    if not udm:
        return jsonify({'error': '服务未启用'}), 503
    username = session['username']
    data = request.get_json(silent=True) or {}
    pl_id = data.get('id')
    if not pl_id:
        return jsonify({'error': '缺少ID'}), 400
    update_data = {}
    if 'name' in data:
        update_data['name'] = data['name']
    if 'videos' in data:
        update_data['videos'] = data['videos']
    if udm.update_playlist(username, pl_id, update_data):
        return jsonify({'success': True})
    return jsonify({'error': '播放列表不存在'}), 404


# ===== 播放进度 =====
@user_data_bp.route('/progress/record', methods=['POST'])
@require_login
def record_progress():
    udm = _get_udm()
    if not udm:
        return jsonify({'error': '服务未启用'}), 503
    username = session['username']
    data = request.get_json(silent=True) or {}
    video_path = data.get('video_path')
    video_name = data.get('video_name', '')
    progress = data.get('progress', 0)
    duration = data.get('duration', 0)
    if not video_path:
        return jsonify({'error': '缺少视频路径'}), 400
    udm.record_progress(username, video_path, video_name, progress, duration)
    return jsonify({'success': True})


@user_data_bp.route('/progress/get', methods=['POST'])
@require_login
def get_progress():
    udm = _get_udm()
    if not udm:
        return jsonify({'success': True, 'progress': 0, 'duration': 0, 'continue_watch': False})
    username = session['username']
    data = request.get_json(silent=True) or {}
    video_path = data.get('video_path')
    if not video_path:
        return jsonify({'error': '缺少视频路径'}), 400
    prog = udm.get_single_progress(username, video_path)
    if prog:
        return jsonify({'success': True, **prog})
    return jsonify({'success': True, 'progress': 0, 'duration': 0, 'continue_watch': False})


# ===== 播放计数 =====
@user_data_bp.route('/play_count/increment', methods=['POST'])
@require_login
def increment_play_count():
    udm = _get_udm()
    if not udm:
        return jsonify({'error': '服务未启用'}), 503
    username = session['username']
    data = request.get_json(silent=True) or {}
    video_path = data.get('video_path')
    if not video_path:
        return jsonify({'error': '缺少视频路径'}), 400
    count = udm.increment_play_count(username, video_path)
    return jsonify({'success': True, 'count': count})
