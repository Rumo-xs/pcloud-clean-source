"""稍后观看队列路由：添加/查询/删除/清空/重排序。

FR-8 合规：JSON 写入已下沉 services/storage.write_json_file。
"""
from src.base.paths import JOIN_USER_DATA_DIR
import os
import json
import time
from urllib.parse import unquote

from flask import request, session, jsonify, current_app

from src.control.security.decorators import require_login

from backend.api.video.routes.playback import video_bp
from backend.api.video.services.scanner import _find_actual_file
from backend.api.video.services.thumbnail import get_or_create_thumbnail
from backend.api.video.services.storage import write_json_file


def _get_watch_later_path(username):
    return os.path.join(JOIN_USER_DATA_DIR, username, 'watch_later.json')


def _load_watch_later(username):
    path = _get_watch_later_path(username)
    if os.path.exists(path):
        try:
            with open(path, 'r', encoding='utf-8') as f:
                return json.load(f)
        except Exception:
            pass
    return []


def _save_watch_later(username, items):
    path = _get_watch_later_path(username)
    return write_json_file(path, items)


@video_bp.route('/watch_later/add', methods=['POST'])
@require_login
def add_watch_later():
    data = request.get_json(silent=True) or {}
    video_path = data.get('path')
    title = data.get('title', '')

    if not video_path:
        return jsonify({'error': '缺少视频路径'}), 400

    video_path = unquote(video_path)
    username = session['username']
    items = _load_watch_later(username)

    for item in items:
        if item.get('path') == video_path:
            return jsonify({'success': True, 'message': '已在队列中'})

    thumbnail = ''
    try:
        um = current_app.config.get('USER_MANAGER')
        if um:
            user = um.get_user_info(username)
            real_path = _find_actual_file(user, video_path)
            if real_path and os.path.isfile(real_path):
                thumbnail = get_or_create_thumbnail(real_path, username)
    except Exception:
        pass

    new_item = {
        'path': video_path,
        'title': str(title).strip()[:200],
        'added_at': int(time.time()),
        'thumbnail': thumbnail
    }
    items.append(new_item)

    if _save_watch_later(username, items):
        return jsonify({'success': True})
    return jsonify({'error': '保存失败'}), 500


@video_bp.route('/watch_later', methods=['GET'])
@require_login
def get_watch_later():
    username = session['username']
    items = _load_watch_later(username)

    for item in items:
        if not item.get('thumbnail'):
            try:
                um = current_app.config.get('USER_MANAGER')
                if um:
                    user = um.get_user_info(username)
                    real_path = _find_actual_file(user, item['path'])
                    if real_path and os.path.isfile(real_path):
                        item['thumbnail'] = get_or_create_thumbnail(real_path, username)
            except Exception:
                item['thumbnail'] = '/static/default_video.jpg'

    return jsonify({'success': True, 'items': items})


@video_bp.route('/watch_later/<int:index>', methods=['DELETE'])
@require_login
def remove_watch_later(index):
    username = session['username']
    items = _load_watch_later(username)

    if index < 0 or index >= len(items):
        return jsonify({'error': '索引无效'}), 400

    del items[index]

    if _save_watch_later(username, items):
        return jsonify({'success': True})
    return jsonify({'error': '删除失败'}), 500


@video_bp.route('/watch_later/clear', methods=['POST'])
@require_login
def clear_watch_later():
    username = session['username']

    if _save_watch_later(username, []):
        return jsonify({'success': True})
    return jsonify({'error': '清空失败'}), 500


@video_bp.route('/watch_later/reorder', methods=['POST'])
@require_login
def reorder_watch_later():
    data = request.get_json(silent=True) or {}
    indices = data.get('indices')

    if not isinstance(indices, list):
        return jsonify({'error': 'indices必须为数组'}), 400

    username = session['username']
    items = _load_watch_later(username)

    try:
        new_items = [items[i] for i in indices if 0 <= i < len(items)]
    except (IndexError, TypeError):
        return jsonify({'error': '索引数组无效'}), 400

    if _save_watch_later(username, new_items):
        return jsonify({'success': True})
    return jsonify({'error': '保存失败'}), 500
