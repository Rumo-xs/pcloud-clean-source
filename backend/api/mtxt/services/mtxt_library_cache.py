"""mtxt 有声书库（/api/mtxt/library）元数据指纹缓存。

无 flask 依赖，可被 worker/路由延迟加载。
缓存按用户隔离（data/join/user_data/<user>/.mtxt_library_cache.json），
以文件 (mtime_ns, size) 为指纹：命中直接返回已解析的元数据，仅当文件
新增/变化/删除时才真正打开 MtxtReader 解析 —— 把 library 请求从
“每本 100ms 级全量解析 × N 本”降为“几十 ms 的 stat + 读缓存”。

内存策略：不常驻大对象；进程内只保留轻量 dict，落盘 JSON（原子写，
tmp+os.replace），避免把大段内容堆在内存。
"""
from __future__ import annotations

import json
import os
import threading

from src.base.paths import JOIN_USER_DATA_DIR

_CACHE_VERSION = 2
_locks: dict[str, threading.Lock] = {}
_global_lock = threading.Lock()


def _lock_for(username: str) -> threading.Lock:
    with _global_lock:
        lk = _locks.get(username)
        if lk is None:
            lk = threading.Lock()
            _locks[username] = lk
        return lk


def cache_path(username: str) -> str:
    """每用户缓存文件：{user_data}/<user>/.mtxt_library_cache.json（不放进 mtxt 目录）。"""
    d = os.path.join(JOIN_USER_DATA_DIR, username)
    try:
        os.makedirs(d, exist_ok=True)
    except OSError:
        pass
    return os.path.join(d, '.mtxt_library_cache.json')


def load_cache(username: str) -> dict:
    """读取缓存。返回 {version, entries: {abspath_lower: {fp, item}}}。"""
    try:
        with open(cache_path(username), 'r', encoding='utf-8') as f:
            data = json.load(f)
        if data.get('version') != _CACHE_VERSION:
            return {'version': _CACHE_VERSION, 'entries': {}}
        entries = data.get('entries') or {}
        return {'version': _CACHE_VERSION, 'entries': entries}
    except (OSError, ValueError):
        return {'version': _CACHE_VERSION, 'entries': {}}


def save_cache(username: str, cache: dict) -> None:
    """原子写回缓存（tmp + os.replace），加用户锁防并发。"""
    with _lock_for(username):
        path = cache_path(username)
        tmp = path + '.tmp'
        try:
            with open(tmp, 'w', encoding='utf-8') as f:
                json.dump(cache, f, ensure_ascii=False)
            os.replace(tmp, path)
        except OSError:
            try:
                if os.path.exists(tmp):
                    os.remove(tmp)
            except OSError:
                pass


def fingerprint(abs_path: str) -> str | None:
    """文件指纹：mtime_ns:size；不存在返回 None。"""
    try:
        st = os.stat(abs_path)
    except OSError:
        return None
    return '%d:%d' % (st.st_mtime_ns, st.st_size)


def is_hit(abs_path: str, cache: dict) -> bool:
    """命中 = 指纹一致（文件未变）且有 item。"""
    fp = fingerprint(abs_path)
    if fp is None:
        return False
    norm = os.path.abspath(abs_path).lower()
    ent = cache.get('entries', {}).get(norm)
    return bool(ent) and ent.get('fp') == fp


def get_item(abs_path: str, cache: dict) -> dict | None:
    """返回缓存 item（浅拷贝），未命中/指纹不符返回 None。"""
    fp = fingerprint(abs_path)
    if fp is None:
        return None
    norm = os.path.abspath(abs_path).lower()
    ent = cache.get('entries', {}).get(norm)
    if not ent or ent.get('fp') != fp:
        return None
    return dict(ent.get('item') or {})


def put_item(abs_path: str, item: dict, cache: dict) -> None:
    """写入/更新条目（item 会被原样保存，请勿含巨大字段）。"""
    fp = fingerprint(abs_path)
    if fp is None:
        return
    norm = os.path.abspath(abs_path).lower()
    cache.setdefault('entries', {})[norm] = {'fp': fp, 'item': item}


def drop_stale(username: str, cache: dict, keep: list[str]) -> dict:
    """剔除不再存在的文件条目，避免缓存无限增长（keep=仍存在的 abs 路径列表）。"""
    keep_set = {os.path.abspath(p).lower() for p in keep}
    entries = cache.get('entries', {})
    removed = 0
    for k in [k for k in entries if k not in keep_set]:
        del entries[k]
        removed += 1
    if removed:
        save_cache(username, cache)
    return cache
