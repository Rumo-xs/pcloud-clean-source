"""mtxt reader 路由：阅读器数据接口。

负责：打开 mtxt 文件，返回章节/句子/书签/片段/批注数据，音频流。
FR-8 合规：routes 层不直接做 sqlite3 写操作（下沉 MtxtReader）。
"""
from __future__ import annotations

import json
import os
import logging

from flask import Blueprint, request, session, jsonify, send_file, Response, current_app

from src.base.paths import JOIN_USER_DATA_DIR
from src.control.security.decorators import require_login
from src.core.file.file_manager import FileManager

from backend.api.mtxt.routes.workshop import mtxt_bp
from backend.api.mtxt.services.mtxt_reader import MtxtReader

_log = logging.getLogger('mtxt_reader_route')


def _get_user_info():
    """获取当前登录用户信息。"""
    username = session.get('username', '')
    if not username:
        return None, None
    um = current_app.config.get('USER_MANAGER')
    if um is None:
        return None, None
    info = um.get_user_info(username)
    return username, info


def _abs_to_user_rel(abs_path: str, user_info) -> str:
    """把绝对路径转换为 @i/sub/path 形式的相对路径。

    遍历用户允许目录，找到匹配的基础目录后构造相对路径。
    找不到匹配时返回 basename 兜底（默认目录场景）。
    """
    if not abs_path or not user_info:
        return os.path.basename(abs_path) if abs_path else ''
    allowed = FileManager._get_allowed_paths(user_info)
    abs_norm = os.path.abspath(abs_path)
    for idx, base in enumerate(allowed):
        base_abs = os.path.abspath(base)
        if abs_norm == base_abs:
            return '@' + str(idx)
        if abs_norm.startswith(base_abs + os.sep):
            sub = abs_norm[len(base_abs) + 1:].replace(os.sep, '/')
            return '@' + str(idx) + '/' + sub
    # 兜底：返回 basename（默认目录会在 _resolve_mtxt_path 中处理）
    return os.path.basename(abs_path)


def _resolve_mtxt_path(filename: str) -> str | None:
    """解析用户 mtxt 文件路径，支持自定义输出目录与目录书(_mtxt_*)子文件。

    解析顺序：
    1. 纯文件名（无路径分隔符）→ 在默认 mtxt 目录查找
    2. 目录书子文件（含 '/'，形如 _mtxt_书名/NNNN.mtxt）→ 限定在默认 mtxt 目录内拼接
    3. 带路径（@i/sub/path/file.mtxt 或绝对路径）→ 通过 FileManager 解析
    4. 兜底：在默认 mtxt 目录查找 basename
    """
    username, user_info = _get_user_info()
    if not username:
        return None

    safe_name = os.path.basename(filename)
    if not safe_name.endswith('.mtxt'):
        return None

    # 默认 mtxt 目录
    default_dir = os.path.join(JOIN_USER_DATA_DIR, username, 'mtxt')

    # 1. 纯文件名：在默认目录查找（向后兼容）
    if filename == safe_name:
        path = os.path.join(default_dir, safe_name)
        return path if os.path.isfile(path) else None

    # 2. 目录书子文件：默认目录内 _mtxt_x/NNNN.mtxt（防目录穿越）
    if '/' in filename and not filename.startswith('@') and not os.path.isabs(filename):
        candidate = os.path.normpath(os.path.join(default_dir, filename))
        if candidate.startswith(os.path.abspath(default_dir) + os.sep):
            parent = os.path.basename(os.path.dirname(candidate))
            if parent.startswith('_mtxt_') and os.path.isfile(candidate):
                return candidate

    # 3. 带路径：通过 FileManager 解析（支持 @i/sub/path 形式）
    if user_info:
        try:
            real = FileManager.resolve_path(user_info, filename)
            if real and os.path.isfile(real):
                # 权限校验：路径必须在用户允许范围内
                um = current_app.config.get('USER_MANAGER')
                if um and um.check_path_allowed(username, real):
                    return real
        except Exception as e:
            _log.warning('解析 mtxt 路径失败 rel=%s err=%s', filename, e)

    # 4. 兜底：在默认目录查找 basename
    path = os.path.join(default_dir, safe_name)
    return path if os.path.isfile(path) else None


@mtxt_bp.route('/api/mtxt/book/<path:dirname>/meta', methods=['GET'])
@require_login
def read_book_meta(dirname: str):
    """获取目录书(_mtxt_书名/)聚合元数据：book_name/每集索引(各子文件可直接读取)。

    dirname 必须是默认 mtxt 目录下、以 _mtxt_ 开头的目录名（防穿越）。
    返回 episodes 均带 file_rel（如 _mtxt_x/0001.mtxt），可直接作为 read/<file> 等接口的 filename。
    """
    username, _ = _get_user_info()
    if not username:
        return jsonify({'success': False, 'error': '未登录'}), 401
    default_dir = os.path.join(JOIN_USER_DATA_DIR, username, 'mtxt')
    norm = os.path.normpath(os.path.join(default_dir, dirname))
    abs_def = os.path.abspath(default_dir)
    if not (norm.startswith(abs_def + os.sep) and os.path.basename(norm).startswith('_mtxt_')):
        return jsonify({'success': False, 'error': '目录书不存在或非法'}), 404
    index_path = os.path.join(norm, 'book.json')
    if not os.path.isfile(index_path):
        return jsonify({'success': False, 'error': '目录书索引缺失 book.json'}), 404
    try:
        with open(index_path, 'r', encoding='utf-8') as f:
            payload = json.load(f)
    except Exception as e:
        return jsonify({'success': False, 'error': '读取目录书索引失败: %s' % e}), 500
    episodes = []
    for e in payload.get('episodes', []):
        row = dict(e)
        row['file_rel'] = dirname + '/' + e.get('file', '')
        episodes.append(row)
    return jsonify({
        'success': True,
        'type': 'mtxt-book',
        'dirname': dirname,
        'meta': {
            'title': payload.get('book_name', ''),
            'narrator': payload.get('narrator', ''),
            'engine': payload.get('engine', ''),
            'language': payload.get('language', 'auto'),
            'created_at': payload.get('created_at', 0),
            'duration_ms': sum(e.get('duration_ms') or 0 for e in payload.get('episodes', [])),
        },
        'episodes': episodes,
        'missing': payload.get('missing', []),
    })


@mtxt_bp.route('/api/mtxt/read/<path:filename>/meta', methods=['GET'])
@require_login
def read_meta(filename: str):
    """获取 mtxt 元数据、章节列表、音轨列表。"""
    path = _resolve_mtxt_path(filename)
    if not path:
        return jsonify({'success': False, 'error': '文件不存在'}), 404
    try:
        reader = MtxtReader(path)
        meta = reader.get_metadata()
        chapters = reader.get_chapters()
        tracks = reader.get_tracks()
        bookmarks = reader.get_bookmarks()
        clips = reader.get_clips()
        reader.close()
        return jsonify({
            'success': True,
            'meta': meta,
            'chapters': chapters,
            'tracks': tracks,
            'bookmarks': bookmarks,
            'clips': clips,
        })
    except Exception as e:
        _log.exception('读取 mtxt 元数据失败: %s', filename)
        return jsonify({'success': False, 'error': str(e)}), 500


@mtxt_bp.route('/api/mtxt/read/<path:filename>/chapter/<int:chapter_id>', methods=['GET'])
@require_login
def read_chapter(filename: str, chapter_id: int):
    """获取指定章节的句子列表。"""
    path = _resolve_mtxt_path(filename)
    if not path:
        return jsonify({'success': False, 'error': '文件不存在'}), 404
    try:
        reader = MtxtReader(path)
        sentences = reader.get_sentences(chapter_id)
        reader.close()
        return jsonify({'success': True, 'sentences': sentences})
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 500


@mtxt_bp.route('/api/mtxt/read/<path:filename>/all_sentences', methods=['GET'])
@require_login
def read_all_sentences(filename: str):
    """获取所有章节的所有句子（用于全文阅读模式）。"""
    path = _resolve_mtxt_path(filename)
    if not path:
        return jsonify({'success': False, 'error': '文件不存在'}), 404
    try:
        reader = MtxtReader(path)
        chapters = reader.get_chapters()
        all_sentences = []
        for ch in chapters:
            sents = reader.get_sentences(ch['id'])
            for s in sents:
                s['chapter_id'] = ch['id']
                s['chapter_title'] = ch['title']
                all_sentences.append(s)
        reader.close()
        return jsonify({'success': True, 'sentences': all_sentences, 'chapter_count': len(chapters)})
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 500


@mtxt_bp.route('/api/mtxt/read/<path:filename>/sentence_at/<int:time_ms>', methods=['GET'])
@require_login
def read_sentence_at(filename: str, time_ms: int):
    """按时间戳查找当前句子（播放器同步用）。"""
    path = _resolve_mtxt_path(filename)
    if not path:
        return jsonify({'success': False, 'error': '文件不存在'}), 404
    try:
        reader = MtxtReader(path)
        sent = reader.get_sentence_at_time(time_ms)
        reader.close()
        return jsonify({'success': True, 'sentence': sent})
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 500


@mtxt_bp.route('/api/mtxt/read/<path:filename>/audio/<int:track_id>/<int:channel_index>', methods=['GET'])
@require_login
def read_audio(filename: str, track_id: int, channel_index: int):
    """获取音频流。

    zip 模式：从 zip 提取音频文件返回。
    blob 模式：从 sqlite BLOB 返回字节。
    支持 Range 请求（浏览器 audio 标签需要）。
    """
    path = _resolve_mtxt_path(filename)
    if not path:
        return jsonify({'success': False, 'error': '文件不存在'}), 404
    try:
        reader = MtxtReader(path)
        audio_data = reader.get_audio_bytes(track_id, channel_index)
        reader.close()
        if audio_data is None:
            return jsonify({'success': False, 'error': '音频轨道不存在'}), 404
        return _audio_response(audio_data)
    except Exception as e:
        _log.exception('读取音频失败: %s', filename)
        return jsonify({'success': False, 'error': str(e)}), 500


def _audio_response(audio_data: bytes) -> Response:
    """按 HTTP Range 返回音频字节（支持 <audio> 拖拽/点击定位 seek）。

    单段 Range：bytes=start-end / bytes=start- / bytes=-suffix；不支持多段时退化为整段 200。
    """
    total = len(audio_data)
    rng = request.headers.get('Range', '')
    start = end = None
    if rng.startswith('bytes='):
        try:
            spec = rng[6:].strip().split(',')[0]  # 仅处理首段
            if spec.startswith('-'):
                # suffix: 最后 N 字节
                n = int(spec[1:])
                if n > 0:
                    start = max(0, total - n)
                    end = total - 1
            elif '-' in spec:
                s, e = spec.split('-', 1)
                start = int(s) if s else 0
                end = int(e) if e else (total - 1)
        except Exception:
            start = end = None

    if start is not None:
        start = max(0, min(start, total - 1 if total else 0))
        end = min(end if end is not None else (total - 1), total - 1)
        if start > end or start >= total:
            resp = Response(b'', status=416, mimetype='audio/mp4')
            resp.headers['Content-Range'] = 'bytes */%d' % total
            resp.headers['Accept-Ranges'] = 'bytes'
            return resp
        body = audio_data[start:end + 1]
        resp = Response(body, status=206, mimetype='audio/mp4')
        resp.headers['Content-Range'] = 'bytes %d-%d/%d' % (start, end, total)
    else:
        resp = Response(audio_data, mimetype='audio/mp4')
    resp.headers['Accept-Ranges'] = 'bytes'
    resp.headers['Content-Length'] = str(len(body) if start is not None else total)
    return resp
