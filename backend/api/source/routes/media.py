"""GET /api/source/play · /api/source/image —— 宿主代理（协议规范 §6）。

两个端点的共同点：**客户端拿到的永远是宿主地址**，远端 URL 与它需要的头
（Referer/UA/Cookie）只存在于签名令牌里。这样防盗链、跨域、混合内容一次性解决，
也把"源站地址 + 用户 IP"的暴露面收回到宿主。

`/play` 与 `/play.m3u8` 是**同一个处理函数**（两个路由别名）：不少播放器（含 xgplayer）
按 URL 扩展名决定由哪个插件接管播放源，因此 HLS 的播放地址必须带 `.m3u8` 后缀。
三段入参形态：
  1. `token=<入口令牌>` —— `resolve` 签发，全量载荷（远端 URL + 头 + 容器）
  2. `u=<b64>&e=<exp>&s=<sig>` —— 播放列表改写出的**子引用**（分片 / 密钥 / 变体列表）
  3. 两者都给时以子引用为准（子引用不带用户身份，分片没有越权价值）

HLS 的处理：命中 `#EXTM3U` 的响应**不直接回给客户端**，而是逐条 URI 换成同源
子引用再回 —— 播放列表、变体列表、分片、AES-128 密钥因此全部走同一代理。

⚠ 端点必然被高频调用（一集短剧几十个分片），响应一律带 `X-Log-Quiet: 1`，
避免把日志与访问统计刷爆（项目既有纪律）。
"""
from __future__ import annotations

import logging

from flask import Blueprint, Response, jsonify, request, session, stream_with_context

from src.core.source_host import fetch, hls, signing, ssrf_guard

from backend.api.source.services import image_cache
from backend.api.source.routes._helpers import PLAY_URL

_log = logging.getLogger('source_routes')

bp = Blueprint('source_media', __name__)

STREAM_HEADERS = ('content-type', 'content-length', 'content-range', 'accept-ranges',
                  'last-modified', 'etag')
HLS_CTYPE = 'application/vnd.apple.mpegurl'
PLAYLIST_MAX = 2 * 1024 * 1024


def _quiet(resp):
    """标记为静默响应（不写访问日志、日志降到 debug）。"""
    resp.headers['X-Log-Quiet'] = '1'
    return resp


def _error(msg: str, status: int):
    return _quiet(jsonify({'success': False, 'error': msg})), status


def _is_playlist_path(url: str) -> bool:
    path = (url or '').split('?')[0].lower()
    return path.endswith('.m3u8') or path.endswith('.m3u')


def _playlist_ref_factory():
    """子引用工厂：给播放列表里每条 URI 签一个短时效代理查询串。"""
    def make_ref(absolute_url: str) -> str:
        return '%s?%s' % (PLAY_URL, signing.sign_ref(absolute_url))
    return make_ref


def _serve_playlist(up) -> Response:
    text = up.read_all(PLAYLIST_MAX).decode('utf-8', errors='replace')
    if not hls.looks_like_playlist(up.url, up.content_type, text):
        return _byte_response(up.status, up.headers, text.encode('utf-8'))
    rewritten = hls.rewrite(text, up.url, _playlist_ref_factory())
    resp = Response(rewritten, status=200, mimetype=HLS_CTYPE)
    resp.headers['Cache-Control'] = 'no-store'
    return _quiet(resp)


def _byte_response(status: int, headers: dict, body: bytes) -> Response:
    resp = Response(body, status=status)
    for key in STREAM_HEADERS:
        if key in headers:
            resp.headers[key] = headers[key]
    resp.headers.setdefault('Content-Type', 'application/octet-stream')
    resp.headers['Cache-Control'] = 'private, max-age=60'
    return _quiet(resp)


def _stream_response(up) -> Response:
    def _gen():
        try:
            yield from up.chunks()
        finally:
            up.close()

    resp = Response(stream_with_context(_gen()), status=up.status)
    for key in STREAM_HEADERS:
        if key in up.headers:
            resp.headers[key] = up.headers[key]
    resp.headers.setdefault('Content-Type', 'application/octet-stream')
    resp.headers.setdefault('Accept-Ranges', 'bytes')
    resp.headers['Cache-Control'] = 'private, max-age=60'
    return _quiet(resp)


@bp.route('/play', methods=['GET'])
@bp.route('/play.m3u8', methods=['GET'])   # HLS 专用别名：见下方注释（扩展名决定插件接管）
def play():
    """播放/分片代理。入口令牌走 session 校验，子引用走签名校验。"""
    ref_u = request.args.get('u')

    if ref_u:
        real = signing.verify_ref(ref_u, request.args.get('e'), request.args.get('s'))
        if not real:
            return _error('播放引用无效或已过期', 403)
        return _proxy(real, {}, container='', range_header=request.headers.get('Range', ''))

    payload = signing.verify(request.args.get('token') or '')
    if not payload:
        return _error('播放令牌无效或已过期', 403)
    user = session.get('username')
    if user and payload.get('n') and user != payload['n']:
        return _error('播放令牌不属于当前用户', 403)
    url = payload.get('u') or ''
    if not url:
        return _error('播放令牌缺少目标地址', 403)
    return _proxy(url, payload.get('h') or {}, container=str(payload.get('c') or ''),
                  range_header=request.headers.get('Range', ''))


def _proxy(url: str, headers: dict, container: str, range_header: str):
    probable_playlist = container == 'hls' or _is_playlist_path(url)
    try:
        up = fetch.open_upstream(url, headers=headers,
                                 range_header='' if probable_playlist else range_header)
    except ssrf_guard.SsrfError as e:
        _log.warning('播放目标被 SSRF 策略拒绝: %s', e)
        return _error('源地址不被允许: %s' % e, 403)
    except fetch.FetchError as e:
        return _error('回源失败: %s' % e, 502)

    if probable_playlist:
        try:
            return _serve_playlist(up)
        finally:
            up.close()
    if up.status >= 400:
        try:
            body = up.read_all(PLAYLIST_MAX)
        except Exception:
            body = b''
        finally:
            up.close()
        return _byte_response(up.status, up.headers, body)
    return _stream_response(up)


@bp.route('/image', methods=['GET'])
def image():
    """封面代理：签名引用 + 磁盘 LRU（规范 §6.2）。"""
    real = signing.verify_ref(request.args.get('u'), request.args.get('e'), request.args.get('s'))
    if not real:
        return _error('图片引用无效或已过期', 403)
    try:
        data, content_type = image_cache.get_image(real)
    except ssrf_guard.SsrfError as e:
        return _error('图片地址不被允许: %s' % e, 403)
    except fetch.FetchError as e:
        return _error('取图失败: %s' % e, 502)
    resp = Response(data, status=200, mimetype=content_type or 'application/octet-stream')
    resp.headers['Cache-Control'] = 'private, max-age=86400'
    return _quiet(resp)
