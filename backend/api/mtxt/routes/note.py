"""mtxt note 路由：笔记、书签、片段收藏、校对写回。

负责：CRUD 书签/片段/批注，更新句子文本（校对）。
FR-8 合规：routes 层调用 MtxtReader 的写回方法，不直接操作 sqlite3。
"""
from __future__ import annotations

import os
import time
import logging

from flask import Blueprint, request, session, jsonify

from src.control.security.decorators import require_login
from src.control.security.csrf import validate_csrf

from backend.api.mtxt.routes.workshop import mtxt_bp
from backend.api.mtxt.services.mtxt_reader import MtxtReader

_log = logging.getLogger('mtxt_note_route')


def _resolve_mtxt_path(filename: str) -> str | None:
    username = session.get('username', 'user')
    safe_name = os.path.basename(filename)
    if not safe_name.endswith('.mtxt'):
        return None
    from src.base.paths import JOIN_USER_DATA_DIR
    path = os.path.join(JOIN_USER_DATA_DIR, username, 'mtxt', safe_name)
    return path if os.path.isfile(path) else None


# ===== 书签 =====

@mtxt_bp.route('/api/mtxt/read/<path:filename>/bookmarks', methods=['GET'])
@require_login
def list_bookmarks(filename: str):
    path = _resolve_mtxt_path(filename)
    if not path:
        return jsonify({'success': False, 'error': '文件不存在'}), 404
    try:
        reader = MtxtReader(path)
        bookmarks = reader.get_bookmarks()
        reader.close()
        return jsonify({'success': True, 'bookmarks': bookmarks})
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 500


@mtxt_bp.route('/api/mtxt/read/<path:filename>/bookmark', methods=['POST'])
@require_login
@validate_csrf
def add_bookmark(filename: str):
    """添加书签。参数：time_ms, label, color"""
    path = _resolve_mtxt_path(filename)
    if not path:
        return jsonify({'success': False, 'error': '文件不存在'}), 404
    data = request.get_json(silent=True) or {}
    time_ms = int(data.get('time_ms', 0))
    label = data.get('label', '')
    color = data.get('color', '#FFD700')
    try:
        reader = MtxtReader(path)
        bm_id = reader.add_bookmark(time_ms, label, color)
        reader.close()
        return jsonify({'success': True, 'bookmark_id': bm_id})
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 500


@mtxt_bp.route('/api/mtxt/read/<path:filename>/bookmark/<int:bm_id>', methods=['DELETE'])
@require_login
@validate_csrf
def delete_bookmark(filename: str, bm_id: int):
    path = _resolve_mtxt_path(filename)
    if not path:
        return jsonify({'success': False, 'error': '文件不存在'}), 404
    try:
        reader = MtxtReader(path)
        reader.delete_bookmark(bm_id)
        reader.close()
        return jsonify({'success': True})
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 500


# ===== 片段收藏 =====

@mtxt_bp.route('/api/mtxt/read/<path:filename>/clips', methods=['GET'])
@require_login
def list_clips(filename: str):
    path = _resolve_mtxt_path(filename)
    if not path:
        return jsonify({'success': False, 'error': '文件不存在'}), 404
    try:
        reader = MtxtReader(path)
        clips = reader.get_clips()
        reader.close()
        return jsonify({'success': True, 'clips': clips})
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 500


@mtxt_bp.route('/api/mtxt/read/<path:filename>/clip', methods=['POST'])
@require_login
@validate_csrf
def add_clip(filename: str):
    """添加片段收藏。参数：track_id, start_ms, end_ms, label, note"""
    path = _resolve_mtxt_path(filename)
    if not path:
        return jsonify({'success': False, 'error': '文件不存在'}), 404
    data = request.get_json(silent=True) or {}
    try:
        reader = MtxtReader(path)
        clip_id = reader.add_clip(
            track_id=int(data.get('track_id', 0)),
            start_ms=int(data.get('start_ms', 0)),
            end_ms=int(data.get('end_ms', 0)),
            label=data.get('label', ''),
            note=data.get('note', ''),
        )
        reader.close()
        return jsonify({'success': True, 'clip_id': clip_id})
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 500


@mtxt_bp.route('/api/mtxt/read/<path:filename>/clip/<int:clip_id>', methods=['DELETE'])
@require_login
@validate_csrf
def delete_clip(filename: str, clip_id: int):
    path = _resolve_mtxt_path(filename)
    if not path:
        return jsonify({'success': False, 'error': '文件不存在'}), 404
    try:
        reader = MtxtReader(path)
        reader.delete_clip(clip_id)
        reader.close()
        return jsonify({'success': True})
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 500


# ===== 句子批注与校对 =====

@mtxt_bp.route('/api/mtxt/read/<path:filename>/annotations/<int:sentence_id>', methods=['GET'])
@require_login
def list_annotations(filename: str, sentence_id: int):
    path = _resolve_mtxt_path(filename)
    if not path:
        return jsonify({'success': False, 'error': '文件不存在'}), 404
    try:
        reader = MtxtReader(path)
        annos = reader.get_annotations(sentence_id)
        reader.close()
        return jsonify({'success': True, 'annotations': annos})
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 500


@mtxt_bp.route('/api/mtxt/read/<path:filename>/annotation', methods=['POST'])
@require_login
@validate_csrf
def add_annotation(filename: str):
    """添加批注。参数：sentence_id, content"""
    path = _resolve_mtxt_path(filename)
    if not path:
        return jsonify({'success': False, 'error': '文件不存在'}), 404
    data = request.get_json(silent=True) or {}
    try:
        reader = MtxtReader(path)
        anno_id = reader.add_annotation(
            sentence_id=int(data.get('sentence_id', 0)),
            content=data.get('content', ''),
        )
        reader.close()
        return jsonify({'success': True, 'annotation_id': anno_id})
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 500


@mtxt_bp.route('/api/mtxt/read/<path:filename>/sentence/<int:sentence_id>', methods=['PUT'])
@require_login
@validate_csrf
def update_sentence(filename: str, sentence_id: int):
    """更新句子文本（校对）。参数：text, highlight"""
    path = _resolve_mtxt_path(filename)
    if not path:
        return jsonify({'success': False, 'error': '文件不存在'}), 404
    data = request.get_json(silent=True) or {}
    try:
        reader = MtxtReader(path)
        reader.update_sentence(
            sentence_id=sentence_id,
            text=data.get('text'),
            highlight=data.get('highlight'),
        )
        reader.close()
        return jsonify({'success': True})
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 500


# ===== 高亮划线 =====

@mtxt_bp.route('/api/mtxt/read/<path:filename>/highlight/<int:sentence_id>', methods=['POST'])
@require_login
@validate_csrf
def toggle_highlight(filename: str, sentence_id: int):
    """切换句子高亮状态。"""
    path = _resolve_mtxt_path(filename)
    if not path:
        return jsonify({'success': False, 'error': '文件不存在'}), 404
    try:
        reader = MtxtReader(path)
        new_state = reader.toggle_highlight(sentence_id)
        reader.close()
        return jsonify({'success': True, 'highlight': new_state})
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 500
