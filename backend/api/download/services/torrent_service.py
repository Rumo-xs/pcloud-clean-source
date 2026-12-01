"""种子文件管理服务：bencode 解析 + SQLite 数据库操作 + 文件扫描 + 导出工具。

FR-8 合规：services 层 0 Flask 导入。所有 sqlite3 操作集中于此模块，
routes/torrent.py 仅调用本模块的查询函数，不直接使用 sqlite3。

数据库路径通过 username 参数传入，不依赖 Flask session。
"""
import os
import time
import sqlite3
import logging
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed

from src.base.paths import JOIN_USER_DATA_DIR
from src.core.file.tree_search import search_tree, strip_base_prefix

logger = logging.getLogger('torrent')

TORRENT_EXTS = tuple(ext.lower() for ext in ['.torrent'])

FILE_TYPE_CATEGORIES = {
    'video': ['.mp4', '.avi', '.mkv', '.mov', '.wmv', '.flv', '.webm', '.m4v', '.mpg', '.mpeg', '.ts', '.m2ts', '.3gp', '.rmvb'],
    'image': ['.jpg', '.jpeg', '.png', '.gif', '.webp', '.bmp', '.svg', '.ico', '.tiff', '.tif'],
    'archive': ['.zip', '.rar', '.7z', '.tar', '.gz', '.bz2', '.xz', '.iso'],
}

_torrent_cache = {}
_torrent_cache_lock = threading.Lock()

_parse_progress = {}
_parse_progress_lock = threading.Lock()


# ========== 文件类型过滤 ==========

def _build_file_type_filter(file_type):
    """根据文件类型构建 SQL 过滤条件（返回 (where_clause, params)）"""
    file_type = (file_type or '').strip().lower()
    if not file_type or file_type == 'all':
        return '', []

    if file_type == 'other':
        all_exts = []
        for exts in FILE_TYPE_CATEGORIES.values():
            all_exts.extend(exts)
        conditions = []
        params = []
        for ext in all_exts:
            conditions.append('LOWER(f.file_name) NOT LIKE ?')
            params.append(f'%{ext}')
        return f"AND ({' AND '.join(conditions)})", params

    exts = FILE_TYPE_CATEGORIES.get(file_type)
    if not exts:
        return '', []

    conditions = []
    params = []
    for ext in exts:
        conditions.append('LOWER(f.file_name) LIKE ?')
        params.append(f'%{ext}')
    return f"AND ({' OR '.join(conditions)})", params


# ========== 种子文件解析（bencode）==========

def _parse_torrent_file(torrent_path):
    """本地解析种子文件（bencode 格式）

    返回:
        {
            'name': '种子名称',
            'size': 总字节数,
            'files': [{'name': '文件路径', 'size': 字节数, 'index': 索引}, ...]
        }
        解析失败返回 None
    """
    try:
        with open(torrent_path, 'rb') as f:
            raw = f.read()

        data, _ = _bdecode(raw, 0)
        if not isinstance(data, dict):
            return None

        info = data.get(b'info', {})
        if not isinstance(info, dict):
            return None

        name = ''
        if b'name' in info:
            name_bytes = info[b'name']
            if isinstance(name_bytes, bytes):
                name = name_bytes.decode('utf-8', errors='replace')

        files = []
        total_size = 0

        if b'files' in info:
            for idx, f_info in enumerate(info[b'files']):
                if not isinstance(f_info, dict):
                    continue
                f_length = f_info.get(b'length', 0)
                f_path_parts = f_info.get(b'path', [])
                path_parts = []
                for part in f_path_parts:
                    if isinstance(part, bytes):
                        path_parts.append(part.decode('utf-8', errors='replace'))
                    else:
                        path_parts.append(str(part))
                f_name = '/'.join(path_parts) if path_parts else f'file_{idx}'

                files.append({
                    'name': f_name,
                    'size': f_length,
                    'index': idx
                })
                total_size += f_length
        elif b'length' in info:
            f_length = info[b'length']
            files.append({
                'name': name or 'file',
                'size': f_length,
                'index': 0
            })
            total_size = f_length
        else:
            return None

        return {
            'name': name,
            'size': total_size,
            'files': files,
        }
    except Exception as e:
        logger.error(f'解析种子文件失败: {e}')
        return None


def _bdecode(data, pos):
    """bencode 解码器

    返回: (decoded_value, new_pos)
    """
    if pos >= len(data):
        return None, pos

    c = data[pos:pos+1]

    if c == b'i':
        end = data.index(b'e', pos + 1)
        num_str = data[pos+1:end]
        try:
            return int(num_str), end + 1
        except ValueError:
            return 0, end + 1

    if c == b'l':
        items = []
        pos += 1
        while pos < len(data) and data[pos:pos+1] != b'e':
            val, pos = _bdecode(data, pos)
            items.append(val)
        return items, pos + 1

    if c == b'd':
        items = {}
        pos += 1
        while pos < len(data) and data[pos:pos+1] != b'e':
            key, pos = _bdecode(data, pos)
            val, pos = _bdecode(data, pos)
            if key is not None:
                items[key] = val
        return items, pos + 1

    if c.isdigit():
        colon = data.index(b':', pos)
        length = int(data[pos:colon])
        start = colon + 1
        return data[start:start+length], start + length

    return None, pos + 1


# ========== 文件扫描 ==========

def _scan_torrents(abs_base, prefix):
    """递归扫描指定目录下的种子文件（遍历统一委托 tree_search.search_tree）"""
    if not os.path.isdir(abs_base):
        return []
    items = search_tree([(abs_base, prefix)], '', exts=TORRENT_EXTS, dirs=False,
                        timeout=3600.0, max_results=10 ** 9)
    results = []
    for it in items:
        path = it['path']
        inner = strip_base_prefix(path)
        results.append({
            'id': path,
            'name': it['name'],
            'path': path,
            'size': it.get('size', 0),
            'mtime': it.get('modified', 0),
            'full_path': os.path.join(abs_base, inner.replace('/', os.sep))
        })
    return results


# ========== 缓存管理 ==========

def get_torrent_cache(username):
    """获取用户的种子缓存"""
    with _torrent_cache_lock:
        return _torrent_cache.get(username)


def set_torrent_cache(username, torrents):
    """设置用户的种子缓存"""
    with _torrent_cache_lock:
        _torrent_cache[username] = torrents


# ========== 解析进度 ==========

def get_parse_progress(username):
    """获取解析进度"""
    with _parse_progress_lock:
        return _parse_progress.get(username)


def is_parse_running(username):
    """检查是否有解析任务在运行"""
    with _parse_progress_lock:
        prog = _parse_progress.get(username)
        return prog is not None and prog.get('status') == 'running'


# ========== SQLite 数据库操作 ==========

def _get_btdata_db_path(username):
    """获取用户的 btdata 数据库路径"""
    db_dir = os.path.join(JOIN_USER_DATA_DIR, username, 'Btdata')
    os.makedirs(db_dir, exist_ok=True)
    return os.path.abspath(os.path.join(db_dir, 'btdata.ab'))


def _init_btdata_db(db_path):
    """初始化 SQLite 数据库（表结构）"""
    conn = sqlite3.connect(db_path, check_same_thread=False)
    conn.execute('PRAGMA journal_mode=WAL')
    conn.execute('PRAGMA synchronous=NORMAL')
    conn.execute('PRAGMA cache_size=-65536')
    conn.execute('''
        CREATE TABLE IF NOT EXISTS torrents (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            torrent_path TEXT UNIQUE,
            torrent_name TEXT,
            total_size INTEGER DEFAULT 0,
            file_count INTEGER DEFAULT 0,
            parsed_at REAL DEFAULT 0
        )
    ''')
    conn.execute('''
        CREATE TABLE IF NOT EXISTS files (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            torrent_id INTEGER,
            file_name TEXT,
            file_size INTEGER DEFAULT 0,
            file_index INTEGER DEFAULT 0,
            parsed_at REAL DEFAULT 0,
            FOREIGN KEY (torrent_id) REFERENCES torrents(id) ON DELETE CASCADE
        )
    ''')
    conn.execute('CREATE INDEX IF NOT EXISTS idx_files_name ON files(file_name)')
    conn.execute('CREATE INDEX IF NOT EXISTS idx_files_torrent ON files(torrent_id)')
    conn.commit()
    return conn


def _get_btdata_conn(username):
    """获取数据库连接"""
    db_path = _get_btdata_db_path(username)
    if not os.path.isfile(db_path):
        return _init_btdata_db(db_path)
    conn = sqlite3.connect(db_path, check_same_thread=False)
    conn.execute('PRAGMA journal_mode=WAL')
    conn.execute('PRAGMA synchronous=NORMAL')
    conn.execute('PRAGMA cache_size=-65536')
    return conn


def db_exists(username):
    """检查数据库是否存在"""
    db_path = _get_btdata_db_path(username)
    return os.path.isfile(db_path)


def _do_parse_all_torrents(username, torrents):
    """后台批量解析所有种子并写入 btdata.ab"""
    db_path = _get_btdata_db_path(username)
    os.makedirs(os.path.dirname(db_path), exist_ok=True)

    with _parse_progress_lock:
        _parse_progress[username] = {
            'status': 'running',
            'total': len(torrents),
            'done': 0,
            'success': 0,
            'failed': 0,
            'message': '开始解析...',
            'updated_at': time.time()
        }

    try:
        conn = sqlite3.connect(db_path, check_same_thread=False)
        conn.execute('PRAGMA journal_mode=WAL')
        conn.execute('PRAGMA synchronous=NORMAL')
        conn.execute('PRAGMA cache_size=-65536')
        conn.execute('''
            CREATE TABLE IF NOT EXISTS torrents (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                torrent_path TEXT UNIQUE,
                torrent_name TEXT,
                total_size INTEGER DEFAULT 0,
                file_count INTEGER DEFAULT 0,
                parsed_at REAL DEFAULT 0
            )
        ''')
        conn.execute('''
            CREATE TABLE IF NOT EXISTS files (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                torrent_id INTEGER,
                file_name TEXT,
                file_size INTEGER DEFAULT 0,
                file_index INTEGER DEFAULT 0,
                parsed_at REAL DEFAULT 0,
                FOREIGN KEY (torrent_id) REFERENCES torrents(id) ON DELETE CASCADE
            )
        ''')
        conn.execute('CREATE INDEX IF NOT EXISTS idx_files_name ON files(file_name)')
        conn.execute('CREATE INDEX IF NOT EXISTS idx_files_torrent ON files(torrent_id)')
        conn.commit()

        total = len(torrents)
        success = 0
        failed = 0
        now = time.time()

        parsed_results = []

        def worker(t):
            rel_path = t.get('path') or t.get('full_path', '')
            full_path = t.get('full_path') or t.get('path', '')
            try:
                parsed = _parse_torrent_file(full_path)
                if not parsed:
                    return {'ok': False, 'path': rel_path, 'error': '解析失败'}
                return {
                    'ok': True,
                    'path': rel_path,
                    'name': parsed.get('name') or t.get('name', ''),
                    'size': parsed.get('size', 0),
                    'files': parsed.get('files', [])
                }
            except Exception as e:
                return {'ok': False, 'path': rel_path, 'error': str(e)}

        batch_size = max(1, total // 100)
        with ThreadPoolExecutor(max_workers=16) as executor:
            future_to_torrent = {executor.submit(worker, t): t for t in torrents}
            for idx, future in enumerate(as_completed(future_to_torrent), start=1):
                result = future.result()
                if result['ok']:
                    parsed_results.append(result)
                    success += 1
                else:
                    failed += 1

                if idx % batch_size == 0 or idx == total:
                    with _parse_progress_lock:
                        _parse_progress[username] = {
                            'status': 'running',
                            'total': total,
                            'done': idx,
                            'success': success,
                            'failed': failed,
                            'message': f'正在解析 {idx}/{total}，成功 {success}，失败 {failed}',
                            'updated_at': time.time()
                        }

        with _parse_progress_lock:
            _parse_progress[username] = {
                'status': 'running',
                'total': total,
                'done': total,
                'success': success,
                'failed': failed,
                'message': f'解析完成 {success} 个，正在写入数据库...',
                'updated_at': time.time()
            }

        conn.execute('DELETE FROM files')
        conn.execute('DELETE FROM torrents')
        conn.commit()

        if parsed_results:
            torrent_rows = [(r['path'], r['name'], r['size'], len(r['files']), now) for r in parsed_results]
            conn.executemany(
                'INSERT INTO torrents (torrent_path, torrent_name, total_size, file_count, parsed_at) VALUES (?, ?, ?, ?, ?)',
                torrent_rows
            )
            conn.commit()
            
            # ========== 双写到统一库存（零风险：失败不阻断主流程）==========
            try:
                from backend.core.base.storage import unified_inventory as ui
                
                unified_records = []
                for r in parsed_results:
                    # parsed_results 格式：{'path', 'name', 'size', 'files': [...]}
                    rel_path = r['path']
                    
                    unified_records.append({
                        'rel_path': rel_path,
                        'root': '',  # torrent 域不区分 root
                        'name': r.get('name', os.path.basename(rel_path)),
                        'filename': os.path.basename(rel_path),
                        'size': int(r.get('size', 0) or 0),
                        'mtime': float(r.get('parsed_at', time.time()) or time.time()),
                        'format': 'torrent',
                        'total_size': int(r.get('size', 0) or 0),
                        'file_count': len(r.get('files', [])),
                        'scraped': 1,  # 已解析
                    })
                
                if unified_records:
                    ui.batch_upsert_unified(username, 'torrent', unified_records)
            except Exception as e:
                import logging
                logging.getLogger(__name__).warning(
                    f'Unified inventory dual-write failed for user {username} (torrents): {e}'
                )
            # ========== 双写结束 ==========

            id_map = {}
            for row in conn.execute('SELECT id, torrent_path FROM torrents'):
                id_map[row[1]] = row[0]

            file_rows = []
            for r in parsed_results:
                torrent_id = id_map.get(r['path'])
                if not torrent_id:
                    continue
                for f in r['files']:
                    file_rows.append((torrent_id, f.get('name', ''), f.get('size', 0), f.get('index', 0), now))

            if file_rows:
                conn.executemany(
                    'INSERT INTO files (torrent_id, file_name, file_size, file_index, parsed_at) VALUES (?, ?, ?, ?, ?)',
                    file_rows
                )
                conn.commit()

        conn.execute('PRAGMA wal_checkpoint(TRUNCATE)')
        conn.close()

        with _parse_progress_lock:
            _parse_progress[username] = {
                'status': 'done',
                'total': total,
                'done': total,
                'success': success,
                'failed': failed,
                'message': f'解析完成：成功 {success}，失败 {failed}',
                'updated_at': time.time()
            }
    except Exception as e:
        logger.error(f'批量解析种子失败: {e}')
        with _parse_progress_lock:
            _parse_progress[username] = {
                'status': 'error',
                'total': len(torrents),
                'done': 0,
                'success': 0,
                'failed': 0,
                'message': f'解析异常: {e}',
                'updated_at': time.time()
            }


# ========== 数据库查询函数（供 routes 调用）==========

def query_torrent_files(username, torrent_path, page, per_page):
    """获取指定种子内部的所有文件（分页）"""
    db_path = _get_btdata_db_path(username)
    if not os.path.isfile(db_path):
        return {'success': False, 'error': '数据库不存在，请先解析种子'}

    conn = sqlite3.connect(db_path, check_same_thread=False)
    try:
        torrent = conn.execute(
            'SELECT id, torrent_name, total_size, file_count FROM torrents WHERE torrent_path=?',
            (torrent_path,)
        ).fetchone()
        if not torrent:
            return {'success': False, 'error': '未找到该种子，请重新解析'}

        torrent_id, torrent_name, total_size, file_count = torrent
        total = file_count or 0
        start = (page - 1) * per_page

        rows = conn.execute(
            'SELECT file_name, file_size, file_index FROM files '
            'WHERE torrent_id=? ORDER BY file_index LIMIT ? OFFSET ?',
            (torrent_id, per_page, start)
        ).fetchall()

        files = []
        for idx, row in enumerate(rows, start=start + 1):
            files.append({
                'index': idx,
                'file_name': row[0],
                'file_size': row[1],
                'file_index': row[2]
            })

        total_pages = (total + per_page - 1) // per_page if per_page > 0 else 1
        return {
            'success': True,
            'torrent_path': torrent_path,
            'torrent_name': torrent_name,
            'total_size': total_size,
            'file_count': total,
            'files': files,
            'total': total,
            'page': page,
            'per_page': per_page,
            'total_pages': total_pages
        }
    finally:
        conn.close()


def query_search_files(username, keyword, page, per_page):
    """在已解析的种子数据库中搜索文件"""
    if not keyword:
        return {'success': True, 'files': [], 'total': 0, 'page': page, 'per_page': per_page, 'total_pages': 0}

    db_path = _get_btdata_db_path(username)
    if not os.path.isfile(db_path):
        return {'success': False, 'error': '数据库不存在，请先解析种子'}

    conn = sqlite3.connect(db_path, check_same_thread=False)
    try:
        like = f'%{keyword}%'
        total = conn.execute(
            'SELECT COUNT(*) FROM files f JOIN torrents t ON f.torrent_id=t.id WHERE f.file_name LIKE ?',
            (like,)
        ).fetchone()[0]

        start = (page - 1) * per_page
        rows = conn.execute(
            'SELECT f.file_name, f.file_size, t.torrent_path, t.torrent_name '
            'FROM files f JOIN torrents t ON f.torrent_id=t.id '
            'WHERE f.file_name LIKE ? '
            'ORDER BY f.file_name '
            'LIMIT ? OFFSET ?',
            (like, per_page, start)
        ).fetchall()

        files = []
        for idx, row in enumerate(rows, start=start + 1):
            files.append({
                'index': idx,
                'file_name': row[0],
                'file_size': row[1],
                'torrent_path': row[2],
                'torrent_name': row[3]
            })

        total_pages = (total + per_page - 1) // per_page if per_page > 0 else 1
        return {
            'success': True,
            'files': files,
            'total': total,
            'page': page,
            'per_page': per_page,
            'total_pages': total_pages
        }
    finally:
        conn.close()


def query_all_files(username, page, per_page, file_type):
    """获取所有种子文件，按文件名去重"""
    db_path = _get_btdata_db_path(username)
    if not os.path.isfile(db_path):
        return {'success': False, 'error': '数据库不存在，请先解析种子'}

    type_filter, type_params = _build_file_type_filter(file_type)

    conn = sqlite3.connect(db_path, check_same_thread=False)
    try:
        total_sql = (
            'SELECT COUNT(DISTINCT f.file_name) FROM files f '
            'WHERE f.id IN (SELECT MIN(id) FROM files GROUP BY file_name) ' + type_filter
        )
        total = conn.execute(total_sql, type_params).fetchone()[0]

        start = (page - 1) * per_page
        rows = conn.execute(
            'SELECT f.file_name, f.file_size, t.torrent_path, t.torrent_name '
            'FROM files f JOIN torrents t ON f.torrent_id=t.id '
            'WHERE f.id IN (SELECT MIN(id) FROM files GROUP BY file_name) '
            + type_filter + ' '
            'ORDER BY f.file_name '
            'LIMIT ? OFFSET ?',
            type_params + [per_page, start]
        ).fetchall()

        files = []
        for idx, row in enumerate(rows, start=start + 1):
            files.append({
                'index': idx,
                'file_name': row[0],
                'file_size': row[1],
                'torrent_path': row[2],
                'torrent_name': row[3]
            })

        total_pages = (total + per_page - 1) // per_page if per_page > 0 else 1
        return {
            'success': True,
            'files': files,
            'total': total,
            'page': page,
            'per_page': per_page,
            'total_pages': total_pages
        }
    finally:
        conn.close()


def query_export_table2(username, torrent_path):
    """导出表二数据：指定种子内部文件列表"""
    db_path = _get_btdata_db_path(username)
    if not os.path.isfile(db_path):
        return None

    conn = sqlite3.connect(db_path, check_same_thread=False)
    try:
        torrent = conn.execute(
            'SELECT id, torrent_name, total_size, file_count FROM torrents WHERE torrent_path=?',
            (torrent_path,)
        ).fetchone()
        if not torrent:
            return None

        torrent_id, torrent_name, total_size, file_count = torrent
        rows = conn.execute(
            'SELECT file_name, file_size, file_index FROM files WHERE torrent_id=? ORDER BY file_index',
            (torrent_id,)
        ).fetchall()

        files = []
        for row in rows:
            files.append({
                'file_name': row[0],
                'file_size': row[1],
                'file_index': row[2]
            })
        return {
            'torrent_name': torrent_name,
            'total_size': total_size,
            'file_count': file_count,
            'files': files,
        }
    finally:
        conn.close()


def query_export_table2_all(username, file_type):
    """导出所有种子文件去重汇总数据"""
    db_path = _get_btdata_db_path(username)
    if not os.path.isfile(db_path):
        return None

    type_filter, type_params = _build_file_type_filter(file_type)

    conn = sqlite3.connect(db_path, check_same_thread=False)
    try:
        rows = conn.execute(
            'SELECT f.file_name, f.file_size, t.torrent_path, t.torrent_name '
            'FROM files f JOIN torrents t ON f.torrent_id=t.id '
            'WHERE f.id IN (SELECT MIN(id) FROM files GROUP BY file_name) '
            + type_filter + ' '
            'ORDER BY f.file_name',
            type_params
        ).fetchall()

        files = []
        for row in rows:
            files.append({
                'file_name': row[0],
                'file_size': row[1],
                'torrent_path': row[2],
                'torrent_name': row[3]
            })
        return files
    finally:
        conn.close()


# ========== 导出工具函数 ==========

def _format_bytes_for_export(b):
    """格式化为人类可读大小"""
    if b is None or b == '' or b == 0:
        return '0 B'
    b = int(b)
    if b < 1024:
        return str(b) + ' B'
    if b < 1024 * 1024:
        return f'{b / 1024:.1f} KB'
    if b < 1024 * 1024 * 1024:
        return f'{b / 1024 / 1024:.1f} MB'
    return f'{b / 1024 / 1024 / 1024:.2f} GB'


def _sanitize_sheet_name(name):
    """清理 Excel 工作表名称中的非法字符"""
    if not name:
        return 'Sheet1'
    invalid = ':*?/\\[]'
    for c in invalid:
        name = name.replace(c, '_')
    name = name[:31]
    return name or 'Sheet1'


# ========== 统一库存适配器（替代 btdata.ab 查询）==========

def _get_torrent_meta(username, torrent_path):
    """从统一库存获取种子元数据（torrent_name, total_size, file_count）"""
    from backend.core.base.storage import unified_inventory as ui
    
    records = ui.query_unified(
        username=username,
        domain='torrent',
        filters={'rel_path': torrent_path},
        limit=1
    )
    
    if not records:
        return None
    
    rec = records[0]
    return {
        'torrent_name': rec.get('title') or rec.get('name') or '',
        'total_size': rec.get('total_size') or rec.get('size') or 0,
        'file_count': rec.get('file_count') or 1,
    }


def query_torrent_files_unified(username, torrent_path, page, per_page):
    """基于统一库存获取指定种子内部文件列表。替代 query_torrent_files()"""
    from backend.core.base.storage import unified_inventory as ui
    
    # 获取种子元数据
    meta = _get_torrent_meta(username, torrent_path)
    if not meta:
        return {'success': False, 'error': '未找到该种子，请重新解析'}
    
    # 查询该种子下的所有文件
    records = ui.query_unified(
        username=username,
        domain='torrent',
        filters={'rel_path_prefix': torrent_path + '/'},  # 前缀匹配种子内文件
        sort_by='name',
        sort_order='ASC',
        limit=per_page,
        offset=(page - 1) * per_page
    )
    
    # 由于统一库存扁平化存储，需要通过 torrent_id 或路径前缀过滤
    # 这里使用路径前缀方式
    files = []
    for idx_offset, rec in enumerate(records, start=(page - 1) * per_page + 1):
        files.append({
            'index': idx_offset,
            'file_name': rec.get('name') or rec.get('filename') or '',
            'file_size': rec.get('size') or 0,
            'file_index': rec.get('file_index') or 0,
        })
    
    total = meta['file_count']
    total_pages = (total + per_page - 1) // per_page if per_page > 0 else 1
    
    return {
        'success': True,
        'torrent_path': torrent_path,
        'torrent_name': meta['torrent_name'],
        'total_size': meta['total_size'],
        'file_count': total,
        'files': files,
        'total': total,
        'page': page,
        'per_page': per_page,
        'total_pages': total_pages,
    }


def query_search_files_unified(username, keyword, page, per_page):
    """基于统一库存搜索种子文件。替代 query_search_files()"""
    from backend.core.base.storage import unified_inventory as ui
    
    if not keyword:
        return {'success': True, 'files': [], 'total': 0, 'page': page, 'per_page': per_page, 'total_pages': 0}
    
    # 查询所有 torrent 域记录，按文件名模糊匹配
    records = ui.query_unified(
        username=username,
        domain='torrent',
        filters={'keyword': keyword},
        sort_by='name',
        sort_order='ASC',
        limit=per_page,
        offset=(page - 1) * per_page
    )
    
    total = ui.count_unified(username, domain='torrent', filters={'keyword': keyword})
    
    files = []
    for idx_offset, rec in enumerate(records, start=(page - 1) * per_page + 1):
        files.append({
            'index': idx_offset,
            'file_name': rec.get('name') or rec.get('filename') or '',
            'file_size': rec.get('size') or 0,
            'torrent_path': rec.get('rel_path', '').rsplit('/', 1)[0] if '/' in rec.get('rel_path', '') else '',
            'torrent_name': rec.get('title') or '',
        })
    
    total_pages = (total + per_page - 1) // per_page if per_page > 0 else 1
    
    return {
        'success': True,
        'files': files,
        'total': total,
        'page': page,
        'per_page': per_page,
        'total_pages': total_pages,
    }


def query_all_files_unified(username, page, per_page, file_type):
    """基于统一库存获取所有种子文件（去重）。替代 query_all_files()"""
    from backend.core.base.storage import unified_inventory as ui
    
    # 构建过滤器
    filters = {}
    if file_type and file_type != 'all':
        # 文件类型过滤通过 format 字段实现
        pass  # TODO: 需要扩展统一库存支持更细粒度的文件类型过滤
    
    total = ui.count_unified(username, domain='torrent', filters=filters or None)
    
    records = ui.query_unified(
        username=username,
        domain='torrent',
        filters=filters or None,
        sort_by='name',
        sort_order='ASC',
        limit=per_page,
        offset=(page - 1) * per_page
    )
    
    # 去重逻辑：按文件名去重，保留第一个
    seen_names = set()
    unique_records = []
    for rec in records:
        name = rec.get('name') or rec.get('filename') or ''
        if name and name not in seen_names:
            seen_names.add(name)
            unique_records.append(rec)
    
    files = []
    for idx_offset, rec in enumerate(unique_records, start=(page - 1) * per_page + 1):
        files.append({
            'index': idx_offset,
            'file_name': rec.get('name') or rec.get('filename') or '',
            'file_size': rec.get('size') or 0,
            'torrent_path': rec.get('rel_path', '').rsplit('/', 1)[0] if '/' in rec.get('rel_path', '') else '',
            'torrent_name': rec.get('title') or '',
        })
    
    total_unique = len(seen_names)
    total_pages = (total_unique + per_page - 1) // per_page if per_page > 0 else 1
    
    return {
        'success': True,
        'files': files,
        'total': total_unique,
        'page': page,
        'per_page': per_page,
        'total_pages': total_pages,
    }


def query_export_table2_unified(username, torrent_path):
    """基于统一库存导出指定种子文件列表。替代 query_export_table2()"""
    from backend.core.base.storage import unified_inventory as ui
    
    meta = _get_torrent_meta(username, torrent_path)
    if not meta:
        return None
    
    records = ui.query_unified(
        username=username,
        domain='torrent',
        filters={'rel_path_prefix': torrent_path + '/'},
        sort_by='name',
        sort_order='ASC',
        limit=100000
    )
    
    files = []
    for rec in records:
        files.append({
            'file_name': rec.get('name') or rec.get('filename') or '',
            'file_size': rec.get('size') or 0,
            'file_index': rec.get('file_index') or 0,
        })
    
    return {
        'torrent_name': meta['torrent_name'],
        'total_size': meta['total_size'],
        'file_count': meta['file_count'],
        'files': files,
    }


def query_export_table2_all_unified(username, file_type):
    """基于统一库存导出所有种子文件汇总。替代 query_export_table2_all()"""
    from backend.core.base.storage import unified_inventory as ui
    
    records = ui.query_unified(
        username=username,
        domain='torrent',
        sort_by='name',
        sort_order='ASC',
        limit=1000000
    )
    
    # 去重
    seen_names = set()
    files = []
    for rec in records:
        name = rec.get('name') or rec.get('filename') or ''
        if name and name not in seen_names:
            seen_names.add(name)
            files.append({
                'file_name': name,
                'file_size': rec.get('size') or 0,
                'torrent_path': rec.get('rel_path', '').rsplit('/', 1)[0] if '/' in rec.get('rel_path', '') else '',
                'torrent_name': rec.get('title') or '',
            })
    
    return files
