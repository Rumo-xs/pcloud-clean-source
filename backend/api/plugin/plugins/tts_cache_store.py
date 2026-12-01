"""TTS 音频缓存 SQLite 存储层。

缓存音频文件统一放 <用户目录>/.temp/tts/；本模块负责索引表 tts_cache 的
登记/命中/统计/清除，不参与合成逻辑（合成在各引擎适配模块，无 flask）。
表结构：
    tts_cache(
        key      TEXT PRIMARY KEY,   -- 缓存键（md5，含音色/语速/采样率）
        vcn      TEXT,               -- 音色 id
        fmt      TEXT,               -- wav|mp3
        path     TEXT,               -- 缓存文件绝对路径
        size     INTEGER,            -- 字节
        created  REAL,               -- 首次写入时间戳
        last_hit REAL,               -- 最近命中时间戳
        hits     INTEGER             -- 命中次数
    )
"""
from __future__ import annotations

import logging
import os
import re
import shutil
import sqlite3
import threading
import time
from typing import Optional

_log = logging.getLogger('tts_cache_store')

# 缓存文件名形如 <md5>.<fmt>（新引擎若产物格式增多，在此扩展）
_CACHE_FN_RE = re.compile(r'[0-9a-f]{32}\.(mp3|wav|opus|m4a)')

_TABLES = '''
CREATE TABLE IF NOT EXISTS tts_cache (
    key      TEXT PRIMARY KEY,
    vcn      TEXT NOT NULL DEFAULT '',
    fmt      TEXT NOT NULL DEFAULT 'wav',
    path     TEXT NOT NULL,
    size     INTEGER NOT NULL DEFAULT 0,
    created  REAL NOT NULL,
    last_hit REAL NOT NULL,
    hits     INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS idx_tts_cache_fmt ON tts_cache(fmt);
'''

_LOCAL = threading.local()


def _connect(db_path: str) -> sqlite3.Connection:
    conn = sqlite3.connect(db_path, timeout=15)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute('PRAGMA journal_mode=WAL')
    except Exception:
        pass
    return conn


def db_path_for(username: str) -> str:
    """<用户目录>/tts_cache.db（用户目录=data/join/user_data/<username>）"""
    from src.base.paths import JOIN_USER_DATA_DIR
    d = os.path.join(JOIN_USER_DATA_DIR, username or 'default')
    os.makedirs(d, exist_ok=True)
    return os.path.join(d, 'tts_cache.db')


def tts_cache_dir_for(username: str) -> str:
    """<用户目录>/.temp/tts —— 音频缓存文件物理目录（隐藏目录，不入书库）"""
    from src.base.paths import JOIN_USER_DATA_DIR
    d = os.path.join(JOIN_USER_DATA_DIR, username or 'default', '.temp', 'tts')
    os.makedirs(d, exist_ok=True)
    return d


def init_db(db_path: str) -> None:
    try:
        with _connect(db_path) as conn:
            conn.executescript(_TABLES)
    except Exception as e:
        _log.warning('tts_cache init_db failed: %s', e)


def upsert(db_path: str, key: str, vcn: str, fmt: str, path: str,
           size: int, created: Optional[float] = None) -> None:
    try:
        now = created if created is not None else time.time()
        with _connect(db_path) as conn:
            conn.execute('''
                INSERT INTO tts_cache(key, vcn, fmt, path, size, created, last_hit, hits)
                VALUES(?,?,?,?,?,?,?,1)
                ON CONFLICT(key) DO UPDATE SET
                  fmt=excluded.fmt, path=excluded.path, size=excluded.size,
                  last_hit=excluded.last_hit,
                  hits=tts_cache.hits+1
            ''', (key, vcn, fmt, path, size, now, now))
    except Exception as e:
        _log.debug('tts_cache upsert failed: %s', e)


def touch(db_path: str, key: str) -> None:
    try:
        now = time.time()
        with _connect(db_path) as conn:
            conn.execute('UPDATE tts_cache SET hits=hits+1, last_hit=? WHERE key=?',
                         (now, key))
    except Exception:
        pass


def get(db_path: str, key: str) -> Optional[dict]:
    try:
        with _connect(db_path) as conn:
            r = conn.execute('SELECT * FROM tts_cache WHERE key=?', (key,)).fetchone()
        return dict(r) if r else None
    except Exception:
        return None


def stats(db_path: str) -> dict:
    try:
        with _connect(db_path) as conn:
            r = conn.execute(
                'SELECT COUNT(*) c, COALESCE(SUM(size),0) b FROM tts_cache').fetchone()
            return {'count': r['c'] if r else 0, 'bytes': r['b'] if r else 0}
    except Exception:
        return {'count': 0, 'bytes': 0}


def clear(db_path: str) -> list[str]:
    """清空索引并返回应删除的缓存文件路径列表（调用方负责删文件）。"""
    paths: list[str] = []
    try:
        with _connect(db_path) as conn:
            rows = conn.execute('SELECT path FROM tts_cache').fetchall()
            paths = [r['path'] for r in rows if r and r['path']]
            conn.execute('DELETE FROM tts_cache')
    except Exception as e:
        _log.warning('tts_cache clear failed: %s', e)
    return paths


def is_cache_file(name: str) -> bool:
    """是否为本模块管理的缓存文件（<md5>.<扩展名>）。"""
    return bool(_CACHE_FN_RE.fullmatch(name or ''))


def find(cache_dir: str, key: str, fmts=('wav',)) -> Optional[str]:
    """只查缓存（不触发合成）：按扩展名顺序找 `<key>.<fmt>`，命中返回绝对路径。

    给「查缓存 → 未命中就提交后台作业」的门面用；`synth_cache` 内部也会自行查一次，
    但那条路径会走进引擎（可能起子进程），此处必须零副作用。
    """
    if not cache_dir or not key:
        return None
    for f in fmts:
        p = os.path.join(cache_dir, '%s.%s' % (key, f))
        try:
            if os.path.isfile(p) and os.path.getsize(p) > 100:
                return p
        except OSError:
            pass
    return None


def dir_stats(cache_dir: str) -> dict:
    """目录内缓存文件数与占用（供与索引统计对照，容忍两者失配）。"""
    n = b = 0
    if cache_dir and os.path.isdir(cache_dir):
        for fn in os.listdir(cache_dir):
            p = os.path.join(cache_dir, fn)
            if os.path.isfile(p) and is_cache_file(fn):
                n += 1
                try:
                    b += os.path.getsize(p)
                except OSError:
                    pass
    return {'count': n, 'bytes': b}


def purge(db_path: str, cache_dir: str) -> tuple:
    """清空索引并删除缓存文件（含索引与磁盘失配的残余），返回 (删除数, 释放字节)。"""
    targets = list(clear(db_path))
    if cache_dir and os.path.isdir(cache_dir):
        targets += [os.path.join(cache_dir, fn) for fn in os.listdir(cache_dir)
                    if is_cache_file(fn)]
    removed = freed = 0
    seen = set()
    for p in targets:
        if not p or p in seen:
            continue
        seen.add(p)
        try:
            if os.path.isfile(p):
                freed += os.path.getsize(p)
                os.remove(p)
                removed += 1
        except OSError:
            pass
    return removed, freed


def migrate_legacy_dir(db_path: str, src_dir: str, dst_dir: str) -> int:
    """把旧版全局缓存目录搬到用户缓存目录并登记索引，返回搬迁条数。

    - 目标已存在同名 key → 丢弃旧文件（保留新的）
    - 搬完若源目录已空则删除它（失败忽略）
    无状态：调用方负责「每进程只跑一次」的去重。
    """
    if not src_dir or not dst_dir or not os.path.isdir(src_dir):
        return 0
    try:
        os.makedirs(dst_dir, exist_ok=True)
    except OSError:
        return 0
    moved = 0
    for fn in list(os.listdir(src_dir)):
        if not is_cache_file(fn):
            continue
        src = os.path.join(src_dir, fn)
        dst = os.path.join(dst_dir, fn)
        if not os.path.isfile(src):
            continue
        if os.path.isfile(dst):
            try:
                os.remove(src)
            except OSError:
                pass
        else:
            try:
                shutil.move(src, dst)
            except Exception:
                continue
        try:
            size = os.path.getsize(dst)
            if size > 100:
                upsert(db_path, fn.rsplit('.', 1)[0], '',
                       fn.rsplit('.', 1)[1], dst, size)
                moved += 1
        except Exception:
            pass
    if moved:
        _log.info('tts 旧缓存迁移完成：%d 个文件 → %s', moved, dst_dir)
    try:
        if not os.listdir(src_dir):
            os.rmdir(src_dir)
    except Exception:
        pass
    return moved
