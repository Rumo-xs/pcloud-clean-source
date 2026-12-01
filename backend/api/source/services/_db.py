"""per-user 库的建表与锁 —— 外部影视源域内各存储模块的公共底座。

为什么需要它：`external_media` / `source_bookmarks` / `source_progress` / `source_meta`
都要"在同一个 per-user `unified_inventory.db` 里建自己的表、用自己的一把锁"。
这段样板重复三遍就是三处可能写错的地方（忘加锁 → 并发写覆盖；忘 row_factory →
`row['x']` 抛 TypeError 被吞掉，表现为"查不到"）。集中一处。

连接来源：`unified_inventory.get_conn()` —— 复用它的 **WAL + row_factory + 长驻连接**，
不自己 `sqlite3.connect`（裸连接没有 `row_factory`，这是本项目反复踩过的坑）。
"""
from __future__ import annotations

import logging
import sqlite3
import threading

from src.base.storage.unified_inventory import get_conn

_log = logging.getLogger('source_host.db')

# 显式归属声明：所有外部源写入的元数据都必须带这个值，
# 与本地媒体（`unified_files` / `video_files` / `video_bookmarks`）**永不混行**。
OWNER_EXTERNAL = 'external'

_ready: set = set()
_locks: dict = {}
_guard = threading.Lock()


def lock_for(username: str) -> threading.Lock:
    """取该用户在本域内的写锁（同一用户的多次写入必须串行）。"""
    with _guard:
        if username not in _locks:
            _locks[username] = threading.Lock()
        return _locks[username]


def conn_for(username: str, tag: str, schema_sql: str) -> sqlite3.Connection:
    """取连接，并保证 `tag` 这批表已存在（每进程每用户只执行一次）。"""
    conn = get_conn(username)
    key = '%s:%s' % (username, tag)
    if key in _ready:
        return conn
    with lock_for(username):
        if key not in _ready:
            conn.executescript(schema_sql)
            conn.commit()
            _ready.add(key)
            _log.debug('已就绪：%s 的表结构（user=%s）', tag, username)
    return conn


def owner_of(plugin_id: str = '') -> str:
    """归属串：`external` 或 `external:<plugin_id>`（便于按源审计）。"""
    return '%s:%s' % (OWNER_EXTERNAL, plugin_id) if plugin_id else OWNER_EXTERNAL
