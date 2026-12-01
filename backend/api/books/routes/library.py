"""书籍库管理路由：列表/封面/资源/容器/章节/阅读进度/书架。

定义唯一的 books_bp Blueprint 实例（url_prefix='/api/books' 由 web_main 注册）。
FR-8 合规：routes 层禁 subprocess/sqlite3/open('w')。
- sqlite3 操作下沉 meta_service（get_books_meta_map / reading_progress 等）
- open('w') 操作下沉 book_service（_save_book_shelf）
- 跨文件依赖（原 from api_grop.book_meta_api import ...）改为从 services 导入
"""
import os
import re
import io
import json
import time
import uuid
import hashlib
import zipfile
import traceback
import logging
import threading
from urllib.parse import quote, unquote


def _strip_text_len(html_text):
    """粗略剥离 HTML 标签后统计纯文本字符数，用于估算章节/全书篇幅（阅读进度用）。"""
    s = re.sub(r'<script[\s\S]*?</script>', ' ', html_text, flags=re.I)
    s = re.sub(r'<style[\s\S]*?</style>', ' ', html_text, flags=re.I)
    s = re.sub(r'<[^>]+>', ' ', s)
    return len(s.strip())


from flask import Blueprint, request, session, jsonify, send_file, send_from_directory, current_app

logger = logging.getLogger(__name__)

from src.control.security.decorators import require_login
from src.control.security.csrf import validate_csrf
from src.core.file.tree_search import search_tree

from backend.api.books.services.book_service import (
    BOOK_EXTS, MAX_CACHE_SIZE, CACHE_EXPIRE_SECONDS,
    EXTRACT_CACHE, EXTRACT_CACHE_ACCESS_TIME,
    DEFAULT_CATEGORIES,
    _get_all_bases, _resolve_filepath, _cleanup_expired_cache,
    get_extracted_path, read_text_with_encoding,
    _get_book_shelf_path, _load_book_shelf, _save_book_shelf,
    _ensure_default_categories, _extract_book_title,
)
from backend.api.books.services.meta_service import (
    get_books_meta_map, _safe_base_name, _get_user_metadata_dir,
    list_library_books, _do_scan_books, get_books_count, list_book_genres,
    upsert_reading_progress, get_reading_progress,
    get_reading_progress_list, delete_reading_progress,
    get_book_id_by_path, delete_book_from_db, _remove_meta_dir,
)
from src.core.file.file_manager import FileManager

# ===== 唯一 books_bp 实例 =====
books_bp = Blueprint('books', __name__)


# ---------- 书籍列表（基于 books SQLite 索引 + 服务端分页） ----------
def _trigger_library_scan(username, user):
    """索引为空时，后台触发一次全量扫描以建立索引（不阻塞当前请求）。"""
    bases = _get_all_bases(user)
    scan_dirs = [(f'@{i}/', base) for i, base in enumerate(bases)]
    if not scan_dirs:
        return
    t = threading.Thread(
        target=_do_scan_books, args=(username, scan_dirs, '全部目录', True), daemon=True
    )
    t.start()


@books_bp.route('/list')
def book_list():
    if 'username' not in session:
        return jsonify({'error': '未登录'}), 401
    username = session['username']
    um = current_app.config['USER_MANAGER']
    user = um.get_user_info(username)
    bases = _get_all_bases(user)
    if not bases:
        return jsonify({'items': [], 'total': 0, 'page': 1, 'size': 50,
                        'pages': 0, 'scanning': False})

    # 分页 / 过滤 / 排序参数
    page = max(1, request.args.get('page', 1, type=int))
    size = max(1, min(200, request.args.get('size', 50, type=int)))
    keyword = (request.args.get('keyword') or '').strip()
    fmt = (request.args.get('format') or '').strip().lower()
    status = (request.args.get('status') or 'all').strip().lower()
    genre = (request.args.get('genre') or '').strip()
    sort = (request.args.get('sort') or 'index').strip().lower()
    order = (request.args.get('order') or 'asc').strip().lower()

    # 索引为空：后台触发扫描，返回 scanning 态（前端轮询 /api/book_meta/scan/progress）
    from backend.core.base.storage import unified_inventory as ui
    book_count = ui.count_unified(username, domain='book')
    if book_count == 0:
        _trigger_library_scan(username, user)
        return jsonify({'items': [], 'total': 0, 'page': page, 'size': size,
                        'pages': 0, 'scanning': True})

    filters = {'keyword': keyword, 'format': fmt, 'status': status, 'genre': genre}
    
    # 使用统一库存适配器
    from backend.api.books.services.meta_service import list_library_books_unified
    items, total, pages = list_library_books_unified(username, filters, sort, order, page, size)
    return jsonify({
        'items': items,
        'total': total,
        'page': page,
        'size': size,
        'pages': pages,
        'scanning': False,
    })


@books_bp.route('/genres')
def book_genres():
    """返回书籍索引中的全部题材标签（含「未分类」），供书库「类型」下拉筛选。"""
    if 'username' not in session:
        return jsonify({'error': '未登录'}), 401
    username = session['username']
    # 使用统一库存适配器
    from backend.api.books.services.meta_service import list_book_genres_unified
    return jsonify({'genres': list_book_genres_unified(username)})


@books_bp.route('/source_check', methods=['GET'])
@require_login
def book_source_check():
    """检查单本书的物理文件是否存在（供前端点击时决定是否提示清理元数据）。

    exists=null 表示无法判定（配置的存储根离线），调用方必须放弃清理。
    """
    username = session['username']
    um = current_app.config['USER_MANAGER']
    user = um.get_user_info(username)
    rel_path = unquote(request.args.get('path') or '').strip()
    if not rel_path:
        return jsonify({'success': False, 'error': '缺少书籍路径'}), 400
    if not FileManager.root_accessible(user, rel_path):
        return jsonify({'success': True, 'exists': None, 'root_ok': False})
    return jsonify({
        'success': True,
        'exists': bool(_resolve_filepath(user, rel_path)),
        'root_ok': True,
    })


@books_bp.route('/purge_missing', methods=['POST'])
@require_login
def book_purge_missing():
    """用户确认后清理「物理文件已缺失」书籍的元数据（不删磁盘文件）。

    清理范围：books 索引行 + Bookmetadata 元数据目录 + 阅读进度 + 书架条目。
    服务端二次校验：存储根可访问且文件确实不存在时才执行，防止误删。
    """
    username = session['username']
    um = current_app.config['USER_MANAGER']
    user = um.get_user_info(username)
    data = request.get_json(silent=True) or {}
    rel_path = unquote((data.get('path') or '')).strip()
    if not rel_path:
        return jsonify({'success': False, 'error': '缺少书籍路径'}), 400
    if not FileManager.root_accessible(user, rel_path):
        return jsonify({'success': False, 'error': '存储目录当前不可访问，已取消清理'}), 409
    if _resolve_filepath(user, rel_path):
        return jsonify({'success': False, 'error': '文件仍存在，已取消清理'}), 409

    bid = get_book_id_by_path(username, rel_path)
    if bid is not None:
        delete_book_from_db(username, bid)
    try:
        _remove_meta_dir(username, rel_path)
    except Exception as e:
        logger.warning('清理书籍元数据目录失败 %s: %s', rel_path, e)
    try:
        delete_reading_progress(username, rel_path)
    except Exception as e:
        logger.warning('清理书籍阅读进度失败 %s: %s', rel_path, e)
    try:
        shelf_data = _load_book_shelf(username)
        _ensure_default_categories(shelf_data)
        removed = False
        for cat in shelf_data.get('categories', []):
            books = cat.get('books', [])
            for i, b in enumerate(books):
                if b.get('path') == rel_path:
                    del books[i]
                    removed = True
                    break
        if removed:
            _save_book_shelf(username, shelf_data)
    except Exception as e:
        logger.warning('从书架移除失败 %s: %s', rel_path, e)

    logger.info('[书籍清理] 用户=%s 路径=%s 文件缺失，已删除元数据', username, rel_path)
    return jsonify({'success': True, 'message': '已清理该书籍的元数据'})


# ---------- 元数据封面 ----------
@books_bp.route('/meta_cover/<path:filepath>')
def book_meta_cover(filepath):
    """返回书籍元数据封面（从 Bookmetadata 目录）"""
    if 'username' not in session:
        return '未登录', 401
    username = session['username']
    safe_base = _safe_base_name(filepath)
    meta_dir = _get_user_metadata_dir(username)
    cover_path = os.path.join(meta_dir, safe_base, f'{safe_base}_cover.jpg')
    if not os.path.isfile(cover_path):
        return 'Not found', 404
    return send_from_directory(os.path.dirname(cover_path), os.path.basename(cover_path))


# ---------- 封面提取 ----------
@books_bp.route('/cover/<path:filepath>')
def book_cover(filepath):
    if 'username' not in session:
        return '未登录', 401
    um = current_app.config['USER_MANAGER']
    user = um.get_user_info(session['username'])
    full_path = _resolve_filepath(user, filepath)
    if not full_path:
        return '文件不存在', 404

    try:
        with zipfile.ZipFile(full_path) as zf:
            opf_file = None
            for name in zf.namelist():
                if name.endswith('.opf'):
                    opf_file = name
                    break
            if not opf_file:
                raise Exception('无 OPF')
            with zf.open(opf_file) as f:
                content = f.read().decode('utf-8', errors='ignore')

            cover_id = None
            match = re.search(r'<meta\s+name="cover"\s+content="([^"]+)"', content)
            if match:
                cover_id = match.group(1)
            if not cover_id:
                match = re.search(r'properties="cover-image"\s+id="([^"]+)"', content)
                if match:
                    cover_id = match.group(1)
            if not cover_id:
                raise Exception('无封面 ID')

            href = None
            pattern = rf'id="{cover_id}"\s+[^>]*href="([^"]+)"'
            match = re.search(pattern, content)
            if match:
                href = match.group(1)
            if not href:
                raise Exception('找不到封面图片路径')

            opf_dir = os.path.dirname(opf_file)
            img_path = os.path.normpath(os.path.join(opf_dir, href)).replace('\\', '/')
            with zf.open(img_path) as imgf:
                img_data = imgf.read()

            ext = os.path.splitext(img_path)[1].lower()
            mime = 'image/jpeg' if ext in ['.jpg','.jpeg'] else 'image/png' if ext == '.png' else 'image/gif' if ext == '.gif' else 'image/jpeg'
            return send_file(io.BytesIO(img_data), mimetype=mime)
    except Exception:
        return send_file('web/static/default_book.jpg')


# ---------- 资源代理（修复版） ----------
@books_bp.route('/resource/<path:filepath>')
def book_resource(filepath):
    if 'username' not in session:
        return '未登录', 401
    um = current_app.config['USER_MANAGER']
    user = um.get_user_info(session['username'])

    # 使用双下划线 __ 作为分隔符：书籍路径__内部资源路径
    parts = filepath.split('__', 1)
    if len(parts) != 2:
        return '路径格式错误', 400
    outer_rel = unquote(parts[0])
    inner_path = unquote(parts[1])

    full_path = _resolve_filepath(user, outer_rel)
    if not full_path:
        return '文件不存在', 404

    extract_dir = get_extracted_path(full_path)
    if not extract_dir:
        return '解压失败', 500

    target = os.path.normpath(os.path.join(extract_dir, inner_path.replace('/', os.sep)))
    # 防穿越：inner_path 含 .. 或为绝对路径时 normpath 后必然逃逸 extract_dir
    extract_root = os.path.normpath(extract_dir)
    if not target.startswith(extract_root + os.sep):
        return '非法路径', 400
    if not os.path.exists(target):
        # 大小写不敏感兜底查找（遍历统一委托 tree_search）
        for it in search_tree([(extract_dir, '')], '', timeout=30.0, max_results=10 ** 9):
            if it['path'].lower() == inner_path.lower():
                target = os.path.join(extract_dir, it['path'].replace('/', os.sep))
                break
        if not os.path.exists(target):
            return '资源不存在', 404

    ext = os.path.splitext(target)[1].lower()
    mime_map = {
        '.css': 'text/css', '.jpg': 'image/jpeg', '.jpeg': 'image/jpeg',
        '.png': 'image/png', '.gif': 'image/gif', '.svg': 'image/svg+xml',
        '.webp': 'image/webp', '.ttf': 'font/ttf', '.woff': 'font/woff',
        '.woff2': 'font/woff2', '.otf': 'font/otf'
    }
    mime = mime_map.get(ext, 'application/octet-stream')
    return send_file(target, mimetype=mime)


# ---------- 容器（目录） ----------
@books_bp.route('/container/<path:filepath>')
def book_container(filepath):
    if 'username' not in session:
        return jsonify({'error': '未登录'}), 401
    um = current_app.config['USER_MANAGER']
    user = um.get_user_info(session['username'])
    full_path = _resolve_filepath(user, filepath)
    if not full_path:
        return jsonify({'error': '文件不存在'}), 404

    ext = os.path.splitext(filepath)[1].lower()
    encoding = request.args.get('encoding', '').strip()
    if ext == '.txt':
        return get_txt_container(full_path, encoding)
    else:
        return get_epub_container(full_path)


def get_epub_container(full_path):
    try:
        extract_dir = get_extracted_path(full_path)
        if not extract_dir:
            return jsonify({'error': '解压失败'}), 500

        with zipfile.ZipFile(full_path, 'r') as zf:
            opf_name = None
            for name in zf.namelist():
                if name.endswith('.opf'):
                    opf_name = name
                    break
            if not opf_name:
                return fallback_epub_container(full_path, extract_dir)

            with zf.open(opf_name) as f:
                opf_content = f.read().decode('utf-8', errors='ignore')

        manifest = {}
        for m in re.finditer(r'<item\s+[^>]*id="([^"]+)"[^>]*href="([^"]+)"[^>]*media-type="([^"]+)"', opf_content):
            mid, href, mtype = m.group(1), m.group(2), m.group(3)
            if 'html' in mtype or 'xhtml' in mtype or 'xml' in mtype or os.path.splitext(href)[1] in ['.htm','.html','.xhtml','.xml']:
                manifest[mid] = {'href': href, 'type': mtype}

        spine_ids = []
        for m in re.finditer(r'<itemref\s+[^>]*?idref="([^"]+)"', opf_content):
            idref = m.group(1)
            if idref in manifest:
                spine_ids.append(idref)

        if not spine_ids:
            spine_ids = list(manifest.keys())

        if not spine_ids:
            return fallback_epub_container(full_path, extract_dir)

        opf_dir = os.path.dirname(opf_name).replace('\\', '/')
        if opf_dir:
            opf_dir += '/'

        nav_points = []
        try:
            ncx_name = None
            with zipfile.ZipFile(full_path, 'r') as zf:
                for name in zf.namelist():
                    if name.endswith('.ncx'):
                        ncx_name = name
                        break
            if ncx_name:
                with zipfile.ZipFile(full_path, 'r') as zf:
                    with zf.open(ncx_name) as f:
                        ncx_content = f.read().decode('utf-8', errors='ignore')

                nav_map = re.search(r'<navMap>(.*?)</navMap>', ncx_content, re.DOTALL)
                if nav_map:
                    def parse_nav_points(text, level=0):
                        points = []
                        for m in re.finditer(r'<navPoint\s+[^>]*>(.*?)</navPoint>', text, re.DOTALL):
                            inner = m.group(1)
                            label_match = re.search(r'<text>(.*?)</text>', inner)
                            content_match = re.search(r'content\s+src="([^"]+)"', inner)
                            if label_match and content_match:
                                href = content_match.group(1).split('#')[0]
                                spine_idx = None
                                for idx, sid in enumerate(spine_ids):
                                    if sid in manifest and manifest[sid]['href'] == href:
                                        spine_idx = idx
                                        break
                                    elif sid in manifest and os.path.basename(manifest[sid]['href']) == os.path.basename(href):
                                        spine_idx = idx
                                        break
                                if spine_idx is not None:
                                    sub_points = parse_nav_points(inner, level+1)
                                    points.append({
                                        'label': label_match.group(1),
                                        'href': href,
                                        'level': level,
                                        'children': sub_points,
                                        'index': spine_idx
                                    })
                        return points
                    nav_points = parse_nav_points(nav_map.group(1))
        except Exception:
            logger.warning("解析NCX导航点失败")

        if not nav_points:
            for idx, sid in enumerate(spine_ids):
                if sid in manifest:
                    href = manifest[sid]['href']
                    title = os.path.splitext(os.path.basename(href))[0]
                    nav_points.append({
                        'label': title,
                        'href': href,
                        'level': 1,
                        'children': [],
                        'index': idx
                    })

        # 计算每章纯文本长度（用于阅读进度：当前片段占全文百分比）
        # 按 spine index 去重，避免目录子条目指向同一章节导致重复计数
        _seen_idx = set()
        _total_len = 0
        _MAX_LEN_CHAPTERS = 600  # 超过则跳过精确长度计算，避免容器加载过慢

        def _assign_lengths(nodes):
            nonlocal _total_len
            for n in nodes:
                idx = n.get('index')
                if idx is not None and idx not in _seen_idx:
                    _seen_idx.add(idx)
                    n['length'] = 0
                    if len(_seen_idx) <= _MAX_LEN_CHAPTERS:
                        href = n.get('href')
                        if href and extract_dir:
                            try:
                                fpath = os.path.normpath(
                                    os.path.join(extract_dir, opf_dir.replace('/', os.sep), href.replace('/', os.sep)))
                                if os.path.exists(fpath):
                                    c = read_text_with_encoding(fpath)
                                    if c:
                                        n['length'] = _strip_text_len(c)
                            except Exception:
                                n['length'] = 0
                    _total_len += n['length']
                if n.get('children'):
                    _assign_lengths(n['children'])

        _assign_lengths(nav_points)

        return jsonify({
            'nav': nav_points,
            'opf_dir': opf_dir,
            'base_path': full_path,
            'type': 'epub',
            'totalLength': _total_len
        })
    except Exception as e:
        return jsonify({'error': str(e), 'traceback': traceback.format_exc()}), 500


def fallback_epub_container(full_path, extract_dir):
    exts = ('.html', '.htm', '.xhtml', '.xml')
    chapters = []
    # 遍历统一委托 tree_search（exts 白名单，按路径排序保证确定顺序）
    items = search_tree([(extract_dir, '')], '', exts=exts, dirs=False,
                        timeout=30.0, max_results=10 ** 9)
    for it in sorted(items, key=lambda x: x['path']):
        full = os.path.join(extract_dir, it['path'].replace('/', os.sep))
        rel = it['path']
        f = it['name']
        title = os.path.splitext(f)[0]
        try:
            text = read_text_with_encoding(full)
            if text:
                tmatch = re.search(r'<title>(.*?)</title>', text, re.IGNORECASE)
                if tmatch:
                    title = tmatch.group(1)
        except Exception:
            logger.warning("回退解析章节标题失败")
        chapters.append({
            'label': title,
            'href': rel,
            'level': 1,
            'children': [],
            'index': len(chapters)
        })
    if not chapters:
        return jsonify({'error': '未找到任何章节'}), 500

    return jsonify({
        'nav': chapters,
        'opf_dir': '',
        'base_path': full_path,
        'type': 'epub'
    })


def get_txt_container(full_path, encoding=None):
    text = read_text_with_encoding(full_path, encoding)
    if text is None:
        return jsonify({'error': '读取文件失败'}), 500

    patterns = [
        (r'^(第[零一二三四五六七八九十百千万\d]+章\s*.*)', 1),
        (r'^(第[零一二三四五六七八九十百千万\d]+节\s*.*)', 2),
        (r'^(Chapter\s+\d+.*)', 1),
        (r'^(Part\s+\d+.*)', 2),
        (r'^(卷[零一二三四五六七八九十百千万\d]+.*)', 1),
        (r'^(第[零一二三四五六七八九十百千万\d]+回\s*.*)', 1),
    ]

    nav = []
    lines = text.split('\n')
    line_starts = [0]
    for line in lines:
        line_starts.append(line_starts[-1] + len(line) + 1)

    for i, line in enumerate(lines):
        line = line.strip()
        if not line:
            continue
        for pattern, level in patterns:
            match = re.match(pattern, line)
            if match:
                nav.append({
                    'label': match.group(1),
                    'level': level,
                    'start': line_starts[i],
                    'end': None,
                    'children': []
                })
                break
        if len(nav) >= 500:
            break

    if not nav:
        nav = [{'label': '全文', 'level': 1, 'start': 0, 'end': len(text), 'children': []}]

    for i in range(len(nav)-1):
        nav[i]['end'] = nav[i+1]['start']
    if nav:
        nav[-1]['end'] = len(text)

    for idx, item in enumerate(nav):
        item['index'] = idx
        item['length'] = (item['end'] or 0) - (item['start'] or 0)

    return jsonify({
        'nav': nav,
        'type': 'txt',
        'totalLength': len(text)
    })


# ---------- 阅读进度云同步 API（SQL 持久化：book_metadata.db/reading_progress 表） ----------
@books_bp.route('/progress', methods=['POST'])
@validate_csrf
@require_login
def save_book_progress():
    data = request.get_json(silent=True) or {}
    book_path = data.get('path')
    chapter = data.get('chapter')

    if not book_path:
        return jsonify({'error': '缺少书籍路径'}), 400
    if chapter is None or chapter < 0:
        return jsonify({'error': '章节参数无效'}), 400

    username = session['username']
    if not upsert_reading_progress(
        username, book_path, chapter,
        position=data.get('position') or 0,
        percent=data.get('percent'),
        total_chapters=data.get('total_chapters'),
        title=data.get('title'),
    ):
        return jsonify({'error': '保存失败'}), 500
    return jsonify({'success': True})


@books_bp.route('/progress', methods=['GET'])
@require_login
def get_book_progress():
    book_path = request.args.get('path')
    if not book_path:
        return jsonify({'error': '缺少书籍路径'}), 400

    book_path = unquote(book_path)
    username = session['username']
    rec = get_reading_progress(username, book_path) or {}

    return jsonify({'success': True, 'progress': {
        'chapter': rec.get('chapter', 0),
        'position': rec.get('position', 0),
        'percent': rec.get('percent'),
        'total_chapters': rec.get('total_chapters'),
        'title': rec.get('title', ''),
        'last_read_at': rec.get('last_read_at', ''),
    }})


@books_bp.route('/progress', methods=['DELETE'])
@validate_csrf
@require_login
def delete_book_progress():
    book_path = request.args.get('path')
    if not book_path:
        return jsonify({'error': '缺少书籍路径'}), 400

    book_path = unquote(book_path)
    username = session['username']
    delete_reading_progress(username, book_path)
    return jsonify({'success': True})


@books_bp.route('/progress/list', methods=['GET'])
@require_login
def get_book_progress_list():
    username = session['username']
    items = [{
        'path': it.get('path'),
        'chapter': it.get('chapter', 0),
        'position': it.get('position', 0),
        'percent': it.get('percent'),
        'total_chapters': it.get('total_chapters'),
        'title': it.get('title', ''),
        'last_read_at': it.get('last_read_at', ''),
    } for it in get_reading_progress_list(username)]

    return jsonify({'success': True, 'items': items})


# ---------- 书架管理 API ----------
@books_bp.route('/shelf/category', methods=['POST'])
@require_login
def create_shelf_category():
    data = request.get_json(silent=True) or {}
    name = data.get('name')
    color = data.get('color', '')
    icon = data.get('icon', '')

    if not name:
        return jsonify({'error': '缺少分类名称'}), 400

    username = session['username']
    shelf_data = _load_book_shelf(username)
    _ensure_default_categories(shelf_data)

    categories = shelf_data['categories']
    for cat in categories:
        if cat['name'] == name:
            return jsonify({'error': '分类名称已存在'}), 400

    new_category = {
        'id': str(uuid.uuid4()),
        'name': name,
        'color': color,
        'icon': icon,
        'books': []
    }
    categories.append(new_category)

    if _save_book_shelf(username, shelf_data):
        return jsonify({'success': True, 'id': new_category['id']})
    return jsonify({'error': '保存失败'}), 500


@books_bp.route('/shelf', methods=['GET'])
@require_login
def get_shelf():
    username = session['username']
    shelf_data = _load_book_shelf(username)
    _ensure_default_categories(shelf_data)
    _save_book_shelf(username, shelf_data)

    categories = []
    for cat in shelf_data['categories']:
        categories.append({
            'id': cat['id'],
            'name': cat['name'],
            'color': cat.get('color', ''),
            'icon': cat.get('icon', ''),
            'book_count': len(cat.get('books', [])),
            'books': cat.get('books', [])
        })

    return jsonify({
        'success': True,
        'categories': categories,
        'default_categories': DEFAULT_CATEGORIES
    })


@books_bp.route('/shelf/category/<id>', methods=['PUT'])
@require_login
def update_shelf_category(id):
    data = request.get_json(silent=True) or {}
    name = data.get('name')
    color = data.get('color')
    icon = data.get('icon')

    if name is None and color is None and icon is None:
        return jsonify({'error': '至少需要提供一个更新字段'}), 400

    username = session['username']
    shelf_data = _load_book_shelf(username)
    _ensure_default_categories(shelf_data)

    found = False
    for cat in shelf_data['categories']:
        if cat['id'] == id:
            if name is not None:
                cat['name'] = name
            if color is not None:
                cat['color'] = color
            if icon is not None:
                cat['icon'] = icon
            found = True
            break

    if not found:
        return jsonify({'error': '分类不存在'}), 404

    if _save_book_shelf(username, shelf_data):
        return jsonify({'success': True})
    return jsonify({'error': '保存失败'}), 500


@books_bp.route('/shelf/category/<id>', methods=['DELETE'])
@require_login
def delete_shelf_category(id):
    username = session['username']
    shelf_data = _load_book_shelf(username)
    _ensure_default_categories(shelf_data)

    categories = shelf_data['categories']
    for i, cat in enumerate(categories):
        if cat['id'] == id:
            if cat['name'] in DEFAULT_CATEGORIES:
                return jsonify({'error': '不能删除默认分类'}), 400
            del categories[i]
            if _save_book_shelf(username, shelf_data):
                return jsonify({'success': True})
            return jsonify({'error': '保存失败'}), 500

    return jsonify({'error': '分类不存在'}), 404


@books_bp.route('/shelf/add', methods=['POST'])
@require_login
def add_book_to_shelf():
    data = request.get_json(silent=True) or {}
    path = data.get('path')
    category_id = data.get('category_id')
    rating = data.get('rating')
    status = data.get('status')

    if not path or not category_id:
        return jsonify({'error': '缺少书籍路径或分类ID'}), 400

    path = unquote(path)
    username = session['username']
    um = current_app.config['USER_MANAGER']
    user = um.get_user_info(username)

    shelf_data = _load_book_shelf(username)
    _ensure_default_categories(shelf_data)

    category = None
    for cat in shelf_data['categories']:
        if cat['id'] == category_id:
            category = cat
            break

    if not category:
        return jsonify({'error': '分类不存在'}), 404

    books = category.setdefault('books', [])
    for book in books:
        if book['path'] == path:
            book['rating'] = rating if rating is not None else book.get('rating')
            book['status'] = status if status is not None else book.get('status')
            if _save_book_shelf(username, shelf_data):
                return jsonify({'success': True})
            return jsonify({'error': '保存失败'}), 500

    title = _extract_book_title(path, user)

    books.append({
        'path': path,
        'title': title,
        'rating': rating,
        'status': status,
        'added_at': time.strftime('%Y-%m-%d %H:%M:%S')
    })

    if _save_book_shelf(username, shelf_data):
        return jsonify({'success': True})
    return jsonify({'error': '保存失败'}), 500


@books_bp.route('/shelf/remove', methods=['DELETE'])
@require_login
def remove_book_from_shelf():
    data = request.get_json(silent=True) or {}
    path = data.get('path')
    category_id = data.get('category_id')

    if not path:
        return jsonify({'error': '缺少书籍路径'}), 400

    path = unquote(path)
    username = session['username']
    shelf_data = _load_book_shelf(username)
    _ensure_default_categories(shelf_data)

    removed = False

    if category_id:
        for cat in shelf_data['categories']:
            if cat['id'] == category_id:
                books = cat.get('books', [])
                for i, book in enumerate(books):
                    if book['path'] == path:
                        del books[i]
                        removed = True
                        break
                break
    else:
        for cat in shelf_data['categories']:
            books = cat.get('books', [])
            for i, book in enumerate(books):
                if book['path'] == path:
                    del books[i]
                    removed = True
                    break

    if removed:
        _save_book_shelf(username, shelf_data)

    return jsonify({'success': True})


@books_bp.route('/shelf/stats', methods=['GET'])
@require_login
def get_shelf_stats():
    username = session['username']
    shelf_data = _load_book_shelf(username)
    _ensure_default_categories(shelf_data)

    total_books = 0
    total_categories = len(shelf_data['categories'])
    read_count = 0
    reading_count = 0
    want_read_count = 0

    for cat in shelf_data['categories']:
        books = cat.get('books', [])
        total_books += len(books)

        name = cat.get('name', '')
        if name == '已读':
            read_count += len(books)
        elif name == '在读':
            reading_count += len(books)
        elif name == '想读':
            want_read_count += len(books)

    return jsonify({
        'success': True,
        'stats': {
            'total_books': total_books,
            'total_categories': total_categories,
            'read_count': read_count,
            'reading_count': reading_count,
            'want_read_count': want_read_count
        }
    })


# ---------- 章节内容（最终修复版） ----------
@books_bp.route('/chapter/<path:filepath>/<int:index>')
def book_chapter(filepath, index):
    if 'username' not in session:
        return jsonify({'error': '未登录'}), 401
    um = current_app.config['USER_MANAGER']
    user = um.get_user_info(session['username'])
    full_path = _resolve_filepath(user, filepath)
    if not full_path:
        return jsonify({'error': '文件不存在'}), 404

    ext = os.path.splitext(filepath)[1].lower()
    encoding = request.args.get('encoding', '').strip()
    if ext == '.txt':
        return get_txt_chapter(full_path, index, encoding)
    else:
        return get_epub_chapter(full_path, index, filepath, encoding)


def get_epub_chapter(full_path, index, filepath, encoding=None):
    try:
        extract_dir = get_extracted_path(full_path)
        if not extract_dir:
            return jsonify({'error': '解压失败'}), 500

        opf_name = None
        opf_dir = ''
        with zipfile.ZipFile(full_path, 'r') as zf:
            for name in zf.namelist():
                if name.endswith('.opf'):
                    opf_name = name
                    break
        if opf_name:
            opf_dir = os.path.dirname(opf_name).replace('\\', '/')
            if opf_dir:
                opf_dir += '/'

        chapter_file = None
        if opf_name:
            opf_full = os.path.join(extract_dir, opf_name.replace('/', os.sep))
            opf_content = read_text_with_encoding(opf_full, encoding)
            if opf_content:
                manifest = {}
                for m in re.finditer(r'<item\s+[^>]*id="([^"]+)"[^>]*href="([^"]+)"[^>]*media-type="([^"]+)"', opf_content):
                    manifest[m.group(1)] = {'href': m.group(2), 'type': m.group(3)}

                spine_ids = []
                for m in re.finditer(r'<itemref\s+[^>]*?idref="([^"]+)"', opf_content):
                    idref = m.group(1)
                    if idref in manifest:
                        spine_ids.append(idref)
                if not spine_ids:
                    spine_ids = list(manifest.keys())

                if 0 <= index < len(spine_ids):
                    item_id = spine_ids[index]
                    if item_id in manifest:
                        href = manifest[item_id]['href']
                        chapter_file = os.path.normpath(os.path.join(extract_dir, opf_dir.replace('/', os.sep), href.replace('/', os.sep)))

        if not chapter_file or not os.path.exists(chapter_file):
            exts = ('.html', '.htm', '.xhtml', '.xml')
            # 遍历统一委托 tree_search（按路径排序保证确定顺序）
            items = search_tree([(extract_dir, '')], '', exts=exts, dirs=False,
                                timeout=30.0, max_results=10 ** 9)
            chapters = [os.path.join(extract_dir, it['path'].replace('/', os.sep))
                        for it in sorted(items, key=lambda x: x['path'])]
            if 0 <= index < len(chapters):
                chapter_file = chapters[index]
                opf_dir = os.path.dirname(os.path.relpath(chapter_file, extract_dir)).replace('\\', '/')
                if opf_dir:
                    opf_dir += '/'
            else:
                return jsonify({'error': '章节不存在'}), 404

        if not os.path.exists(chapter_file):
            return jsonify({'error': '章节文件缺失'}), 404

        html = read_text_with_encoding(chapter_file, encoding)
        if not html:
            return jsonify({'error': '读取文件失败'}), 500

        # 生成资源代理 URL：对书籍相对路径和内部资源路径分别编码，用 __ 连接
        book_rel_encoded = quote(filepath, safe='')

        def replace_path(match):
            attr = match.group(1)
            url = match.group(2)
            if url.startswith('http') or url.startswith('/api/'):
                return match.group(0)
            # 计算在 epub 内的绝对路径
            if opf_dir:
                abs_url = os.path.normpath(os.path.join(opf_dir, url)).replace('\\', '/')
            else:
                abs_url = url
            # 对资源路径编码，但保留 /
            encoded_url = quote(abs_url, safe='/')
            return f'{attr}="/api/books/resource/{book_rel_encoded}__{encoded_url}"'

        html = re.sub(r'(src|href)="([^"]+)"', replace_path, html)
        html = re.sub(r"(src|href)='([^']+)'", replace_path, html)

        return html, 200, {
            'Content-Type': 'text/html; charset=utf-8',
            'X-Chapter-Length': str(_strip_text_len(html))
        }

    except Exception as e:
        return jsonify({'error': str(e), 'traceback': traceback.format_exc()}), 500


def get_txt_chapter(full_path, index, encoding=None):
    text = read_text_with_encoding(full_path, encoding)
    if text is None:
        return jsonify({'error': '读取文件失败'}), 500

    patterns = [
        (r'^(第[零一二三四五六七八九十百千万\d]+章\s*.*)', 1),
        (r'^(第[零一二三四五六七八九十百千万\d]+节\s*.*)', 2),
        (r'^(Chapter\s+\d+.*)', 1),
        (r'^(Part\s+\d+.*)', 2),
        (r'^(卷[零一二三四五六七八九十百千万\d]+.*)', 1),
        (r'^(第[零一二三四五六七八九十百千万\d]+回\s*.*)', 1),
    ]

    nav = []
    lines = text.split('\n')
    line_starts = [0]
    for line in lines:
        line_starts.append(line_starts[-1] + len(line) + 1)

    for i, line in enumerate(lines):
        line = line.strip()
        if not line:
            continue
        for pattern, level in patterns:
            match = re.match(pattern, line)
            if match:
                nav.append({
                    'label': match.group(1),
                    'start': line_starts[i],
                    'end': None
                })
                break
        if len(nav) >= 500:
            break

    if not nav:
        nav = [{'label': '全文', 'start': 0, 'end': len(text)}]

    for i in range(len(nav)-1):
        nav[i]['end'] = nav[i+1]['start']
    if nav:
        nav[-1]['end'] = len(text)

    if index < 0 or index >= len(nav):
        return jsonify({'error': '章节不存在'}), 404

    chapter = nav[index]
    chapter_text = text[chapter['start']:chapter['end']]

    # 去掉 chapter_text 开头的标题行及其后空行，避免与强制插入的 <h3> 重复
    raw_lines = chapter_text.split('\n')
    if raw_lines:
        first_line = raw_lines[0].strip()
        # 统一归一化：去空白、去常见 Markdown/HTML 标题前缀
        label_normalized = re.sub(r'\s+', '', chapter['label'])

        def _norm(s):
            s = s.strip()
            s = re.sub(r'^[#=\-\*_\.•\s]+', '', s)     # 去掉 Markdown/装饰前缀
            s = re.sub(r'[#=\-\*_\.•\s]+$', '', s)
            return re.sub(r'\s+', '', s)

        first_plain = _norm(first_line)
        label_plain = _norm(chapter['label'])
        # 判定标题行是否重复：完全相等 / 去除前后缀后相等 / 一方以另一方开头
        duplicate = False
        if first_plain and label_plain:
            duplicate = (
                first_plain == label_plain
                or first_plain.startswith(label_plain)
                or label_plain.startswith(first_plain)
            )
        if not duplicate and first_line and label_normalized:
            first_nospace = re.sub(r'\s+', '', first_line)
            duplicate = first_nospace == label_normalized or first_nospace.startswith(label_normalized)

        if duplicate:
            raw_lines = raw_lines[1:]
            while raw_lines and not raw_lines[0].strip():
                raw_lines = raw_lines[1:]
    body_text = '\n'.join(raw_lines)

    html = f"<h3>{chapter['label']}</h3><p>" + body_text.replace('\n', '</p><p>') + "</p>"
    return html, 200, {
        'Content-Type': 'text/html; charset=utf-8',
        'X-Chapter-Length': str(len(chapter_text))
    }
