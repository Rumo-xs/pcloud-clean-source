"""外部源的**用户侧状态**存储：书签 / 播放进度 / 宿主侧元数据。

三张表都落在 per-user `unified_inventory.db` 里，但**与本地媒体的表完全隔离**：

| 本模块 | 本地媒体对应物 | 隔离理由 |
|---|---|---|
| `source_bookmarks` | `video_bookmarks` | 后者索引键是本地实体文件的 `rel_path`（经 `canonical_video_key`），虚拟条目没有 rel_path |
| `source_progress` | `user_progress` | 同上（键也是 rel_path） |
| `source_meta` | `video_files` / `unified_files` | 后者语义是"allowed 根下真实存在的文件"，塞虚拟条目会让扫描/转码/海报全线出脏分支 |

**每一行都显式带 `owner` 列**（`'external:<plugin_id>'`）—— 这是"这些元数据属于外部源"
的机器可读声明：任何审计/清理脚本只要 `WHERE owner LIKE 'external%'` 就能把外部源
产生的一切数据一次捞干净，不会误伤本地媒体；反过来本地媒体的查询也不会看到它们。

`vid` 参与唯一键：同一部剧的不同剧集各有自己的书签与进度。
"""
from __future__ import annotations

import hashlib
import json
import logging
import time

from backend.api.source.services import _db

_log = logging.getLogger('source_host.store')

_SCHEMA = """
CREATE TABLE IF NOT EXISTS source_bookmarks (
  id         TEXT PRIMARY KEY,
  owner      TEXT NOT NULL,
  username   TEXT NOT NULL,
  plugin_id  TEXT NOT NULL,
  item_id    TEXT NOT NULL,
  vid        TEXT NOT NULL DEFAULT '',
  title      TEXT,
  time       REAL NOT NULL,
  end_time   REAL,
  kind       TEXT NOT NULL DEFAULT 'point',
  created_at REAL,
  updated_at REAL
);
CREATE UNIQUE INDEX IF NOT EXISTS ux_source_bm
  ON source_bookmarks(username, plugin_id, item_id, vid, time);
CREATE INDEX IF NOT EXISTS ix_source_bm_owner ON source_bookmarks(owner);

CREATE TABLE IF NOT EXISTS source_progress (
  key            TEXT PRIMARY KEY,
  owner          TEXT NOT NULL,
  username       TEXT NOT NULL,
  plugin_id      TEXT NOT NULL,
  item_id        TEXT NOT NULL,
  vid            TEXT NOT NULL DEFAULT '',
  title          TEXT,
  position       REAL NOT NULL DEFAULT 0,
  duration       REAL NOT NULL DEFAULT 0,
  continue_watch INTEGER NOT NULL DEFAULT 0,
  updated_at     REAL
);
CREATE UNIQUE INDEX IF NOT EXISTS ux_source_pg
  ON source_progress(username, plugin_id, item_id, vid);
CREATE INDEX IF NOT EXISTS ix_source_pg_owner ON source_progress(owner);

CREATE TABLE IF NOT EXISTS source_meta (
  key        TEXT PRIMARY KEY,
  owner      TEXT NOT NULL,
  username   TEXT NOT NULL,
  plugin_id  TEXT NOT NULL,
  item_id    TEXT NOT NULL,
  data       TEXT NOT NULL DEFAULT '{}',
  created_at REAL,
  updated_at REAL
);
CREATE UNIQUE INDEX IF NOT EXISTS ux_source_meta
  ON source_meta(username, plugin_id, item_id);
CREATE INDEX IF NOT EXISTS ix_source_meta_owner ON source_meta(owner);
"""

TAG = 'source_state'


def _conn(username: str):
    return _db.conn_for(username, TAG, _SCHEMA)


def _key(*parts) -> str:
    return hashlib.md5('|'.join(str(p) for p in parts).encode('utf-8')).hexdigest()


def _row_hash(username, plugin_id, item_id, vid) -> str:
    return _key(username, plugin_id, item_id, vid)


# ===== 书签 =====

def list_bookmarks(username: str, plugin_id: str, item_id: str, vid: str = '') -> list:
    rows = _conn(username).execute(
        'SELECT id, owner, title, time, end_time, kind, vid, created_at, updated_at'
        ' FROM source_bookmarks WHERE username=? AND plugin_id=? AND item_id=? AND vid=?'
        ' ORDER BY time ASC',
        (username, plugin_id, item_id, vid or '')).fetchall()
    return [dict(r) for r in rows]


def add_bookmark(username: str, plugin_id: str, item_id: str, vid: str, at: float,
                 title: str = '', end: float = 0.0, kind: str = 'point') -> dict:
    """加点去重：同一 `(item, vid, 时间)` 只保留一条（重复点则刷新标题与 updated_at）。"""
    now = time.time()
    bid = _key(username, plugin_id, item_id, vid or '', '%.3f' % at)
    row = {
        'id': bid, 'owner': _db.owner_of(plugin_id), 'username': username,
        'plugin_id': plugin_id, 'item_id': item_id, 'vid': vid or '',
        'title': (title or '')[:120], 'time': float(at),
        'end_time': float(end) if end else None,
        'kind': 'chapter' if kind == 'chapter' else 'point',
        'created_at': now, 'updated_at': now,
    }
    conn = _conn(username)
    with _db.lock_for(username):
        conn.execute(
            """INSERT INTO source_bookmarks
                 (id, owner, username, plugin_id, item_id, vid, title, time, end_time,
                  kind, created_at, updated_at)
               VALUES (:id,:owner,:username,:plugin_id,:item_id,:vid,:title,:time,
                       :end_time,:kind,:created_at,:updated_at)
               ON CONFLICT(username, plugin_id, item_id, vid, time) DO UPDATE SET
                 title=excluded.title, end_time=excluded.end_time, kind=excluded.kind,
                 owner=excluded.owner, updated_at=excluded.updated_at""", row)
        conn.commit()
    row['id'] = bid
    return row


def delete_bookmark(username: str, bookmark_id: str) -> bool:
    conn = _conn(username)
    with _db.lock_for(username):
        cur = conn.execute('DELETE FROM source_bookmarks WHERE username=? AND id=?',
                           (username, bookmark_id))
        conn.commit()
    return cur.rowcount > 0


# ===== 播放进度 =====

def get_progress(username: str, plugin_id: str, item_id: str, vid: str = ''):
    row = _conn(username).execute(
        'SELECT owner, position, duration, continue_watch, title, updated_at'
        ' FROM source_progress WHERE username=? AND plugin_id=? AND item_id=? AND vid=?',
        (username, plugin_id, item_id, vid or '')).fetchone()
    return dict(row) if row else None


def save_progress(username: str, plugin_id: str, item_id: str, vid: str,
                  position: float, duration: float, title: str = '') -> dict:
    """记录进度；`continue_watch` 与本地播放同口径（>10s 且未过 95%）。"""
    pos, dur = float(position or 0), float(duration or 0)
    cont = 1 if (pos > 10 and dur > 0 and pos < dur * 0.95) else 0
    row = {
        'key': _row_hash(username, plugin_id, item_id, vid or ''),
        'owner': _db.owner_of(plugin_id), 'username': username,
        'plugin_id': plugin_id, 'item_id': item_id, 'vid': vid or '',
        'title': (title or '')[:200], 'position': pos, 'duration': dur,
        'continue_watch': cont, 'updated_at': time.time(),
    }
    conn = _conn(username)
    with _db.lock_for(username):
        conn.execute(
            """INSERT INTO source_progress
                 (key, owner, username, plugin_id, item_id, vid, title, position,
                  duration, continue_watch, updated_at)
               VALUES (:key,:owner,:username,:plugin_id,:item_id,:vid,:title,:position,
                       :duration,:continue_watch,:updated_at)
               ON CONFLICT(username, plugin_id, item_id, vid) DO UPDATE SET
                 position=excluded.position, duration=excluded.duration,
                 continue_watch=excluded.continue_watch, title=excluded.title,
                 owner=excluded.owner, updated_at=excluded.updated_at""", row)
        conn.commit()
    row.pop('key', None)
    return row


def list_progress(username: str, limit: int = 50) -> list:
    rows = _conn(username).execute(
        'SELECT owner, plugin_id, item_id, vid, title, position, duration,'
        ' continue_watch, updated_at FROM source_progress'
        ' WHERE username=? AND continue_watch=1 ORDER BY updated_at DESC LIMIT ?',
        (username, limit)).fetchall()
    return [dict(r) for r in rows]


# ===== 宿主侧元数据（对该外部条目的用户注释/自定义字段）=====

def get_meta(username: str, plugin_id: str, item_id: str):
    row = _conn(username).execute(
        'SELECT owner, data, created_at, updated_at FROM source_meta'
        ' WHERE username=? AND plugin_id=? AND item_id=?',
        (username, plugin_id, item_id)).fetchone()
    if not row:
        return None
    out = dict(row)
    try:
        out['data'] = json.loads(out['data'] or '{}')
    except Exception:
        out['data'] = {}
    return out


def save_meta(username: str, plugin_id: str, item_id: str, patch: dict) -> dict:
    """合并写入（浅合并），只保留字符串/数字/布尔值，避免被塞进任意结构。"""
    current = (get_meta(username, plugin_id, item_id) or {}).get('data') or {}
    # 先落成局部变量：Cython 3.3 对 `for k, v in (x or {}).items()` 会在
    # AnalyseExpressionsTransform 里崩溃（Compiler crash），写法等价但更稳。
    patch = patch or {}
    for key, value in patch.items():
        k = str(key)[:48]
        if isinstance(value, (str, int, float, bool)) or value is None:
            current[k] = value if not isinstance(value, str) else value[:1000]
    now = time.time()
    row = {
        'key': _key(username, plugin_id, item_id),
        'owner': _db.owner_of(plugin_id), 'username': username,
        'plugin_id': plugin_id, 'item_id': item_id,
        'data': json.dumps(current, ensure_ascii=False),
        'created_at': now, 'updated_at': now,
    }
    conn = _conn(username)
    with _db.lock_for(username):
        conn.execute(
            """INSERT INTO source_meta
                 (key, owner, username, plugin_id, item_id, data, created_at, updated_at)
               VALUES (:key,:owner,:username,:plugin_id,:item_id,:data,:created_at,:updated_at)
               ON CONFLICT(username, plugin_id, item_id) DO UPDATE SET
                 data=excluded.data, owner=excluded.owner, updated_at=excluded.updated_at""",
            row)
        conn.commit()
    return {'owner': row['owner'], 'data': current, 'updated_at': now}


def audit(username: str) -> dict:
    """按 `owner` 汇总本域写入的所有行 —— 让"归属声明"可被一条查询审计。"""
    conn = _conn(username)
    out = {}
    for table in ('source_bookmarks', 'source_progress', 'source_meta'):
        rows = conn.execute(
            'SELECT owner, COUNT(*) AS n FROM %s WHERE username=? GROUP BY owner'
            % table, (username,)).fetchall()
        out[table] = {r['owner']: r['n'] for r in rows}
    return out
