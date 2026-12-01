"""音乐路由：目录浏览 + 音频流 + 歌词。

定义唯一的 music_bp Blueprint 实例（url_prefix 由注册时指定 '/api/music'）。
FR-8 合规：routes 层禁 subprocess/ffmpeg/sqlite3/open('w')（services 层本域无写文件需求）。
"""
import os

from flask import Blueprint, request, jsonify, session, current_app, send_file

from src.core.file.file_manager import FileManager
from src.core.media.music_manager import MusicManager

from backend.api.media.services.scan_service import (
    AUDIO_MIME,
    get_allowed_paths,
    resolve_music_dir,
)

# ===== 唯一 music_bp 实例（url_prefix 由 web_main.py 注册时指定 '/api/music'）=====
music_bp = Blueprint('music', __name__)

fm = FileManager()
mm = MusicManager()


@music_bp.route('/dirs')
def list_dirs():
    if 'username' not in session:
        return jsonify({'error': '未登录'}), 401
    um = current_app.config['USER_MANAGER']
    user = um.get_user_info(session['username'])
    if not user:
        return jsonify({'error': '用户不存在'}), 401
    allowed = get_allowed_paths(user)
    dirs = [{'id': i, 'name': os.path.basename(p.rstrip(os.sep)) or p, 'path': f'@{i}'}
            for i, p in enumerate(allowed) if os.path.isdir(p)]
    return jsonify({'dirs': dirs})


@music_bp.route('/list')
def list_music():
    if 'username' not in session:
        return jsonify({'error': '未登录'}), 401
    um = current_app.config['USER_MANAGER']
    user = um.get_user_info(session['username'])
    dir_param = request.args.get('dir', '')
    all_files = request.args.get('all', '0')

    allowed = get_allowed_paths(user)
    if not allowed:
        return jsonify({'files': [], 'dirs': []})

    if all_files == '1':
        all_audio = []
        for i, base in enumerate(allowed):
            if not os.path.isdir(base):
                continue
            prefix = f'@{i}/' if len(allowed) > 1 else ''
            files = mm.get_audio_files(base, '', recursive=True)
            for f in files:
                f = dict(f)
                f['path'] = prefix + f['path']
                all_audio.append(f)
        return jsonify({'files': all_audio, 'dirs': []})

    base, real_subdir, prefix = resolve_music_dir(user, dir_param)
    if not base:
        return jsonify({'files': [], 'dirs': []})

    if not real_subdir and len(allowed) > 1 and not dir_param:
        virtual_dirs = [{'id': i, 'name': os.path.basename(p.rstrip(os.sep)) or p, 'path': f'@{i}'}
                        for i, p in enumerate(allowed) if os.path.isdir(p)]
        return jsonify({'files': [], 'dirs': virtual_dirs})

    items = mm.scan_directory(base, real_subdir)
    audio_files = []
    subdirs = []
    for item in items:
        item = dict(item)
        item['path'] = prefix + item['path']
        if item['type'] == 'audio':
            audio_files.append(item)
        else:
            subdirs.append(item)
    return jsonify({'files': audio_files, 'dirs': subdirs})


@music_bp.route('/stream')
def stream_audio():
    if 'username' not in session:
        return jsonify({'error': '未登录'}), 401
    um = current_app.config['USER_MANAGER']
    user = um.get_user_info(session['username'])
    path = request.args.get('path')
    if not path:
        return jsonify({'error': '缺少路径'}), 400

    real_path = fm.resolve_path(user, path)
    if not real_path or not os.path.isfile(real_path):
        return jsonify({'error': '文件不存在'}), 404

    ext = os.path.splitext(real_path)[1].lower()
    mime = AUDIO_MIME.get(ext, 'application/octet-stream')

    file_size = os.path.getsize(real_path)
    range_header = request.headers.get('Range', None)

    if range_header:
        start, end = 0, file_size - 1
        range_match = range_header.replace('bytes=', '').split('-')
        start = int(range_match[0]) if range_match[0] else 0
        end = int(range_match[1]) if len(range_match) > 1 and range_match[1] else file_size - 1

        if start >= file_size:
            return '', 416

        length = end - start + 1

        def generate():
            with open(real_path, 'rb') as f:
                f.seek(start)
                remaining = length
                while remaining > 0:
                    chunk_size = min(8192, remaining)
                    data = f.read(chunk_size)
                    if not data:
                        break
                    yield data
                    remaining -= len(data)

        resp = current_app.response_class(
            generate(),
            206,
            mimetype=mime,
            direct_passthrough=True,
        )
        resp.headers.add('Content-Range', f'bytes {start}-{end}/{file_size}')
        resp.headers.add('Content-Length', str(length))
        resp.headers.add('Accept-Ranges', 'bytes')
        resp.headers.add('Cache-Control', 'no-cache')
        return resp

    return send_file(
        real_path,
        mimetype=mime,
        as_attachment=False,
        conditional=True,
    )


@music_bp.route('/lyrics')
def get_lyrics():
    if 'username' not in session:
        return jsonify({'error': '未登录'}), 401
    um = current_app.config['USER_MANAGER']
    user = um.get_user_info(session['username'])
    path = request.args.get('path')
    if not path:
        return jsonify({'success': False, 'error': '缺少路径'}), 400

    real_path = fm.resolve_path(user, path)
    if not real_path:
        return jsonify({'success': False, 'error': '路径无效'}), 400

    lrc_path = os.path.splitext(real_path)[0] + '.lrc'

    if os.path.isfile(lrc_path):
        try:
            with open(lrc_path, 'r', encoding='utf-8') as f:
                lyrics = f.read()
            return jsonify({'success': True, 'lyrics': lyrics, 'has_lrc': True})
        except Exception as e:
            return jsonify({'success': False, 'error': str(e), 'has_lrc': False}), 500
    else:
        return jsonify({'success': True, 'lyrics': '', 'has_lrc': False})


__all__ = ['music_bp']
