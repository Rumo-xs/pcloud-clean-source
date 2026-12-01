"""全局统一搜索：跨类型（视频/书籍/漫画/音乐/文件）关键词搜索。

遍历统一委托 backend.api.file.services.tree_search.search_tree（scandir DFS + 正则 +
线程池分片），本模块只负责按类型注入扩展名白名单并做输出字段增强（缩略图/封面/类型分类等）。
"""
import os
import zipfile

from flask import Blueprint, request, session, jsonify, current_app

from src.core.file.file_manager import FileManager
from src.core.file.tree_search import search_tree

search_bp = Blueprint('search', __name__)

VIDEO_EXTS = ('.mp4', '.mkv', '.avi', '.mov', '.flv', '.wmv', '.webm', '.m4v', '.ts', '.mpeg', '.mpg', '.3gp', '.f4v', '.m2ts', '.mts')
BOOK_EXTS = ('.epub', '.txt', '.pdf', '.mobi', '.azw3')
COMIC_EXTS = ('.cbz', '.cbr', '.cbt', '.cb7', '.zip', '.rar', '.tar', '.7z')
MUSIC_EXTS = ('.mp3', '.flac', '.wav', '.ogg', '.m4a', '.aac', '.wma', '.opus', '.ape', '.aiff')
IMAGE_EXTS = ('.jpg', '.jpeg', '.png', '.gif', '.bmp', '.webp')

MAX_RESULTS_PER_TYPE = 20
SEARCH_TIMEOUT = 20.0  # 单类型搜索时限（秒）


def _get_user_allowed_paths(user_info):
    return FileManager._get_allowed_paths(user_info)


def _build_search(allowed):
    """构造 search_bases 与 idx->绝对基目录 映射（基目录不可达时跳过）"""
    bases = []
    lookup = {}
    for idx, base in enumerate(allowed):
        abs_base = os.path.abspath(base)
        if not os.path.isdir(abs_base):
            continue
        lookup[idx] = abs_base
        prefix = f'@{idx}/' if len(allowed) > 1 else ''
        bases.append((abs_base, prefix))
    return bases, lookup


def _split_index(path):
    """拆分 '@i/xxx' 前缀 -> (i, rel)；无前缀默认 (0, path)"""
    if path.startswith('@') and '/' in path:
        head, rel = path.split('/', 1)
        try:
            return int(head[1:]), rel
        except ValueError:
            pass
    return 0, path


def _root_of(lookup, idx):
    """结果所属基目录的展示名（basename）"""
    abs_base = lookup.get(idx) or next(iter(lookup.values()), '')
    return os.path.basename(abs_base.rstrip(os.sep)) or abs_base


def _scan_common(user_info, keyword, exts):
    """统一扫描骨架：注入扩展名白名单调用 tree_search，返回原始条目列表"""
    allowed = _get_user_allowed_paths(user_info)
    if not allowed:
        return [], {}
    bases, lookup = _build_search(allowed)
    if not bases:
        return [], lookup
    items = search_tree(bases, keyword, exts=exts, dirs=False,
                        timeout=SEARCH_TIMEOUT, max_results=MAX_RESULTS_PER_TYPE)
    return items, lookup


def _scan_videos(user_info, keyword):
    items, lookup = _scan_common(user_info, keyword, VIDEO_EXTS)
    results = []
    for it in items:
        idx, rel = _split_index(it['path'])
        base_name = os.path.splitext(it['name'])[0]
        thumb_filename = f'{base_name}.jpg'
        thumb_full = os.path.join('huanchun/thumbnails', thumb_filename)
        thumb_path = f'/api/video/thumbnail/{thumb_filename}' if os.path.exists(thumb_full) else '/static/default_video.jpg'
        results.append({
            'type': 'video',
            'name': it['name'],
            'path': it['path'],
            'thumbnail': thumb_path,
            'size': it.get('size', 0),
            'modified': it.get('modified', 0),
            'root': _root_of(lookup, idx)
        })
    return results


def _scan_books(user_info, keyword):
    items, lookup = _scan_common(user_info, keyword, BOOK_EXTS)
    results = []
    for it in items:
        idx, rel = _split_index(it['path'])
        has_cover = False
        ext = os.path.splitext(it['name'])[1].lower()
        if ext == '.epub':
            try:
                with zipfile.ZipFile(os.path.join(lookup[idx], rel)) as zf:
                    for n in zf.namelist():
                        if n.endswith('.opf'):
                            with zf.open(n) as opf_file:
                                content = opf_file.read().decode('utf-8', errors='ignore')
                            if 'cover' in content.lower():
                                has_cover = True
                            break
            except Exception:
                pass
        cover_url = f'/api/books/cover/{it["path"]}' if has_cover else '/static/default_book.jpg'
        results.append({
            'type': 'book',
            'name': it['name'],
            'path': it['path'],
            'cover': cover_url,
            'size': it.get('size', 0),
            'modified': it.get('modified', 0),
            'root': _root_of(lookup, idx),
            'has_cover': has_cover
        })
    return results


def _scan_comics(user_info, keyword):
    items, lookup = _scan_common(user_info, keyword, COMIC_EXTS)
    return [{
        'type': 'comic',
        'name': it['name'],
        'path': it['path'],
        'size': it.get('size', 0),
        'modified': it.get('modified', 0),
        'root': _root_of(lookup, _split_index(it['path'])[0])
    } for it in items]


def _scan_music(user_info, keyword):
    items, lookup = _scan_common(user_info, keyword, MUSIC_EXTS)
    return [{
        'type': 'music',
        'name': it['name'],
        'path': it['path'],
        'size': it.get('size', 0),
        'modified': it.get('modified', 0),
        'root': _root_of(lookup, _split_index(it['path'])[0])
    } for it in items]


def _scan_files(user_info, keyword):
    items, lookup = _scan_common(user_info, keyword, None)
    results = []
    for it in items:
        ext = os.path.splitext(it['name'])[1].lower()
        if ext in IMAGE_EXTS:
            file_type = 'image'
        elif ext in VIDEO_EXTS:
            file_type = 'video'
        elif ext in MUSIC_EXTS:
            file_type = 'audio'
        elif ext in BOOK_EXTS:
            file_type = 'book'
        elif ext in COMIC_EXTS:
            file_type = 'comic'
        else:
            file_type = 'file'
        results.append({
            'type': 'file',
            'name': it['name'],
            'path': it['path'],
            'file_type': file_type,
            'size': it.get('size', 0),
            'modified': it.get('modified', 0),
            'root': _root_of(lookup, _split_index(it['path'])[0])
        })
    return results


@search_bp.route('/search')
def unified_search():
    if 'username' not in session:
        return jsonify({'success': False, 'error': '未登录'}), 401

    keyword = request.args.get('q', '').strip()
    types_param = request.args.get('types', '')
    selected_types = [t.strip().lower() for t in types_param.split(',') if t.strip()] if types_param else []

    if not keyword:
        return jsonify({'success': False, 'error': '搜索关键词不能为空'}), 400

    um = current_app.config['USER_MANAGER']
    user = um.get_user_info(session['username'])

    search_funcs = {
        'video': _scan_videos,
        'book': _scan_books,
        'comic': _scan_comics,
        'music': _scan_music,
        'file': _scan_files
    }

    all_types = ['video', 'book', 'comic', 'music', 'file']
    target_types = selected_types if selected_types else all_types

    results = {}
    for t in all_types:
        if t in target_types:
            results[t] = search_funcs[t](user, keyword)
        else:
            results[t] = []

    return jsonify({
        'success': True,
        'results': results,
        'keyword': keyword,
        'types': target_types
    })