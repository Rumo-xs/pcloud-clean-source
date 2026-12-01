"""刮削元数据 SQLite 索引存储层（按用户隔离）—— 唯一事实源。

数据保存以 SQLite 索引为准，库文件位于
data/join/user_data/{username}/video_Metadata/video_metadata.db
（与视频每用户元数据目录一致，作用域按用户隔离）。

设计要点（回应"SQLite 唯一事实源"诉求）：
1. 每用户独立库：每个用户一份 video_metadata.db，互不干扰；
   所有刮削读/写只走本库，视频与元数据按用户强隔离。
2. guaxiao.json 仅作为「旧版一次性迁移来源」（库为空时灌入），不再自动写回；
   需要备份时由用户显式导出（export_user_backup 写每视频 *_metadata.json），
   或本模块的 export_legacy_json 输出整库快照。
3. video_files 表是对文件系统扫描结果的派生快照（供列表页快速查询），
   其中的刮削投影字段由 refresh_inventory_record 在保存后按行刷新，绝不作权威数据。
4. 进程内按用户缓存，减少重复解析；并发写由 per-user 事务锁保护。

FR-8 合规：services 层，0 Flask 导入，仅依赖 src.base.paths 与标准库。
"""
import os
import json
import time
import copy
import threading
import sqlite3
import logging
import contextvars

from src.base.paths import (
    user_video_metadata_db, GUAXIAO_FILE, JOIN_USER_DATA_DIR,
    user_video_metadata_dir,
    sanitize_metadata_base,
)

logger = logging.getLogger('guaxiao.store')

# 当前用户上下文（由 web_main before_request 注入；后台任务显式设置）。
_current_user_var = contextvars.ContextVar('guaxiao_current_user', default=None)

DEFAULT_USER = 'default'

# 按用户缓存：{username: {videos, next_index, poster_sites}}
_caches = {}
_lock = threading.RLock()


def set_current_user(username):
    """设置当前用户（请求级，由框架注入或后台任务显式调用）。"""
    _current_user_var.set(username)


def get_current_user():
    u = _current_user_var.get()
    return u if u else DEFAULT_USER


def _resolve_username(username):
    if username:
        return username
    return get_current_user()


def _db_path(username):
    return user_video_metadata_db(username)


def _get_conn(db_path):
    db_dir = os.path.dirname(db_path)
    if db_dir:
        os.makedirs(db_dir, exist_ok=True)
    conn = sqlite3.connect(db_path, check_same_thread=False)
    conn.execute('PRAGMA journal_mode=WAL')
    conn.execute('PRAGMA synchronous=NORMAL')
    conn.execute('PRAGMA cache_size=-65536')
    conn.row_factory = sqlite3.Row
    return conn


def _init_db(conn):
    conn.execute(
        '''CREATE TABLE IF NOT EXISTS guaxiao_videos (
            key TEXT PRIMARY KEY,
            data TEXT NOT NULL,
            updated_at REAL
        )'''
    )
    conn.execute(
        '''CREATE TABLE IF NOT EXISTS guaxiao_meta (
            k TEXT PRIMARY KEY,
            v TEXT NOT NULL
        )'''
    )
    # 视频文件清单索引：把 video_list 原先"每次请求全量 walk + 逐文件 stat/字幕/海报探测"
    # 的重活下沉为一次扫描后落库。与 guaxiao 同库，按用户隔离。
    conn.execute(
        '''CREATE TABLE IF NOT EXISTS video_files (
            rel_path TEXT PRIMARY KEY,
            name TEXT,
            size INTEGER,
            mtime REAL,
            bitrate INTEGER,
            root TEXT,
            poster_url TEXT,
            thumbnail_url TEXT,
            subtitle_url TEXT,
            subtitle_available INTEGER,
            hls_available INTEGER,
            codec TEXT,
            tags TEXT,
            tag_search TEXT,
            scraped INTEGER,
            title TEXT,
            author TEXT,
            actors TEXT,
            code TEXT,
            year TEXT,
            rating REAL,
            idx INTEGER,
            description TEXT,
            dynamic TEXT,
            dynamics TEXT,
            actor_images TEXT,
            updated_at REAL
        )'''
    )
    conn.execute('CREATE INDEX IF NOT EXISTS idx_vf_name ON video_files(name)')
    conn.execute('CREATE INDEX IF NOT EXISTS idx_vf_title ON video_files(title)')
    conn.execute('CREATE INDEX IF NOT EXISTS idx_vf_author ON video_files(author)')
    conn.execute('CREATE INDEX IF NOT EXISTS idx_vf_codec ON video_files(codec)')
    conn.execute('CREATE INDEX IF NOT EXISTS idx_vf_year ON video_files(year)')
    conn.execute('CREATE INDEX IF NOT EXISTS idx_vf_scraped ON video_files(scraped)')
    # 兼容旧库：若缺少 bitrate 列则补上（SQLite ALTER TABLE ADD COLUMN）
    try:
        conn.execute('SELECT bitrate FROM video_files LIMIT 0')
    except Exception:
        try:
            conn.execute('ALTER TABLE video_files ADD COLUMN bitrate INTEGER DEFAULT 0')
        except Exception:
            pass
    # 兼容旧库：新增 type_specific_meta 列（universal scanner 集成）
    try:
        conn.execute('SELECT type_specific_meta FROM video_files LIMIT 0')
    except Exception:
        try:
            conn.execute('ALTER TABLE video_files ADD COLUMN type_specific_meta TEXT')
        except Exception:
            pass
    conn.commit()


def _write_to_db(conn, data):
    """把全量 data 写入 SQLite（整表覆盖，与原"整文件重写"语义一致）。"""
    videos = data.get('videos', {}) or {}
    now = time.time()
    conn.execute('BEGIN')
    try:
        conn.execute('DELETE FROM guaxiao_videos')
        conn.executemany(
            'INSERT OR REPLACE INTO guaxiao_videos (key, data, updated_at) VALUES (?, ?, ?)',
            [(k, json.dumps(v, ensure_ascii=False), now) for k, v in videos.items()],
        )
        conn.execute(
            'INSERT OR REPLACE INTO guaxiao_meta (k, v) VALUES (?, ?)',
            ('next_index', str(int(data.get('next_index', 1) or 1))),
        )
        conn.execute(
            'INSERT OR REPLACE INTO guaxiao_meta (k, v) VALUES (?, ?)',
            ('poster_sites', json.dumps(data.get('poster_sites', []) or [], ensure_ascii=False)),
        )
        conn.execute('COMMIT')
    except Exception:
        conn.execute('ROLLBACK')
        raise


def _read_from_db(conn):
    """从 SQLite 还原全量 data 结构。"""
    videos = {}
    for row in conn.execute('SELECT key, data FROM guaxiao_videos'):
        try:
            videos[row['key']] = json.loads(row['data'])
        except Exception:
            logger.warning('跳过损坏的刮削记录: %s', row['key'])
    next_index = 1
    poster_sites = []
    for row in conn.execute('SELECT k, v FROM guaxiao_meta'):
        if row['k'] == 'next_index':
            try:
                next_index = int(row['v'])
            except Exception:
                pass
        elif row['k'] == 'poster_sites':
            try:
                poster_sites = json.loads(row['v'])
            except Exception:
                pass
    return {'videos': videos, 'next_index': next_index, 'poster_sites': poster_sites}


# ===== 视频文件清单索引（供 video_list / 搜索窗口 查询，避免每次请求全量 walk）=====
_VIDEO_FILE_COLUMNS = [
    'rel_path', 'name', 'size', 'mtime', 'bitrate', 'root', 'poster_url', 'thumbnail_url',
    'subtitle_url', 'subtitle_available', 'hls_available', 'codec', 'tags', 'tag_search',
    'scraped', 'title', 'author', 'actors', 'code', 'year', 'rating', 'idx',
    'description', 'dynamic', 'dynamics', 'actor_images', 'type_specific_meta', 'updated_at',
]


def _normalize_idx(val):
    if val in (None, ''):
        return None
    try:
        return int(val)
    except (ValueError, TypeError):
        return None


def upsert_video_files(username, records):
    """批量写入视频文件清单（整批 INSERT OR REPLACE）。records 为 dict 列表。"""
    username = _resolve_username(username)
    db_path = _db_path(username)
    conn = _get_conn(db_path)
    try:
        _init_db(conn)
        now = time.time()
        rows = []
        for r in records:
            rows.append((
                r.get('rel_path'),
                r.get('name'),
                int(r.get('size', 0) or 0),
                float(r.get('mtime', 0) or 0),
                int(r.get('bitrate', 0) or 0),
                r.get('root', ''),
                r.get('poster_url') or '',
                r.get('thumbnail_url') or '',
                r.get('subtitle_url') or '',
                1 if r.get('subtitle_available') else 0,
                1 if r.get('hls_available') else 0,
                r.get('codec') or '',
                r.get('tags') or '[]',
                r.get('tag_search') or '',
                1 if r.get('scraped') else 0,
                r.get('title') or '',
                r.get('author') or '',
                r.get('actors') or '',
                r.get('code') or '',
                str(r.get('year') or ''),
                float(r.get('rating', 0) or 0),
                _normalize_idx(r.get('idx')),
                r.get('description') or '',
                r.get('dynamic') or '',
                r.get('dynamics') or '[]',
                r.get('actor_images') or '[]',
                r.get('type_specific_meta'),  # JSON string from universal scanner
                now,
            ))
        conn.execute('BEGIN')
        conn.executemany(
            'INSERT OR REPLACE INTO video_files (' + ','.join(_VIDEO_FILE_COLUMNS) + ') '
            'VALUES (' + ','.join(['?'] * len(_VIDEO_FILE_COLUMNS)) + ')',
            rows,
        )
        conn.execute('COMMIT')
        
        # ========== 双写到统一库存（零风险：失败不阻断主流程）==========
        try:
            from backend.core.base.storage import unified_inventory as ui
            import os
            
            unified_records = []
            for r in records:
                # 从 rel_path 提取 format（扩展名）
                ext = os.path.splitext(r.get('rel_path', ''))[1]
                fmt = ext.lstrip('.').lower() if ext else ''
                
                unified_records.append({
                    'rel_path': r.get('rel_path', ''),
                    'root': r.get('root', ''),
                    'name': r.get('name', ''),
                    'size': int(r.get('size', 0) or 0),
                    'mtime': float(r.get('mtime', 0) or 0),
                    'format': fmt,
                    'title': r.get('title', ''),
                    'author': r.get('author', ''),
                    'actors': r.get('actors', ''),
                    'code': r.get('code', ''),
                    'year': str(r.get('year') or ''),
                    'rating': float(r.get('rating', 0) or 0),
                    'tags': r.get('tags', '[]'),  # JSON 字符串
                    'idx': _normalize_idx(r.get('idx')),
                    'scraped': int(r.get('scraped', 0) or 0),
                    'bitrate': int(r.get('bitrate', 0) or 0),
                    'duration': int(r.get('duration', 0) or 0),
                    'codec': r.get('codec', ''),
                    'resolution': r.get('resolution', '') or '',
                    'poster_url': r.get('poster_url', ''),
                    'thumbnail_url': r.get('thumbnail_url', ''),
                    'subtitle_url': r.get('subtitle_url', ''),
                    'subtitle_available': int(r.get('subtitle_available', 0) or 0),
                    'dynamic': r.get('dynamic', ''),
                    'dynamics': r.get('dynamics', '[]'),
                    'actor_images': r.get('actor_images', '[]'),
                    'type_specific_meta': r.get('type_specific_meta'),  # JSON string or None
                })
            
            if unified_records:
                ui.batch_upsert_unified(username, 'video', unified_records)
        except Exception as e:
            # 双写失败不影响主流程，仅记录日志
            import logging
            logging.getLogger(__name__).warning(
                f'Unified inventory dual-write failed for user {username}: {e}'
            )
        # ========== 双写结束 ==========
    except Exception:
        conn.execute('ROLLBACK')
        raise
    finally:
        conn.close()
    with _lock:
        _caches.pop(username, None)


def canonical_video_key(username, key):
    """把视频键归一化为带 '@<idx>/' 前缀的规范形态（无法唯一确定时原样返回）。

    规范键以 video_files 清单为准（它恒为带前缀形态）。裸键若在清单中唯一匹配到
    '某个前缀 + 裸路径'，则返回该规范键；否则保持不变（不猜）。
    """
    if not key or key.startswith('@'):
        return key
    username = _resolve_username(username)
    conn = _get_conn(_db_path(username))
    try:
        _init_db(conn)
        rows = conn.execute(
            'SELECT rel_path FROM video_files WHERE rel_path = ? OR rel_path LIKE ?',
            (key, '%/' + key)).fetchall()
    except Exception:
        return key
    cands = [r[0] for r in rows if r[0]]
    return cands[0] if len(cands) == 1 else key


def normalize_video_keys(username, apply=False, backup=True):
    """把**视频域**历史裸键统一为带 '@<idx>/' 前缀的规范键。

    背景：用户新增第二个播放根目录后，扫描产出的 rel_path 变为 '@<idx>/...'，
    而此前（单根目录时期）保存的刮削数据用的是不带前缀的裸键 → 两侧对不上，
    表现为卡片标题退回文件名、保存后视频页不更新。

    影响面（仅视频域，其它域键形态规则不同，绝不触碰）：
      1. video_metadata.db → guaxiao_videos.key（刮削事实源）
      2. unified_inventory.db → scraped_metadata.key（domain='video'）
      3. unified_inventory.db → unified_files(domain='video') 的裸键重复行（有规范键对应则删）
    冲突策略：目标键已存在时保留 updated_at 较新的一条，删除另一条。
    apply=False 时只统计不改动；apply=True 前会先做 SQLite 在线备份。

    返回统计报告 dict。
    """
    import shutil
    username = _resolve_username(username)
    legacy_path = _db_path(username)
    from backend.core.base.storage import unified_inventory as ui
    from backend.core.base.storage.unified_inventory import user_unified_inventory_db as _unified_db_path
    unified_path = _unified_db_path(username)

    report = {'canonical_mapping': 0, 'guaxiao_videos_renamed': 0, 'guaxiao_videos_merged': 0,
              'scraped_metadata_renamed': 0, 'scraped_metadata_merged': 0,
              'unified_bare_removed': 0, 'unified_bare_renamed': 0,
              'skipped_no_match': 0, 'skipped_ambiguous': 0, 'backup': '', 'applied': bool(apply)}

    lconn = _get_conn(legacy_path)
    _init_db(lconn)
    # 1) 用 video_files 清单建立 裸路径 -> 规范键 的唯一映射
    canon = {}
    for r in lconn.execute('SELECT rel_path FROM video_files').fetchall():
        p = r[0] if not isinstance(r, sqlite3.Row) else r['rel_path']
        if p and str(p).startswith('@') and '/' in str(p):
            canon.setdefault(str(p).split('/', 1)[1], []).append(str(p))

    def _resolve(bare):
        hits = canon.get(bare) or []
        if len(hits) == 1:
            return hits[0]
        return None

    uconn = ui.get_conn(username)
    uconn.row_factory = sqlite3.Row

    # 2) 收集待改项（先统计，便于 dry-run 报告）
    gv_bare = [r['key'] for r in lconn.execute('SELECT key FROM guaxiao_videos').fetchall()
               if r['key'] and not str(r['key']).startswith('@')]
    sm_bare = [r['key'] for r in uconn.execute(
        "SELECT key FROM scraped_metadata WHERE domain='video'").fetchall()
        if r['key'] and not str(r['key']).startswith('@')]
    uf_bare = [r['rel_path'] for r in uconn.execute(
        "SELECT rel_path FROM unified_files WHERE domain='video'").fetchall()
        if r['rel_path'] and not str(r['rel_path']).startswith('@')]

    plans = {'gv': [], 'sm': [], 'uf': []}
    for group, keys in (('gv', gv_bare), ('sm', sm_bare), ('uf', uf_bare)):
        for k in keys:
            tgt = _resolve(k)
            if tgt:
                plans[group].append((k, tgt))
            else:
                report['skipped_no_match'] += 1
    report['canonical_mapping'] = len(plans['gv']) + len(plans['sm']) + len(plans['uf'])

    if not apply:
        return report

    # 3) 备份（SQLite 在线备份，含 WAL 内容）
    if backup:
        ts = time.strftime('%Y%m%d_%H%M%S')
        bdir = os.path.join(JOIN_USER_DATA_DIR, username, '_backup_keynorm_' + ts)
        os.makedirs(bdir, exist_ok=True)
        for src, name in ((legacy_path, 'video_metadata.db'),
                          (unified_path, 'unified_inventory.db')):
            if src and os.path.exists(src):
                dst = sqlite3.connect(os.path.join(bdir, name))
                try:
                    sqlite3.connect(src).backup(dst)
                finally:
                    dst.close()
        report['backup'] = bdir

    # 4) 执行：guaxiao_videos
    for bare, tgt in plans['gv']:
        row = lconn.execute('SELECT updated_at FROM guaxiao_videos WHERE key=?', (tgt,)).fetchone()
        if row is None:
            lconn.execute('UPDATE guaxiao_videos SET key=? WHERE key=?', (tgt, bare))
            report['guaxiao_videos_renamed'] += 1
        else:
            new_ts = lconn.execute('SELECT updated_at FROM guaxiao_videos WHERE key=?', (bare,)).fetchone()[0]
            old_ts = row[0]
            if (new_ts or 0) >= (old_ts or 0):
                lconn.execute('DELETE FROM guaxiao_videos WHERE key=?', (tgt,))
                lconn.execute('UPDATE guaxiao_videos SET key=? WHERE key=?', (tgt, bare))
            else:
                lconn.execute('DELETE FROM guaxiao_videos WHERE key=?', (bare,))
            report['guaxiao_videos_merged'] += 1
    lconn.commit()

    # 5) 执行：scraped_metadata（仅 video 域）
    for bare, tgt in plans['sm']:
        row = uconn.execute("SELECT updated_at FROM scraped_metadata WHERE domain='video' AND key=?",
                            (tgt,)).fetchone()
        if row is None:
            uconn.execute("UPDATE scraped_metadata SET key=? WHERE domain='video' AND key=?",
                          (tgt, bare))
            report['scraped_metadata_renamed'] += 1
        else:
            new_ts = uconn.execute("SELECT updated_at FROM scraped_metadata WHERE domain='video' AND key=?",
                                   (bare,)).fetchone()[0]
            if (new_ts or 0) >= (row[0] or 0):
                uconn.execute("DELETE FROM scraped_metadata WHERE domain='video' AND key=?", (tgt,))
                uconn.execute("UPDATE scraped_metadata SET key=? WHERE domain='video' AND key=?",
                              (tgt, bare))
            else:
                uconn.execute("DELETE FROM scraped_metadata WHERE domain='video' AND key=?", (bare,))
            report['scraped_metadata_merged'] += 1

    # 6) 执行：unified_files(video) 的裸键行（派生快照：有规范键则删重复，否则改键）
    for bare, tgt in plans['uf']:
        row = uconn.execute("SELECT rel_path FROM unified_files WHERE domain='video' AND rel_path=?",
                            (tgt,)).fetchone()
        if row is not None:
            uconn.execute("DELETE FROM unified_files WHERE domain='video' AND rel_path=?", (bare,))
            report['unified_bare_removed'] += 1
        else:
            uconn.execute("UPDATE unified_files SET rel_path=? WHERE domain='video' AND rel_path=?",
                          (tgt, bare))
            report['unified_bare_renamed'] += 1
    uconn.commit()

    with _lock:
        _caches.pop(username, None)
    return report


def delete_video_file(username, rel_path):
    """删除单条清单记录（文件被移除时调用）。"""
    username = _resolve_username(username)
    db_path = _db_path(username)
    conn = _get_conn(db_path)
    try:
        _init_db(conn)
        conn.execute('DELETE FROM video_files WHERE rel_path = ?', (rel_path,))
        conn.commit()
        
        # 从统一库存删除
        try:
            from backend.core.base.storage import unified_inventory as ui
            conn_ui = ui.get_conn(username)
            conn_ui.execute('DELETE FROM unified_files WHERE domain=? AND rel_path=?', ('video', rel_path))
            conn_ui.commit()
        except Exception as e:
            logger.warning(f'Video delete dual-write to unified inventory failed for {rel_path}: {e}')
    finally:
        conn.close()


def relocate_video_paths(username, old_rel, new_rel, is_dir=False, new_root=None, copy=False):
    """把视频域按路径键存储的记录平移到新路径（文件/目录移动、复制后调用）。

    为什么需要：`guaxiao_videos.key` 与 `video_files.rel_path` 都是**路径键**。
    文件一移动，扫描产出的新 rel_path 就对不上旧键 → 卡片标题退回文件名、
    code 为空、scraped=0，且没有任何报错（属静默失效，最容易漏）。

    只平移与 old_rel 精确匹配（或目录前缀匹配）的键；历史遗留的 basename 键
    （如 'UUE29'）与路径无关，移动后仍按原名命中，**不动**。

    Args:
        old_rel: 旧相对路径（可带 '@<idx>/' 前缀）
        new_rel: 新相对路径（须与 old_rel 同形态，由调用方按 dest 计算）
        is_dir: True 时按目录前缀迁移（子文件一并平移）
        new_root: 跨根移动时的新根标签（video_files.root），None 表示不改
        copy: True 时保留旧记录并新增一份（复制语义），False 时删除旧记录

    Returns:
        {'guaxiao': n, 'files': n} 迁移条数
    """
    from backend.core.base.storage.path_keys import path_key_pairs, shift_any

    username = _resolve_username(username)
    pairs = path_key_pairs(old_rel, new_rel)
    stat = {'guaxiao': 0, 'files': 0}
    conn = _get_conn(_db_path(username))
    try:
        _init_db(conn)
        conn.execute('BEGIN')
        # ---- 1) 刮削事实源：guaxiao_videos ----
        for (k,) in conn.execute('SELECT key FROM guaxiao_videos').fetchall():
            hit, nk = shift_any(k, pairs, is_dir)
            if hit is None or nk == k:
                continue
            row = conn.execute(
                'SELECT data, updated_at FROM guaxiao_videos WHERE key=?', (k,)).fetchone()
            if not row:
                continue
            data_json = row['data']
            try:
                payload = json.loads(data_json)
                if isinstance(payload, dict) and payload.get('id') in (hit, k):
                    payload['id'] = nk
                    data_json = json.dumps(payload, ensure_ascii=False)
            except (ValueError, TypeError):
                pass
            if copy:
                conn.execute(
                    'INSERT OR REPLACE INTO guaxiao_videos (key, data, updated_at) VALUES (?,?,?)',
                    (nk, data_json, row['updated_at']))
            else:
                exists = conn.execute(
                    'SELECT 1 FROM guaxiao_videos WHERE key=?', (nk,)).fetchone()
                if exists:
                    conn.execute('DELETE FROM guaxiao_videos WHERE key=?', (k,))
                else:
                    conn.execute(
                        'UPDATE guaxiao_videos SET key=?, data=? WHERE key=?', (nk, data_json, k))
            stat['guaxiao'] += 1

        # ---- 2) 派生快照：video_files ----
        cols = [r[1] for r in conn.execute('PRAGMA table_info(video_files)').fetchall()]
        if cols:
            placeholders = ','.join(['?'] * len(cols))
            insert_sql = f'INSERT OR REPLACE INTO video_files ({",".join(cols)}) VALUES ({placeholders})'
            for row in conn.execute('SELECT * FROM video_files').fetchall():
                rec = dict(row)
                rel = rec.get('rel_path') or ''
                hit, nr = shift_any(rel, pairs, is_dir)
                if hit is None or nr == rel:
                    continue
                rec['rel_path'] = nr
                if new_root:
                    rec['root'] = new_root
                conn.execute(insert_sql, [rec.get(c) for c in cols])
                if not copy:
                    conn.execute('DELETE FROM video_files WHERE rel_path=?', (rel,))
                stat['files'] += 1
        conn.execute('COMMIT')
    except Exception:
        try:
            conn.execute('ROLLBACK')
        except Exception:
            pass
        raise
    finally:
        conn.close()
    with _lock:
        _caches.pop(username, None)
    return stat


def delete_video_record(username, vid_id):
    """删除单条刮削记录（仅元数据，不动磁盘），返回是否删除。

    语义与 guaxiao 路由 delete_video_info 一致：删除后按剩余 index 升序
    从 1 重新编号，并同步 video_files 行的 idx 投影。键兼容带/不带 @<i>/ 前缀。
    """
    username = _resolve_username(username)
    if not vid_id:
        return False
    data = load_all(username)
    videos = data.get('videos', {}) or {}
    target = vid_id
    if target not in videos:
        clean = _strip_path_prefix_any(vid_id)
        matches = [k for k in videos if _strip_path_prefix_any(k) == clean]
        if len(matches) != 1:
            return False
        target = matches[0]

    def _idx_of(item):
        info = item[1]
        try:
            return int((info or {}).get('index', 0) or 0)
        except (ValueError, TypeError, AttributeError):
            return 0

    del videos[target]
    sorted_videos = sorted(videos.items(), key=_idx_of)
    changed = []
    new_index = 1
    for key, info in sorted_videos:
        if isinstance(info, dict):
            if str(info.get('index', '')) != str(new_index):
                changed.append((new_index, key))
            info['index'] = str(new_index)
        new_index += 1
    data['videos'] = {k: v for k, v in sorted_videos}
    if not save_all(data, username):
        return False
    if changed:
        db_path = _db_path(username)
        conn = _get_conn(db_path)
        try:
            _init_db(conn)
            conn.execute('BEGIN')
            conn.executemany('UPDATE video_files SET idx=? WHERE rel_path=?', changed)
            conn.execute('COMMIT')
        except Exception:
            conn.execute('ROLLBACK')
            raise
        finally:
            conn.close()
    refresh_inventory_record(username, target, None)
    return True


def clear_inventory(username):
    """清空某用户的视频清单索引（重建前调用）。"""
    username = _resolve_username(username)
    db_path = _db_path(username)
    conn = _get_conn(db_path)
    try:
        _init_db(conn)
        conn.execute('DELETE FROM video_files')
        conn.commit()
    finally:
        conn.close()


def _rel_path_variants(rel_path):
    """同一视频的两种键形态：带 '@<idx>/' 前缀 与 裸相对路径。

    刮削元数据/旧清单里两种形态历史上都出现过（有的写入 'sp/a.mp4'，有的写入
    '@0/sp/a.mp4'），按行刷新时必须两种都试，否则保存后视频页不更新。
    """
    out = [rel_path]
    if rel_path.startswith('@') and '/' in rel_path:
        out.append(rel_path.split('/', 1)[1])
    return out


def _sync_unified_projection(username, rel_path, gmeta, rating=0.0):
    """把刮削结果同步到统一索引（视频页的数据源），保证保存后卡片标题/元数据立即一致。

    batch_upsert_unified 是 INSERT OR REPLACE 整行覆盖，必须先读出原行再合并覆盖，
    否则会把 size/mtime/format/thumbnail_url 等其他列清空。
    """
    from backend.core.base.storage import unified_inventory as ui_mod
    uni_rel = rel_path
    existing = None
    for rp in _rel_path_variants(rel_path):
        rows = ui_mod.query_unified(username=username, domain='video',
                                    filters={'rel_path': rp}, limit=1)
        if rows:
            existing = dict(rows[0])
            uni_rel = rp
            break
    base = existing or {'rel_path': uni_rel, 'name': os.path.basename(uni_rel)}
    if gmeta:
        base.update({
            'title': gmeta.get('title') or gmeta.get('name') or base.get('name') or '',
            'actors': gmeta.get('actors', '') or '',
            'author': gmeta.get('author', '') or '',
            'code': gmeta.get('code', '') or '',
            'year': str(gmeta.get('year', '') or ''),
            'rating': rating,
            'idx': _normalize_idx(gmeta.get('index', '')),
            'description': gmeta.get('description', '') or '',
            'poster_url': gmeta.get('poster', '') or '',
            'tags': json.dumps(gmeta.get('tags') or [], ensure_ascii=False),
            'scraped': 1 if gmeta.get('scraped') else 0,
        })
    else:
        base.update({
            'title': base.get('name') or '', 'actors': '', 'author': '', 'code': '',
            'year': '', 'rating': 0, 'poster_url': '', 'tags': '[]',
            'description': '', 'scraped': 0,
        })
    base['rel_path'] = uni_rel
    base['domain'] = 'video'
    ui_mod.batch_upsert_unified(username, 'video', [base])


def refresh_inventory_record(username, rel_path, gmeta=None):
    """保存/删除刮削记录后，按行刷新清单投影（派生缓存，非权威）。

    同时刷新两处投影：
      1. 旧表 video_files（历史表，兼容在用逻辑）；
      2. 统一索引 unified_files（视频页列表/搜索的实际数据源）——原先漏掉，
         导致"刮削页改了标题，视频卡片还是旧名/文件名"。
    gmeta 为 None 时清空该行的刮削投影（删除记录场景）。
    """
    username = _resolve_username(username)
    if not rel_path:
        return
    db_path = _db_path(username)
    conn = _get_conn(db_path)
    try:
        _init_db(conn)
        # 键形态兼容：'sp/a.mp4' 与 '@0/sp/a.mp4' 都试，取实际存在的那一行
        hit = None
        for rp in _rel_path_variants(rel_path):
            row = conn.execute('SELECT rel_path FROM video_files WHERE rel_path = ?', (rp,)).fetchone()
            if row is not None:
                hit = rp
                break
        rating = 0.0
        if hit is not None:
            if not gmeta:
                conn.execute(
                    '''UPDATE video_files SET
                        poster_url='', title=name, author='', actors='', code='', year='',
                        rating=0, idx=NULL, description='', dynamic='', dynamics='[]',
                        actor_images='[]', scraped=0, tag_search=''
                       WHERE rel_path=?''',
                    (hit,),
                )
            else:
                try:
                    rating = float(gmeta.get('rating', 0) or 0)
                except (ValueError, TypeError):
                    rating = 0
                tags = gmeta.get('tags') or []
                conn.execute(
                    '''UPDATE video_files SET
                        poster_url=?, title=?, author=?, actors=?, code=?, year=?,
                        rating=?, idx=?, description=?, dynamic=?, dynamics=?,
                        actor_images=?, scraped=?, tag_search=?
                       WHERE rel_path=?''',
                    (
                        gmeta.get('poster', '') or '',
                        gmeta.get('title') or gmeta.get('name') or '',
                        gmeta.get('author', '') or '',
                        gmeta.get('actors', '') or '',
                        gmeta.get('code', '') or '',
                        str(gmeta.get('year', '') or ''),
                        rating,
                        _normalize_idx(gmeta.get('index', '')),
                        gmeta.get('description', '') or '',
                        gmeta.get('dynamic', '') or '',
                        json.dumps(gmeta.get('dynamics', []) or [], ensure_ascii=False),
                        json.dumps(gmeta.get('actor_images', []) or [], ensure_ascii=False),
                        1 if gmeta.get('scraped') else 0,
                        ' '.join(str(t) for t in tags).lower(),
                        hit,
                    )
                )
            conn.commit()

        # 统一索引同步（失败不影响主流程）
        try:
            _sync_unified_projection(username, hit or rel_path, gmeta, rating)
        except Exception as e:
            logging.getLogger(__name__).warning(
                '统一索引刮削投影同步失败 %s: %s', rel_path, e)
    finally:
        conn.close()
    with _lock:
        _caches.pop(username, None)


def set_video_thumbnail(username, rel_path, thumbnail_url):
    """把本地海报 URL 写入视频清单索引（自动截帧海报生成后调用）。

    - 主库：unified_inventory.unified_files（视频页列表/搜索的实际数据源）
    - 兼容：video_files（历史表，部分在用逻辑仍读它）
    只在值确实变化时写，避免每次列表请求造成无意义的写库；返回写入行数。
    """
    username = _resolve_username(username)
    if not (rel_path and thumbnail_url):
        return 0
    written = 0
    variants = _rel_path_variants(rel_path)

    # 1) unified_files（走带锁接口：每用户共享连接，多线程并发写会触发 SQLite MISUSE）
    try:
        from backend.core.base.storage import unified_inventory as ui_mod
        for rp in variants:
            rows = ui_mod.query_unified(username=username, domain='video',
                                        filters={'rel_path': rp}, limit=1)
            if not rows:
                continue
            if (rows[0].get('thumbnail_url') or '') == thumbnail_url:
                break
            n = ui_mod.update_file_fields(
                username, 'video', rp,
                {'thumbnail_url': thumbnail_url, 'updated_at': time.time()})
            written += n
            break
    except Exception as e:
        logging.getLogger(__name__).warning('海报索引写入 unified_files 失败 %s: %s', rel_path, e)

    # 2) video_files（历史兼容表）
    try:
        conn = _get_conn(_db_path(username))
        try:
            for rp in variants:
                row = conn.execute(
                    'SELECT thumbnail_url FROM video_files WHERE rel_path=?', (rp,)).fetchone()
                if row is None:
                    continue
                if (row[0] or '') == thumbnail_url:
                    break
                conn.execute('UPDATE video_files SET thumbnail_url=?, updated_at=? WHERE rel_path=?',
                             (thumbnail_url, time.time(), rp))
                conn.commit()
                written += 1
                break
        finally:
            conn.close()
    except Exception as e:
        logging.getLogger(__name__).warning('海报索引写入 video_files 失败 %s: %s', rel_path, e)

    with _lock:
        _caches.pop(username, None)     # 让后续读取避开缓存里的旧缩略图
    return written


def reset_inventory_scraped(username):
    """清空该用户全部 video_files 行的刮削投影（rescrape_all/整库重置场景）。

    文件仍存在（未删除），但刮削记录被整体清空时，列表不应再展示旧 title/海报等；
    目录签名未变不会触发重扫，故主动把投影重置回文件基础字段。
    """
    username = _resolve_username(username)
    db_path = _db_path(username)
    conn = _get_conn(db_path)
    try:
        _init_db(conn)
        conn.execute(
            '''UPDATE video_files SET
                poster_url='', title=name, author='', actors='', code='', year='',
                rating=0, idx=NULL, description='', dynamic='', dynamics='[]',
                actor_images='[]', scraped=0, tag_search=''
               WHERE scraped = 1'''
        )
        conn.commit()
    finally:
        conn.close()
    with _lock:
        _caches.pop(username, None)


def _atomic_write_json(path, data):
    """原子写 JSON（.tmp + os.replace），防止断电/并发导致文件损坏。"""
    parent = os.path.dirname(path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    tmp = path + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


def export_user_backup(username):
    """可选备份：把该用户 SQLite 中的刮削记录导出为每视频 *_metadata.json。

    输出到 data/join/user_data/{username}/video_Metadata/：
      - {safe_base}/{safe_base}_metadata.json  每条视频一份（含 exported_at）
      - video_list.json                        全量列表（向后兼容）
    返回 {'exported': int, 'failed': int}；成功写盘才算数，失败记录 warning。
    """
    username = _resolve_username(username)
    data = load_all(username)
    videos = data.get('videos', {}) or {}
    if not videos:
        return {'exported': 0, 'failed': 0}

    exported = 0
    failed = 0
    video_list = []
    now = time.time()
    for vid_id, info in videos.items():
        try:
            if not isinstance(info, dict):
                continue
            name = info.get('name') or vid_id
            safe_base = sanitize_metadata_base(os.path.splitext(str(name))[0]) or 'unnamed'
            meta_dir = user_video_metadata_dir(username, safe_base)
            os.makedirs(meta_dir, exist_ok=True)
            export_path = os.path.join(meta_dir, f'{safe_base}_metadata.json')
            export_record = dict(info)
            export_record['exported_at'] = now
            _atomic_write_json(export_path, export_record)
            video_list.append(f'{name},{name}')
            exported += 1
        except Exception as e:
            logger.warning('export_user_backup 导出失败 %s: %s', vid_id, e)
            failed += 1

    try:
        root = os.path.join(JOIN_USER_DATA_DIR, username, 'video_Metadata')
        os.makedirs(root, exist_ok=True)
        _atomic_write_json(os.path.join(root, 'video_list.json'), video_list)
    except Exception as e:
        logger.warning('export_user_backup 写 video_list.json 失败: %s', e)
        failed += 1
    logger.info('export_user_backup[%s]: exported=%d failed=%d', username, exported, failed)
    return {'exported': exported, 'failed': failed}


def export_legacy_json(username=None):
    """可选备份：把指定用户（缺省=当前用户）的整库刮削数据写回旧版 guaxiao.json 快照。

    供显式迁移/对外工具使用；正常业务运行不依赖此文件。
    """
    username = _resolve_username(username)
    data = load_all(username)
    try:
        _atomic_write_json(GUAXIAO_FILE, data)
        return True
    except Exception as e:
        logger.error('export_legacy_json 写入失败: %s', e)
        return False


def count_inventory(username):
    """返回某用户清单索引中的视频总数（0 表示尚未建立索引）。"""
    username = _resolve_username(username)
    db_path = _db_path(username)
    conn = _get_conn(db_path)
    try:
        _init_db(conn)
        return conn.execute('SELECT COUNT(*) AS c FROM video_files').fetchone()['c']
    finally:
        conn.close()


def get_inventory_meta(username, key, default=None):
    """读取清单索引的元数据（如 roots_mtime / last_mtime_check / video_count）。"""
    username = _resolve_username(username)
    db_path = _db_path(username)
    conn = _get_conn(db_path)
    try:
        _init_db(conn)
        row = conn.execute('SELECT v FROM guaxiao_meta WHERE k = ?', (key,)).fetchone()
        return row['v'] if row else default
    finally:
        conn.close()


def set_inventory_meta(username, key, value):
    """写入清单索引的元数据。"""
    username = _resolve_username(username)
    db_path = _db_path(username)
    conn = _get_conn(db_path)
    try:
        _init_db(conn)
        conn.execute(
            'INSERT OR REPLACE INTO guaxiao_meta (k, v) VALUES (?, ?)',
            (key, str(value)),
        )
        conn.commit()
    finally:
        conn.close()


def _row_to_dict(r):
    """把 video_files 行转换为与前端兼容的 dict（字段形状与原 video_list 返回一致）。"""
    def _jload(v):
        if not v:
            return []
        try:
            return json.loads(v)
        except Exception:
            return []

    # type_specific_meta 需要特殊处理：可能为 None 或 JSON string
    tsm = r.get('type_specific_meta') if hasattr(r, 'get') else r['type_specific_meta']
    type_specific_meta = None
    if tsm:
        try:
            type_specific_meta = json.loads(tsm)
        except Exception:
            type_specific_meta = {}

    return {
        'name': r['name'],
        'path': r['rel_path'],
        'thumbnail': r['thumbnail_url'] or '/static/default_video.jpg',
        'poster': r['poster_url'] or '',
        'dynamic': r['dynamic'] or '',
        'dynamics': _jload(r['dynamics']),
        'hls_available': bool(r['hls_available']),
        'size': r['size'],
        'modified': r['mtime'],
        'bitrate': r['bitrate'] if r['bitrate'] is not None else 0,
        'tags': _jload(r['tags']),
        'subtitle_available': bool(r['subtitle_available']),
        'subtitle_url': r['subtitle_url'] or '',
        'title': r['title'] or r['name'],
        'code': r['code'] or '',
        'author': r['author'] or '未知',
        'actors': r['actors'] or '未知',
        'actor_images': _jload(r['actor_images']),
        'description': r['description'] or '',
        'year': r['year'] or '',
        'rating': r['rating'] or 0,
        'index': r['idx'] if r['idx'] is not None else '',
        'scraped': bool(r['scraped']),
        'codec': r['codec'] or '',
        'type_specific_meta': type_specific_meta,  # dict from universal scanner
    }


def query_inventory(username, params):
    """按筛选/排序/分页查询视频清单索引，返回 (items, total)。

    params 支持：keyword, tag, actor, studio, code, year, min_size, max_size, format,
    scraped_only, sort_by(index|name|size|modified|title|rating|year|scraped),
    sort_order(asc|desc), page, per_page。
    返回的 items 为与前端兼容的 dict 列表。
    """
    username = _resolve_username(username)
    db_path = _db_path(username)
    conn = _get_conn(db_path)
    try:
        _init_db(conn)
        where = []
        args = []

        kw = (params.get('keyword') or '').strip().lower()
        if kw:
            where.append('(LOWER(name) LIKE ? OR LOWER(title) LIKE ? OR LOWER(code) LIKE ? OR LOWER(actors) LIKE ?)')
            args += [f'%{kw}%', f'%{kw}%', f'%{kw}%', f'%{kw}%']

        tag = (params.get('tag') or '').strip().lower()
        if tag:
            where.append('LOWER(tag_search) LIKE ?')
            args.append(f'%{tag}%')

        actor = (params.get('actor') or '').strip().lower()
        if actor:
            where.append('LOWER(actors) LIKE ?')
            args.append(f'%{actor}%')

        studio = (params.get('studio') or '').strip().lower()
        if studio:
            where.append('LOWER(author) = ?')
            args.append(studio)

        code = (params.get('code') or '').strip().lower()
        if code:
            where.append('LOWER(code) LIKE ?')
            args.append(f'%{code}%')

        year = (params.get('year') or '').strip()
        if year:
            where.append('year = ?')
            args.append(year)

        min_size = params.get('min_size')
        if min_size is not None:
            where.append('size >= ?')
            args.append(min_size)
        max_size = params.get('max_size')
        if max_size is not None:
            where.append('size <= ?')
            args.append(max_size)

        # 容器格式筛选：按文件扩展名匹配（调用方需先白名单化，避免 LIKE 通配符注入）
        fmt = (params.get('format') or '').strip().lower()
        if fmt:
            where.append('LOWER(name) LIKE ?')
            args.append(f'%.{fmt}')

        if params.get('scraped_only'):
            where.append('scraped = 1')

        where_sql = (' WHERE ' + ' AND '.join(where)) if where else ''

        total = conn.execute(
            f'SELECT COUNT(*) AS c FROM video_files{where_sql}', args
        ).fetchone()['c']

        rev = 'DESC' if (params.get('sort_order') or 'asc') == 'desc' else 'ASC'
        sort_by = params.get('sort_by', 'index')
        if sort_by == 'size':
            order = f'size {rev}'
        elif sort_by == 'bitrate':
            order = f'bitrate {rev}'
        elif sort_by == 'modified':
            order = f'mtime {rev}'
        elif sort_by == 'title':
            order = f'LOWER(title) {rev}'
        elif sort_by == 'rating':
            order = f'rating {rev}'
        elif sort_by == 'year':
            order = f'year {rev}'
        elif sort_by == 'scraped':
            order = f'scraped {rev}'
        elif sort_by == 'name':
            order = f'LOWER(name) {rev}'
        else:  # index
            order = f'(idx IS NULL) {rev}, idx {rev}, LOWER(name) {rev}'

        page = max(1, int(params.get('page', 1) or 1))
        per_page = max(1, min(5000, int(params.get('per_page', 50) or 50)))
        offset = (page - 1) * per_page

        rows = conn.execute(
            f'SELECT * FROM video_files{where_sql} ORDER BY {order} LIMIT ? OFFSET ?',
            args + [per_page, offset],
        )
        items = [_row_to_dict(r) for r in rows]
        return items, total
    finally:
        conn.close()


def _user_metadata_dirs(username):
    """返回该用户 video_Metadata 目录下的全部子目录名（safe_base 集合）。

    用于迁移过滤：guaxiao.json 是旧版跨用户共享文件，用户库首次初始化时
    只能迁移"该用户自己的刮削记录"。判定依据：记录 name 派生出的 safe_base
    目录存在于该用户的 video_Metadata 下（用户显式导出备份时会写 *_metadata.json
    到该目录）。文件不存在的历史记录不迁移，避免把其他用户数据灌入。
    """
    meta_root = os.path.join(JOIN_USER_DATA_DIR, username, 'video_Metadata')
    if not os.path.isdir(meta_root):
        return set()
    result = set()
    try:
        for entry in os.listdir(meta_root):
            full = os.path.join(meta_root, entry)
            if os.path.isdir(full):
                result.add(entry)
    except OSError:
        pass
    return result


def _strip_path_prefix_any(vid_id):
    """去掉 @<idx>/ 或 <root>/ 风格前缀，返回纯相对路径（用于迁移过滤匹配）。"""
    if not vid_id:
        return vid_id
    if vid_id.startswith('@'):
        parts = vid_id.split('/', 1)
        if len(parts) == 2:
            return parts[1]
    return vid_id


def _record_belongs_to_user(key, record, user_meta_dirs):
    """判断一条刮削记录是否属于指定用户（按 safe_base 目录是否存在）。

    兼容多种 key 形态：@n/xxx、sp/xxx、xxx（根目录）。取 key 最后一段
    （去扩展名）与 record['name'] 两条线索，任一命中的 safe_base 目录存在即视为属于该用户。
    """
    candidates = []
    if isinstance(record, dict):
        nm = record.get('name') or record.get('title') or ''
        if nm:
            candidates.append(sanitize_metadata_base(os.path.splitext(nm)[0]))
    rel = _strip_path_prefix_any(key)
    if rel:
        base = os.path.basename(rel)
        if base:
            candidates.append(sanitize_metadata_base(os.path.splitext(base)[0]))
    for c in candidates:
        if c and c in user_meta_dirs:
            return True
    return False


def _migrate_from_json(conn, username=None):
    """若 SQLite 为空且 guaxiao.json 存在且有数据，则按用户过滤后迁移。幂等。

    全局 guaxiao.json 是所有用户共用的镜像文件，不能整库灌入某个用户的 SQLite，
    否则会把其他用户的视频记录混入当前用户（导致刮削管理"未刮削/已刮削"判定错乱）。
    迁移时以该用户 video_Metadata 目录为界，只迁移属于该用户的记录。
    """
    username = _resolve_username(username)
    try:
        cur = conn.execute('SELECT COUNT(*) AS c FROM guaxiao_videos')
        if cur.fetchone()['c'] > 0:
            return
    except Exception:
        # 表可能尚未创建（首次），交给 _init_db 处理
        pass
    if not os.path.exists(GUAXIAO_FILE):
        return
    try:
        with open(GUAXIAO_FILE, 'r', encoding='utf-8') as f:
            data = json.load(f)
    except Exception as e:
        logger.warning('迁移 guaxiao.json 到 SQLite 失败(读取): %s', e)
        return
    videos = data.get('videos', {}) or {}
    if not videos:
        return
    user_meta_dirs = _user_metadata_dirs(username)
    if not user_meta_dirs:
        logger.info('用户 %s 无 video_Metadata 目录，跳过迁移（避免灌入全局数据）', username)
        return
    owned = {
        key: rec for key, rec in videos.items()
        if _record_belongs_to_user(key, rec, user_meta_dirs)
    }
    if not owned:
        logger.info('用户 %s 的 video_Metadata 目录与全局刮削记录无交集，跳过迁移', username)
        return
    owned_data = dict(data)
    owned_data['videos'] = owned
    _write_to_db(conn, owned_data)
    logger.info('已从 guaxiao.json 按用户过滤迁移 %d/%d 条刮削记录到用户 %s 的 SQLite 索引',
                len(owned), len(videos), username)


def _load_for_user(username):
    db_path = _db_path(username)
    conn = _get_conn(db_path)
    try:
        _init_db(conn)
        _migrate_from_json(conn, username)
        return _read_from_db(conn)
    finally:
        conn.close()


def _write_db_for_user(username, data):
    db_path = _db_path(username)
    conn = _get_conn(db_path)
    try:
        _init_db(conn)
        _write_to_db(conn, data)
    finally:
        conn.close()
    with _lock:
        _caches.pop(username, None)


def load_all(username=None):
    """读取指定用户全量刮削数据，返回 {videos, next_index, poster_sites} 的深拷贝。"""
    username = _resolve_username(username)
    with _lock:
        if username in _caches:
            return copy.deepcopy(_caches[username])
    data = _load_for_user(username)
    with _lock:
        _caches[username] = data
        return copy.deepcopy(data)


def save_all(data, username=None):
    """写入全量刮削数据到指定用户的 SQLite 库（唯一事实源）。返回 True/False。

    不再自动写回 guaxiao.json（旧版实时镜像已废止）；备份请走显式导出。
    防御：若该用户库为空且 guaxiao.json 有数据，先迁移，避免用空数据覆盖历史。
    """
    if not isinstance(data, dict):
        logger.error('save_all 收到非法数据（非 dict），已拒绝写入以防数据丢失')
        return False
    username = _resolve_username(username)
    try:
        conn0 = _get_conn(_db_path(username))
        try:
            _init_db(conn0)
            cnt = conn0.execute('SELECT COUNT(*) AS c FROM guaxiao_videos').fetchone()['c']
            if cnt == 0 and os.path.exists(GUAXIAO_FILE):
                _migrate_from_json(conn0, username)
        finally:
            conn0.close()
    except Exception as e:
        logger.warning('save_all 前置迁移检查失败: %s', e)

    try:
        _write_db_for_user(username, data)
    except Exception as e:
        logger.error('写入用户 %s 的 SQLite 索引失败: %s', username, e)
        return False
    return True


def _list_user_dbs():
    """枚举所有已存在 video_metadata.db 的用户（user_data/{u}/video_Metadata/video_metadata.db）。"""
    result = []
    if not os.path.isdir(JOIN_USER_DATA_DIR):
        return result
    try:
        for u in os.listdir(JOIN_USER_DATA_DIR):
            p = os.path.join(JOIN_USER_DATA_DIR, u, 'video_Metadata', 'video_metadata.db')
            if os.path.exists(p):
                result.append(u)
    except Exception:
        pass
    return result


def invalidate_cache(username=None):
    """使进程内缓存失效（测试或外部直接改库后调用）。"""
    with _lock:
        if username:
            _caches.pop(username, None)
        else:
            _caches.clear()


# ========== 统一库存适配器（替代旧 video_metadata.db 查询）==========

def _as_list(val):
    """归一化为 list：query_unified 已反序列化则直接返回，兼容仍为 JSON 串/分号串的情况。"""
    if not val:
        return []
    if isinstance(val, list):
        return val
    if isinstance(val, str):
        try:
            parsed = json.loads(val)
            return parsed if isinstance(parsed, list) else []
        except (json.JSONDecodeError, TypeError, ValueError):
            return [s.strip() for s in val.split(';') if s.strip()]
    return []


def _as_dict(val):
    """归一化为 dict：兼容已反序列化的 dict 与 JSON 字符串两种形态。"""
    if not val:
        return None
    if isinstance(val, dict):
        return val
    if isinstance(val, str):
        try:
            parsed = json.loads(val)
            return parsed if isinstance(parsed, dict) else None
        except (json.JSONDecodeError, TypeError, ValueError):
            return None
    return None


def count_inventory_unified(username):
    """基于统一库存的视频总数统计。替代 count_inventory()"""
    from backend.core.base.storage import unified_inventory as ui
    return ui.count_unified(username, domain='video')


def query_inventory_unified(username, params):
    """基于统一库存的视频清单查询。替代 query_inventory()
    
    映射参数：
    - keyword/tag/actor/studio/code/year/min_size/max_size/format/scraped_only → filters
    - duration_type(long|short) 或 min_duration/max_duration → filters（时长分流）
    - series_rel_paths → filters.rel_paths（系列视频包筛选）
    - sort_by/sort_order/page/per_page → sort_by/sort_order/limit/offset
    """
    from backend.core.base.storage import unified_inventory as ui
    
    # 构建过滤器
    filters = {}
    kw = (params.get('keyword') or '').strip()
    if kw:
        filters['keyword'] = kw
    
    tag = (params.get('tag') or '').strip()
    if tag:
        filters['tag_search'] = tag
    
    actor = (params.get('actor') or '').strip()
    if actor:
        filters['actor'] = actor
    
    studio = (params.get('studio') or '').strip()
    if studio:
        filters['author'] = studio
    
    code = (params.get('code') or '').strip()
    if code:
        filters['code'] = code
    
    year = (params.get('year') or '').strip()
    if year:
        filters['year'] = year
    
    min_size = params.get('min_size')
    if min_size is not None:
        filters['min_size'] = int(min_size)
    
    max_size = params.get('max_size')
    if max_size is not None:
        filters['max_size'] = int(max_size)
    
    fmt = (params.get('format') or '').strip().lower()
    if fmt:
        filters['format'] = fmt
    
    scraped_only = params.get('scraped_only')
    if scraped_only:
        filters['scraped'] = 1

    # 时长筛选：长视频/短视频（秒）
    min_duration = params.get('min_duration')
    if min_duration is not None and str(min_duration) != '':
        filters['min_duration'] = int(min_duration)

    max_duration = params.get('max_duration')
    if max_duration is not None and str(max_duration) != '':
        filters['max_duration'] = int(max_duration)

    # 系列（视频包）筛选：精确匹配系列成员的 rel_path 集合
    rel_paths = params.get('rel_paths')
    if rel_paths:
        if isinstance(rel_paths, str):
            rel_paths = [p for p in rel_paths.split('|') if p]
        rel_paths = list(rel_paths)
        if rel_paths:
            filters['rel_paths'] = rel_paths

    # 映射排序字段
    sort_map = {
        'index': 'idx',
        'name': 'name',
        'size': 'size',
        'bitrate': 'bitrate',
        'modified': 'mtime',
        'created': 'created',
        'title': 'title',
        'rating': 'rating',
        'year': 'year',
        'scraped': 'scraped',
    }
    sort_by = sort_map.get(params.get('sort_by', 'index'), 'idx')
    sort_order = (params.get('sort_order') or 'asc').upper()
    
    # 分页
    page = max(1, int(params.get('page', 1) or 1))
    per_page = max(1, min(5000, int(params.get('per_page', 50) or 50)))
    limit = per_page
    offset = (page - 1) * per_page
    
    # 查询总数
    total = ui.count_unified(username, domain='video', filters=filters or None)
    
    # 查询记录
    records = ui.query_unified(
        username=username,
        domain='video',
        filters=filters or None,
        sort_by=sort_by,
        sort_order=sort_order,
        limit=limit,
        offset=offset
    )
    
    # 转换为前端兼容格式（复用 _row_to_dict 逻辑）
    items = []
    for rec in records:
        items.append({
            'name': rec.get('name') or rec.get('filename') or '',
            'path': rec.get('rel_path', ''),
            'thumbnail': rec.get('thumbnail_url') or '/static/default_video.jpg',
            'poster': rec.get('poster_url') or '',
            'dynamic': rec.get('dynamic') or '',
            'dynamics': _as_list(rec.get('dynamics')),
            'hls_available': bool(rec.get('hls_available')),
            'size': rec.get('size') or 0,
            'modified': rec.get('mtime') or 0,
            'bitrate': rec.get('bitrate') or 0,
            'tags': _as_list(rec.get('tags')),
            'subtitle_available': bool(rec.get('subtitle_available')),
            'subtitle_url': rec.get('subtitle_url') or '',
            'title': rec.get('title') or rec.get('name') or '',
            'actors': rec.get('actors') or '',
            'author': rec.get('author') or '',
            'code': rec.get('code') or '',
            'year': rec.get('year') or '',
            'rating': rec.get('rating') or 0,
            'description': rec.get('description') or '',
            'resolution': rec.get('resolution') or '',
            'duration': rec.get('duration') or 0,
            'scraped': bool(rec.get('scraped')),
            'idx': rec.get('idx'),
            'codec': rec.get('codec') or '',
            'type_specific_meta': _as_dict(rec.get('type_specific_meta')),  # dict from universal scanner
        })
    
    return items, total


def load_all_unified(username=None):
    """基于统一库存加载全量视频数据。替代 load_all()
    
    返回格式：{'videos': {path: video_dict}, 'next_index': int, 'poster_sites': []}
    """
    from backend.core.base.storage import unified_inventory as ui
    
    username = _resolve_username(username)
    
    # 查询所有视频记录
    records = ui.query_unified(
        username=username,
        domain='video',
        limit=1000000  # 获取全部
    )
    
    # 构建 videos dict
    videos = {}
    max_idx = 0
    for rec in records:
        path = rec.get('rel_path', '')
        if not path:
            continue
        
        idx = rec.get('idx') or 0
        if idx > max_idx:
            max_idx = idx
        
        videos[path] = {
            'name': rec.get('name') or rec.get('filename') or '',
            'path': path,
            'thumbnail': rec.get('thumbnail_url') or '/static/default_video.jpg',
            'poster': rec.get('poster_url') or '',
            'dynamic': rec.get('dynamic') or '',
            'dynamics': _as_list(rec.get('dynamics')),
            'hls_available': bool(rec.get('hls_available')),
            'size': rec.get('size') or 0,
            'modified': rec.get('mtime') or 0,
            'bitrate': rec.get('bitrate') or 0,
            'tags': _as_list(rec.get('tags')),
            'subtitle_available': bool(rec.get('subtitle_available')),
            'subtitle_url': rec.get('subtitle_url') or '',
            'title': rec.get('title') or rec.get('name') or '',
            'actors': rec.get('actors') or '',
            'author': rec.get('author') or '',
            'code': rec.get('code') or '',
            'year': rec.get('year') or '',
            'rating': rec.get('rating') or 0,
            'description': rec.get('description') or '',
            'resolution': rec.get('resolution') or '',
            'duration': rec.get('duration') or 0,
            'scraped': bool(rec.get('scraped')),
            'idx': idx,
            'index': str(idx),  # 兼容旧 load_all 语义：_get_recent_scraped_videos 按 index 解析
            'codec': rec.get('codec') or '',
        }
    
    return {
        'videos': videos,
        'next_index': max_idx + 1,
        'poster_sites': [],  # 统一库存不存储此字段，保持空列表
    }


__all__ = [
    'load_all', 'save_all',
    'set_current_user', 'get_current_user', 'invalidate_cache',
    'upsert_video_files', 'delete_video_file', 'delete_video_record', 'clear_inventory',
    'refresh_inventory_record', 'reset_inventory_scraped',
    'export_user_backup', 'export_legacy_json',
    'count_inventory', 'get_inventory_meta', 'set_inventory_meta', 'query_inventory',
    'count_inventory_unified', 'query_inventory_unified', 'load_all_unified',
    # 智能刮削模块导出
    'smart_scrape_video', 'batch_smart_scrape',
    '_list_user_dbs',
]


# ========== 智能刮削模块导出（纯 AI 解析文件名）==========

def smart_scrape_video(video_path: str, username: str, config_manager=None):
    """智能刮削视频元数据（AI 解析文件名）。"""
    from backend.core.core.guaxiao.smart_scraper import smart_scrape_video as _scraper
    return _scraper(video_path, username, config_manager)


def batch_smart_scrape(video_paths: list, username: str, config_manager=None, callback=None):
    """批量智能刮削视频（AI 解析文件名）。"""
    from backend.core.core.guaxiao.smart_scraper import batch_smart_scrape as _batch
    return _batch(video_paths, username, config_manager, callback)
