"""统一用户文件库存管理器（Unified File Inventory）。

合并视频/书籍/种子/外站书四大域的元数据到单一 SQLite 数据库，
按用户隔离存储于 data/join/user_data/{username}/unified_inventory.db。

核心表：
- unified_files: 统一文件清单主表（含所有域的稀疏字段）
- user_progress: 阅读/播放进度表（合并 reading_progress + play_counts）
- scraped_metadata: 刮削元数据缓存（JSON blob，按 domain 分区）
- inventory_meta: 全局配置 KV 表（替代 guaxiao_meta）

设计原则：
1. 每用户独立 DB，路径由 paths.user_unified_inventory_db() 提供
2. WAL 模式 + NORMAL synchronous + 64MB cache
3. 线程安全：每用户一把 RLock
4. 向后兼容：保留旧库读写接口，双写期同时写入新旧库
5. 增量检测：基于 mtime 签名避免全量重扫
"""
import os
import sqlite3
import time
import threading
from typing import Dict, List, Optional, Tuple, Any
from src.base.paths import JOIN_USER_DATA_DIR


# ========== 路径常量 ==========

def user_unified_inventory_db(username: str) -> str:
    """返回指定用户的统一文件库存 DB 路径。"""
    db_dir = os.path.join(JOIN_USER_DATA_DIR, username, 'unified_inventory')
    os.makedirs(db_dir, exist_ok=True)
    return os.path.join(db_dir, 'unified_inventory.db')


# ========== 连接管理 ==========

_connections: Dict[str, sqlite3.Connection] = {}
_locks: Dict[str, threading.RLock] = {}
_global_lock = threading.Lock()


def _get_lock(username: str) -> threading.RLock:
    with _global_lock:
        if username not in _locks:
            _locks[username] = threading.RLock()
        return _locks[username]


def get_conn(username: str) -> sqlite3.Connection:
    """获取或创建指定用户的数据库连接（长驻连接，非每次开闭）。"""
    if username not in _connections:
        db_path = user_unified_inventory_db(username)
        conn = sqlite3.connect(db_path, check_same_thread=False)
        conn.execute('PRAGMA journal_mode=WAL')
        conn.execute('PRAGMA synchronous=NORMAL')
        conn.execute('PRAGMA cache_size=-65536')  # 64MB
        conn.row_factory = sqlite3.Row
        # 自动初始化 schema（幂等）
        conn.executescript(_SCHEMA_SQL)
        conn.commit()
        _connections[username] = conn
    return _connections[username]


def close_conn(username: str):
    """关闭指定用户的数据库连接（用于清理或重启）。"""
    if username in _connections:
        try:
            _connections[username].close()
        except Exception:
            pass
        del _connections[username]


# ========== Schema 初始化 ==========

_SCHEMA_SQL = '''
-- 统一文件清单主表
CREATE TABLE IF NOT EXISTS unified_files (
    id INTEGER PRIMARY KEY AUTOINCREMENT,

    -- 基础标识
    domain TEXT NOT NULL,           -- 'video' | 'book' | 'torrent' | 'waiwu_book' | 'audio' | 'image' | 'document' | 'comic' | 'subtitle'
    rel_path TEXT NOT NULL,         -- 相对路径（去重键：UNIQUE(domain, rel_path)）
    root TEXT,                      -- 根目录标签

    -- 文件系统属性
    name TEXT,                      -- 文件名
    filename TEXT,                  -- 别名/原始名
    size INTEGER,
    mtime REAL,
    format TEXT,                    -- 扩展名小写: mp4/epub/torrent...

    -- 内容元数据（稀疏存储，未刮削为 NULL）
    title TEXT,
    author TEXT,
    protagonist TEXT,               -- 仅书籍
    actors TEXT,                    -- 仅视频
    code TEXT,                      -- 仅视频媒体编号
    year TEXT,
    rating REAL,
    description TEXT,
    tags TEXT,                      -- JSON 数组
    idx INTEGER,                    -- 排序索引

    -- 刮削状态
    scraped INTEGER DEFAULT 0,
    manual INTEGER DEFAULT 0,       -- 手动编辑标记
    missing INTEGER DEFAULT 0,      -- 文件丢失标记

    -- 媒体专属
    bitrate INTEGER,                -- 视频码率
    codec TEXT,                     -- 视频编码
    duration INTEGER,               -- 时长秒
    resolution TEXT,                -- 分辨率

    -- 书籍专属
    chapters INTEGER,               -- 章节数
    has_cover INTEGER DEFAULT 0,
    cover_path TEXT,
    cover_url TEXT,

    -- 种子专属
    torrent_id INTEGER,             -- 自引用：指向 torrents 表（预留，暂不使用）
    file_index INTEGER,             -- 种子内文件序号
    total_size INTEGER,             -- 种子总大小
    file_count INTEGER,             -- 种子文件数

    -- 外站书专属
    rooted INTEGER DEFAULT 0,
    txt_path TEXT,
    epub_path TEXT,

    -- URL 缓存
    poster_url TEXT,
    thumbnail_url TEXT,
    subtitle_url TEXT,
    subtitle_available INTEGER,

    -- 动态封面/演员图
    dynamic TEXT,                   -- JSON
    dynamics TEXT,                  -- JSON 数组
    actor_images TEXT,              -- JSON

    -- 类型专属元数据（JSON 字符串，存储格式/编码等类型特定字段）
    -- video: {"fps": 29.97, "vcodec": "h264", "acodec": "aac", "color_space": "bt709"}
    -- audio: {"sample_rate": 44100, "channels": 2, "bit_depth": 16, "codec": "flac"}
    -- image: {"width": 1920, "height": 1080, "color_space": "sRGB", "orientation": 1}
    -- book: {"chapter_count": 150, "word_count": 500000, "language": "zh-CN"}
    type_specific_meta TEXT,        -- JSON 字符串

    -- 时间戳
    updated_at REAL,
    created_at REAL,

    UNIQUE(domain, rel_path)
);

-- 阅读/播放进度表（合并 reading_progress + play_counts）
CREATE TABLE IF NOT EXISTS user_progress (
    domain TEXT NOT NULL,           -- 'video' | 'book' | 'audio'
    rel_path TEXT NOT NULL,
    username TEXT NOT NULL,

    -- 视频/音频进度
    position REAL,                  -- 当前秒数
    duration REAL,                  -- 总时长
    percent REAL,                   -- 百分比

    -- 书籍进度
    chapter INTEGER DEFAULT 0,
    total_chapters INTEGER,

    -- 通用
    play_count INTEGER DEFAULT 0,
    last_played_at TEXT,
    last_read_at TEXT,
    updated_at REAL,

    PRIMARY KEY(domain, rel_path, username)
);

-- 刮削元数据缓存（保留 guaxiao_videos 的 JSON blob 结构，但按 domain 分区）
CREATE TABLE IF NOT EXISTS scraped_metadata (
    key TEXT PRIMARY KEY,           -- domain:rel_path
    domain TEXT NOT NULL,
    data TEXT NOT NULL,             -- JSON 完整记录
    updated_at REAL
);

-- 全局配置 KV 表（替代 guaxiao_meta）
CREATE TABLE IF NOT EXISTS inventory_meta (
    k TEXT PRIMARY KEY,
    v TEXT NOT NULL
);

-- 索引策略
CREATE INDEX IF NOT EXISTS idx_uf_domain ON unified_files(domain);
CREATE INDEX IF NOT EXISTS idx_uf_name ON unified_files(name);
CREATE INDEX IF NOT EXISTS idx_uf_title ON unified_files(title);
CREATE INDEX IF NOT EXISTS idx_uf_author ON unified_files(author);
CREATE INDEX IF NOT EXISTS idx_uf_scraped ON unified_files(scraped);
CREATE INDEX IF NOT EXISTS idx_uf_missing ON unified_files(missing);
CREATE INDEX IF NOT EXISTS idx_uf_format ON unified_files(format);
CREATE INDEX IF NOT EXISTS idx_uf_domain_scraped ON unified_files(domain, scraped DESC);
CREATE INDEX IF NOT EXISTS idx_uf_domain_mtime ON unified_files(domain, mtime DESC);
CREATE INDEX IF NOT EXISTS idx_uf_domain_title ON unified_files(domain, title);
CREATE INDEX IF NOT EXISTS idx_uf_domain_relpath ON unified_files(domain, rel_path);
CREATE INDEX IF NOT EXISTS idx_up_user ON user_progress(username, domain);
'''


def init_db(username: str):
    """初始化指定用户的统一文件库存数据库（幂等，可多次调用）。"""
    conn = get_conn(username)
    conn.executescript(_SCHEMA_SQL)
    conn.commit()


# ========== 辅助函数 ==========

def _jload(val):
    """安全加载 JSON 字符串，失败返回空列表/字典。"""
    import json
    if not val:
        return []
    try:
        return json.loads(val)
    except Exception:
        return []


def _jdumps(val):
    """安全序列化 JSON，None 返回 None。"""
    import json
    if val is None:
        return None
    try:
        return json.dumps(val, ensure_ascii=False)
    except Exception:
        return None


def _row_to_dict(row: sqlite3.Row) -> dict:
    """将 sqlite3.Row 转换为普通 dict，处理 None 值。"""
    if row is None:
        return {}
    d = dict(row)
    # JSON 字段自动反序列化
    for key in ['tags', 'dynamics', 'actor_images', 'type_specific_meta']:
        if key in d and d[key]:
            d[key] = _jload(d[key])
    return d


# ========== 批量插入/更新 ==========

def batch_upsert_unified(
    username: str,
    domain: str,
    records: List[Dict[str, Any]]
):
    """批量插入或更新统一文件清单（事务包裹）。

    Args:
        username: 用户名
        domain: 域标识 ('video' | 'book' | 'torrent' | 'waiwu_book')
        records: 记录列表，每个 dict 包含 unified_files 表的字段
    """
    lock = _get_lock(username)
    with lock:
        conn = get_conn(username)
        now = time.time()

        # 构建 INSERT OR REPLACE 语句
        columns = [
            'domain', 'rel_path', 'root', 'name', 'filename', 'size', 'mtime', 'format',
            'title', 'author', 'protagonist', 'actors', 'code', 'year', 'rating',
            'description', 'tags', 'idx', 'scraped', 'manual', 'missing',
            'bitrate', 'codec', 'duration', 'resolution',
            'chapters', 'has_cover', 'cover_path', 'cover_url',
            'torrent_id', 'file_index', 'total_size', 'file_count',
            'rooted', 'txt_path', 'epub_path',
            'poster_url', 'thumbnail_url', 'subtitle_url', 'subtitle_available',
            'dynamic', 'dynamics', 'actor_images',
            'type_specific_meta',  # 新增：类型专属元数据
            'updated_at', 'created_at'
        ]

        placeholders = ', '.join(['?' for _ in columns])
        col_names = ', '.join(columns)
        sql = f'INSERT OR REPLACE INTO unified_files ({col_names}) VALUES ({placeholders})'

        rows = []
        for r in records:
            row = [
                domain,
                r.get('rel_path') or r.get('path') or '',
                r.get('root', ''),
                r.get('name', ''),
                r.get('filename', ''),
                int(r.get('size', 0) or 0),
                float(r.get('mtime', 0) or 0),
                r.get('format', ''),
                r.get('title', ''),
                r.get('author', ''),
                r.get('protagonist', ''),
                r.get('actors', ''),
                r.get('code', ''),
                r.get('year', ''),
                float(r.get('rating', 0) or 0),
                r.get('description', ''),
                _jdumps(r.get('tags')),
                r.get('idx', 0) if r.get('idx') is not None else 0,
                int(r.get('scraped', 0) or 0),
                int(r.get('manual', 0) or 0),
                int(r.get('missing', 0) or 0),
                int(r.get('bitrate', 0) or 0),
                r.get('codec', ''),
                int(r.get('duration', 0) or 0),
                r.get('resolution', ''),
                int(r.get('chapters', 0) or 0),
                int(r.get('has_cover', 0) or 0),
                r.get('cover_path', ''),
                r.get('cover_url', ''),
                r.get('torrent_id'),
                r.get('file_index'),
                int(r.get('total_size', 0) or 0),
                int(r.get('file_count', 0) or 0),
                int(r.get('rooted', 0) or 0),
                r.get('txt_path', ''),
                r.get('epub_path', ''),
                r.get('poster_url', ''),
                r.get('thumbnail_url', ''),
                r.get('subtitle_url', ''),
                int(r.get('subtitle_available', 0) or 0),
                _jdumps(r.get('dynamic')),
                _jdumps(r.get('dynamics')),
                _jdumps(r.get('actor_images')),
                _jdumps(r.get('type_specific_meta')),  # 新增：类型专属元数据（自动序列化）
                now,
                now
            ]
            rows.append(tuple(row))

        conn.executemany(sql, rows)
        conn.commit()


def update_file_fields(
    username: str,
    domain: str,
    rel_path: str,
    fields: Dict[str, Any],
) -> int:
    """按行更新 unified_files 的指定列（只更新存在的行），返回受影响行数。

    与 batch_upsert_unified 的区别：不必先读出整行再整行覆盖，用于"列表派生字段"
    （如自动海报 thumbnail_url）的轻量补写。**必须持用户级锁**——get_conn 返回的
    是每用户共享连接，多线程（列表请求 + 后台截帧线程池）并发写会触发
    sqlite3 "bad parameter or other API misuse"。
    """
    if not (username and domain and rel_path and fields):
        return 0
    lock = _get_lock(username)
    with lock:
        conn = get_conn(username)
        cols = list(fields.keys())
        set_sql = ', '.join(f'{c}=?' for c in cols)
        params = [fields[c] for c in cols]
        params.extend([domain, rel_path])
        cur = conn.execute(
            f'UPDATE unified_files SET {set_sql} WHERE domain=? AND rel_path=?',
            params,
        )
        conn.commit()
        return cur.rowcount


def _rel_where(col, pairs, is_dir):
    """构造「等值 或 目录前缀」的 WHERE 片段（不用 LIKE，避免路径里 %/_ 的转义坑）。"""
    parts = []
    params = []
    for old, _new in pairs:
        parts.append(f'{col} = ?')
        params.append(old)
        if is_dir:
            prefix = old.rstrip('/') + '/'
            parts.append(f'substr({col}, 1, ?) = ?')
            params.extend([len(prefix), prefix])
    return (' OR '.join(parts) if parts else '0'), params


def relocate_paths(
    username: str,
    old_rel: str,
    new_rel: str,
    is_dir: bool = False,
    new_root: Optional[str] = None,
    copy: bool = False,
) -> Dict[str, int]:
    """把统一库存里按 rel_path 存储的记录平移到新路径（文件/目录移动、复制后调用）。

    涉及三张表，缺一即「文件移动了但视频页/书籍页看不到元数据」：
      · unified_files   —— 各域列表的数据源（UNIQUE(domain, rel_path)）
      · scraped_metadata —— 键为 'domain:rel_path'
      · user_progress   —— 键为 (domain, rel_path, username)

    历史路径有两种形态（带 '@<idx>/' 前缀 / 裸相对路径），这里两种都匹配。
    目标键已存在时以**新路径**为准（旧行删除），避免同一文件两行。

    Returns:
        {'files': n, 'scraped': n, 'progress': n}
    """
    from backend.core.base.storage.path_keys import path_key_pairs, shift_any
    import json

    stat = {'files': 0, 'scraped': 0, 'progress': 0}
    if not (username and old_rel and new_rel):
        return stat
    pairs = path_key_pairs(old_rel, new_rel)
    lock = _get_lock(username)
    with lock:
        # 用**独立连接**而不是长驻的 get_conn：迁移在后台线程执行，长驻连接由
        # 请求线程创建并可能持有读事务，跨线程共用同一 Connection 会互相等待
        # （实测后台线程卡在 SELECT 上直到超时）。独立连接 + 显式事务最稳。
        conn = sqlite3.connect(user_unified_inventory_db(username), timeout=30)
        conn.row_factory = sqlite3.Row
        cols = [r[1] for r in conn.execute('PRAGMA table_info(unified_files)').fetchall()]
        file_cols = [c for c in cols if c != 'id']
        placeholders = ','.join(['?'] * len(file_cols))
        insert_sql = ('INSERT OR REPLACE INTO unified_files ({}) VALUES ({})'
                      .format(','.join(file_cols), placeholders))
        try:
            # ---- unified_files ----
            # 必须**定向查询**：该表在真实库里可达 20 万行（单用户 240MB），
            # 全表 SELECT + dict(row) 会把后台线程拖到几十秒，用户会以为卡死。
            if file_cols:
                where, wparams = _rel_where('rel_path', pairs, is_dir)
                for row in conn.execute(
                        f'SELECT * FROM unified_files WHERE {where}', wparams).fetchall():
                    rec = dict(row)
                    rel = rec.get('rel_path') or ''
                    hit, nr = shift_any(rel, pairs, is_dir)
                    if hit is None or nr == rel:
                        continue
                    rec['rel_path'] = nr
                    if new_root:
                        rec['root'] = new_root
                    conn.execute(insert_sql, [rec.get(c) for c in file_cols])
                    if not copy:
                        conn.execute(
                            'DELETE FROM unified_files WHERE domain=? AND rel_path=? AND id<>?',
                            (rec.get('domain'), rel, rec.get('id')))
                    stat['files'] += 1

            # ---- scraped_metadata（键 'domain:rel_path'）----
            for row in conn.execute('SELECT key, domain, data, updated_at FROM scraped_metadata').fetchall():
                key = row['key'] or ''
                domain = row['domain'] or ''
                prefix = f'{domain}:'
                if not key.startswith(prefix):
                    continue
                rel = key[len(prefix):]
                hit, nr = shift_any(rel, pairs, is_dir)
                if hit is None or nr == rel:
                    continue
                new_key = prefix + nr
                try:
                    payload = json.loads(row['data'] or '{}')
                    if isinstance(payload, dict):
                        for f in ('rel_path', 'path', 'id'):
                            if payload.get(f) in (rel, hit):
                                payload[f] = nr
                        data_json = json.dumps(payload, ensure_ascii=False)
                    else:
                        data_json = row['data']
                except (ValueError, TypeError):
                    data_json = row['data']
                conn.execute(
                    'INSERT OR REPLACE INTO scraped_metadata (key, domain, data, updated_at) '
                    'VALUES (?,?,?,?)', (new_key, domain, data_json, row['updated_at']))
                if not copy:
                    conn.execute('DELETE FROM scraped_metadata WHERE key=?', (key,))
                stat['scraped'] += 1

            # ---- user_progress ----
            for row in conn.execute(
                    'SELECT domain, rel_path FROM user_progress WHERE username=?',
                    (username,)).fetchall():
                rel = row['rel_path'] or ''
                hit, nr = shift_any(rel, pairs, is_dir)
                if hit is None or nr == rel:
                    continue
                if copy:
                    conn.execute(
                        'INSERT OR REPLACE INTO user_progress (domain, rel_path, username, position, '
                        'duration, percent, chapter, total_chapters, play_count, last_played_at, '
                        'last_read_at, updated_at) '
                        'SELECT domain, ?, username, position, duration, percent, chapter, '
                        'total_chapters, play_count, last_played_at, last_read_at, updated_at '
                        'FROM user_progress WHERE domain=? AND rel_path=? AND username=?',
                        (nr, row['domain'], rel, username))
                else:
                    conn.execute(
                        'UPDATE OR REPLACE user_progress SET rel_path=? '
                        'WHERE domain=? AND rel_path=? AND username=?',
                        (nr, row['domain'], rel, username))
                stat['progress'] += 1

            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()
    return stat


def purge_backslash_rel_paths(username: str, domain: Optional[str] = None) -> int:
    """删除 rel_path 含反斜杠的残留行，返回删除行数（domain=None 表示全部域）。

    背景：Windows 下旧版扫描以 os.path.relpath 的反斜杠形式写 rel_path，与
    guaxiao 元数据键 / 历史迁移数据的正斜杠形式分裂为两条记录（同一文件在
    清单中出现两张卡片、元数据合并 miss 的根因）。修复后的扫描已统一写正斜杠；
    本函数用于清理存量反斜杠行。

    调用前提：仅在该域刚完成一次全量重建后调用——此时现存文件已全部以正斜杠
    重新写入，残留反斜杠行必然是同一文件的分裂副本或已失效记录，删除安全。
    """
    lock = _get_lock(username)
    with lock:
        conn = get_conn(username)
        if domain:
            cur = conn.execute(
                'DELETE FROM unified_files WHERE domain = ? AND instr(rel_path, char(92)) > 0',
                (domain,),
            )
        else:
            cur = conn.execute(
                'DELETE FROM unified_files WHERE instr(rel_path, char(92)) > 0'
            )
        conn.commit()
        return cur.rowcount or 0


def upsert_progress(
    username: str,
    domain: str,
    rel_path: str,
    **kwargs
):
    """插入或更新用户进度记录。

    Args:
        username: 用户名
        domain: 域标识 ('video' | 'book' | 'audio')
        rel_path: 相对路径
        **kwargs: 其他字段 (position, duration, percent, chapter, total_chapters,
                  play_count, last_played_at, last_read_at)
    """
    lock = _get_lock(username)
    with lock:
        conn = get_conn(username)
        now = time.time()

        sql = '''
        INSERT OR REPLACE INTO user_progress
        (domain, rel_path, username, position, duration, percent,
         chapter, total_chapters, play_count, last_played_at, last_read_at, updated_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        '''

        conn.execute(sql, (
            domain,
            rel_path,
            username,
            kwargs.get('position'),
            kwargs.get('duration'),
            kwargs.get('percent'),
            kwargs.get('chapter', 0),
            kwargs.get('total_chapters'),
            kwargs.get('play_count', 0),
            kwargs.get('last_played_at'),
            kwargs.get('last_read_at'),
            now
        ))
        conn.commit()


def upsert_scraped_metadata(
    username: str,
    key: str,
    domain: str,
    data: Dict[str, Any]
):
    """插入或更新刮削元数据缓存。

    Args:
        username: 用户名
        key: 唯一键 (domain:rel_path)
        domain: 域标识
        data: 完整元数据记录（将被序列化为 JSON）
    """
    lock = _get_lock(username)
    with lock:
        conn = get_conn(username)
        now = time.time()

        sql = '''
        INSERT OR REPLACE INTO scraped_metadata (key, domain, data, updated_at)
        VALUES (?, ?, ?, ?)
        '''

        conn.execute(sql, (
            key,
            domain,
            _jdumps(data),
            now
        ))
        conn.commit()


def set_meta_value(username: str, key: str, value: str):
    """设置全局配置 KV。"""
    lock = _get_lock(username)
    with lock:
        conn = get_conn(username)
        conn.execute(
            'INSERT OR REPLACE INTO inventory_meta (k, v) VALUES (?, ?)',
            (key, value)
        )
        conn.commit()


def get_meta_value(username: str, key: str, default: str = None) -> Optional[str]:
    """获取全局配置 KV。"""
    conn = get_conn(username)
    row = conn.execute('SELECT v FROM inventory_meta WHERE k = ?', (key,)).fetchone()
    return row['v'] if row else default


# ========== 查询接口 ==========

def _build_where(domain: Optional[str], filters: Optional[Dict[str, Any]]):
    """构建 WHERE 子句与参数（query_unified / count_unified 共用，避免逻辑漂移）。

    返回 (where_sql, params)。
    """
    where_clauses = []
    params = []

    if domain:
        where_clauses.append('domain = ?')
        params.append(domain)

    if filters:
        if filters.get('format'):
            # 支持精确匹配或 LIKE 语义（含 % 时）
            fmt = filters['format']
            if '%' in fmt:
                where_clauses.append('format LIKE ?')
                params.append(fmt)
            else:
                where_clauses.append('format = ?')
                params.append(fmt)
        if filters.get('codec'):
            where_clauses.append('codec = ?')
            params.append(filters['codec'])
        if filters.get('scraped') is not None:
            where_clauses.append('scraped = ?')
            params.append(int(filters['scraped']))
        if filters.get('keyword'):
            # 关键词搜索：文件名/标题/相对路径 + 元数据字段（演员、导演、媒体编号、标签）
            # 视频页搜索框承诺"搜索标题、演员、导演..."，故元数据需一并匹配
            kw = f"%{filters['keyword']}%"
            where_clauses.append(
                '(name LIKE ? OR title LIKE ? OR rel_path LIKE ? '
                'OR actors LIKE ? OR author LIKE ? OR code LIKE ? OR tags LIKE ?)')
            params.extend([kw] * 7)
        if filters.get('title_like'):
            where_clauses.append('title LIKE ?')
            params.append(f"%{filters['title_like']}%")
        if filters.get('author_like'):
            where_clauses.append('author LIKE ?')
            params.append(f"%{filters['author_like']}%")

        # 视频域专属过滤器
        if filters.get('tag_search'):
            where_clauses.append('tags LIKE ?')
            params.append(f"%{filters['tag_search']}%")
        if filters.get('actor'):
            where_clauses.append('actors LIKE ?')
            params.append(f"%{filters['actor']}%")
        if filters.get('code'):
            where_clauses.append('code LIKE ?')
            params.append(f"%{filters['code']}%")
        if filters.get('year'):
            where_clauses.append('year = ?')
            params.append(str(filters['year']))
        if filters.get('min_size') is not None:
            where_clauses.append('size >= ?')
            params.append(int(filters['min_size']))
        if filters.get('max_size') is not None:
            where_clauses.append('size <= ?')
            params.append(int(filters['max_size']))
        # 时长筛选（秒）：长视频/短视频分流。
        # duration 为 0/NULL 表示"时长未知"（未探测到），必须排除——
        # 否则 `duration <= 360` 会把未知时长的记录误判成短视频。
        if filters.get('min_duration') is not None:
            where_clauses.append('duration >= ?')
            params.append(int(filters['min_duration']))
        if filters.get('max_duration') is not None:
            where_clauses.append('duration > 0 AND duration <= ?')
            params.append(int(filters['max_duration']))
        # 系列（视频包）筛选：按 rel_path 精确匹配系列成员
        if filters.get('rel_paths'):
            paths = list(filters['rel_paths'])
            if paths:
                placeholders = ','.join('?' * len(paths))
                where_clauses.append(f'rel_path IN ({placeholders})')
                params.extend(paths)

        # 路径前缀过滤（用于种子域获取指定种子下的文件）
        if filters.get('rel_path_prefix'):
            where_clauses.append('rel_path LIKE ?')
            params.append(f"{filters['rel_path_prefix']}%")

        # 精确路径匹配
        if filters.get('rel_path'):
            where_clauses.append('rel_path = ?')
            params.append(filters['rel_path'])

    where_sql = ' AND '.join(where_clauses) if where_clauses else '1=1'
    return where_sql, params


def query_unified(
    username: str,
    domain: Optional[str] = None,
    filters: Optional[Dict[str, Any]] = None,
    sort_by: str = 'mtime',
    sort_order: str = 'DESC',
    limit: int = 50,
    offset: int = 0
) -> List[Dict[str, Any]]:
    """分页查询统一文件清单。

    Args:
        username: 用户名
        domain: 域标识（None 表示查询所有域）
        filters: 过滤条件字典，支持：
            - format/codec/scraped: 精确匹配
            - keyword: 关键词搜索 (name/title/rel_path)
            - title_like/author_like: LIKE 模糊匹配
            - tag_search: 标签搜索 (tags LIKE %keyword%)
            - actor: 演员搜索 (actors LIKE %keyword%)
            - code: 媒体编号搜索 (code LIKE %keyword%)
            - year: 年份精确匹配
            - min_size/max_size: 文件大小范围
        sort_by: 排序字段 (mtime/scraped/title/size/bitrate/rating/year/name/idx)
        sort_order: 排序方向 (ASC/DESC)，默认 DESC
        limit: 每页数量
        offset: 偏移量

    Returns:
        记录列表（dict 格式）
    """
    conn = get_conn(username)

    where_sql, params = _build_where(domain, filters)

    # 构建 ORDER BY（支持自定义排序方向）
    rev = sort_order.upper() if sort_order.upper() in ('ASC', 'DESC') else 'DESC'
    
    # 特殊排序处理
    if sort_by == 'idx':
        # idx NULLS LAST 排序（未刮削的排后面）
        order_sql = 'CASE WHEN idx IS NULL THEN 1 ELSE 0 END ASC, idx ASC, name ASC'
    elif sort_by == 'year':
        order_sql = f'year {rev} NULLS LAST'
    elif sort_by == 'name':
        order_sql = f'LOWER(name) {rev}'
    elif sort_by == 'title':
        order_sql = f'LOWER(title) {rev}'
    elif sort_by == 'created':
        # 入库时间排序：created_at 为空时回退 mtime，保证排序稳定
        order_sql = f'COALESCE(created_at, mtime, 0) {rev}, name ASC'
    else:
        # mtime/scraped/size/bitrate/rating/duration
        order_sql = f'{sort_by} {rev}'

    # 执行查询
    sql = f'''
    SELECT * FROM unified_files
    WHERE {where_sql}
    ORDER BY {order_sql}
    LIMIT ? OFFSET ?
    '''

    params.extend([limit, offset])
    rows = conn.execute(sql, params).fetchall()

    return [_row_to_dict(r) for r in rows]


def count_unified(username: str, domain: Optional[str] = None, filters: Optional[Dict[str, Any]] = None) -> int:
    """统计符合条件的记录数（与 query_unified 共用 _build_where，保证分页总数一致）。"""
    conn = get_conn(username)

    where_sql, params = _build_where(domain, filters)

    sql = f'SELECT COUNT(*) FROM unified_files WHERE {where_sql}'
    row = conn.execute(sql, params).fetchone()
    return row[0] if row else 0


def get_progress(username: str, domain: str, rel_path: str) -> Optional[Dict[str, Any]]:
    """获取单个文件的进度记录。"""
    conn = get_conn(username)
    row = conn.execute(
        'SELECT * FROM user_progress WHERE username = ? AND domain = ? AND rel_path = ?',
        (username, domain, rel_path)
    ).fetchone()
    return _row_to_dict(row) if row else None


def get_scraped_metadata(username: str, key: str) -> Optional[Dict[str, Any]]:
    """获取单个刮削元数据记录。"""
    conn = get_conn(username)
    row = conn.execute(
        'SELECT data FROM scraped_metadata WHERE key = ?',
        (key,)
    ).fetchone()
    if row:
        import json
        try:
            return json.loads(row['data'])
        except Exception:
            return None
    return None


def load_all_scraped(username: str, domain: str) -> Dict[str, Any]:
    """加载某域的所有刮削元数据（返回 {key: data} 字典）。"""
    conn = get_conn(username)
    rows = conn.execute(
        'SELECT key, data FROM scraped_metadata WHERE domain = ?',
        (domain,)
    ).fetchall()

    result = {}
    for row in rows:
        import json
        try:
            result[row['key']] = json.loads(row['data'])
        except Exception:
            pass
    return result


# ========== 清理接口 ==========

def clear_domain(username: str, domain: str):
    """清空某域的所有记录（用于重建索引）。"""
    lock = _get_lock(username)
    with lock:
        conn = get_conn(username)
        conn.execute('DELETE FROM unified_files WHERE domain = ?', (domain,))
        conn.execute('DELETE FROM scraped_metadata WHERE domain = ?', (domain,))
        conn.commit()


def delete_file(username: str, domain: str, rel_path: str):
    """删除单个文件记录。"""
    lock = _get_lock(username)
    with lock:
        conn = get_conn(username)
        conn.execute(
            'DELETE FROM unified_files WHERE domain = ? AND rel_path = ?',
            (domain, rel_path)
        )
        conn.execute(
            'DELETE FROM scraped_metadata WHERE key = ?',
            (f'{domain}:{rel_path}',)
        )
        conn.commit()


# ========== 导出给外部使用 ==========

__all__ = [
    'user_unified_inventory_db',
    'init_db',
    'get_conn',
    'close_conn',
    'batch_upsert_unified',
    'purge_backslash_rel_paths',
    'upsert_progress',
    'upsert_scraped_metadata',
    'set_meta_value',
    'get_meta_value',
    'query_unified',
    'count_unified',
    'get_progress',
    'get_scraped_metadata',
    'load_all_scraped',
    'clear_domain',
    'delete_file',
]
