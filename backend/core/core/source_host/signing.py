"""播放/代理令牌 —— HMAC 短时效签名（协议规范 §6.1）。

两条硬要求：

1. **播放地址永不出网暴露**：`<video src>` 只能指向宿主自己的
   `/api/source/play?token=…`，远端真实地址与 `headers`（含 Referer/Cookie）
   只存在于宿主的令牌载荷里。这样既解决了跨域/防盗链，也不把源站 URL 漏给客户端。
2. **令牌校验失败/过期只回 403，绝不自动重新 resolve**：
   否则 `/play` 会退化成"无限刷新资源"的放大器。

载荷设计（两类令牌共用同一签名函数）：
  - **入口令牌**（`resolve` 签发）：绑定用户 + 插件 + 远端 URL + 响应头 + 过期时刻。
    用户维度必须绑 —— 否则 A 用户拿到的链接可被 B 用户直接用（越权取流）。
  - **子引用**（playlist 改写时签发）：绑定"某个真实上游 URL + 过期时刻"，
    让 m3u8 里的分片/密钥 URI 也能走同一代理，而**不带**用户身份
    （分片没有越权价值，且要让 URL 短）。

密钥存在 `data/join/source_proxy.key`（随机 32 字节，首次自动生成）。
不复用 flask 的 secret_key：core 层不依赖 flask（分层铁律）。
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import os
import secrets
import threading
import time

from src.base.paths import JOIN_DIR

_log = logging.getLogger('source_host.signing')

KEY_FILE = os.path.join(JOIN_DIR, 'source_proxy.key')
DEFAULT_TTL = 900                 # 15 分钟（规范 §6.1）
MAX_TTL = 3600
_key_lock = threading.Lock()
_key_cache = b''


def _key() -> bytes:
    """取（或首次生成）本机签名密钥。"""
    global _key_cache
    if _key_cache:
        return _key_cache
    with _key_lock:
        if _key_cache:
            return _key_cache
        try:
            if os.path.isfile(KEY_FILE):
                with open(KEY_FILE, 'rb') as f:
                    raw = f.read().strip()
                if len(raw) >= 32:
                    _key_cache = raw
                    return _key_cache
            os.makedirs(os.path.dirname(KEY_FILE), exist_ok=True)
            raw = secrets.token_bytes(32)
            with open(KEY_FILE, 'wb') as f:
                f.write(raw)
            try:
                os.chmod(KEY_FILE, 0o600)
            except OSError:
                pass
            _key_cache = raw
            _log.info('已生成本机影视源代理密钥 %s', KEY_FILE)
        except Exception as e:                       # 极端情况下退化为进程内密钥
            _log.error('读写代理密钥失败，改用进程内临时密钥: %s', e)
            _key_cache = secrets.token_bytes(32)
        return _key_cache


def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode('ascii').rstrip('=')


def _unb64(text: str) -> bytes:
    pad = '=' * (-len(text) % 4)
    return base64.urlsafe_b64decode(text + pad)


def _mac(payload: bytes) -> bytes:
    return hmac.new(_key(), payload, hashlib.sha256).digest()


def sign(payload: dict, ttl: int = DEFAULT_TTL) -> str:
    """把载荷签成 `b64(json).b64(sig)` 形式的令牌。"""
    body = dict(payload)
    body['exp'] = int(time.time()) + max(30, min(int(ttl or DEFAULT_TTL), MAX_TTL))
    raw = json.dumps(body, ensure_ascii=False, separators=(',', ':')).encode('utf-8')
    return '%s.%s' % (_b64(raw), _b64(_mac(raw)))


def verify(token: str):
    """校验令牌并返回载荷；无效/过期返回 None（调用方一律回 403）。"""
    if not token or '.' not in token:
        return None
    left, right = token.split('.', 1)
    try:
        raw = _unb64(left)
        sig = _unb64(right)
    except Exception:
        return None
    if not hmac.compare_digest(sig, _mac(raw)):
        _log.warning('代理令牌签名不匹配（可能被篡改）')
        return None
    try:
        payload = json.loads(raw.decode('utf-8'))
    except Exception:
        return None
    if not isinstance(payload, dict):
        return None
    if int(payload.get('exp') or 0) < time.time():
        return None
    return payload


# ===== 子引用（m3u8 里的分片/密钥 URI）=====
# 形如 `u=<b64url(url)>&e=<exp>&s=<sig[:16]>`，比整包令牌短得多 —— 一个 playlist
# 可能有几百行，逐行塞完整 JSON 令牌会让 URL 膨胀到不可读。

def sign_ref(url: str, ttl: int = DEFAULT_TTL) -> str:
    """把单个上游 URL 签成查询串片段（不含前导 `?`）。"""
    exp = int(time.time()) + max(30, min(int(ttl or DEFAULT_TTL), MAX_TTL))
    msg = ('%s|%d' % (url, exp)).encode('utf-8')
    sig = _b64(hmac.new(_key(), msg, hashlib.sha256).digest())[:22]
    return 'u=%s&e=%d&s=%s' % (_b64(url.encode('utf-8')), exp, sig)


def verify_ref(encoded_url: str, exp, sig: str):
    """校验子引用，通过返回真实 URL，否则 None。"""
    if not encoded_url or not sig:
        return None
    try:
        url = _unb64(encoded_url).decode('utf-8')
        exp_i = int(exp)
    except Exception:
        return None
    if exp_i < time.time():
        return None
    msg = ('%s|%d' % (url, exp_i)).encode('utf-8')
    expect = _b64(hmac.new(_key(), msg, hashlib.sha256).digest())[:22]
    if not hmac.compare_digest(expect, str(sig)):
        return None
    return url
