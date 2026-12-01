"""POST /api/source/resolve —— 取可播放地址，并换成宿主签名播放地址。

规范 §6.1 的两条硬要求在这里落地：

1. **播放地址永不出网暴露**：响应里只有 `/api/source/play?token=…`，
   远端 URL 与 `headers`（含 Referer/Cookie）被塞进 HMAC 载荷。
2. **令牌过期只回 403，不自动重新 resolve**：`/play` 侧只校验不重试
   —— 否则一个过期链接会变成"无限刷新资源"的放大器。客户端要续播必须
   重新调本接口（那是一次有节制的、可审计的调用）。

令牌 TTL = `min(15 分钟, Playable.expires_at - now)`：绝不比源站声明的有效期长，
否则会出现"宿主说能播、源站说已过期"的错位。

为什么是 POST：这是**签发凭据**的动作（产生一个可播 URL），不是幂等读取；
用 POST 也让 CSRF 校验的适用面更自然（写请求）。
"""
from __future__ import annotations

import logging
import time

from flask import Blueprint, jsonify, request, session

from src.control.security.decorators import require_login

from backend.api.source.routes._helpers import (PLAY_URL, PLAY_URL_HLS, _check_csrf,
                                                csrf_error, error_response,
                                                resolve_target)
from backend.api.source.services import catalog, invoke
from src.core.source_host import contracts, pool, protocol as P, signing
from src.core.source_host.session import SourceError

_log = logging.getLogger('source_routes')

bp = Blueprint('source_resolve', __name__)

MIN_TOKEN_TTL = 30


def _target_from_request():
    body = request.get_json(silent=True) or {}
    return resolve_target(request.args, body)


def _issue(playable: dict, username: str, plugin_id: str) -> dict:
    """给一个 Playable 签出宿主播放地址（含字幕轨的同源代理地址）。"""
    left = int(playable['expires_at'] - time.time())
    ttl = max(MIN_TOKEN_TTL, min(signing.DEFAULT_TTL, left))
    token = signing.sign({
        'n': username,                                   # 绑用户：防越权取流
        'p': plugin_id,
        'u': playable['url'],
        'h': playable.get('headers') or {},
        'c': playable.get('container') or '',
        'v': playable.get('vid') or '',
    }, ttl=ttl)
    # 字幕轨同样**不能**把远端地址给客户端：跨域 + 防盗链直接取不到，
    # 且 `<track>` 需要同源。走同一套 /play 子引用（它只是搬运字节，不关心是不是分片）。
    subs = []
    for sub in (playable.get('subtitles') or []):
        item = dict(sub)
        if item.get('url'):
            item['url'] = '%s?%s' % (PLAY_URL, signing.sign_ref(item['url'], ttl))
        subs.append(item)
    # HLS 走带 .m3u8 后缀的别名，让播放器的 hls 插件能靠扩展名接管
    base = PLAY_URL_HLS if (playable.get('container') == 'hls') else PLAY_URL
    return {
        'play_url': '%s?token=%s' % (base, token),
        'vid': playable.get('vid') or '',
        'container': playable.get('container') or 'other',
        'playback_mode': playable.get('playback_mode') or 'proxy',
        'quality': playable.get('quality') or {},
        'subtitles': subs,
        'audio_tracks': playable.get('audio_tracks') or [],
        'expires_at': playable['expires_at'],
        'token_ttl': ttl,
    }


@bp.route('/resolve', methods=['POST'])
@require_login
def resolve():
    if not _check_csrf():
        return csrf_error()
    username = session.get('username') or ''
    pid, item, vid = _target_from_request()
    if not pid or not (item or vid):
        return jsonify({'success': False,
                        'error': '缺少寻址参数（u=src://plugin/item#vid）'}), 400

    # 引用形态要对齐插件的宽容解析：有 vid 时把 vid 放进引用，否则给 item 本身
    ref = P.build_src_uri(pid, item, vid) if item else vid
    allowed = ('proxy', 'direct')
    try:
        mf = catalog.require(username, pid)
        allowed = tuple(mf.capabilities.get('playback_modes') or allowed) or allowed
        raw = invoke.fetch(username, pid, P.M_RESOLVE, {'id': ref},
                           use_cache=True, ttl=None, timeout=30.0)
    except catalog.SourceNotFound as e:
        return jsonify({'success': False, 'error': str(e)}), 404
    except catalog.SourceGated as e:
        return jsonify({'success': False, 'error': str(e),
                        'code': 'ERR_GATED', 'plugin_id': pid}), 403
    except SourceError as e:
        return error_response(e, pid)

    playables = contracts.clean_playable_list(raw, allowed_modes=allowed)
    if not playables:
        return jsonify({'success': False,
                        'error': '该源未返回可播放的片源（可能是 DRM 或不支持的类型）',
                        'code': 'ERR_NO_PLAYABLE'}), 502

    items = [_issue(p, username, pid) for p in playables]
    return jsonify({
        'success': True,
        'plugin_id': pid,
        'u': ref,
        'primary': items[0],
        'items': items,
        'session_running': pool.peek(pid) is not None,
    })
