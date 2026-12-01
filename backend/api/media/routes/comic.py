"""漫画路由：归档浏览 + 书架管理 + 元数据管理。

定义唯一的 comic_bp Blueprint 实例（url_prefix 由注册时指定 '/api'）。
FR-8 合规：routes 层禁 subprocess/ffmpeg/sqlite3/open('w')（已下沉 services/scan_service.py）。
"""
import os
import io
import json
import time
import uuid
import base64
import urllib.parse

from flask import Blueprint, request, jsonify, send_file, current_app, session
from PIL import Image

from src.control.security.decorators import require_login

from src.core.file.tree_search import strip_base_prefix, search_tree
from backend.api.media.services.scan_service import (
    COMIC_EXTENSIONS,
    find_comic_entries,
    get_allowed_paths,
    resolve_prefixed_path,
    get_archive_files,
    get_comic_chapters,
    extract_image_data,
    create_thumbnail,
    get_comic_shelf_path,
    load_comic_shelf,
    save_comic_shelf,
    ensure_default_comic_categories,
    extract_comic_title,
    get_comic_metadata_path,
    normalize_comic_metadata,
    load_comic_metadata,
    save_comic_metadata,
    delete_comic_metadata,
)

# ===== 唯一 comic_bp 实例（url_prefix 由 web_main.py 注册时指定 '/api'）=====
comic_bp = Blueprint('comic', __name__)


@comic_bp.route('/comic/dirs')
def get_dirs():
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


# ===== 漫画目录白名单（只有白名单目录内的压缩文件才被视为漫画，避免误判）=====

def _map_abs_to_prefixed(user_info, abs_dir):
    """把白名单绝对目录映射为搜索前缀；不属于任何一个允许目录则返回 None。"""
    allowed = get_allowed_paths(user_info)
    ad = os.path.abspath(abs_dir).rstrip(os.sep)
    for i, b in enumerate(allowed):
        ab = os.path.abspath(b).rstrip(os.sep)
        if ad == ab or ad.startswith(ab + os.sep):
            return f'@{i}/' if len(allowed) > 1 else ''
    return None


def _abs_to_prefixed(user_info, abs_dir):
    """绝对路径 → '@i/相对' 网络标识（根目录为 '@i'）；不在允许目录内返回 None。

    网络层统一走该编码，绝对路径只在服务端内部使用，避免泄露磁盘目录结构。
    """
    allowed = get_allowed_paths(user_info)
    ad = os.path.abspath(abs_dir).rstrip(os.sep)
    for i, b in enumerate(allowed):
        ab = os.path.abspath(b).rstrip(os.sep)
        if ad == ab:
            return f'@{i}'
        if ad.startswith(ab + os.sep):
            # 相对段统一正斜杠，与 search_tree / resolve_prefixed_path 的标识一致
            rel = ad[len(ab) + 1:].replace(os.sep, '/')
            return f'@{i}/{rel}'
    return None


def _prefixed_to_abs(user_info, prefixed):
    """把网络标识还原为绝对路径（含 allowed 归属与路径穿越校验）；非法返回 None。

    支持两种形式：
      - '@i/相对'（多基目录）；           - '相对'（单基目录时 selectable 无前缀）。
    一律做 abspath 归一化后校验必须落在对应允许目录内，防 '../' 穿越。
    """
    allowed = get_allowed_paths(user_info)
    if not allowed:
        return None
    if prefixed.startswith('@'):
        parts = prefixed.split('/', 1)
        try:
            idx = int(parts[0][1:])
        except ValueError:
            return None
        if not (0 <= idx < len(allowed)):
            return None
        base, rel = allowed[idx], (parts[1] if len(parts) > 1 else '')
    else:
        # 无 '@' 前缀：单基目录场景下的相对路径（根目录为 ''）
        base, rel = allowed[0], prefixed
    root = os.path.abspath(base).rstrip(os.sep)
    target = os.path.abspath(os.path.join(root, rel))
    if target == root or target.startswith(root + os.sep):
        return target
    return None


def _load_comic_dirs(username):
    return load_comic_shelf(username).get('comic_dirs') or []


def _save_comic_dirs(username, dirs):
    shelf = load_comic_shelf(username)
    ensure_default_comic_categories(shelf)
    shelf['comic_dirs'] = dirs
    save_comic_shelf(username, shelf)


@comic_bp.route('/comic/dirs/selectable')
def selectable_dirs():
    """返回可勾选的漫画目录树（允许目录根 + 任意子目录，平铺带 @idx 前缀）。"""
    if 'username' not in session:
        return jsonify({'error': '未登录'}), 401
    um = current_app.config['USER_MANAGER']
    user = um.get_user_info(session['username'])
    if not user:
        return jsonify({'error': '用户不存在'}), 401
    allowed = get_allowed_paths(user)
    if not allowed:
        return jsonify({'dirs': []})

    result = []
    for i, base in enumerate(allowed):
        if not os.path.isdir(base):
            continue
        prefix = f'@{i}/' if len(allowed) > 1 else ''
        pref_root = f'@{i}' if prefix else ''
        result.append({
            'path': pref_root,
            'name': os.path.basename(base.rstrip(os.sep)) or base,
        })
        # 子目录收集统一委托 tree_search（只收目录条目）；网络层不暴露绝对路径
        try:
            items = search_tree([(base, prefix)], '', dirs=True, exts=None,
                                timeout=20.0, max_results=5000)
        except Exception:
            items = []
        for it in items:
            full = resolve_prefixed_path(user, it['path'])
            if full and os.path.isdir(full):
                result.append({'path': it['path'], 'name': it['name']})
    return jsonify({'dirs': result})


@comic_bp.route('/comic/whitelist')
def get_comic_whitelist():
    if 'username' not in session:
        return jsonify({'error': '未登录'}), 401
    um = current_app.config['USER_MANAGER']
    user = um.get_user_info(session['username'])
    dirs = _load_comic_dirs(session['username'])
    result = []
    for d in dirs:
        pref = _abs_to_prefixed(user, d)  # 网络层只返回 '@i/' 标识，不暴露绝对路径
        result.append({
            'path': pref or '',
            'name': os.path.basename(os.path.normpath(d)) if pref else None,
            'valid': pref is not None,
        })
    return jsonify({'success': True, 'dirs': result, 'configured': bool(dirs)})


@comic_bp.route('/comic/whitelist', methods=['POST'])
@require_login
def save_comic_whitelist():
    data = request.get_json(silent=True) or {}
    req = data.get('dirs') or []
    um = current_app.config['USER_MANAGER']
    user = um.get_user_info(session['username'])
    valid = []
    for p in req:
        if not isinstance(p, str):
            continue
        # 客户端只传 '@i/' 网络标识，服务端还原并校验；绝对路径不经过网络
        abs_dir = _prefixed_to_abs(user, p.strip())
        if abs_dir and os.path.isdir(abs_dir):
            valid.append(abs_dir.rstrip(os.sep))
    seen = set()
    cleaned = [v for v in valid if not (v in seen or seen.add(v))]
    _save_comic_dirs(session['username'], cleaned)
    return jsonify({'success': True, 'dirs': len(cleaned)})


@comic_bp.route('/comic/list')
def list_comics():
    if 'username' not in session:
        return jsonify({'error': '未登录'}), 401
    um = current_app.config['USER_MANAGER']
    user = um.get_user_info(session['username'])
    if not user:
        return jsonify({'error': '用户不存在'}), 401

    allowed = get_allowed_paths(user)
    if not allowed:
        return jsonify({'comics': [], 'count': 0})

    search = request.args.get('search', '').strip().lower()
    sort_by = request.args.get('sort', 'name:asc')
    dir_filter = request.args.get('dir', '')

    # 漫画目录白名单：配置了 comic_dirs 后只扫描白名单目录，未配置则维持现状（全部允许目录）
    whitelist = [w for w in _load_comic_dirs(session['username']) if os.path.isdir(w)]
    scan_targets = []
    if not whitelist:
        for i, base_dir in enumerate(allowed):
            if os.path.isdir(base_dir):
                scan_targets.append((base_dir, f'@{i}/' if len(allowed) > 1 else ''))
    else:
        for w in whitelist:
            pref = _map_abs_to_prefixed(user, w)
            if pref is not None:
                scan_targets.append((w, pref))

    comics = []
    for base_dir, prefix in scan_targets:
        if dir_filter and not dir_filter.startswith(prefix.rstrip('/')):
            continue

        # 遍历委托 scan_service.find_comic_entries：归档文件 + 漫画目录
        # （漫画名/章节名/图片 这种纯文件夹结构）都算一部漫画；关键词同样做名字剪枝，
        # 未命中的不再解析 page_count/cover
        items = find_comic_entries(base_dir, prefix, search, timeout=60.0, max_results=10 ** 9)
        for it in items:
            path = it['path']
            inner = strip_base_prefix(path)
            full = os.path.join(base_dir, inner.replace('/', os.sep))
            try:
                page_count = len(get_archive_files(full))
            except Exception:
                page_count = 0
            try:
                cover_data = create_thumbnail(extract_image_data(full, 0)[0])
            except Exception:
                cover_data = None
            comics.append({
                'name': it['name'],
                'path': path,
                'size': it.get('size', 0),
                'modified': it.get('modified', 0),
                'page_count': page_count,
                'cover': base64.b64encode(cover_data).decode() if cover_data else None
            })

    if search:
        comics = [c for c in comics if search in c['name'].lower()]

    key, order = sort_by.split(':')
    reverse = order == 'desc'
    if key == 'name':
        comics.sort(key=lambda x: x['name'].lower(), reverse=reverse)
    elif key == 'size':
        comics.sort(key=lambda x: x['size'], reverse=reverse)
    else:
        comics.sort(key=lambda x: x['modified'], reverse=reverse)

    return jsonify({'comics': comics[:200], 'count': len(comics)})


@comic_bp.route('/comic/info/<path:comic_path>')
def get_info(comic_path):
    if 'username' not in session:
        return jsonify({'error': '未登录'}), 401
    um = current_app.config['USER_MANAGER']
    user = um.get_user_info(session['username'])
    full = resolve_prefixed_path(user, comic_path)
    if not full or not os.path.exists(full):
        return jsonify({'error': '文件不存在'}), 404

    files = get_archive_files(full)
    base = os.path.basename(full)
    # 目录型漫画没有扩展名可去；只有归档文件才去扩展名
    title = os.path.splitext(base)[0] if os.path.isfile(full) else base
    chapters = get_comic_chapters(files, title)
    try:
        size = os.path.getsize(full)
    except OSError:
        size = 0
    return jsonify({
        'name': base,
        'path': comic_path,
        'page_count': len(files),
        'size': size,
        'chapters': chapters,
        # flat = 完全扁平（一页都没落在子目录里）⇒ 前端直接铺全部缩略图；
        # 只要有子目录就按章折叠，哪怕只切出一章（例如整本只有一个「第01话/」）
        'flat': len(chapters) == 1 and not chapters[0]['dir']
    })


@comic_bp.route('/comic/pages/<path:comic_path>')
def get_pages_info(comic_path):
    """返回所有页面信息用于虚拟列表"""
    if 'username' not in session:
        return jsonify({'error': '未登录'}), 401
    um = current_app.config['USER_MANAGER']
    user = um.get_user_info(session['username'])
    full = resolve_prefixed_path(user, comic_path)
    if not full or not os.path.exists(full):
        return jsonify({'error': '文件不存在'}), 404

    files = get_archive_files(full)
    return jsonify({
        'pages': [{'index': i, 'name': f} for i, f in enumerate(files)],
        'total': len(files)
    })


@comic_bp.route('/comic/page/<path:comic_path>')
def get_page(comic_path):
    """流式读取单张图片"""
    if 'username' not in session:
        return jsonify({'error': '未登录'}), 401

    um = current_app.config['USER_MANAGER']
    user = um.get_user_info(session['username'])
    full = resolve_prefixed_path(user, comic_path)
    if not full or not os.path.exists(full):
        return jsonify({'error': '文件不存在'}), 404

    page = int(request.args.get('page', 0))
    size = request.args.get('size', '')

    data, mime = extract_image_data(full, page)
    if not data:
        return jsonify({'error': '无法读取图片'}), 500

    if size == 'thumb':
        thumb = create_thumbnail(data, (100, 150))
        if thumb:
            return send_file(io.BytesIO(thumb), mimetype='image/jpeg')

    return send_file(io.BytesIO(data), mimetype=mime)


@comic_bp.route('/comic/thumbnails/<path:comic_path>')
def get_thumbnails(comic_path):
    """批量获取缩略图，支持分页"""
    if 'username' not in session:
        return jsonify({'error': '未登录'}), 401

    um = current_app.config['USER_MANAGER']
    user = um.get_user_info(session['username'])
    full = resolve_prefixed_path(user, comic_path)
    if not full or not os.path.exists(full):
        return jsonify({'error': '文件不存在'}), 404

    files = get_archive_files(full)
    total = len(files)

    offset = int(request.args.get('offset', 0))
    limit = int(request.args.get('limit', 100))
    limit = min(limit, 200)

    end = min(offset + limit, total)
    thumbs = []
    for i in range(offset, end):
        data, _ = extract_image_data(full, i)
        if data:
            thumb = create_thumbnail(data, (80, 120))
            thumbs.append({
                'index': i,
                'thumb': base64.b64encode(thumb).decode() if thumb else None
            })

    return jsonify({
        'thumbnails': thumbs,
        'total': total,
        'offset': offset,
        'limit': limit,
        'has_more': end < total
    })


@comic_bp.route('/comic/range/<path:comic_path>')
def get_page_range(comic_path):
    """批量获取多张图片用于预加载"""
    if 'username' not in session:
        return jsonify({'error': '未登录'}), 401

    um = current_app.config['USER_MANAGER']
    user = um.get_user_info(session['username'])
    full = resolve_prefixed_path(user, comic_path)
    if not full or not os.path.exists(full):
        return jsonify({'error': '文件不存在'}), 404

    start = int(request.args.get('start', 0))
    count = int(request.args.get('count', 5))

    files = get_archive_files(full)
    result = []

    for i in range(start, min(start + count, len(files))):
        data, mime = extract_image_data(full, i)
        if data:
            result.append({
                'index': i,
                'data': base64.b64encode(data).decode(),
                'mime': mime
            })

    return jsonify({'pages': result})


@comic_bp.route('/comic/preload/<path:comic_path>')
def preload_pages(comic_path):
    """预加载指定范围的图片，返回数据URL"""
    if 'username' not in session:
        return jsonify({'error': '未登录'}), 401

    um = current_app.config['USER_MANAGER']
    user = um.get_user_info(session['username'])
    full = resolve_prefixed_path(user, comic_path)
    if not full or not os.path.exists(full):
        return jsonify({'error': '文件不存在'}), 404

    indices = request.args.get('indices', '')
    if not indices:
        return jsonify({'pages': []})

    try:
        idx_list = [int(x) for x in indices.split(',')]
    except Exception:
        return jsonify({'pages': []})

    result = []
    for idx in idx_list[:20]:
        data, mime = extract_image_data(full, idx)
        if data:
            result.append({
                'index': idx,
                'url': f'data:{mime};base64,{base64.b64encode(data).decode()}'
            })

    return jsonify({'pages': result})


# ---------- 漫画书架管理 API ----------

@comic_bp.route('/comic/shelf/category', methods=['POST'])
def create_comic_category():
    if 'username' not in session:
        return jsonify({'error': '未登录'}), 401

    data = request.get_json(silent=True) or {}
    name = data.get('name')

    if not name:
        return jsonify({'error': '缺少分类名称'}), 400

    username = session['username']
    shelf_data = load_comic_shelf(username)
    ensure_default_comic_categories(shelf_data)

    categories = shelf_data['categories']
    for cat in categories:
        if cat['name'] == name:
            return jsonify({'error': '分类名称已存在'}), 400

    new_category = {
        'id': str(uuid.uuid4()),
        'name': name,
        'comics': []
    }
    categories.append(new_category)

    if save_comic_shelf(username, shelf_data):
        return jsonify({'success': True, 'id': new_category['id']})
    return jsonify({'error': '保存失败'}), 500


@comic_bp.route('/comic/shelf', methods=['GET'])
def get_comic_shelf():
    if 'username' not in session:
        return jsonify({'error': '未登录'}), 401

    username = session['username']
    shelf_data = load_comic_shelf(username)
    ensure_default_comic_categories(shelf_data)
    save_comic_shelf(username, shelf_data)

    categories = []
    for cat in shelf_data['categories']:
        categories.append({
            'id': cat['id'],
            'name': cat['name'],
            'book_count': len(cat.get('comics', [])),
            'comics': cat.get('comics', [])
        })

    return jsonify({
        'success': True,
        'categories': categories
    })


@comic_bp.route('/comic/shelf/add', methods=['POST'])
def add_comic_to_shelf():
    if 'username' not in session:
        return jsonify({'error': '未登录'}), 401

    data = request.get_json(silent=True) or {}
    path = data.get('path')
    category_id = data.get('category_id')
    status = data.get('status')

    if not path or not category_id:
        return jsonify({'error': '缺少漫画路径或分类ID'}), 400

    path = request.args.get('path', path)
    if '%' in path:
        path = urllib.parse.unquote(path)

    username = session['username']
    shelf_data = load_comic_shelf(username)
    ensure_default_comic_categories(shelf_data)

    category = None
    for cat in shelf_data['categories']:
        if cat['id'] == category_id:
            category = cat
            break

    if not category:
        return jsonify({'error': '分类不存在'}), 404

    comics = category.setdefault('comics', [])
    for comic in comics:
        if comic['path'] == path:
            if status is not None:
                comic['status'] = status
            if save_comic_shelf(username, shelf_data):
                return jsonify({'success': True})
            return jsonify({'error': '保存失败'}), 500

    title = extract_comic_title(path)

    comics.append({
        'path': path,
        'title': title,
        'status': status or '未读',
        'added_at': time.strftime('%Y-%m-%d %H:%M:%S')
    })

    if save_comic_shelf(username, shelf_data):
        return jsonify({'success': True})
    return jsonify({'error': '保存失败'}), 500


@comic_bp.route('/comic/shelf/remove', methods=['DELETE'])
def remove_comic_from_shelf():
    if 'username' not in session:
        return jsonify({'error': '未登录'}), 401

    data = request.get_json(silent=True) or {}
    path = data.get('path')
    category_id = data.get('category_id')

    if not path:
        return jsonify({'error': '缺少漫画路径'}), 400

    if '%' in path:
        path = urllib.parse.unquote(path)

    username = session['username']
    shelf_data = load_comic_shelf(username)
    ensure_default_comic_categories(shelf_data)

    removed = False

    if category_id:
        for cat in shelf_data['categories']:
            if cat['id'] == category_id:
                comics = cat.get('comics', [])
                for i, comic in enumerate(comics):
                    if comic['path'] == path:
                        del comics[i]
                        removed = True
                        break
                break
    else:
        for cat in shelf_data['categories']:
            comics = cat.get('comics', [])
            for i, comic in enumerate(comics):
                if comic['path'] == path:
                    del comics[i]
                    removed = True
                    break

    if removed:
        save_comic_shelf(username, shelf_data)

    return jsonify({'success': True})


@comic_bp.route('/comic/shelf/status', methods=['POST'])
def update_comic_status():
    if 'username' not in session:
        return jsonify({'error': '未登录'}), 401

    data = request.get_json(silent=True) or {}
    path = data.get('path')
    status = data.get('status')

    if not path or not status:
        return jsonify({'error': '缺少漫画路径或状态'}), 400

    if '%' in path:
        path = urllib.parse.unquote(path)

    username = session['username']
    shelf_data = load_comic_shelf(username)
    ensure_default_comic_categories(shelf_data)

    found = False
    for cat in shelf_data['categories']:
        comics = cat.get('comics', [])
        for comic in comics:
            if comic['path'] == path:
                comic['status'] = status
                found = True
                break
        if found:
            break

    if not found:
        return jsonify({'error': '漫画不在书架中'}), 404

    if save_comic_shelf(username, shelf_data):
        return jsonify({'success': True})
    return jsonify({'error': '保存失败'}), 500


# ---------- 漫画元数据管理 API ----------

@comic_bp.route('/comic/metadata', methods=['POST'])
@require_login
def save_comic_metadata_route():
    data = request.get_json(silent=True) or {}
    path = data.get('path')
    if not path:
        return jsonify({'error': '缺少漫画路径'}), 400

    path = urllib.parse.unquote(path)

    metadata = {
        'path': path,
        'title': data.get('title'),
        'author': data.get('author'),
        'publisher': data.get('publisher'),
        'year': data.get('year'),
        'description': data.get('description'),
        'tags': data.get('tags')
    }

    if save_comic_metadata(path, metadata):
        return jsonify({'success': True})
    return jsonify({'error': '保存失败'}), 500


@comic_bp.route('/comic/metadata', methods=['GET'])
@require_login
def get_comic_metadata_route():
    path = request.args.get('path')
    if not path:
        return jsonify({'error': '缺少漫画路径'}), 400

    path = urllib.parse.unquote(path)
    metadata = load_comic_metadata(path)

    if metadata:
        return jsonify({'success': True, 'metadata': metadata})
    return jsonify({'success': True, 'metadata': normalize_comic_metadata({'path': path})})


@comic_bp.route('/comic/metadata', methods=['DELETE'])
@require_login
def delete_comic_metadata_route():
    path = request.args.get('path')
    if not path:
        return jsonify({'error': '缺少漫画路径'}), 400

    path = urllib.parse.unquote(path)

    if delete_comic_metadata(path):
        return jsonify({'success': True})
    return jsonify({'error': '删除失败'}), 500


__all__ = ['comic_bp']
