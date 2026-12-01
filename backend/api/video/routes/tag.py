"""视频标签管理路由：自动生成 + 用户自定义标签 CRUD。

FR-8 合规：JSON 写入已下沉 services/storage.write_json_file。
"""
from src.base.paths import VIDEO_TAGS_FILE
import os
import re
import json

from flask import request, session, jsonify, current_app

from src.control.security.decorators import require_login, require_permission

from backend.api.video.routes.playback import video_bp
from backend.api.video.services.scanner import _get_user_allowed_paths, _get_cached_scan
from backend.api.video.services.storage import write_json_file


_VIDEO_TAGS_FILE = VIDEO_TAGS_FILE


def _load_video_tags():
    """加载用户自定义视频标签"""
    if os.path.exists(_VIDEO_TAGS_FILE):
        try:
            with open(_VIDEO_TAGS_FILE, 'r', encoding='utf-8') as f:
                return json.load(f)
        except Exception:
            pass
    return {}


def _save_video_tags(tags_map):
    """保存用户自定义视频标签"""
    return write_json_file(_VIDEO_TAGS_FILE, tags_map)


@video_bp.route('/tags/all')
@require_login
@require_permission('video')
def get_all_tags():
    """获取所有视频标签汇总（自动生成 + 用户自定义），返回按使用频率排序的列表"""
    um = current_app.config['USER_MANAGER']
    user = um.get_user_info(session['username'])
    allowed = _get_user_allowed_paths(user)
    if not allowed:
        return jsonify({'tags': []})

    custom_tags = _load_video_tags()
    tag_count = {}

    for base_idx, base in enumerate(allowed):
        try:
            abs_base = os.path.abspath(base)
            if not os.path.isdir(abs_base):
                continue
            prefix = f'@{base_idx}/' if len(allowed) > 1 else ''
            exts = tuple(ext.lower() for ext in ['.mp4', '.mkv', '.avi', '.mov', '.flv', '.wmv', '.webm', '.m4v', '.ts', '.mpeg', '.mpg', '.3gp', '.f4v', '.m2ts', '.mts'])
            raw_items = _get_cached_scan(abs_base, prefix, '', exts)
            for f, full_path, rel_path in raw_items:
                # 自动生成的标签
                f_lower = f.lower()
                auto_tags = set()
                if '1080p' in f_lower or 'fullhd' in f_lower: auto_tags.add('1080p')
                if '4k' in f_lower or '2160p' in f_lower: auto_tags.add('4K')
                if 'bluray' in f_lower or 'blu-ray' in f_lower or 'bdrip' in f_lower: auto_tags.add('蓝光')
                if 'hdr' in f_lower: auto_tags.add('HDR')
                if 'mp4' in f_lower: auto_tags.add('MP4')
                if 'mkv' in f_lower: auto_tags.add('MKV')
                season_match = re.search(r's(\d+)', f_lower)
                if season_match: auto_tags.add('第' + season_match.group(1) + '季')
                episode_match = re.search(r'e(\d+)', f_lower)
                if episode_match: auto_tags.add('第' + episode_match.group(1) + '集')

                # 用户自定义标签
                user_tags = set(custom_tags.get(rel_path, []))

                # 合并
                all_tags = auto_tags | user_tags
                for t in all_tags:
                    tag_count[t] = tag_count.get(t, 0) + 1
        except Exception:
            continue

    # 按使用频率排序
    sorted_tags = sorted(tag_count.items(), key=lambda x: x[1], reverse=True)
    return jsonify({'tags': [t[0] for t in sorted_tags]})


@video_bp.route('/tags/get', methods=['POST'])
@require_login
@require_permission('video')
def get_video_tags():
    """获取单个视频的自定义标签"""
    data = request.get_json(silent=True) or {}
    video_path = data.get('video_path')
    if not video_path:
        return jsonify({'error': '缺少视频路径'}), 400
    custom_tags = _load_video_tags()
    tags = custom_tags.get(video_path, [])
    return jsonify({'success': True, 'tags': tags})


@video_bp.route('/tags', methods=['GET', 'POST'])
@require_login
@require_permission('video')
def video_tags_compat():
    """兼容前端调用：GET返回所有标签，POST返回指定视频的标签"""
    if request.method == 'GET':
        custom_tags = _load_video_tags()
        all_tags = set()
        for tags in custom_tags.values():
            all_tags.update(tags)
        return jsonify({'success': True, 'tags': sorted(list(all_tags))})
    else:
        data = request.get_json(silent=True) or {}
        video_path = data.get('video_path')
        if not video_path:
            return jsonify({'error': '缺少视频路径'}), 400
        custom_tags = _load_video_tags()
        tags = custom_tags.get(video_path, [])
        return jsonify({'success': True, 'tags': tags})


@video_bp.route('/tags/update', methods=['POST'])
@require_login
@require_permission('video')
def update_video_tags():
    """更新视频的自定义标签"""
    data = request.get_json(silent=True) or {}
    video_path = data.get('video_path')
    tags = data.get('tags', [])
    if not video_path:
        return jsonify({'error': '缺少视频路径'}), 400
    if not isinstance(tags, list):
        return jsonify({'error': 'tags必须为列表'}), 400
    # 限制标签数量和长度
    tags = [str(t).strip()[:20] for t in tags if str(t).strip()][:20]
    custom_tags = _load_video_tags()
    custom_tags[video_path] = tags
    if _save_video_tags(custom_tags):
        return jsonify({'success': True, 'tags': tags})
    return jsonify({'error': '保存失败'}), 500


@video_bp.route('/tags/delete', methods=['POST'])
@require_login
@require_permission('video')
def delete_video_tags():
    """删除视频的自定义标签"""
    data = request.get_json(silent=True) or {}
    video_path = data.get('video_path')
    if not video_path:
        return jsonify({'error': '缺少视频路径'}), 400
    custom_tags = _load_video_tags()
    if video_path in custom_tags:
        del custom_tags[video_path]
        if _save_video_tags(custom_tags):
            return jsonify({'success': True})
    return jsonify({'success': True})
