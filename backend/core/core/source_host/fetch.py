"""带安全校验的上游取回 —— 封面代理与播放代理**共用**的唯一回源入口。

职责：把一个（来自不可信插件的）URL 安全地取回来，并把字节以流的形式交给调用方。
不做任何业务判断（那是 routes / services 的事）。

三条纪律（都是踩过的坑）：

- **绝不透传 `Host` 头**。源站和分片常在不同 CDN；把播放列表请求的 Host 复用到
  分片请求上，会被分片 CDN 直接 reset（实测）。`headers` 里通常只需要 `User-Agent`。
- **强制 `Accept-Encoding: identity`**。一旦上游 gzip，`Content-Length` 与 Range
  的字节偏移就不再是实体字节，206 分段会错位。
- **`trust_env=False`**。本机环境若有 `HTTP_PROXY/HTTPS_PROXY`，requests 会对
  本机/内网地址也返回假 502（27 字节 body）；代理策略由宿主自己决定，不读环境。

重定向**手工跟随并逐跳重校验**：`requests` 的自动跟随会让 `public → 169.254.169.254`
一条 302 就绕过 SSRF 防线。
"""
from __future__ import annotations

import logging
from urllib.parse import urljoin

import requests

from src.core.source_host.ssrf_guard import SsrfError, check_url

_log = logging.getLogger('source_host.fetch')

UA_DEFAULT = ('Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 '
              '(KHTML, like Gecko) Chrome/126.0 Safari/537.36')

# 不允许插件指定的头（安全与正确性都相关）
_FORBIDDEN_HEADERS = {'host', 'connection', 'content-length', 'transfer-encoding',
                      'accept-encoding', 'te', 'upgrade'}
# 可以回传给客户端的响应头（其余一律丢弃，避免漏出 Set-Cookie 之类）
PASS_RESPONSE_HEADERS = ('content-type', 'content-length', 'content-range',
                         'accept-ranges', 'last-modified', 'etag')
MAX_REDIRECTS = 5
CHUNK = 65536

_session = None


class FetchError(RuntimeError):
    """回源失败（面向用户：源站不可达）。"""


def _get_session() -> requests.Session:
    global _session
    if _session is None:
        s = requests.Session()
        s.trust_env = False                 # 不读 HTTP_PROXY 等环境变量
        s.max_redirects = 0
        _session = s
    return _session


def clean_headers(raw) -> dict:
    """过滤插件给的头：剔除 Host/Connection/Content-Length 等不可控项。"""
    out = {}
    if not isinstance(raw, dict):
        return out
    for key, value in raw.items():
        name = str(key).strip()
        if not name or name.lower() in _FORBIDDEN_HEADERS:
            if name:
                _log.debug('丢弃插件下发的头: %s', name)
            continue
        text = str(value)
        if '\n' in text or '\r' in text:    # 头注入
            continue
        out[name] = text[:1024]
    out.setdefault('User-Agent', UA_DEFAULT)
    out['Accept-Encoding'] = 'identity'
    return out


class Upstream:
    """一次成功的上游响应（流式；调用方必须 close）。"""

    def __init__(self, status: int, headers: dict, url: str, resp):
        self.status = status
        self.headers = headers
        self.url = url                  # 最终 URL（经过全部跳转）
        self._resp = resp

    @property
    def content_type(self) -> str:
        return (self.headers.get('content-type') or '').split(';')[0].strip().lower()

    def chunks(self):
        try:
            yield from self._resp.iter_content(CHUNK)
        except Exception as e:                       # 中途断流：交给上层结束响应
            _log.warning('上游读取中断 %s: %s', self.url, e)

    def read_all(self, max_bytes: int) -> bytes:
        """读满整个响应（有上限；超限抛 FetchError 而不是悄悄截断）。"""
        buf = bytearray()
        for chunk in self.chunks():
            buf.extend(chunk)
            if len(buf) > max_bytes:
                raise FetchError('响应超过上限 %d 字节' % max_bytes)
        return bytes(buf)

    def close(self):
        try:
            self._resp.close()
        except Exception:
            pass


def open_upstream(url: str, headers=None, range_header: str = '',
                  timeout: float = 20.0, max_redirects: int = MAX_REDIRECTS) -> Upstream:
    """安全地发起一次 GET（流式）。返回 Upstream；调用方负责 close()。

    range_header 形如 `bytes=start-end`，原样转发给上游；上游不支持时按它的
    实际响应处理（可能是 200 全量），由路由层决定怎么回给客户端。
    """
    target = (url or '').strip()
    hdrs = clean_headers(headers)
    if range_header:
        hdrs['Range'] = str(range_header)[:128]
    sess = _get_session()

    for hop in range(max_redirects + 1):
        try:
            check_url(target)                    # 每一跳都重新过 scheme + DNS
        except SsrfError:
            raise
        try:
            resp = sess.get(target, headers=hdrs, stream=True, timeout=timeout,
                            allow_redirects=False)
        except requests.RequestException as e:
            raise FetchError('回源失败: %s' % e) from e

        if resp.status_code in (301, 302, 303, 307, 308):
            location = resp.headers.get('Location') or ''
            resp.close()
            if not location:
                raise FetchError('上游返回重定向但缺少 Location')
            if hop >= max_redirects:
                raise FetchError('重定向次数过多（>%d）' % max_redirects)
            target = urljoin(target, location)
            _log.debug('回源重定向 %d → %s', hop + 1, target)
            continue

        out_headers = {k.lower(): v for k, v in resp.headers.items()
                       if k.lower() in PASS_RESPONSE_HEADERS}
        return Upstream(resp.status_code, out_headers, target, resp)

    raise FetchError('重定向次数过多')


def fetch_bytes(url: str, headers=None, max_bytes: int = 4 * 1024 * 1024,
                timeout: float = 20.0):
    """取回小体积内容（图片、m3u8 文本）。返回 `(bytes, content_type, final_url)`。"""
    up = open_upstream(url, headers=headers, timeout=timeout)
    try:
        if up.status >= 400:
            raise FetchError('上游返回 HTTP %d' % up.status)
        return up.read_all(max_bytes), up.content_type, up.url
    finally:
        up.close()


def fetch_text(url: str, headers=None, max_bytes: int = 2 * 1024 * 1024,
               timeout: float = 20.0):
    """取回文本（m3u8 用）。优先 UTF-8，失败回退本地编码。"""
    raw, ctype, final = fetch_bytes(url, headers=headers, max_bytes=max_bytes,
                                    timeout=timeout)
    for enc in ('utf-8', 'gbk'):
        try:
            return raw.decode(enc), final
        except UnicodeDecodeError:
            continue
    return raw.decode('utf-8', errors='replace'), final
