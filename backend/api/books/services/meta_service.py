"""元数据 + SQLite + 扫描服务。

FR-8 合规：services 层 0 Flask 导入（无 current_app/session/request）。
所有 sqlite3 / open('w') 操作集中在此，供 routes 层调用。

提供：
1. SQLite 主索引管理（_init_db / _get_db_conn / _get_db_path）
2. 元数据目录与命名（_get_user_metadata_dir / _safe_base_name / _sanitize_filename）
3. JSON 元数据读写（_load_meta_json / _save_meta_json / _remove_meta_dir）
4. 书籍文本提取（_read_epub_meta / _read_book_text）
5. 扫描入库（_do_scan_books / _walk_books / _get_scan_progress / _set_scan_progress）
6. 高级 DB 操作（供 routes 调用，避免 routes 直接接触 sqlite3）：
   - get_books_meta_map / get_books_count / get_book_by_id
   - get_book_path_format_by_id / get_all_books_id_path
   - update_book_meta_in_db / delete_book_from_db / batch_delete_books
   - list_books_paginated / list_books_for_export
"""
from src.base.paths import JOIN_USER_DATA_DIR
from src.core.file.tree_search import search_tree
import os
import re
import csv
import json
import shutil
import sqlite3
import hashlib
import logging
import threading
import zipfile
import time
from datetime import datetime
from urllib.parse import quote

logger = logging.getLogger('book_meta')

# 元数据根目录（相对于项目根）
BOOK_META_DIR_NAME = 'Bookmetadata'
DB_FILENAME = 'book_metadata.db'

BOOK_EXTS = {'.txt', '.epub', '.pdf', '.mobi', '.azw3'}
SEGMENT_TEXT_LIMIT = 10 * 1024 * 1024  # 10MB

_SORT_WHITELIST = {'id', 'path', 'filename', 'title', 'author', 'protagonist', 'size', 'format',
                   'index', 'scraped', 'updated_at', 'created_at', 'modified'}

# 遍历目录时跳过的无关目录名
_SKIP_DIRS = {
    'node_modules', '.git', '__pycache__', '.svn', '.hg', '$RECYCLE.BIN',
    'System Volume Information', 'cache', 'tmp', 'temp', '.cache',
    '.idea', '.vscode', 'dist', 'build', 'venv', 'env', '.venv',
    'windows', 'Windows', 'Program Files', 'Program Files (x86)', 'ProgramData',
    'chapters',  # 外部书院 fetch 产物：分章纯文本不是独立书籍
}

_db_lock = threading.RLock()

# 扫描进度跟踪：{username: {status, phase, total, processed, added, skipped, missing, started_at, finished_at, error}}
_scan_progress = {}
_scan_progress_lock = threading.RLock()


# ============ 路径与命名 ============

def _get_user_metadata_dir(username):
    """返回 join/user_data/{username}/Bookmetadata/，自动创建目录"""
    base = os.path.join(JOIN_USER_DATA_DIR, username, BOOK_META_DIR_NAME)
    os.makedirs(base, exist_ok=True)
    return base


def _get_db_path(username):
    """返回 Bookmetadata/book_metadata.db 完整路径"""
    return os.path.join(_get_user_metadata_dir(username), DB_FILENAME)


def _safe_base_name(path):
    """生成元数据子目录安全名：SHA1 短哈希(8位) + 原名净化

    规则：
    - 去掉 @n/ 前缀
    - 去掉扩展名
    - 替换非法字符（\\/:*?"<>|）为 _
    - 限制长度（前 60 字符）避免 Windows 路径过长
    - 前缀 8 位 SHA1 短哈希避免冲突
    """
    # 去掉 @n/ 前缀
    clean = re.sub(r'^@\d+/', '', path)
    # 去掉扩展名
    clean = os.path.splitext(clean)[0]
    # 替换非法字符
    clean = re.sub(r'[\\/:*?"<>|]', '_', clean)
    # 限制长度
    if len(clean) > 60:
        clean = clean[:60]
    # 生成短哈希
    short_hash = hashlib.sha1(path.encode('utf-8')).hexdigest()[:8]
    return f'{short_hash}_{clean}' if clean else short_hash


def _sanitize_filename(name):
    """清理文件名/目录名，避免非法字符与长度问题（参考 guaxiao 教训）"""
    if not name:
        return 'unknown'
    # 替换非法字符
    clean = re.sub(r'[\\/:*?"<>|]', '_', name)
    # 去掉首尾空白和点
    clean = clean.strip('. ')
    # 限制长度（Windows 单组件最大 255，留余量）
    if len(clean) > 100:
        clean = clean[:100]
    return clean or 'unknown'


# ============ SQLite 主索引 ============

def _init_db(username):
    """初始化 SQLite 主索引表 books，字段见 spec"""
    db_path = _get_db_path(username)
    with _db_lock:
        conn = sqlite3.connect(db_path)
        try:
            # 性能优化：WAL 模式 + 减少同步 + 内存临时表
            conn.execute('PRAGMA journal_mode=WAL')
            conn.execute('PRAGMA synchronous=NORMAL')
            conn.execute('PRAGMA temp_store=MEMORY')
            conn.execute('PRAGMA cache_size=-65536')  # 64MB 缓存
            conn.execute('''
                CREATE TABLE IF NOT EXISTS books (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    path TEXT UNIQUE,
                    filename TEXT,
                    title TEXT,
                    author TEXT,
                    protagonist TEXT,
                    description TEXT,
                    tags TEXT,
                    size INTEGER,
                    format TEXT,
                    "index" INTEGER,
                    scraped INTEGER DEFAULT 0,
                    manual INTEGER DEFAULT 0,
                    missing INTEGER DEFAULT 0,
                    cover_path TEXT,
                    updated_at REAL,
                    created_at REAL,
                    modified REAL,
                    cover_url TEXT,
                    has_cover INTEGER DEFAULT 0
                )
            ''')
            # 迁移：为旧数据库添加新列（IF NOT EXISTS 仅 SQLite 3.35+ 支持，用 try/except 兼容）
            for col in ('protagonist TEXT', 'modified REAL', 'cover_url TEXT',
                        'has_cover INTEGER DEFAULT 0'):
                try:
                    conn.execute(f'ALTER TABLE books ADD COLUMN {col}')
                except sqlite3.OperationalError:
                    pass  # 列已存在
            conn.execute('CREATE INDEX IF NOT EXISTS idx_books_path ON books(path)')
            conn.execute('CREATE INDEX IF NOT EXISTS idx_books_scraped ON books(scraped)')
            conn.execute('CREATE INDEX IF NOT EXISTS idx_books_missing ON books(missing)')
            # 阅读进度（书库/书架/外部书院阅读器统一记录，跨设备继承）
            conn.execute('''
                CREATE TABLE IF NOT EXISTS reading_progress (
                    path TEXT PRIMARY KEY,
                    chapter INTEGER NOT NULL DEFAULT 0,
                    position REAL NOT NULL DEFAULT 0,
                    percent REAL,
                    total_chapters INTEGER,
                    title TEXT,
                    last_read_at TEXT,
                    updated_at REAL
                )
            ''')
            conn.commit()
        finally:
            conn.close()


def _get_db_conn(username):
    """获取 SQLite 连接（已初始化）"""
    _init_db(username)
    conn = sqlite3.connect(_get_db_path(username))
    conn.row_factory = sqlite3.Row
    # 每次连接都设置优化（WAL 是持久设置，但其他需要每次设置）
    conn.execute('PRAGMA synchronous=NORMAL')
    conn.execute('PRAGMA temp_store=MEMORY')
    conn.execute('PRAGMA cache_size=-65536')
    return conn


def _row_to_dict(row):
    """sqlite3.Row 转 dict"""
    return {k: row[k] for k in row.keys()} if row else None


def _parse_tags(raw):
    """将 tags 字段解析为 list。

    兼容三种来源：旧库/JSON 的字符串形式、统一库存已反序列化的 list、分号分隔串。
    """
    if not raw:
        return []
    if isinstance(raw, list):
        return [str(t).strip() for t in raw if str(t).strip()]
    try:
        val = json.loads(raw)
        if isinstance(val, list):
            return [str(t).strip() for t in val if str(t).strip()]
    except (json.JSONDecodeError, TypeError):
        pass
    if isinstance(raw, str):
        return [t.strip() for t in raw.split(';') if t.strip()]
    return []


# ============ JSON 元数据 ============

def _get_meta_json_path(username, book_path):
    """返回 Bookmetadata/{safe_base}/{safe_base}_metadata.json"""
    safe_base = _safe_base_name(book_path)
    return os.path.join(_get_user_metadata_dir(username), safe_base, f'{safe_base}_metadata.json')


def _load_meta_json(username, book_path):
    """加载 JSON 元数据，不存在返回 {}"""
    path = _get_meta_json_path(username, book_path)
    if os.path.isfile(path):
        try:
            with open(path, 'r', encoding='utf-8') as f:
                return json.load(f)
        except Exception:
            return {}
    return {}


def _save_meta_json(username, book_path, data):
    """保存 JSON 元数据，自动创建目录"""
    path = _get_meta_json_path(username, book_path)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, 'w', encoding='utf-8') as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


def _remove_meta_dir(username, book_path):
    """删除 Bookmetadata/{safe_base}/ 目录"""
    safe_base = _safe_base_name(book_path)
    dir_path = os.path.join(_get_user_metadata_dir(username), safe_base)
    if os.path.isdir(dir_path):
        shutil.rmtree(dir_path, ignore_errors=True)


# ============ 书籍文本提取 ============

def _read_epub_meta(full_path):
    """读取 EPUB OPF 中的 title/creator，返回 (title, author)"""
    try:
        with zipfile.ZipFile(full_path, 'r') as zf:
            opf_name = None
            for name in zf.namelist():
                if name.endswith('.opf'):
                    opf_name = name
                    break
            if not opf_name:
                return (None, None)
            with zf.open(opf_name) as f:
                content = f.read().decode('utf-8', errors='ignore')
        title = None
        m = re.search(r'<dc:title[^>]*>([^<]+)</dc:title>', content, re.IGNORECASE)
        if not m:
            m = re.search(r'<title[^>]*>([^<]+)</title>', content, re.IGNORECASE)
        if m:
            title = m.group(1).strip()
        author = None
        m = re.search(r'<dc:creator[^>]*>([^<]+)</dc:creator>', content, re.IGNORECASE)
        if not m:
            m = re.search(r'<creator[^>]*>([^<]+)</creator>', content, re.IGNORECASE)
        if m:
            author = m.group(1).strip()
        return (title, author)
    except Exception:
        return (None, None)


def _read_book_text(full_path, ext):
    """根据格式读取书籍纯文本，返回 (text, error)"""
    if ext == '.txt':
        for enc in ('utf-8', 'gbk', 'gb2312', 'latin-1'):
            try:
                with open(full_path, 'r', encoding=enc) as f:
                    return f.read(), None
            except UnicodeDecodeError:
                continue
        try:
            with open(full_path, 'r', encoding='utf-8', errors='ignore') as f:
                return f.read(), None
        except Exception as e:
            return None, str(e)

    if ext == '.epub':
        try:
            parts = []
            with zipfile.ZipFile(full_path, 'r') as zf:
                for name in zf.namelist():
                    if name.lower().endswith(('.html', '.htm', '.xhtml', '.xml')):
                        try:
                            parts.append(zf.read(name).decode('utf-8', errors='ignore'))
                        except Exception:
                            continue
            text = '\n'.join(parts)
            text = re.sub(r'<[^>]+>', ' ', text)
            text = re.sub(r'&nbsp;', ' ', text)
            text = re.sub(r'&amp;', '&', text)
            text = re.sub(r'&lt;', '<', text)
            text = re.sub(r'&gt;', '>', text)
            text = re.sub(r'\s+', ' ', text).strip()
            return text, None
        except Exception as e:
            return None, str(e)

    if ext == '.pdf':
        try:
            import PyPDF2
        except ImportError:
            return None, 'PyPDF2 未安装，无法读取 PDF'
        try:
            parts = []
            with open(full_path, 'rb') as f:
                reader = PyPDF2.PdfReader(f)
                for page in reader.pages:
                    try:
                        parts.append(page.extract_text() or '')
                    except Exception:
                        continue
            return '\n'.join(parts), None
        except Exception as e:
            return None, str(e)

    if ext in ('.mobi', '.azw3'):
        return None, '暂不支持该格式分词'

    return None, f'不支持的格式: {ext}'


# ============ 扫描入库 ============

def _get_scan_progress(username):
    with _scan_progress_lock:
        return dict(_scan_progress.get(username, {'status': 'idle'}))


def _set_scan_progress(username, data):
    with _scan_progress_lock:
        _scan_progress[username] = data


def _walk_books(username, base, prefix, found_paths, to_insert, to_restore, existing_paths, existing_missing, next_idx_ref, now):
    """使用公共引擎快速遍历目录，收集书籍文件。返回 walk_count

    遍历统一委托 tree_search.search_tree（skip_dir 跳过 node_modules/.git/隐藏目录等）；
    每个文件捕获：size / mtime(modified) / 封面 URL（仅基于已刮削元数据封面文件存在性，
    避免打开 EPUB 压缩包，保证扫描性能；EPUB 内置封面在打开阅读器时按需提取）。
    """
    walk_count = 0
    meta_dir = _get_user_metadata_dir(username)
    items = search_tree([(base, prefix)], '', exts=BOOK_EXTS, dirs=False,
                        timeout=3600.0, max_results=10 ** 9,
                        skip_dir=lambda n: n.startswith('.') or n in _SKIP_DIRS)
    for it in items:
        rel_path = it['path']
        ext = os.path.splitext(it['name'])[1].lower()
        size = it.get('size', 0)
        mtime = it.get('modified', 0)
        found_paths.add(rel_path)
        if rel_path in existing_paths:
            if existing_missing.get(rel_path) == 1:
                to_restore.append(rel_path)
        else:
            if not size and not mtime:
                continue  # stat 失败条目跳过（与原实现一致）
            # 封面：优先已刮削元数据封面文件；否则默认占位（EPUB 内置封面按需提取）
            safe_base = _safe_base_name(rel_path)
            meta_cover = os.path.join(meta_dir, safe_base, f'{safe_base}_cover.jpg')
            if os.path.isfile(meta_cover):
                cover_url = f'/api/books/meta_cover/{quote(rel_path)}'
                has_cover = 1
            else:
                cover_url = '/icons/book_cover_modern.svg'
                has_cover = 0
            to_insert.append((rel_path, it['name'], it['name'], None, None,
                              size, ext.lstrip('.'), next_idx_ref[0], now,
                              mtime, cover_url, has_cover))
            next_idx_ref[0] += 1
        walk_count += 1
    return walk_count


def _do_scan_books(username, scan_dirs, scan_label='', full_scan=True):
    """后台扫描线程：仅记录文件信息，不读 EPUB 元数据（懒加载到 get_book_meta）

    参数:
        scan_dirs: 要扫描的 [(prefix, abs_path), ...] 列表
        scan_label: 进度显示用的标签（目录名）
        full_scan: 是否全量扫描（全量时检查 missing，指定目录时不检查）
    """
    _set_scan_progress(username, {
        'status': 'scanning', 'phase': 'walk', 'total': 0, 'processed': 0,
        'added': 0, 'skipped': 0, 'missing': 0, 'label': scan_label,
        'started_at': time.time(), 'finished_at': None, 'error': None,
    })
    try:
        # 阶段1: 加载已存在的 path 集合（短时持锁）
        with _db_lock:
            conn = _get_db_conn(username)
            try:
                existing_paths = set()
                existing_missing = {}
                for row in conn.execute('SELECT path, missing FROM books'):
                    existing_paths.add(row['path'])
                    existing_missing[row['path']] = row['missing']
                max_idx_row = conn.execute('SELECT MAX("index") AS m FROM books').fetchone()
                next_idx = (max_idx_row['m'] or 0) + 1
            finally:
                conn.close()

        # 阶段2: 遍历目录，收集新增文件（不持锁，使用 scandir 快速遍历）
        now = datetime.now().timestamp()
        found_paths = set()
        to_insert = []
        to_restore = []
        to_missing = []  # 需要标记为 missing 的路径
        next_idx_ref = [next_idx]  # 用列表包装以便在函数内修改
        walk_count = 0

        # 计算扫描范围前缀（用于筛选哪些 existing_paths 需要检查 missing）
        scan_prefixes = set(p for p, _ in scan_dirs)

        for prefix, base in scan_dirs:
            if not os.path.isdir(base):
                continue
            _set_scan_progress(username, {
                'status': 'scanning', 'phase': 'walk', 'total': walk_count,
                'processed': walk_count, 'added': len(to_insert), 'skipped': 0,
                'missing': 0, 'label': scan_label, 'started_at': time.time(),
                'finished_at': None, 'error': None,
            })
            cnt = _walk_books(username, base, prefix, found_paths, to_insert, to_restore,
                              existing_paths, existing_missing, next_idx_ref, now)
            walk_count += cnt
            _set_scan_progress(username, {
                'status': 'scanning', 'phase': 'walk', 'total': walk_count,
                'processed': walk_count, 'added': len(to_insert), 'skipped': 0,
                'missing': 0, 'label': scan_label, 'started_at': time.time(),
                'finished_at': None, 'error': None,
            })

        # 全量扫描时标记缺失文件；指定目录扫描时，仅检查该目录前缀下的已有文件
        if full_scan:
            for path in existing_paths:
                if path not in found_paths and existing_missing.get(path) == 0:
                    to_missing.append(path)
        else:
            for path in existing_paths:
                # 只检查本次扫描范围内的路径
                in_range = any(path.startswith(sp) for sp in scan_prefixes)
                if in_range and path not in found_paths and existing_missing.get(path) == 0:
                    to_missing.append(path)

        added = len(to_insert)
        skipped = len(found_paths) - added
        missing = len(to_missing)

        # 阶段3: 批量写入数据库（短时持锁）
        _set_scan_progress(username, {
            'status': 'scanning', 'phase': 'index', 'total': added + len(to_restore) + missing,
            'processed': 0, 'added': 0, 'skipped': skipped, 'missing': 0,
            'label': scan_label, 'started_at': time.time(),
            'finished_at': None, 'error': None,
        })

        with _db_lock:
            conn = _get_db_conn(username)
            try:
                if to_insert:
                    conn.executemany(
                        'INSERT INTO books (path, filename, title, author, protagonist, size, format, "index", scraped, missing, created_at, modified, cover_url, has_cover) '
                        'VALUES (?,?,?,?,?,?,?,?,0,0,?,?,?,?)',
                        to_insert
                    )
                if to_restore:
                    conn.executemany(
                        'UPDATE books SET missing=0 WHERE path=?',
                        [(p,) for p in to_restore]
                    )
                if to_missing:
                    conn.executemany(
                        'UPDATE books SET missing=1 WHERE path=?',
                        [(p,) for p in to_missing]
                    )
                if full_scan:
                    # 外部书院 fetch 的 chapters/ 分章产物不是独立书籍：
                    # _SKIP_DIRS 已跳过新扫描，这里清掉历史版本入库的残留行
                    conn.execute("DELETE FROM books WHERE path LIKE '%/chapters/%'")
                conn.commit()
                total = conn.execute('SELECT COUNT(*) AS c FROM books').fetchone()['c']
                
                # ========== 双写到统一库存（零风险：失败不阻断主流程）==========
                try:
                    from backend.core.base.storage import unified_inventory as ui
                    
                    # 构建 unified_records：从 to_insert 列表提取字段
                    unified_records = []
                    for row_data in to_insert:
                        # to_insert 格式：(path, filename, title, author, protagonist, size, format, index, created_at, modified, cover_url, has_cover)
                        rel_path = row_data[0]
                        filename = row_data[1]
                        title = row_data[2]
                        author = row_data[3]
                        size = row_data[5]
                        fmt = row_data[6]
                        
                        unified_records.append({
                            'rel_path': rel_path,
                            'root': '',  # books 域不区分 root
                            'name': filename or os.path.basename(rel_path),
                            'filename': filename or '',
                            'size': int(size or 0),
                            'mtime': float(row_data[9] or time.time()),  # modified
                            'format': fmt or 'txt',
                            'title': title or '',
                            'author': author or '',
                            'protagonist': row_data[4] or '',
                            'scraped': 0,  # 刚扫描，未刮削
                            'cover_url': row_data[10] or '',
                            'has_cover': int(row_data[11] or 0),
                        })
                    
                    if unified_records:
                        ui.batch_upsert_unified(username, 'book', unified_records)
                except Exception as e:
                    import logging
                    logging.getLogger(__name__).warning(
                        f'Unified inventory dual-write failed for user {username} (books): {e}'
                    )
                # ========== 双写结束 ==========
            finally:
                conn.close()

        _set_scan_progress(username, {
            'status': 'done', 'phase': 'done', 'total': len(found_paths),
            'processed': len(found_paths), 'added': added, 'skipped': skipped,
            'missing': missing, 'total_books': total, 'label': scan_label,
            'started_at': time.time(), 'finished_at': time.time(), 'error': None,
        })
    except Exception as e:
        logger.error(f'scan_books failed: {e}', exc_info=True)
        _set_scan_progress(username, {
            'status': 'failed', 'phase': 'error', 'total': 0, 'processed': 0,
            'added': 0, 'skipped': 0, 'missing': 0, 'label': scan_label,
            'started_at': time.time(), 'finished_at': time.time(), 'error': str(e),
        })


# ============ 下载入库（外部书院等来源，供后台线程调用，FR-8 合规） ============

def save_downloaded_cover(username, rel_path, src_cover):
    """把下载附带的封面图复制为元数据封面约定路径（Bookmetadata/<safe>/<safe>_cover.jpg）。
    该位置被 list_library_books / meta_cover 路由实时识别，书库与书架即显示真实封面。
    无封面/复制失败返回 None，不抛异常。"""
    if not src_cover or not os.path.isfile(src_cover):
        return None
    try:
        safe_base = _safe_base_name(rel_path)
        dst_dir = os.path.join(_get_user_metadata_dir(username), safe_base)
        os.makedirs(dst_dir, exist_ok=True)
        dst = os.path.join(dst_dir, f'{safe_base}_cover.jpg')
        shutil.copyfile(src_cover, dst)
        return dst
    except Exception as e:
        logger.warning('save_downloaded_cover failed for %s: %s', rel_path, e)
        return None


def upsert_downloaded_book(username, rel_path, title, filename=None, author='',
                           description='', tags=None, size=0, fmt='txt', modified=None):
    """下载完成后把书籍 upsert 进 per-user SQLite 主索引（scraped=1、missing=0）。
    path 已存在则补全元数据，否则 INSERT（index=MAX+1）。返回 book id，失败返回 None。"""
    try:
        tag_json = json.dumps([str(t).strip() for t in (tags or []) if str(t).strip()],
                              ensure_ascii=False)
        now = time.time()
        _init_db(username)
        with _db_lock:
            conn = _get_db_conn(username)
            try:
                row = conn.execute('SELECT id FROM books WHERE path=?', (rel_path,)).fetchone()
                if row:
                    conn.execute(
                        'UPDATE books SET title=?, author=?, description=?, tags=?, '
                        'scraped=1, missing=0, updated_at=? WHERE id=?',
                        (title, author, description, tag_json, now, row['id']))
                    bid = row['id']
                else:
                    max_idx = conn.execute('SELECT MAX("index") AS m FROM books').fetchone()['m'] or 0
                    cur = conn.execute(
                        'INSERT INTO books (path, filename, title, author, description, tags, '
                        'size, format, "index", scraped, missing, created_at, modified) '
                        'VALUES (?,?,?,?,?,?,?,?,?,1,0,?,?)',
                        (rel_path, filename or os.path.basename(rel_path), title, author,
                         description, tag_json, size or 0, fmt or 'txt', max_idx + 1,
                         now, modified if modified is not None else now))
                    bid = cur.lastrowid
                conn.commit()
            finally:
                conn.close()
        return bid
    except Exception as e:
        logger.warning('upsert_downloaded_book failed for %s: %s', rel_path, e)
        return None


# ============ 阅读进度（reading_progress 表 + 旧 JSON 一次性迁移） ============

_progress_migrated = set()
_progress_migrate_lock = threading.RLock()


def _ensure_progress_migrated(username):
    """一次性把旧 book_progress.json 导入 reading_progress 表，成功后改名为 .migrated。
    每用户进程内只尝试一次；迁移失败不阻塞（下次不再自动重试，文件保留）。"""
    with _progress_migrate_lock:
        if username in _progress_migrated:
            return
        _progress_migrated.add(username)
        json_path = os.path.join(JOIN_USER_DATA_DIR, username, 'book_progress.json')
        if not os.path.isfile(json_path):
            return
        try:
            with open(json_path, 'r', encoding='utf-8') as f:
                data = json.load(f)
            if isinstance(data, dict) and data:
                now = time.time()
                _init_db(username)
                with _db_lock:
                    conn = _get_db_conn(username)
                    try:
                        for bpath, prog in data.items():
                            if not isinstance(prog, dict):
                                continue
                            conn.execute(
                                'INSERT OR REPLACE INTO reading_progress '
                                '(path, chapter, position, last_read_at, updated_at) VALUES (?,?,?,?,?)',
                                (bpath, int(prog.get('chapter', 0) or 0),
                                 float(prog.get('position', 0) or 0),
                                 prog.get('last_read_at', ''), now))
                        conn.commit()
                    finally:
                        conn.close()
            os.replace(json_path, json_path + '.migrated')
            logger.info('book_progress.json 已迁移至 reading_progress 表: %s', username)
        except Exception as e:
            logger.warning('book_progress.json 迁移失败（忽略，不影响阅读）: %s', e)


def upsert_reading_progress(username, book_path, chapter, position=0, percent=None,
                            total_chapters=None, title=None, last_read_at=''):
    """记录/更新阅读进度（按 path 主键覆盖），失败返回 False。"""
    try:
        _ensure_progress_migrated(username)
        _init_db(username)
        with _db_lock:
            conn = _get_db_conn(username)
            try:
                conn.execute(
                    'INSERT OR REPLACE INTO reading_progress '
                    '(path, chapter, position, percent, total_chapters, title, last_read_at, updated_at) '
                    'VALUES (?,?,?,?,?,?,?,?)',
                    (book_path, int(chapter), float(position or 0),
                     float(percent) if percent is not None else None,
                     int(total_chapters) if total_chapters else None,
                     title or '', last_read_at or time.strftime('%Y-%m-%d %H:%M:%S'),
                     time.time()))
                conn.commit()
            finally:
                conn.close()
        return True
    except Exception as e:
        logger.warning('upsert_reading_progress failed for %s: %s', book_path, e)
        return False


def get_reading_progress(username, book_path):
    """返回单本阅读进度 dict（无记录返回 None）"""
    try:
        _ensure_progress_migrated(username)
        conn = _get_db_conn(username)
        try:
            row = conn.execute('SELECT * FROM reading_progress WHERE path=?', (book_path,)).fetchone()
            return _row_to_dict(row)
        finally:
            conn.close()
    except Exception:
        return None


def get_reading_progress_list(username):
    """返回全部阅读进度（按最近阅读倒序）"""
    try:
        _ensure_progress_migrated(username)
        conn = _get_db_conn(username)
        try:
            rows = conn.execute(
                'SELECT * FROM reading_progress ORDER BY updated_at DESC').fetchall()
            return [_row_to_dict(r) for r in rows]
        finally:
            conn.close()
    except Exception:
        return []


def delete_reading_progress(username, book_path):
    try:
        _ensure_progress_migrated(username)
        with _db_lock:
            conn = _get_db_conn(username)
            try:
                conn.execute('DELETE FROM reading_progress WHERE path=?', (book_path,))
                conn.commit()
            finally:
                conn.close()
        return True
    except Exception as e:
        logger.warning('delete_reading_progress failed for %s: %s', book_path, e)
        return False


# ============ 高级 DB 操作（供 routes 调用，避免 routes 直接接触 sqlite3） ============

def get_books_meta_map(username):
    """返回 {path: row_dict} 字典，仅包含 missing=0 的记录（供 book_list 融合元数据）"""
    try:
        conn = _get_db_conn(username)
        try:
            rows = conn.execute('SELECT * FROM books WHERE missing = 0').fetchall()
        finally:
            conn.close()
        return {_row_to_dict(row)['path']: _row_to_dict(row) for row in rows}
    except Exception:
        return {}


def get_books_count(username):
    """返回 books 表总行数（供 scan_progress 附加 total_books）"""
    try:
        from backend.core.base.storage import unified_inventory as ui
        return ui.count_unified(username, domain='book')
    except Exception:
        return 0


def get_book_by_id(username, bid):
    """按主键查询单本，返回 dict（含解析后的 tags）或 None"""
    from backend.core.base.storage import unified_inventory as ui
    
    # 统一库存没有自增 ID，需要通过行号或遍历查找
    # 这里使用 query_unified + offset 方式模拟
    records = ui.query_unified(username=username, domain='book', limit=bid+1)
    
    if not records or len(records) <= bid:
        return None
    
    rec = records[bid]
    data = {
        'id': bid,
        'path': rec.get('rel_path', ''),
        'filename': rec.get('filename') or rec.get('name', ''),
        'title': rec.get('title') or rec.get('name', ''),
        'author': rec.get('author', ''),
        'protagonist': rec.get('protagonist', ''),
        'description': rec.get('description', ''),
        'tags': _parse_tags(rec.get('tags', '')),
        'size': rec.get('size', 0),
        'format': rec.get('format', ''),
        'index': rec.get('idx'),
        'scraped': bool(rec.get('scraped')),
        'missing': bool(rec.get('missing')),
        'updated_at': rec.get('updated_at'),
        'created_at': rec.get('created_at'),
        'cover_url': rec.get('cover_url', ''),
        'has_cover': bool(rec.get('has_cover')),
    }
    return data


def get_book_raw_by_id(username, bid):
    """按主键查询单本，返回原始 dict（tags 不解析）或 None。供 update_book_meta 获取原始 path。"""
    conn = _get_db_conn(username)
    try:
        row = conn.execute('SELECT * FROM books WHERE id=?', (bid,)).fetchone()
    finally:
        conn.close()
    return _row_to_dict(row)


def get_book_path_format_by_id(username, bid):
    """按主键查询 (path, format)，返回 dict {path, format} 或 None（供 segment_book）"""
    conn = _get_db_conn(username)
    try:
        row = conn.execute('SELECT path, format FROM books WHERE id=?', (bid,)).fetchone()
    finally:
        conn.close()
    return _row_to_dict(row)


def get_all_books_id_path(username):
    """返回所有记录的 [{id, path, filename, title}] 列表（供 check_exist）"""
    conn = _get_db_conn(username)
    try:
        rows = conn.execute('SELECT id, path, filename, title FROM books').fetchall()
    finally:
        conn.close()
    return [_row_to_dict(r) for r in rows]


def get_book_id_by_path(username, path):
    """按书籍相对路径查主键 id，返回 int 或 None（供文件缺失清理定位记录）"""
    conn = _get_db_conn(username)
    try:
        row = conn.execute('SELECT id FROM books WHERE path=?', (path,)).fetchone()
    finally:
        conn.close()
    return row['id'] if row else None


def update_book_meta_in_db(username, bid, title, author, protagonist, description, tags_json, now):
    """更新 books 表的元数据字段（scraped=1）。返回 None。"""
    with _db_lock:
        conn = _get_db_conn(username)
        try:
            conn.execute(
                'UPDATE books SET title=?, author=?, protagonist=?, description=?, tags=?, scraped=1, updated_at=? WHERE id=?',
                (title, author, protagonist, description, tags_json, now, bid)
            )
            conn.commit()
            
            # 双写到统一库存
            try:
                from backend.core.base.storage import unified_inventory as ui
                
                # 获取更新后的记录
                row = conn.execute('SELECT * FROM books WHERE id=?', (bid,)).fetchone()
                if row:
                    book_dict = _row_to_dict(row)
                    record = {
                        'rel_path': book_dict.get('path', ''),
                        'name': book_dict.get('filename', '') or os.path.basename(book_dict.get('path', '')),
                        'filename': book_dict.get('filename', ''),
                        'size': int(book_dict.get('size', 0) or 0),
                        'mtime': float(book_dict.get('modified', 0) or time.time()),
                        'format': book_dict.get('format', ''),
                        'title': title or '',
                        'author': author or '',
                        'protagonist': protagonist or '',
                        'description': description or '',
                        'tags': _parse_tags(tags_json),
                        'scraped': 1,
                        'cover_url': book_dict.get('cover_url', ''),
                        'has_cover': int(book_dict.get('has_cover', 0)),
                        'updated_at': now,
                    }
                    ui.batch_upsert_unified(username, 'book', [record])
            except Exception as e:
                logger.warning(f'Book meta dual-write to unified inventory failed for bid={bid}: {e}')
        finally:
            conn.close()


def delete_book_from_db(username, bid):
    """删除单本记录，返回被删除的 book dict（含 path）或 None（不存在）"""
    with _db_lock:
        conn = _get_db_conn(username)
        try:
            row = conn.execute('SELECT * FROM books WHERE id=?', (bid,)).fetchone()
            if not row:
                return None
            book = _row_to_dict(row)
            conn.execute('DELETE FROM books WHERE id=?', (bid,))
            conn.commit()
            
            # 从统一库存删除
            try:
                from backend.core.base.storage import unified_inventory as ui
                rel_path = book.get('path', '')
                if rel_path:
                    conn_ui = ui.get_conn(username)
                    conn_ui.execute('DELETE FROM unified_files WHERE domain=? AND rel_path=?', ('book', rel_path))
                    conn_ui.commit()
            except Exception as e:
                logger.warning(f'Book delete dual-write to unified inventory failed for bid={bid}: {e}')
        finally:
            conn.close()
    return book


def batch_delete_books(username, ids):
    """批量删除并重排 index。返回被删除的 paths 列表；未找到匹配返回 None。"""
    with _db_lock:
        conn = _get_db_conn(username)
        try:
            placeholders = ','.join('?' * len(ids))
            rows = conn.execute(
                f'SELECT id, path FROM books WHERE id IN ({placeholders})', ids
            ).fetchall()
            if not rows:
                return None
            paths = [r['path'] for r in rows]
            conn.execute(f'DELETE FROM books WHERE id IN ({placeholders})', ids)
            # 重新排序 index 保持连续
            conn.execute('UPDATE books SET "index" = (SELECT COUNT(*) FROM books b2 WHERE b2.id < books.id)')
            conn.commit()
        finally:
            conn.close()
    return paths


def _build_list_where(filters):
    """根据 filters dict 构建 WHERE 子句与参数列表"""
    where = []
    params = []
    keyword = filters.get('keyword', '').strip()
    fmt = filters.get('format', '').strip().lower()
    status = filters.get('status', 'all').strip().lower()
    tag = filters.get('tag', '').strip()

    if keyword:
        where.append('(filename LIKE ? OR title LIKE ? OR author LIKE ? OR protagonist LIKE ?)')
        kw = f'%{keyword}%'
        params.extend([kw, kw, kw, kw])
    if fmt:
        where.append('format = ?')
        params.append(fmt)
    if status == 'scraped':
        where.append('scraped = 1')
    elif status == 'unscraped':
        where.append('scraped = 0')
    elif status == 'missing':
        where.append('missing = 1')
    if tag:
        where.append('tags LIKE ?')
        params.append(f'%{tag}%')
    genre = filters.get('genre', '').strip()
    if genre:
        if genre == '未分类':
            # 未刮削，或刮削了但无题材标签
            where.append('(scraped = 0 OR tags IS NULL OR tags = ? OR tags = ?)')
            params.extend(['[]', ''])
        else:
            safe = genre.replace('\\', '\\\\').replace('%', '\\%').replace('_', '\\_')
            where.append("tags LIKE ? ESCAPE '\\'")
            params.append('%"' + safe + '"%')

    where_clause = (' WHERE ' + ' AND '.join(where)) if where else ''
    return where_clause, params


def list_books_paginated(username, filters, sort, order, page, size):
    """分页查询书籍列表，返回 (items, total, pages)"""
    if sort not in _SORT_WHITELIST:
        sort = 'index'
    if order not in ('asc', 'desc'):
        order = 'asc'

    where_clause, params = _build_list_where(filters)
    conn = _get_db_conn(username)
    try:
        total = conn.execute(
            f'SELECT COUNT(*) AS c FROM books{where_clause}', params
        ).fetchone()['c']
        pages = (total + size - 1) // size if total > 0 else 0
        offset = (page - 1) * size
        rows = conn.execute(
            f'SELECT * FROM books{where_clause} ORDER BY "{sort}" {order.upper()} LIMIT ? OFFSET ?',
            params + [size, offset]
        ).fetchall()
    finally:
        conn.close()

    items = []
    for r in rows:
        item = _row_to_dict(r)
        item['tags'] = _parse_tags(item.get('tags'))
        items.append(item)
    return items, total, pages


# 书城列表专用：从索引表读取，按前端固定字段形状返回（与 os.walk 版字段一致）
_LIBRARY_SORT_WHITELIST = {'name', 'size', 'modified', 'title', 'author', 'index'}


def list_library_books(username, filters, sort, order, page, size):
    """书城主列表：基于 books 索引表的服务端分页查询。

    返回 (items, total, pages)，items 字段形状与旧 os.walk 版完全一致：
    name / path / size / modified / cover / has_cover / title / author /
    description / tags / scraped / format

    封面 URL 实时补算（基于已刮削元数据封面文件存在性），避免打开 EPUB 压缩包。
    """
    # 排序白名单（仅允许索引列；rating/status 为书架派生字段，由前端分页内处理）
    if sort not in _LIBRARY_SORT_WHITELIST:
        sort = 'index'
    if order not in ('asc', 'desc'):
        order = 'asc'

    where_clause, params = _build_list_where(filters)
    conn = _get_db_conn(username)
    try:
        total = conn.execute(
            f'SELECT COUNT(*) AS c FROM books{where_clause}', params
        ).fetchone()['c']
        pages = (total + size - 1) // size if total > 0 else 0
        offset = (page - 1) * size
        rows = conn.execute(
            f'SELECT * FROM books{where_clause} ORDER BY "{sort}" {order.upper()} LIMIT ? OFFSET ?',
            params + [size, offset]
        ).fetchall()
    finally:
        conn.close()

    meta_dir = _get_user_metadata_dir(username)
    items = []
    for r in rows:
        d = _row_to_dict(r)
        path = d.get('path')
        # 实时补算封面（已刮削元数据封面优先）
        safe_base = _safe_base_name(path)
        meta_cover = os.path.join(meta_dir, safe_base, f'{safe_base}_cover.jpg')
        if os.path.isfile(meta_cover):
            cover_url = f'/api/books/meta_cover/{quote(path)}'
            has_cover = True
        else:
            cover_url = d.get('cover_url') or '/icons/book_cover_modern.svg'
            has_cover = bool(d.get('has_cover'))
        items.append({
            'name': d.get('filename') or '',
            'path': path,
            'size': d.get('size') or 0,
            'modified': d.get('modified') or 0,
            'cover': cover_url,
            'has_cover': has_cover,
            'title': d.get('title') or d.get('filename') or '',
            'author': d.get('author') or '',
            'description': d.get('description') or '',
            'tags': _parse_tags(d.get('tags')),
            'scraped': bool(d.get('scraped')),
            'format': d.get('format') or '',
            'type': (_parse_tags(d.get('tags')) or ['未分类'])[0],
        })
    return items, total, pages


def list_book_genres(username):
    """返回书籍索引中的全部题材标签（去重排序），首项固定为「未分类」。"""
    conn = _get_db_conn(username)
    try:
        rows = conn.execute('SELECT tags FROM books').fetchall()
    finally:
        conn.close()
    genres = set()
    for r in rows:
        for t in _parse_tags(r['tags']):
            if t:
                genres.add(t)
    return ['未分类'] + sorted(genres, key=lambda x: x)


def list_books_for_export(username, filters, sort, order):
    """查询全量书籍列表（CSV 导出用），返回 items 列表"""
    if sort not in _SORT_WHITELIST:
        sort = 'index'
    if order not in ('asc', 'desc'):
        order = 'asc'

    where_clause, params = _build_list_where(filters)
    conn = _get_db_conn(username)
    try:
        rows = conn.execute(
            f'SELECT * FROM books{where_clause} ORDER BY "{sort}" {order.upper()}',
            params
        ).fetchall()
    finally:
        conn.close()

    items = []
    for r in rows:
        item = _row_to_dict(r)
        item['tags'] = _parse_tags(item.get('tags'))
        items.append(item)
    return items


def build_books_csv(items):
    """将书籍列表转为 CSV 字符串（带 UTF-8 BOM），供 routes 导出"""
    output = __import__('io').StringIO()
    writer = csv.writer(output)
    writer.writerow(['ID', '路径', '文件名', '标题', '作者', '主角', '简介', '标签',
                     '大小', '格式', '索引', '已爬取', '缺失', '更新时间', '创建时间'])
    for item in items:
        tag_list = _parse_tags(item.get('tags')) if isinstance(item.get('tags'), str) else (item.get('tags') or [])
        writer.writerow([
            item.get('id'), item.get('path'), item.get('filename'),
            item.get('title', ''), item.get('author', ''), item.get('protagonist', ''),
            item.get('description', ''),
            '; '.join(tag_list) if tag_list else '',
            item.get('size'), item.get('format'),
            item.get('index'), item.get('scraped'), item.get('missing'),
            item.get('updated_at'), item.get('created_at')
        ])
    return '\ufeff' + output.getvalue()


# ============ 统一库存适配器（Phase 2） ============

def list_library_books_unified(username, filters, sort, order, page, size):
    """基于统一库存的书城主列表查询。
    
    替代 list_library_books()，从 unified_inventory.db 读取数据。
    返回 (items, total, pages)，字段形状与旧版完全一致。
    """
    from backend.core.base.storage import unified_inventory as ui
    
    # 映射排序字段
    sort_map = {
        'name': 'name',
        'size': 'size',
        'modified': 'mtime',
        'title': 'title',
        'author': 'author',
        'index': 'idx',
    }
    sort_field = sort_map.get(sort, 'idx')
    
    # 构建过滤器
    ui_filters = {}
    keyword = filters.get('keyword', '').strip()
    fmt = filters.get('format', '').strip().lower()
    status = filters.get('status', 'all').strip().lower()
    tag = filters.get('tag', '').strip()
    genre = filters.get('genre', '').strip()
    
    if keyword:
        ui_filters['keyword'] = keyword
    if fmt:
        ui_filters['format'] = fmt
    
    # 状态过滤映射
    if status == 'scraped':
        ui_filters['scraped'] = 1
    elif status == 'unscraped':
        ui_filters['scraped'] = 0
    elif status == 'missing':
        # 统一库存没有 missing 字段，需要后处理过滤
        pass
    
    # 标签/题材过滤
    if tag:
        ui_filters['tag_search'] = tag
    if genre and genre != '未分类':
        ui_filters['tag_search'] = genre
    
    # 查询总数
    total = ui.count_unified(username, domain='book', filters=ui_filters if ui_filters else None)
    
    # 分页查询
    offset = (page - 1) * size
    records = ui.query_unified(
        username=username,
        domain='book',
        filters=ui_filters if ui_filters else None,
        sort_by=sort_field,
        sort_order=order.upper(),
        limit=size,
        offset=offset
    )
    
    pages = (total + size - 1) // size if total > 0 else 0
    
    # 转换为前端兼容格式
    meta_dir = _get_user_metadata_dir(username)
    items = []
    for rec in records:
        path = rec.get('rel_path', '')
        safe_base = _safe_base_name(path)
        
        # 实时补算封面
        meta_cover = os.path.join(meta_dir, safe_base, f'{safe_base}_cover.jpg')
        if os.path.isfile(meta_cover):
            cover_url = f'/api/books/meta_cover/{quote(path)}'
            has_cover = True
        else:
            cover_url = rec.get('cover_url') or '/icons/book_cover_modern.svg'
            has_cover = bool(rec.get('has_cover'))
        
        # 解析 tags（统一库存存储为 JSON 字符串）
        tags_raw = rec.get('tags', '')
        tags = _parse_tags(tags_raw)
        
        items.append({
            'name': rec.get('name') or rec.get('filename') or '',
            'path': path,
            'size': rec.get('size') or 0,
            'modified': rec.get('mtime') or 0,
            'cover': cover_url,
            'has_cover': has_cover,
            'title': rec.get('title') or rec.get('name') or '',
            'author': rec.get('author') or '',
            'description': rec.get('description') or '',
            'tags': tags,
            'scraped': bool(rec.get('scraped')),
            'format': rec.get('format') or '',
            'type': (tags or ['未分类'])[0],
        })
    
    # 如果过滤了 missing=1，需要后处理（因为统一库存没有此字段）
    if status == 'missing':
        # TODO: 需要从文件系统检查文件是否存在，或依赖 type_specific_meta 中的标记
        # 暂时返回空列表，等待后续完善
        items = []
        total = 0
        pages = 0
    
    # 处理"未分类"特殊逻辑
    if genre == '未分类':
        items = [
            item for item in items
            if not item['scraped'] or not item['tags'] or item['tags'] == ['未分类']
        ]
        total = len(items)
        pages = (total + size - 1) // size if total > 0 else 0
        items = items[:size]  # 重新分页
    
    return items, total, pages


def list_book_genres_unified(username):
    """基于统一库存的题材标签提取。
    
    替代 list_book_genres()，从 unified_inventory.db 读取所有书籍的 tags 字段。
    返回去重排序后的标签列表，首项固定为「未分类」。
    """
    from backend.core.base.storage import unified_inventory as ui
    
    # 查询所有书籍记录（不分页，限制最大数量防止内存溢出）
    records = ui.query_unified(
        username=username,
        domain='book',
        limit=100000,
        offset=0
    )
    
    genres = set()
    for rec in records:
        tags_raw = rec.get('tags', '')
        tags = _parse_tags(tags_raw)
        for t in tags:
            if t:
                genres.add(t)
    
    return ['未分类'] + sorted(genres, key=lambda x: x)


def get_reading_progress_unified(username, book_path):
    """从统一库存获取阅读进度。
    
    替代 get_reading_progress()，从 user_progress 表读取。
    """
    from backend.core.base.storage import unified_inventory as ui
    
    progress = ui.get_progress(username, domain='book', rel_path=book_path)
    return progress


def get_reading_progress_list_unified(username):
    """从统一库存获取全部阅读进度。
    
    替代 get_reading_progress_list()，从 user_progress 表读取。
    """
    from backend.core.base.storage import unified_inventory as ui
    
    # 统一库存目前没有批量查询进度的接口，需要扩展
    # 暂时返回空列表，等待后续实现
    return []



# ============ 路径键迁移（文件移动/复制后调用） ============

def _relocate_meta_dir(username, old_path, new_path, copy=False):
    """把书籍元数据目录 Bookmetadata/{safe_base}/ 平移到新路径对应的目录名。

    safe_base 含「去扩展名路径」与 sha1(path) 前缀 ⇒ 文件一移动目录名就变，
    不迁移的话封面/简介 JSON 全部读不到（表现为封面丢失、简介变空）。
    """
    src = os.path.join(_get_user_metadata_dir(username), _safe_base_name(old_path))
    dst = os.path.join(_get_user_metadata_dir(username), _safe_base_name(new_path))
    if not os.path.isdir(src) or os.path.abspath(src) == os.path.abspath(dst):
        return False
    try:
        if os.path.isdir(dst):
            return False  # 目标已存在，交给后续保存覆盖，不合并（避免双份冲突）
        if copy:
            shutil.copytree(src, dst, dirs_exist_ok=True)
        else:
            shutil.move(src, dst)
        return True
    except OSError:
        return False


def relocate_paths(username, old_rel, new_rel, is_dir=False, copy=False):
    """书架索引 / 阅读进度 / 元数据目录随文件移动（目录移动时按前缀批量处理）。

    为什么需要：books.path 与 reading_progress.path 都是路径键，移动后不同步
    → 卡片消失（或变成"缺失"）、读到一半的进度归零，且没有任何报错。

    Returns:
        {'books': n, 'progress': n, 'meta_dirs': n}
    """
    from backend.core.base.storage.path_keys import path_key_pairs, shift_any

    stat = {'books': 0, 'progress': 0, 'meta_dirs': 0}
    if not (username and old_rel and new_rel):
        return stat
    pairs = path_key_pairs(old_rel, new_rel)
    _init_db(username)
    db_path = _get_db_path(username)
    with _db_lock:
        conn = sqlite3.connect(db_path)
        conn.row_factory = sqlite3.Row
        try:
            # ---- books 表 ----
            rows = conn.execute('SELECT * FROM books').fetchall()
            for row in rows:
                rec = dict(row)
                old_path = rec.get('path') or ''
                hit, np = shift_any(old_path, pairs, is_dir)
                if hit is None or np == old_path:
                    continue
                if copy:
                    rec.pop('id', None)
                    rec['path'] = np
                    cols = list(rec.keys())
                    conn.execute(
                        'INSERT OR REPLACE INTO books ({}) VALUES ({})'.format(
                            ','.join(cols), ','.join(['?'] * len(cols))),
                        [rec[c] for c in cols])
                else:
                    conn.execute('UPDATE OR REPLACE books SET path=? WHERE id=?',
                                 (np, rec.get('id')))
                if _relocate_meta_dir(username, old_path, np, copy):
                    stat['meta_dirs'] += 1
                stat['books'] += 1

            # ---- reading_progress 表（path 为主键）----
            for row in conn.execute('SELECT * FROM reading_progress').fetchall():
                prec = dict(row)
                old_path = prec.get('path') or ''
                hit, np = shift_any(old_path, pairs, is_dir)
                if hit is None or np == old_path:
                    continue
                cols = list(prec.keys())
                if copy:
                    conn.execute(
                        'INSERT OR REPLACE INTO reading_progress ({}) VALUES ({})'.format(
                            ','.join(cols), ','.join(['?'] * len(cols))),
                        [prec[c] for c in cols])
                else:
                    conn.execute(
                        'UPDATE OR REPLACE reading_progress SET path=? WHERE path=?',
                        (np, old_path))
                stat['progress'] += 1

            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()
    return stat
