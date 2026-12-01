"""视频元数据诊断 + 元数据编辑器路由。

包含两类 /metadata 端点：
1. 诊断（GET /metadata）：返回帧率/分辨率/编码等播放诊断信息
2. 编辑器（GET/POST/DELETE /metadata, GET /metadata/list）：用户自定义元数据 CRUD
"""
import os
import json
from urllib.parse import unquote

from flask import request, session, jsonify, current_app

from src.control.security.decorators import require_login

from backend.api.video.routes.playback import video_bp
from backend.api.video.services.scanner import _find_actual_file
from backend.api.video.services.thumbnail import get_or_create_thumbnail
from backend.core.core.media.metadata import (
    get_video_metadata,
    _get_video_metadata_dir, _normalize_metadata,
    _load_video_metadata, _save_video_metadata, _delete_video_metadata,
)


# ===== 视频元数据诊断 API =====

@video_bp.route('/metadata')
@require_login
def video_metadata():
    """获取视频元数据（帧率、分辨率、编码等），用于诊断播放问题"""
    path = request.args.get('path')
    if not path:
        return jsonify({'error': '缺少视频路径'}), 400
    um = current_app.config['USER_MANAGER']
    user = um.get_user_info(session['username'])
    real_path = _find_actual_file(user, path)
    if not real_path or not os.path.isfile(real_path):
        return jsonify({'error': '视频不存在'}), 404

    metadata = get_video_metadata(real_path)
    if metadata:
        return jsonify({
            'success': True,
            'path': path,
            'fps': metadata['fps'],
            'resolution': f"{metadata['width']}x{metadata['height']}",
            'codec': metadata['codec'],
            'bitrate': metadata['bitrate'],
            'fps_label': f"{metadata['fps']}fps",
            'duration': metadata.get('duration', 0),
            'format': metadata.get('format', '')
        })
    return jsonify({'success': False, 'error': '无法读取视频元数据'})


# ===== 视频元数据编辑器 API =====

@video_bp.route('/metadata', methods=['POST'])
@require_login
def save_video_metadata():
    data = request.get_json(silent=True) or {}
    video_path = data.get('path')
    if not video_path:
        return jsonify({'error': '缺少视频路径'}), 400

    video_path = unquote(video_path)
    metadata = {
        'path': video_path,
        'title': data.get('title'),
        'description': data.get('description'),
        'year': data.get('year'),
        'director': data.get('director'),
        'actors': data.get('actors'),
        'tags': data.get('tags'),
        'rating': data.get('rating')
    }

    if _save_video_metadata(video_path, metadata):
        return jsonify({'success': True})
    return jsonify({'error': '保存失败'}), 500


@video_bp.route('/metadata', methods=['GET'])
@require_login
def get_video_metadata_editor():
    video_path = request.args.get('path')
    if not video_path:
        return jsonify({'error': '缺少视频路径'}), 400

    video_path = unquote(video_path)
    metadata = _load_video_metadata(video_path)

    if metadata:
        return jsonify({'success': True, 'metadata': metadata})
    return jsonify({'success': True, 'metadata': _normalize_metadata({'path': video_path})})


@video_bp.route('/metadata/batch', methods=['POST'])
@require_login
def batch_video_metadata():
    """批量获取多个视频的元数据，避免前端逐条请求打满线程池"""
    data = request.get_json(silent=True) or {}
    paths = data.get('paths', [])
    if not paths or not isinstance(paths, list):
        return jsonify({'error': '缺少 paths 参数'}), 400

    metadata_map = {}
    for p in paths:
        try:
            meta = _load_video_metadata(p)
            metadata_map[p] = meta if meta else _normalize_metadata({'path': p})
        except Exception:
            metadata_map[p] = _normalize_metadata({'path': p})
    return jsonify({'success': True, 'metadata_map': metadata_map})


@video_bp.route('/metadata', methods=['DELETE'])
@require_login
def delete_video_metadata_editor():
    video_path = request.args.get('path')
    if not video_path:
        return jsonify({'error': '缺少视频路径'}), 400

    video_path = unquote(video_path)

    if _delete_video_metadata(video_path):
        return jsonify({'success': True})
    return jsonify({'error': '删除失败'}), 500


@video_bp.route('/metadata/list', methods=['GET'])
@require_login
def list_video_metadata():
    metadata_dir = _get_video_metadata_dir()
    if not os.path.isdir(metadata_dir):
        return jsonify({'success': True, 'items': []})

    items = []
    username = session['username']
    um = current_app.config.get('USER_MANAGER')

    try:
        for filename in os.listdir(metadata_dir):
            if not filename.endswith('.json'):
                continue
            filepath = os.path.join(metadata_dir, filename)
            try:
                with open(filepath, 'r', encoding='utf-8') as f:
                    data = json.load(f)
                data = _normalize_metadata(data)

                thumbnail = '/static/default_video.jpg'
                try:
                    if um:
                        user = um.get_user_info(username)
                        real_path = _find_actual_file(user, data['path'])
                        if real_path and os.path.isfile(real_path):
                            thumbnail = get_or_create_thumbnail(real_path, username)
                except Exception:
                    pass

                item = data.copy()
                item['thumbnail'] = thumbnail
                items.append(item)
            except Exception:
                continue
    except Exception:
        pass

    items.sort(key=lambda x: x.get('updated_at', 0), reverse=True)
    return jsonify({'success': True, 'items': items})
