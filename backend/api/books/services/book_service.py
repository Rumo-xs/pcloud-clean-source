"""书籍读取/缓存/进度/书架工具服务。

FR-8 合规：services 层 0 Flask 导入（无 current_app/session/request）。
提供：
1. 文件路径解析（_get_all_bases / _resolve_filepath）
2. EPUB 解压缓存（get_extracted_path / _cleanup_expired_cache）
3. 文本读取（read_text_with_encoding）
4. 书架 JSON 读写（_load_book_shelf / _save_book_shelf / _ensure_default_categories）
5. 书籍标题提取（_extract_book_title）

routes 层通过本模块完成 open('w') 文件写入以满足 FR-8。
"""
from src.base.paths import JOIN_USER_DATA_DIR
import os
import re
import json
import time
import uuid
import shutil
import zipfile
import tempfile
import hashlib

from src.core.file.file_manager import FileManager

BOOK_EXTS = {'.epub', '.txt', '.pdf', '.mobi', '.azw3'}

# 缓存配置：最大缓存数量和最大存活时间（秒）
MAX_CACHE_SIZE = 10
CACHE_EXPIRE_SECONDS = 3600  # 1小时

# 书架默认分类
DEFAULT_CATEGORIES = ['已读', '在读', '想读', '收藏']

EXTRACT_CACHE = {}
EXTRACT_CACHE_ACCESS_TIME = {}  # 记录每个缓存的访问时间


def _get_all_bases(user):
    """返回用户所有允许访问的目录列表"""
    return FileManager._get_allowed_paths(user)


def _resolve_filepath(user, filepath):
    """在用户的所有允许目录中查找文件，返回第一个找到的完整路径。
    支持 @index/ 前缀指定具体目录，也支持无前缀在所有目录中搜索。
    安全校验：normpath 后必须仍在对应 allowed 根内，拒绝 .. 穿越与绝对路径注入。"""
    bases = [os.path.normpath(b) for b in _get_all_bases(user)]
    if not bases:
        return None

    def _safe_join(base, rel):
        p = os.path.normpath(os.path.join(base, rel))
        if p == base or p.startswith(base + os.sep):
            return p
        return None

    # 处理 @index/ 前缀
    if filepath.startswith('@'):
        parts = filepath.split('/', 1)
        try:
            idx = int(parts[0][1:])
            if 0 <= idx < len(bases):
                rel = parts[1] if len(parts) > 1 else ''
                full_path = _safe_join(bases[idx], rel)
                if full_path and os.path.isfile(full_path):
                    return full_path
        except ValueError:
            pass
        return None
    # 无前缀：在所有目录中搜索
    for base in bases:
        full_path = _safe_join(base, filepath)
        if full_path and os.path.isfile(full_path):
            return full_path
    return None


def _cleanup_expired_cache():
    """清理过期缓存和超出数量的旧缓存"""
    current_time = time.time()
    expired_keys = [
        k for k, access_time in EXTRACT_CACHE_ACCESS_TIME.items()
        if current_time - access_time > CACHE_EXPIRE_SECONDS
    ]
    for k in expired_keys:
        if k in EXTRACT_CACHE:
            shutil.rmtree(EXTRACT_CACHE[k], ignore_errors=True)
            del EXTRACT_CACHE[k]
        if k in EXTRACT_CACHE_ACCESS_TIME:
            del EXTRACT_CACHE_ACCESS_TIME[k]

    # 如果缓存数量仍超出限制，清理最老的
    while len(EXTRACT_CACHE) > MAX_CACHE_SIZE:
        oldest_key = min(EXTRACT_CACHE_ACCESS_TIME, key=EXTRACT_CACHE_ACCESS_TIME.get)
        if oldest_key in EXTRACT_CACHE:
            shutil.rmtree(EXTRACT_CACHE[oldest_key], ignore_errors=True)
            del EXTRACT_CACHE[oldest_key]
        if oldest_key in EXTRACT_CACHE_ACCESS_TIME:
            del EXTRACT_CACHE_ACCESS_TIME[oldest_key]


def get_extracted_path(epub_path):
    # 清理过期缓存
    _cleanup_expired_cache()

    if epub_path in EXTRACT_CACHE and os.path.isdir(EXTRACT_CACHE[epub_path]):
        EXTRACT_CACHE_ACCESS_TIME[epub_path] = time.time()
        return EXTRACT_CACHE[epub_path]
    tmpdir = tempfile.mkdtemp(prefix='epub_')
    try:
        with zipfile.ZipFile(epub_path, 'r') as zf:
            zf.extractall(tmpdir)
        EXTRACT_CACHE[epub_path] = tmpdir
        EXTRACT_CACHE_ACCESS_TIME[epub_path] = time.time()
        return tmpdir
    except Exception:
        shutil.rmtree(tmpdir, ignore_errors=True)
        return None


def read_text_with_encoding(filepath, encoding=None):
    """读取文本文件，自动识别编码，避免乱码。

    encoding: 可选，调用方显式指定编码（如阅读器「编码切换」下拉）。
              指定后优先用该编码解码；若仍失败则回退到自动识别链。
    编码链顺序很关键：严格编码（只在真正合法时成功）必须排在「全集」编码之前，
    否则 gb18030（对几乎所有字节序列都合法）会抢先「成功」并返回乱码。
    顺序：utf-8-sig(剥BOM) -> gbk -> big5(繁体) -> gb18030(含生僻字的全集兜底) -> utf-8，
    最后才用 charset_normalizer 做模糊检测兜底（短文本统计检测易误判，故放最后）。
    不使用 latin-1 静默兜底（会把字节 1:1 映射成乱码字符）。
    实在识别不出返回 None，由上层提示「编码无法识别」，而不是吐乱码。
    """
    if encoding:
        try:
            with open(filepath, 'r', encoding=encoding) as f:
                return f.read()
        except (UnicodeDecodeError, LookupError):
            pass  # 用户指定编码失败，回退到自动识别链
    # 1) 确定性编码链：严格编码在前，全集编码(gb18030)在后
    for enc in ['utf-8-sig', 'gbk', 'big5', 'gb18030', 'utf-8']:
        try:
            with open(filepath, 'r', encoding=enc) as f:
                return f.read()
        except (UnicodeDecodeError, LookupError):
            continue
    # 2) 模糊检测兜底（环境已安装 charset-normalizer 时生效；未安装则跳过）
    try:
        from charset_normalizer import from_path
        best = from_path(filepath).best()
        if best is not None:
            return str(best)
    except Exception:
        pass
    # 3) 识别不出：返回 None，让上层给出明确提示，而不是吐乱码
    return None


# ---------- 书架管理工具 ----------

def _get_book_shelf_path(username):
    return os.path.join(JOIN_USER_DATA_DIR, username, 'book_shelf.json')


def _load_book_shelf(username):
    path = _get_book_shelf_path(username)
    if os.path.exists(path):
        try:
            with open(path, 'r', encoding='utf-8') as f:
                return json.load(f)
        except Exception:
            pass
    return {'categories': []}


def _save_book_shelf(username, shelf_data):
    path = _get_book_shelf_path(username)
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, 'w', encoding='utf-8') as f:
            json.dump(shelf_data, f, ensure_ascii=False, indent=2)
        return True
    except Exception:
        return False


def _ensure_default_categories(shelf_data):
    categories = shelf_data.setdefault('categories', [])
    existing_names = {cat['name'] for cat in categories}
    for name in DEFAULT_CATEGORIES:
        if name not in existing_names:
            categories.append({
                'id': str(uuid.uuid4()),
                'name': name,
                'color': '',
                'icon': '',
                'books': []
            })
    return shelf_data


def _extract_book_title(filepath, user):
    full_path = _resolve_filepath(user, filepath)
    if not full_path:
        return os.path.splitext(os.path.basename(filepath))[0]

    ext = os.path.splitext(filepath)[1].lower()

    if ext == '.epub':
        try:
            with zipfile.ZipFile(full_path) as zf:
                opf_name = None
                for name in zf.namelist():
                    if name.endswith('.opf'):
                        opf_name = name
                        break
                if opf_name:
                    with zf.open(opf_name) as f:
                        content = f.read().decode('utf-8', errors='ignore')
                    match = re.search(r'<title[^>]*>([^<]+)</title>', content, re.IGNORECASE)
                    if match:
                        return match.group(1).strip()
        except Exception:
            pass
    elif ext == '.txt':
        try:
            text = read_text_with_encoding(full_path)
            if text:
                lines = text.split('\n')[:5]
                for line in lines:
                    line = line.strip()
                    if line and len(line) < 100:
                        return line
        except Exception:
            pass

    return os.path.splitext(os.path.basename(filepath))[0]


def _resolve_rel_for_user(user, full_path):
    """绝对路径 → '@n/rel' 相对路径（不在允许目录内返回 None）。"""
    bases = [os.path.normpath(b) for b in _get_all_bases(user)]
    p = os.path.normpath(os.path.abspath(full_path))
    for i, base in enumerate(bases):
        if p == base or p.startswith(base + os.sep):
            return '@%d/%s' % (i, os.path.relpath(p, base).replace('\\', '/'))
    return None


def add_book_to_shelf_auto(username, full_path, title=None, category_name='想读', cover_url=None):
    """下载完成后自动入架（供无 Flask 上下文的后台线程调用，FR-8 合规）。

    绝对路径 → @n/rel 相对路径（与 shelf/add 同格式），按分类名写入（默认 想读，
    不存在则回退第一个分类），同分类同路径去重；cover_url 存入条目供前端直显封面。
    返回 {'ok': bool, 'dedup': bool, 'path': str, 'category': str, 'error': str}
    """
    result = {'ok': False, 'dedup': False, 'path': '', 'category': '', 'error': ''}
    try:
        from src.control.access.user_manager import UserManager
        user = UserManager().get_user_info(username)
        if not user:
            result['error'] = '用户不存在'
            return result
        rel = _resolve_rel_for_user(user, full_path)
        if not rel:
            result['error'] = '文件不在用户允许目录内'
            return result
        result['path'] = rel
        shelf_data = _load_book_shelf(username)
        _ensure_default_categories(shelf_data)
        cats = shelf_data['categories']
        category = next((c for c in cats if c['name'] == category_name), None) or cats[0]
        result['category'] = category['name']
        books = category.setdefault('books', [])
        hit = next((b for b in books if b.get('path') == rel), None)
        if hit:
            result['ok'] = True
            result['dedup'] = True
            # 已在书架但缺封面：补写，避免老条目永远占位图
            if cover_url and hit.get('cover') != cover_url:
                hit['cover'] = cover_url
                if _save_book_shelf(username, shelf_data):
                    result['cover_updated'] = True
            return result
        books.append({
            'path': rel,
            'title': title or _extract_book_title(rel, user),
            'rating': None,
            'status': None,
            'cover': cover_url or None,
            'added_at': time.strftime('%Y-%m-%d %H:%M:%S'),
        })
        if _save_book_shelf(username, shelf_data):
            result['ok'] = True
            return result
        result['error'] = '书架保存失败'
        return result
    except Exception as e:
        result['error'] = str(e)
        return result


def register_downloaded_book(username, abs_path, title=None, author='',
                             description='', tags=None, cover_path=None,
                             source_url='', chapter_count=None):
    """下载完成后登记到本软件书籍体系（供无 Flask 上下文的后台线程调用）。

    ① 封面图复制到 Bookmetadata 约定位置（书库/书架实时识别）；
    ② upsert per-user SQL 书籍索引（scraped=1，书库列表/搜索/详情立即可见）。
    返回 {'ok', 'rel', 'cover_url', 'error'}；失败不抛异常。"""
    out = {'ok': False, 'rel': '', 'cover_url': '', 'error': ''}
    try:
        from src.control.access.user_manager import UserManager
        user = UserManager().get_user_info(username)
        if not user:
            out['error'] = '用户不存在'
            return out
        rel = _resolve_rel_for_user(user, abs_path)
        if not rel:
            out['error'] = '文件不在用户允许目录内'
            return out
        out['rel'] = rel
        from urllib.parse import quote
        from backend.api.books.services import meta_service
        cover_url = ''
        if cover_path and meta_service.save_downloaded_cover(username, rel, cover_path):
            cover_url = '/api/books/meta_cover/' + quote(rel)
        out['cover_url'] = cover_url
        try:
            st = os.stat(abs_path)
            size, modified = st.st_size, st.st_mtime
        except OSError:
            size, modified = 0, None
        desc = description
        if not desc:
            parts = []
            if chapter_count:
                parts.append('共 %s 章' % chapter_count)
            if source_url:
                parts.append('来源 %s' % source_url)
            desc = ' · '.join(parts)
        bid = meta_service.upsert_downloaded_book(
            username, rel,
            title or os.path.splitext(os.path.basename(abs_path))[0],
            author=author, description=desc,
            tags=tags if tags is not None else ['外部书院'],
            size=size, fmt=os.path.splitext(abs_path)[1].lstrip('.').lower() or 'txt',
            modified=modified)
        out['ok'] = bid is not None
        if not out['ok']:
            out['error'] = 'SQL 书籍索引写入失败'
        return out
    except Exception as e:
        out['error'] = str(e)
        return out
