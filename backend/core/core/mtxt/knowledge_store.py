"""知识库 SQLite 存储层。

单一职责：校对历史替换对的持久化存储与查询，不含提取逻辑。
表结构：knowledge_pairs(id, original, replaced, count, source_book, context,
                        enabled, is_hotword, first_used, last_used)

数据来源：proofread.py 校对句子时提取的差异片段自动写入。
用途：
1. 低频替换对作为后处理规则（hotword_service.get_postprocess_rules 调用）
2. 高频替换对可手动转为热词（前端「转热词」按钮）
3. 统计分析校对操作历史

与 proofreading_memory.py 的关系：
- proofreading_memory：JSON 存储，词级匹配，跨书复用，用于校对时的实时推荐
- knowledge_store：SQLite 存储，统计导向，用于后处理规则和热词反哺
两者数据来源相同（校对差异），但用途不同，独立存储。
"""
from __future__ import annotations

import logging
import os
import sqlite3
import threading
import time
from typing import Optional

_log = logging.getLogger('mtxt_knowledge_store')


def _connect(db_path: str) -> sqlite3.Connection:
    """打开数据库连接，启用 WAL 模式。"""
    os.makedirs(os.path.dirname(db_path), exist_ok=True)
    conn = sqlite3.connect(db_path, timeout=10, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute('PRAGMA journal_mode=WAL')
    conn.execute('PRAGMA synchronous=NORMAL')
    return conn


def _init_schema(conn: sqlite3.Connection) -> None:
    """初始化表结构（幂等）。"""
    conn.executescript('''
        CREATE TABLE IF NOT EXISTS knowledge_pairs (
            id          INTEGER PRIMARY KEY AUTOINCREMENT,
            original    TEXT NOT NULL,
            replaced    TEXT NOT NULL,
            count       INTEGER DEFAULT 1,
            source_book TEXT DEFAULT '',
            context     TEXT DEFAULT '',
            enabled     INTEGER DEFAULT 1,
            is_hotword  INTEGER DEFAULT 0,
            first_used  INTEGER,
            last_used   INTEGER,
            UNIQUE(original, replaced)
        );
        CREATE INDEX IF NOT EXISTS idx_kp_count ON knowledge_pairs(count);
        CREATE INDEX IF NOT EXISTS idx_kp_enabled ON knowledge_pairs(enabled);
        CREATE INDEX IF NOT EXISTS idx_kp_hotword ON knowledge_pairs(is_hotword);
    ''')
    conn.commit()


class KnowledgeStore:
    """知识库存储管理器（线程安全）。

    每个用户一个实例，通过 get_store(username) 获取单例。
    """

    _instances: dict[str, 'KnowledgeStore'] = {}
    _instances_lock = threading.Lock()

    def __init__(self, db_path: str):
        self._db_path = db_path
        self._lock = threading.RLock()
        self._conn = _connect(db_path)
        _init_schema(self._conn)

    @classmethod
    def get_store(cls, username: str) -> 'KnowledgeStore':
        """获取指定用户的知识库单例。"""
        from src.base.paths import user_mtxt_knowledge_db
        path = user_mtxt_knowledge_db(username)
        with cls._instances_lock:
            if username not in cls._instances:
                cls._instances[username] = KnowledgeStore(path)
            return cls._instances[username]

    def add(self, original: str, replaced: str,
            source_book: str = '', context: str = '') -> dict:
        """新增或更新替换对。

        若 (original, replaced) 已存在，count+1 并更新 last_used；
        否则新增一条。
        """
        original = original.strip()
        replaced = replaced.strip()
        if not original or not replaced or original == replaced:
            raise ValueError('original 与 replaced 不能为空且不能相同')
        now = int(time.time())
        with self._lock:
            self._conn.execute(
                '''INSERT INTO knowledge_pairs (original, replaced, count, source_book, context,
                                                enabled, is_hotword, first_used, last_used)
                   VALUES (?, ?, 1, ?, ?, 1, 0, ?, ?)
                   ON CONFLICT(original, replaced) DO UPDATE SET
                     count=count+1, last_used=excluded.last_used''',
                (original, replaced, source_book, context, now, now),
            )
            self._conn.commit()
        return self.get_pair(original, replaced)

    def get_pair(self, original: str, replaced: str) -> Optional[dict]:
        """按 (original, replaced) 查询。"""
        with self._lock:
            row = self._conn.execute(
                'SELECT * FROM knowledge_pairs WHERE original=? AND replaced=?',
                (original, replaced),
            ).fetchone()
        return dict(row) if row else None

    def list_all(self, keyword: str = '', min_count: int = 1,
                 enabled: bool = None, is_hotword: bool = None,
                 limit: int = 500, offset: int = 0) -> list[dict]:
        """条件查询替换对列表。"""
        sql = 'SELECT * FROM knowledge_pairs WHERE count >= ?'
        params: list = [min_count]
        if enabled is not None:
            sql += ' AND enabled=?'
            params.append(1 if enabled else 0)
        if is_hotword is not None:
            sql += ' AND is_hotword=?'
            params.append(1 if is_hotword else 0)
        if keyword:
            sql += ' AND (original LIKE ? OR replaced LIKE ?)'
            params.extend([f'%{keyword}%', f'%{keyword}%'])
        sql += ' ORDER BY count DESC, last_used DESC LIMIT ? OFFSET ?'
        params.extend([limit, offset])
        with self._lock:
            rows = self._conn.execute(sql, params).fetchall()
        return [dict(r) for r in rows]

    def get_replacement_pairs(self, max_count: int = 2,
                              enabled: bool = True) -> list[dict]:
        """获取低频替换对（作为后处理替换规则）。

        高频的应已转热词，低频的作为文本替换规则。
        返回 [{original, replaced}, ...]
        """
        sql = 'SELECT original, replaced FROM knowledge_pairs WHERE count <= ?'
        params: list = [max_count]
        if enabled is not None:
            sql += ' AND enabled=?'
            params.append(1 if enabled else 0)
        sql += ' ORDER BY count DESC'
        with self._lock:
            rows = self._conn.execute(sql, params).fetchall()
        return [{'original': r['original'], 'replaced': r['replaced']} for r in rows]

    def mark_as_hotword(self, pair_id: int) -> bool:
        """标记替换对已转为热词（避免重复转）。"""
        with self._lock:
            cur = self._conn.execute(
                'UPDATE knowledge_pairs SET is_hotword=1 WHERE id=?', (pair_id,)
            )
            self._conn.commit()
            return cur.rowcount > 0

    def update(self, pair_id: int, enabled: bool = None) -> bool:
        """更新替换对状态（启用/禁用）。"""
        sets, params = [], []
        if enabled is not None:
            sets.append('enabled=?')
            params.append(1 if enabled else 0)
        if not sets:
            return False
        params.append(pair_id)
        with self._lock:
            cur = self._conn.execute(
                f'UPDATE knowledge_pairs SET {", ".join(sets)} WHERE id=?', params
            )
            self._conn.commit()
            return cur.rowcount > 0

    def delete(self, pair_id: int) -> bool:
        """删除替换对。"""
        with self._lock:
            cur = self._conn.execute('DELETE FROM knowledge_pairs WHERE id=?', (pair_id,))
            self._conn.commit()
            return cur.rowcount > 0

    def count(self) -> int:
        """替换对总数。"""
        with self._lock:
            return self._conn.execute('SELECT COUNT(*) FROM knowledge_pairs').fetchone()[0]

    def stats(self) -> dict:
        """统计信息。"""
        with self._lock:
            total = self._conn.execute('SELECT COUNT(*) FROM knowledge_pairs').fetchone()[0]
            enabled = self._conn.execute(
                'SELECT COUNT(*) FROM knowledge_pairs WHERE enabled=1'
            ).fetchone()[0]
            hotword = self._conn.execute(
                'SELECT COUNT(*) FROM knowledge_pairs WHERE is_hotword=1'
            ).fetchone()[0]
            high_freq = self._conn.execute(
                'SELECT COUNT(*) FROM knowledge_pairs WHERE count >= 3'
            ).fetchone()[0]
        return {'total': total, 'enabled': enabled, 'is_hotword': hotword, 'high_freq': high_freq}
