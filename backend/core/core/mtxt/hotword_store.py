"""热词库 SQLite 存储层。

单一职责：热词的持久化存储与查询，不含业务逻辑。
表结构：hotwords(id, word, category, priority, source, enabled, count, note, created_at, updated_at)
每个用户独立数据库文件，路径由 paths.user_mtxt_hotwords_db 决定。
"""
from __future__ import annotations

import logging
import os
import sqlite3
import threading
import time
from typing import Optional

_log = logging.getLogger('mtxt_hotword_store')

# 热词分类常量
CATEGORY_PERSON = 'person'        # 人名
CATEGORY_PLACE = 'place'          # 地名
CATEGORY_TERM = 'term'            # 专业术语
CATEGORY_PARTICLE = 'particle'    # 语气词
CATEGORY_OTHER = 'other'          # 其他

ALL_CATEGORIES = [CATEGORY_PERSON, CATEGORY_PLACE, CATEGORY_TERM, CATEGORY_PARTICLE, CATEGORY_OTHER]

# 来源常量
SOURCE_MANUAL = 'manual'                  # 手工录入
SOURCE_AUTO_EXTRACT = 'auto_extract'      # 校对历史自动提取
SOURCE_BOOK_META = 'book_meta'            # 书籍元数据导入


def _connect(db_path: str) -> sqlite3.Connection:
    """打开数据库连接，启用 WAL 模式提升并发性能。"""
    os.makedirs(os.path.dirname(db_path), exist_ok=True)
    conn = sqlite3.connect(db_path, timeout=10, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute('PRAGMA journal_mode=WAL')
    conn.execute('PRAGMA synchronous=NORMAL')
    return conn


def _init_schema(conn: sqlite3.Connection) -> None:
    """初始化表结构（幂等）。"""
    conn.executescript('''
        CREATE TABLE IF NOT EXISTS hotwords (
            id          INTEGER PRIMARY KEY AUTOINCREMENT,
            word        TEXT NOT NULL UNIQUE,
            category    TEXT DEFAULT 'other',
            priority    INTEGER DEFAULT 5,
            source      TEXT DEFAULT 'manual',
            enabled     INTEGER DEFAULT 1,
            count       INTEGER DEFAULT 0,
            note        TEXT DEFAULT '',
            created_at  INTEGER,
            updated_at  INTEGER
        );
        CREATE INDEX IF NOT EXISTS idx_hotwords_category ON hotwords(category);
        CREATE INDEX IF NOT EXISTS idx_hotwords_enabled ON hotwords(enabled);
        CREATE INDEX IF NOT EXISTS idx_hotwords_source ON hotwords(source);
    ''')
    conn.commit()


class HotwordStore:
    """热词库存储管理器（线程安全）。

    每个用户一个实例，内部维护连接锁。
    通过 get_store(username) 获取单例。
    """

    _instances: dict[str, 'HotwordStore'] = {}
    _instances_lock = threading.Lock()

    def __init__(self, db_path: str):
        self._db_path = db_path
        self._lock = threading.RLock()
        self._conn = _connect(db_path)
        _init_schema(self._conn)

    @classmethod
    def get_store(cls, username: str) -> 'HotwordStore':
        """获取指定用户的热词库单例。"""
        from src.base.paths import user_mtxt_hotwords_db
        path = user_mtxt_hotwords_db(username)
        with cls._instances_lock:
            if username not in cls._instances:
                cls._instances[username] = HotwordStore(path)
            return cls._instances[username]

    # === CRUD ===

    def add(self, word: str, category: str = CATEGORY_OTHER,
            priority: int = 5, source: str = SOURCE_MANUAL,
            note: str = '') -> dict:
        """新增热词。若 word 已存在则更新。返回热词条目 dict。"""
        word = word.strip()
        if not word:
            raise ValueError('热词不能为空')
        now = int(time.time())
        with self._lock:
            self._conn.execute(
                '''INSERT INTO hotwords (word, category, priority, source, enabled, count, note, created_at, updated_at)
                   VALUES (?, ?, ?, ?, 1, 0, ?, ?, ?)
                   ON CONFLICT(word) DO UPDATE SET
                     category=excluded.category, priority=excluded.priority,
                     note=excluded.note, updated_at=excluded.updated_at''',
                (word, category, priority, source, note, now, now),
            )
            self._conn.commit()
        _log.info('热词已保存: %s [%s]', word, category)
        return self.get_by_word(word)

    def update(self, hotword_id: int, word: str = None, category: str = None,
               priority: int = None, enabled: bool = None, note: str = None) -> bool:
        """更新热词条目。仅更新非 None 字段。"""
        sets, params = [], []
        if word is not None:
            sets.append('word=?')
            params.append(word.strip())
        if category is not None:
            sets.append('category=?')
            params.append(category)
        if priority is not None:
            sets.append('priority=?')
            params.append(priority)
        if enabled is not None:
            sets.append('enabled=?')
            params.append(1 if enabled else 0)
        if note is not None:
            sets.append('note=?')
            params.append(note)
        if not sets:
            return False
        sets.append('updated_at=?')
        params.append(int(time.time()))
        params.append(hotword_id)
        with self._lock:
            cur = self._conn.execute(
                f'UPDATE hotwords SET {", ".join(sets)} WHERE id=?', params,
            )
            self._conn.commit()
            return cur.rowcount > 0

    def delete(self, hotword_id: int) -> bool:
        """删除热词。"""
        with self._lock:
            cur = self._conn.execute('DELETE FROM hotwords WHERE id=?', (hotword_id,))
            self._conn.commit()
            return cur.rowcount > 0

    def get_by_id(self, hotword_id: int) -> Optional[dict]:
        """按 ID 查询。"""
        with self._lock:
            row = self._conn.execute('SELECT * FROM hotwords WHERE id=?', (hotword_id,)).fetchone()
        return dict(row) if row else None

    def get_by_word(self, word: str) -> Optional[dict]:
        """按词文本查询。"""
        with self._lock:
            row = self._conn.execute('SELECT * FROM hotwords WHERE word=?', (word,)).fetchone()
        return dict(row) if row else None

    def list_all(self, category: str = None, source: str = None,
                 enabled: bool = None, keyword: str = '',
                 limit: int = 500, offset: int = 0) -> list[dict]:
        """条件查询热词列表。"""
        sql = 'SELECT * FROM hotwords WHERE 1=1'
        params = []
        if category:
            sql += ' AND category=?'
            params.append(category)
        if source:
            sql += ' AND source=?'
            params.append(source)
        if enabled is not None:
            sql += ' AND enabled=?'
            params.append(1 if enabled else 0)
        if keyword:
            sql += ' AND word LIKE ?'
            params.append(f'%{keyword}%')
        sql += ' ORDER BY priority DESC, updated_at DESC LIMIT ? OFFSET ?'
        params.extend([limit, offset])
        with self._lock:
            rows = self._conn.execute(sql, params).fetchall()
        return [dict(r) for r in rows]

    def count(self, category: str = None, enabled: bool = None) -> int:
        """统计热词数量。"""
        sql = 'SELECT COUNT(*) FROM hotwords WHERE 1=1'
        params = []
        if category:
            sql += ' AND category=?'
            params.append(category)
        if enabled is not None:
            sql += ' AND enabled=?'
            params.append(1 if enabled else 0)
        with self._lock:
            return self._conn.execute(sql, params).fetchone()[0]

    def get_enabled_words(self, category: str = None) -> list[str]:
        """获取所有启用的热词文本列表（供 FunASR hotword 参数使用）。

        FunASR hotword 参数格式：空格分隔的字符串，或字符串列表。
        本方法返回列表，由调用方转换格式。
        """
        sql = 'SELECT word FROM hotwords WHERE enabled=1'
        params = []
        if category:
            sql += ' AND category=?'
            params.append(category)
        sql += ' ORDER BY priority DESC'
        with self._lock:
            rows = self._conn.execute(sql, params).fetchall()
        return [r['word'] for r in rows]

    def increment_count(self, word: str) -> None:
        """增加热词使用次数。"""
        with self._lock:
            self._conn.execute(
                'UPDATE hotwords SET count=count+1, updated_at=? WHERE word=?',
                (int(time.time()), word),
            )
            self._conn.commit()

    def batch_add(self, words: list[dict]) -> int:
        """批量添加热词。words: [{word, category, priority, source, note}]。
        返回新增数量（已存在的跳过）。
        """
        now = int(time.time())
        added = 0
        with self._lock:
            for w in words:
                word = (w.get('word') or '').strip()
                if not word:
                    continue
                try:
                    self._conn.execute(
                        '''INSERT INTO hotwords (word, category, priority, source, enabled, count, note, created_at, updated_at)
                           VALUES (?, ?, ?, ?, 1, 0, ?, ?, ?)''',
                        (word, w.get('category', CATEGORY_OTHER),
                         w.get('priority', 5), w.get('source', SOURCE_MANUAL),
                         w.get('note', ''), now, now),
                    )
                    added += 1
                except sqlite3.IntegrityError:
                    pass  # 已存在，跳过
            self._conn.commit()
        return added

    def stats(self) -> dict:
        """返回热词统计信息。"""
        with self._lock:
            total = self._conn.execute('SELECT COUNT(*) FROM hotwords').fetchone()[0]
            enabled = self._conn.execute('SELECT COUNT(*) FROM hotwords WHERE enabled=1').fetchone()[0]
            by_cat = {}
            for row in self._conn.execute(
                'SELECT category, COUNT(*) as cnt FROM hotwords GROUP BY category'
            ).fetchall():
                by_cat[row['category']] = row['cnt']
            by_src = {}
            for row in self._conn.execute(
                'SELECT source, COUNT(*) as cnt FROM hotwords GROUP BY source'
            ).fetchall():
                by_src[row['source']] = row['cnt']
        return {'total': total, 'enabled': enabled, 'by_category': by_cat, 'by_source': by_src}
