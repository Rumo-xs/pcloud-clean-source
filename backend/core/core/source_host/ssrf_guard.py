"""SSRF 防线 —— 外部源给的 URL **一律不可信**（协议规范 §7）。

插件是第三方代码，它返回的 `Playable.url` / `Item.cover.url` / playlist 里的分片地址
都会被宿主取回。若不设防，一个恶意插件就能让宿主去请求 `http://192.168.1.1/`、
`http://127.0.0.1:5000/api/admin/...` 或云元数据地址 —— 这是**宿主代插件发请求**
这一能力的固有风险，必须在取回前拦掉。

三道闸（缺一不可）：
  1. **scheme 白名单**（只 http/https）+ 拒绝带内嵌凭据的 URL
  2. **DNS 逐地址校验**：解析出的**每一个** A/AAAA 都必须落在公网
     （只看第一个地址是经典漏洞：`evil.com` 解析到 1 个公网 + 1 个内网）
  3. **重定向逐跳重校验**：`fetch` 里手工跟随，每一跳都重新过 1+2
     （否则 `https://public.example → http://169.254.169.254/` 一条 302 就绕过）

⚠ 本模块只做"能不能去"，不做"去了拿什么"。连接复用/超时/流式读取在 `fetch.py`。
"""
from __future__ import annotations

import ipaddress
import logging
import socket
from urllib.parse import urlsplit

_log = logging.getLogger('source_host.ssrf')

ALLOWED_SCHEMES = ('http', 'https')
# 额外封禁的主机名（DNS 层面不一定能拦到，例如 hosts 文件或搜索域补全）
BLOCKED_HOST_SUFFIX = ('.local', '.localhost', '.internal', '.home.arpa')
BLOCKED_HOSTS = {'localhost', 'localhost.localdomain'}


class SsrfError(ValueError):
    """目标地址被安全策略拒绝（面向用户：源地址不安全）。"""


def _is_blocked_ip(ip) -> bool:
    """判断单个 IP 是否属于不可访问范围。"""
    return bool(
        ip.is_private or ip.is_loopback or ip.is_link_local
        or ip.is_multicast or ip.is_reserved or ip.is_unspecified
        or getattr(ip, 'is_site_local', False)
    )


def check_host(host: str, port=None) -> list:
    """解析主机名并要求**全部**地址都是公网 IP；返回解析出的地址列表。

    纯 IP 字面量不查 DNS，直接判定；域名查不到（NXDOMAIN 等）也视为失败 ——
    正是这些"解析异常"常被用来做 DNS rebinding 的时序窗口。
    """
    host = (host or '').strip().strip('[]')
    if not host:
        raise SsrfError('地址为空')
    lower = host.lower()
    if lower in BLOCKED_HOSTS or lower.endswith(BLOCKED_HOST_SUFFIX):
        raise SsrfError('拒绝内网/本机地址: %s' % host)

    literal = lower.split('%')[0]          # IPv6 可能带 scope id（fe80::1%eth0）
    try:
        ip = ipaddress.ip_address(literal)
    except ValueError:
        ip = None
    if ip is not None:
        # ⚠ 字面量 IP **也必须过内网判定** —— 早期版本在这里直接 return，
        # 导致 `http://127.0.0.1:5000/…` / `http://192.168.1.1/` 能穿过防线
        # （实测真的被代理回了本机服务）。这条分支是 SSRF 防线最常被绕的口子。
        if _is_blocked_ip(ip):
            raise SsrfError('拒绝内网/本机地址: %s' % host)
        return [ip]

    try:
        infos = socket.getaddrinfo(host, port or 443, proto=socket.IPPROTO_TCP)
    except socket.gaierror as e:
        raise SsrfError('域名无法解析: %s（%s）' % (host, e)) from e
    if not infos:
        raise SsrfError('域名无解析结果: %s' % host)

    addrs, bad = [], []
    for info in infos:
        raw = info[4][0].split('%')[0]     # 去掉 IPv6 scope id
        try:
            ip = ipaddress.ip_address(raw)
        except ValueError:
            continue
        if _is_blocked_ip(ip):
            bad.append(raw)
        addrs.append(ip)
    if bad:
        raise SsrfError('目标解析到内网地址，已拒绝: %s → %s' % (host, ','.join(bad)))
    if not addrs:
        raise SsrfError('域名无可用的公网地址: %s' % host)
    return addrs


def check_url(url: str) -> str:
    """校验一个完整 URL，返回它本身；不合法抛 SsrfError。"""
    raw = (url or '').strip()
    if not raw:
        raise SsrfError('地址为空')
    if len(raw) > 4096:
        raise SsrfError('地址过长')
    parts = urlsplit(raw)
    scheme = (parts.scheme or '').lower()
    if scheme not in ALLOWED_SCHEMES:
        raise SsrfError('仅支持 http/https，收到: %s' % (scheme or '(空)'))
    if parts.username or parts.password:
        raise SsrfError('拒绝带内嵌凭据的地址')
    if not parts.hostname:
        raise SsrfError('地址缺少主机名')
    try:
        port = parts.port
    except ValueError as e:                # 非法端口（如 :99999）
        raise SsrfError('端口非法: %s' % e) from e
    check_host(parts.hostname, port)
    return raw


def safe_scheme(url: str) -> bool:
    """只做 scheme 判断（用于"要不要试着取回"的快速前置判断，不触 DNS）。"""
    try:
        return (urlsplit((url or '').strip()).scheme or '').lower() in ALLOWED_SCHEMES
    except Exception:
        return False
