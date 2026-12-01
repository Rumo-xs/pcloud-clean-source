# -*- coding: utf-8 -*-
"""设备令牌：给移动壳一个不依赖 Cookie 的长期登录凭据。

为什么需要它：
  · Flutter WebView 里的 session cookie 是 **HttpOnly**，Dart 侧读不到；
  · `WebViewCookieManager` 对 **IP 形式的 host**（10.x.x.x）读写都不可靠，
    `getCookies()` 经常直接返回空 —— 于是 `_persistCookies()` 一直是空转；
  · 结果就是"清后台 → cookie 没了 → 重新登录"。

这里签发一个普通字符串令牌，由前端写入 localStorage，
App 直接读写 localStorage 就能带着它走，彻底绕开 cookie 的 domain/HttpOnly 限制。

存储：`data/join/device_tokens.json`，写入用 fsync 同步落盘（进程被杀也不丢）。
"""
from __future__ import annotations

import json
import logging
import os
import secrets
import threading
import time

from backend.core.base.paths import JOIN_DIR

_log = logging.getLogger('device_token')
_lock = threading.Lock()

_STORE = os.path.join(JOIN_DIR, 'device_tokens.json')

TOKEN_TTL = 90 * 24 * 3600      # 90 天


def _load() -> dict:
    try:
        with open(_STORE, 'r', encoding='utf-8') as f:
            data = json.load(f)
            return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _save(data: dict) -> None:
    try:
        os.makedirs(os.path.dirname(_STORE), exist_ok=True)
        tmp = _STORE + '.tmp'
        with open(tmp, 'w', encoding='utf-8') as f:
            json.dump(data, f, ensure_ascii=False)
            f.flush()
            os.fsync(f.fileno())        # 同步落盘
        os.replace(tmp, _STORE)
    except OSError as e:
        _log.warning('设备令牌写入失败: %s', e)


def issue_token(username: str) -> str:
    """签发新令牌；同一用户只保留最新一个（避免文件无限膨胀）。"""
    token = secrets.token_urlsafe(32)
    now = int(time.time())
    with _lock:
        data = _load()
        data = {
            k: v for k, v in data.items()
            if isinstance(v, dict)
            and now - int(v.get('created', 0)) < TOKEN_TTL
            and v.get('username') != username
        }
        data[token] = {'username': username, 'created': now}
        _save(data)
    return token


def issue_or_get_token(username: str) -> str:
    """已有未过期令牌就复用，没有才签发。

    页面每次加载都会来领一次；如果每次都新建，多开标签页会互相踢掉。
    """
    now = int(time.time())
    with _lock:
        data = _load()
        for k, v in data.items():
            if (isinstance(v, dict)
                    and v.get('username') == username
                    and now - int(v.get('created', 0)) < TOKEN_TTL):
                return k
    return issue_token(username)


def verify_token(token: str) -> str | None:
    """校验令牌，返回用户名；无效/过期返回 None。"""
    if not token:
        return None
    with _lock:
        data = _load()
    item = data.get(token)
    if not isinstance(item, dict):
        return None
    if time.time() - int(item.get('created', 0)) > TOKEN_TTL:
        return None
    return item.get('username')


def revoke_token(token: str) -> None:
    if not token:
        return
    with _lock:
        data = _load()
        if data.pop(token, None) is not None:
            _save(data)
