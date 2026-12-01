"""方法级 TTL 内存缓存（协议规范 §8 的 TTL 表落地）。

为什么是内存而不是磁盘：这些是**会话内的热数据**（一次浏览要翻好几页、
每个条目都要 detail）。落盘会在重启后拿到可能已过期的上游数据，
而协议里 `resolve` 有"播放地址永不过缓存寿命"的硬约束 —— 内存 + 短 TTL
更容易保证这条。重启丢缓存是可接受的代价（重新问插件即可）。

容量策略：条目数上限 + 到期即弃 + 满了丢**最早写入**的。不做 LRU 精确统计
（统计成本高于收益），只保证内存有界。
"""
from __future__ import annotations

import hashlib
import json
import threading
import time

# 规范 §8 的 TTL 表（秒）
_TTL = {
    'source.filters': 24 * 3600,
    'source.browse': 5 * 60,
    'source.search': 5 * 60,
    'source.detail': 12 * 3600,
    'source.preview': 6 * 3600,
    'source.subtitle': 24 * 3600,
    'source.resolve': 60,
    'source.health': 60,
}
DEFAULT_TTL = 60
MAX_ENTRIES = 512

_lock = threading.Lock()
_store: dict = {}          # key -> (expire_at, value)


def ttl_for(method: str, ttl: int | None = None) -> int:
    if ttl is not None:
        return max(1, int(ttl))
    return _TTL.get(method, DEFAULT_TTL)


def make_key(method: str, plugin_id: str, params=None, username: str = '') -> str:
    """稳定缓存键。`username` 只在**用户相关**的方法上参与（见各调用点）。

    参数一律排序序列化后再 hash —— 用 `str(dict)` 会因插入顺序不同而错失命中。
    """
    blob = json.dumps(params or {}, ensure_ascii=False, sort_keys=True, default=str)
    digest = hashlib.sha1(blob.encode('utf-8')).hexdigest()[:20]
    return '%s|%s|%s|%s' % (method, plugin_id, username, digest)


def get(key: str):
    """取缓存；不存在或过期返回 None。"""
    item = _store.get(key)
    if not item:
        return None
    expire_at, value = item
    if expire_at < time.time():
        with _lock:
            _store.pop(key, None)
        return None
    return value


def put(key: str, value, ttl: int = DEFAULT_TTL) -> None:
    now = time.time()
    with _lock:
        if len(_store) >= MAX_ENTRIES:
            _evict_locked(now)
        _store[key] = (now + max(1, int(ttl)), value)


def invalidate(plugin_id: str = '') -> int:
    """按插件清缓存（插件升级/健康检查失败后调用）；空字符串清全部。"""
    with _lock:
        if not plugin_id:
            count = len(_store)
            _store.clear()
            return count
        victims = [k for k in _store if k.startswith('%s' % plugin_id)
                   or '|%s|' % plugin_id in k]
        for k in victims:
            _store.pop(k, None)
        return len(victims)


def _evict_locked(now: float) -> None:
    expired = [k for k, (exp, _) in _store.items() if exp < now]
    for k in expired:
        _store.pop(k, None)
    if len(_store) < MAX_ENTRIES:
        return
    oldest = sorted(_store.items(), key=lambda kv: kv[1][0])
    for k, _ in oldest[:max(1, len(oldest) // 4)]:
        _store.pop(k, None)


def stats() -> dict:
    now = time.time()
    with _lock:
        alive = sum(1 for exp, _ in _store.values() if exp >= now)
        return {'entries': len(_store), 'alive': alive, 'max': MAX_ENTRIES}
