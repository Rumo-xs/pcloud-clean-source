"""调用插件方法 + TTL 缓存 + 错误归一 —— 所有只读路由的唯一调用入口。

抽这一层是为了让"缓存键怎么算、TTL 取多少、缓存命中要不要跳过池子"只有一处实现。
缓存键**不含 username**：源内容对所有宿主用户是同一份（规范 §8 的 key 也只有
plugin_id + 参数），带上用户会把缓存切成 N 份、命中率掉到 1/N。
真正需要绑定用户的是**播放令牌**（`signing.py` 的入口令牌），不是数据缓存。
"""
from __future__ import annotations

import logging

from backend.api.source.services import cache, catalog
from src.core.source_host import pool

_log = logging.getLogger('source_host.invoke')


def fetch(username: str, plugin_id: str, method: str, params: dict | None = None,
          ttl: int | None = None, use_cache: bool = True, timeout: float | None = None):
    """调用一次插件方法。抛 `catalog.SourceNotFound` / `SourceGated` / `SourceError`。"""
    mf = catalog.require(username, plugin_id)
    key = cache.make_key(method, mf.plugin_id, params)
    if use_cache:
        hit = cache.get(key)
        if hit is not None:
            _log.debug('缓存命中 %s', key)
            return hit
    result = pool.get_session(mf).call(method, params or {}, timeout=timeout)
    if use_cache:
        cache.put(key, result, cache.ttl_for(method, ttl))
    return result


def invalidate(plugin_id: str = '') -> int:
    """清缓存（插件被覆盖升级 / 健康检查失败后调用）。"""
    return cache.invalidate(plugin_id)
