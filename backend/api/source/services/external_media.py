"""`external_media` —— 外部源「加入片库（侧载）」的唯一存储（协议规范 §5.2）。

**为什么不塞 `unified_files`**：那张表的语义是「已存在于 allowed 根下的实体文件」，
塞进虚拟条目会让扫描 / 转码 / 海报 / 有效性校验全线出现"文件不存在"的脏分支
（`unified_inventory` 里到处是 `os.path.isfile` 假设）。因此独立建表，
以 `(username, plugin_id, item_id)` 做唯一键；查询层若要合并展示，
在接口层拼结果集即可，两套数据互不污染。

**库的位置**：与 `unified_inventory` 同一个 per-user 库
（`join/user_data/<user>/unified_inventory/unified_inventory.db`），
复用它的连接与 `row_factory`，只在自己的模块里建自己的表 —— 避免改
`unified_inventory` 的 `_SCHEMA_SQL`（那是它自己那条单一职责链上的东西）。
"""
from __future__ import annotations

import hashlib
import json
import logging
import time

from backend.api.source.services import _db

_log = logging.getLogger('source_host.external_media')

TAG = 'external_media'

_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS external_media (
  key        TEXT PRIMARY KEY,
  owner      TEXT NOT NULL DEFAULT 'external',
  username   TEXT NOT NULL,
  plugin_id  TEXT NOT NULL,
  item_id    TEXT NOT NULL,
  title      TEXT,
  cover_url  TEXT,
  cover_local TEXT,
  type       TEXT,
  year       INTEGER,
  item_json  TEXT NOT NULL,
  expires_at REAL,
  created    REAL,
  updated    REAL
);
CREATE UNIQUE INDEX IF NOT EXISTS ux_external_media
  ON external_media(username, plugin_id, item_id);
CREATE INDEX IF NOT EXISTS ix_external_media_plugin
  ON external_media(username, plugin_id, updated DESC);
"""


def _conn(username: str):
    return _db.conn_for(username, TAG, _SCHEMA_SQL)


def row_key(username: str, plugin_id: str, item_id: str) -> str:
    raw = '%s|%s|%s' % (username, plugin_id, item_id)
    return hashlib.md5(raw.encode('utf-8')).hexdigest()


def upsert(username: str, plugin_id: str, item: dict) -> dict:
    """把一条 `Item` 快照写入片库（幂等）。返回落库后的行。"""
    item_id = str(item.get('id') or '')
    if not item_id:
        raise ValueError('item 缺少 id')
    cover = item.get('cover') or {}
    now = time.time()
    row = {
        'key': row_key(username, plugin_id, item_id),
        'owner': _db.owner_of(plugin_id),
        'username': username,
        'plugin_id': plugin_id,
        'item_id': item_id,
        'title': str(item.get('title') or ''),
        'cover_url': str(cover.get('url') or '') if isinstance(cover, dict) else '',
        'cover_local': '',
        'type': str(item.get('type') or ''),
        'year': int(item.get('year') or 0),
        'item_json': json.dumps(item, ensure_ascii=False),
        'expires_at': float(item.get('expires_at') or 0),
        'created': now,
        'updated': now,
    }
    conn = _conn(username)
    with _db.lock_for(username):
        conn.execute(
            """INSERT INTO external_media
                 (key, owner, username, plugin_id, item_id, title, cover_url, cover_local,
                  type, year, item_json, expires_at, created, updated)
               VALUES (:key, :owner, :username, :plugin_id, :item_id, :title, :cover_url,
                       :cover_local, :type, :year, :item_json, :expires_at,
                       :created, :updated)
               ON CONFLICT(username, plugin_id, item_id) DO UPDATE SET
                 title=excluded.title, cover_url=excluded.cover_url,
                 type=excluded.type, year=excluded.year,
                 item_json=excluded.item_json, expires_at=excluded.expires_at,
                 owner=excluded.owner, updated=excluded.updated""",
            row,
        )
        conn.commit()
    return row


def list_items(username: str, plugin_id: str = '', limit: int = 100,
               offset: int = 0) -> list:
    """列出片库条目（`item_json` 反序列化回 Item 形状）。"""
    conn = _conn(username)
    if plugin_id:
        rows = conn.execute(
            'SELECT item_json, plugin_id, updated FROM external_media'
            ' WHERE username=? AND plugin_id=? ORDER BY updated DESC LIMIT ? OFFSET ?',
            (username, plugin_id, limit, offset)).fetchall()
    else:
        rows = conn.execute(
            'SELECT item_json, plugin_id, updated FROM external_media WHERE username=?'
            ' ORDER BY updated DESC LIMIT ? OFFSET ?',
            (username, limit, offset)).fetchall()
    out = []
    for row in rows:
        try:
            item = json.loads(row['item_json'])
        except Exception:
            continue
        item['_plugin_id'] = row['plugin_id']      # 供列表接口回填寻址信息
        item['_added_at'] = row['updated']
        out.append(item)
    return out


def has(username: str, plugin_id: str, item_id: str) -> bool:
    row = _conn(username).execute(
        'SELECT 1 FROM external_media WHERE username=? AND plugin_id=? AND item_id=?',
        (username, plugin_id, item_id)).fetchone()
    return row is not None


def remove(username: str, plugin_id: str, item_id: str) -> bool:
    conn = _conn(username)
    with _db.lock_for(username):
        cur = conn.execute(
            'DELETE FROM external_media WHERE username=? AND plugin_id=? AND item_id=?',
            (username, plugin_id, item_id))
        conn.commit()
    return cur.rowcount > 0


def count(username: str, plugin_id: str = '') -> int:
    conn = _conn(username)
    if plugin_id:
        row = conn.execute('SELECT COUNT(*) AS n FROM external_media'
                           ' WHERE username=? AND plugin_id=?', (username, plugin_id)).fetchone()
    else:
        row = conn.execute('SELECT COUNT(*) AS n FROM external_media'
                           ' WHERE username=?', (username,)).fetchone()
    return int(row['n']) if row else 0
