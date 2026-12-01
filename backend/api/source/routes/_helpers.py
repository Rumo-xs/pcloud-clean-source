"""source 域路由的共用工具（纯函数，无状态）。"""
from __future__ import annotations

import logging

from flask import jsonify, request, session

from src.core.source_host import protocol as P
from src.core.source_host import signing
from src.core.source_host.session import SourceError

_log = logging.getLogger('source_routes')

# 插件错误码 → HTTP 状态：让前端"非 2xx 即失败"的既有判断继续成立，
# 同时保留机器可读的 `code`/`action` 供 UI 决定重试与提示。
_STATUS_BY_CODE = {
    P.NEED_AUTH: 502,
    P.NEED_CAPTCHA: 503,
    P.UPSTREAM_LIMIT: 503,
    P.NEED_PROXY_FETCH: 403,
    P.NOT_IMPLEMENTED: 501,
    P.GONE: 404,
    P.EXPIRED: 502,
}

IMAGE_URL = '/api/source/image'
PLAY_URL = '/api/source/play'
# HLS 的播放地址必须**带 .m3u8 后缀**：xgplayer（以及不少播放器）靠扩展名决定由哪个
# 插件接管播放源；`/api/source/play?token=…` 没有后缀时 hls 插件不会接管，
# 播放器会立刻抛错（实测踩过）。`/play.m3u8` 与 `/play` 是同一个处理函数。
PLAY_URL_HLS = '/api/source/play.m3u8'


def clamp_int(value, default: int, low: int, high: int) -> int:
    """把 query 参数钳到合法区间（协议规定 page_size 默认 20、上限 50）。"""
    try:
        num = int(str(value).strip())
    except (TypeError, ValueError):
        return default
    return max(low, min(high, num))


def _check_csrf() -> bool:
    """写请求的 CSRF 手工比对（AGENTS.md §4.3 的约定写法）。

    `web_main` 里还有一道**全域守卫**（`src.control.security.csrf.register_csrf_guard`）
    对所有已登录会话的 POST/PUT/PATCH/DELETE 生效；这里再比一次是契约要求，
    也让本域路由在脱离 app 工厂做单测时仍然自洽。
    """
    token = request.headers.get('X-CSRF-Token') or request.form.get('csrf_token')
    return bool(token and token == session.get('csrf_token'))


def csrf_error():
    return jsonify({'success': False, 'error': 'CSRF 验证失败',
                    'code': 'ERR_CSRF'}), 403


def error_response(err: SourceError, plugin_id: str = ''):
    """把 SourceError 转成统一 JSON 错误响应。"""
    if err.timeout:
        status = 504
    else:
        status = _STATUS_BY_CODE.get(err.code, 502)
    return jsonify({
        'success': False,
        'error': str(err),
        'code': err.code,
        'action': err.action,
        'retryable': err.retryable,
        'plugin_id': plugin_id or err.plugin_id,
    }), status


def image_proxy_url(real_url: str, ttl: int = signing.DEFAULT_TTL) -> str:
    """把远端图片地址换成宿主代理地址（不暴露远端 URL，规范 §6.2）。"""
    return '%s?%s' % (IMAGE_URL, signing.sign_ref(real_url, ttl))


def publicize_item(item, ttl: int = signing.DEFAULT_TTL) -> dict:
    """Item 出网前处理：`cover.needs_proxy` 的地址换成代理地址。

    `needs_proxy` 为假的保持直连（有些源允许外链，宿主不该多绕一跳带宽）。
    """
    if not isinstance(item, dict):
        return item
    cover = item.get('cover')
    if isinstance(cover, dict) and cover.get('needs_proxy') and cover.get('url'):
        out = dict(item)
        out['cover'] = dict(cover, url=image_proxy_url(cover['url'], ttl))
        return out
    return item


def publicize_page(page: dict, ttl: int = signing.DEFAULT_TTL) -> dict:
    if not isinstance(page, dict):
        return page
    out = dict(page)
    out['items'] = [publicize_item(i, ttl) for i in (page.get('items') or [])]
    return out


def publicize_detail(detail, ttl: int = signing.DEFAULT_TTL) -> dict:
    """Detail 出网前处理：gallery 逐张换代理地址。"""
    if not isinstance(detail, dict):
        return detail
    out = dict(detail)
    out['gallery'] = [image_proxy_url(u, ttl) for u in (detail.get('gallery') or [])]
    return out


def publicize_preview(preview, ttl: int = signing.DEFAULT_TTL) -> dict:
    """Preview 出网前处理：三组图片换代理地址；试看片段**剥掉远端 url**。

    试看片段仍可播：客户端拿它的 `vid` 去 `/api/source/resolve` 走正常签发流程
    （宿主在这里就不把远端地址发出去，规范 §6.1）。
    """
    if not isinstance(preview, dict):
        return preview
    out = dict(preview)
    for key in ('posters', 'backdrops', 'screenshots'):
        out[key] = [image_proxy_url(u, ttl) for u in (preview.get(key) or [])]
    clips = []
    for clip in (preview.get('clips') or []):
        if not isinstance(clip, dict):
            continue
        safe = {k: v for k, v in clip.items() if k != 'url'}
        clips.append(safe)
    out['clips'] = clips
    return out


def resolve_target(args, body=None):
    """从请求里取 `(plugin_id, item_id, vid)`：优先 `u=src://…`，否则拆独立参数。"""
    body = body if isinstance(body, dict) else {}
    raw = (args.get('u') or args.get('id') or body.get('u') or body.get('id') or '').strip()
    pid, item, vid = P.parse_src_uri(raw)
    if not pid:
        pid = (args.get('plugin_id') or body.get('plugin_id') or '').strip()
    if not item:
        item = (args.get('item_id') or body.get('item_id') or '').strip()
    if not vid:
        vid = (args.get('vid') or body.get('vid') or '').strip()
    return pid, item, vid
