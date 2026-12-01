"""播放列表管理路由：CRUD + 添加/移除视频。

FR-8 合规：JSON 写入已下沉 services/storage.write_json_file。
"""
from src.base.paths import PLAYLISTS_FILE
import os
import json
import time
import uuid

from flask import request, session, jsonify

from src.control.security.decorators import require_login, require_permission

from backend.api.video.routes.playback import video_bp
from backend.api.video.services.storage import write_json_file


_PLAYLISTS_FILE = PLAYLISTS_FILE


def _load_playlists():
    """加载播放列表"""
    if os.path.exists(_PLAYLISTS_FILE):
        try:
            with open(_PLAYLISTS_FILE, 'r', encoding='utf-8') as f:
                return json.load(f)
        except Exception:
            pass
    return {}


def _save_playlists(playlists):
    """保存播放列表"""
    return write_json_file(_PLAYLISTS_FILE, playlists)


@video_bp.route('/playlists', methods=['GET'])
@require_login
@require_permission('video')
def list_playlists():
    """获取所有播放列表"""
    playlists = _load_playlists()
    result = []
    for pl_id, pl in playlists.items():
        result.append({
            'id': pl_id,
            'name': pl.get('name', ''),
            'videos': pl.get('videos', []),
            'created_at': pl.get('created_at', ''),
            'updated_at': pl.get('updated_at', '')
        })
    result.sort(key=lambda x: x.get('updated_at', ''), reverse=True)
    return jsonify({'success': True, 'playlists': result})


@video_bp.route('/playlists/create', methods=['POST'])
@require_login
@require_permission('video')
def create_playlist():
    """创建播放列表"""
    data = request.get_json(silent=True) or {}
    name = (data.get('name') or '').strip()
    if not name:
        return jsonify({'error': '请输入播放列表名称'}), 400
    playlists = _load_playlists()
    pl_id = str(uuid.uuid4())[:8]
    playlists[pl_id] = {
        'name': name[:50],
        'videos': data.get('videos', []),
        'created_at': int(time.time()),
        'updated_at': int(time.time())
    }
    if _save_playlists(playlists):
        return jsonify({'success': True, 'id': pl_id, 'playlist': playlists[pl_id]})
    return jsonify({'error': '保存失败'}), 500


@video_bp.route('/playlists/update', methods=['POST'])
@require_login
@require_permission('video')
def update_playlist():
    """更新播放列表（重命名或修改视频列表）"""
    data = request.get_json(silent=True) or {}
    pl_id = data.get('id')
    if not pl_id:
        return jsonify({'error': '缺少播放列表ID'}), 400
    playlists = _load_playlists()
    if pl_id not in playlists:
        return jsonify({'error': '播放列表不存在'}), 404
    if 'name' in data:
        playlists[pl_id]['name'] = (data['name'] or '').strip()[:50]
    if 'videos' in data:
        playlists[pl_id]['videos'] = data['videos']
    playlists[pl_id]['updated_at'] = int(time.time())
    if _save_playlists(playlists):
        return jsonify({'success': True, 'playlist': playlists[pl_id]})
    return jsonify({'error': '保存失败'}), 500


@video_bp.route('/playlists/delete', methods=['POST'])
@require_login
@require_permission('video')
def delete_playlist():
    """删除播放列表"""
    data = request.get_json(silent=True) or {}
    pl_id = data.get('id')
    if not pl_id:
        return jsonify({'error': '缺少播放列表ID'}), 400
    playlists = _load_playlists()
    if pl_id not in playlists:
        return jsonify({'error': '播放列表不存在'}), 404
    del playlists[pl_id]
    if _save_playlists(playlists):
        return jsonify({'success': True})
    return jsonify({'error': '删除失败'}), 500


@video_bp.route('/playlists/add_video', methods=['POST'])
@require_login
@require_permission('video')
def add_video_to_playlist():
    """添加视频到播放列表"""
    data = request.get_json(silent=True) or {}
    pl_id = data.get('id')
    video_path = data.get('video_path')
    video_name = data.get('video_name', '')
    if not pl_id or not video_path:
        return jsonify({'error': '缺少参数'}), 400
    playlists = _load_playlists()
    if pl_id not in playlists:
        return jsonify({'error': '播放列表不存在'}), 404
    videos = playlists[pl_id]['videos']
    for v in videos:
        if v.get('path') == video_path:
            return jsonify({'success': True, 'message': '已在列表中'})
    videos.append({'path': video_path, 'name': video_name})
    playlists[pl_id]['updated_at'] = int(time.time())
    if _save_playlists(playlists):
        return jsonify({'success': True, 'playlist': playlists[pl_id]})
    return jsonify({'error': '保存失败'}), 500


@video_bp.route('/playlists/remove_video', methods=['POST'])
@require_login
@require_permission('video')
def remove_video_from_playlist():
    """从播放列表移除视频"""
    data = request.get_json(silent=True) or {}
    pl_id = data.get('id')
    video_path = data.get('video_path')
    if not pl_id or not video_path:
        return jsonify({'error': '缺少参数'}), 400
    playlists = _load_playlists()
    if pl_id not in playlists:
        return jsonify({'error': '播放列表不存在'}), 404
    playlists[pl_id]['videos'] = [
        v for v in playlists[pl_id]['videos'] if v.get('path') != video_path
    ]
    playlists[pl_id]['updated_at'] = int(time.time())
    if _save_playlists(playlists):
        return jsonify({'success': True, 'playlist': playlists[pl_id]})
    return jsonify({'error': '保存失败'}), 500
