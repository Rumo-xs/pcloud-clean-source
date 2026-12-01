"""GET /api/source/detail · /api/source/preview —— 单条目的详情与预览素材。

寻址（规范 §5.1）：`u=src://<plugin_id>/<item_id>[#<vid>]`。
宿主不解析 item_id 的语义，只按 plugin_id 路由、把 item_id 原样回传。

两个接口都走 TTL 缓存（detail 12h / preview 6h），且**出网前把所有远端地址
换成宿主代理地址或剥掉** —— 客户端拿不到源站 URL，也就绕不过宿主的
防盗链处理与 SSRF 校验。
"""
from __future__ import annotations

import logging

from flask import Blueprint, jsonify, request, session

from src.control.security.decorators import require_login

from backend.api.source.routes._helpers import (error_response, publicize_detail,
                                                publicize_preview, resolve_target)
from backend.api.source.services import catalog, external_media, invoke
from src.core.source_host import contracts, protocol as P
from src.core.source_host.session import SourceError

_log = logging.getLogger('source_routes')

bp = Blueprint('source_detail', __name__)


def _target_or_error(args):
    """解析寻址参数；返回 `(pid, item, vid)`，不合法时返回 `(None, resp)`。"""
    pid, item, _vid = resolve_target(args)
    if not pid or not item:
        return None, (jsonify({'success': False,
                               'error': '缺少寻址参数（u=src://plugin/item）'}), 400)
    return (pid, item), None


@bp.route('/detail', methods=['GET'])
@require_login
def detail():
    username = session.get('username') or ''
    target, err = _target_or_error(request.args)
    if err:
        return err
    pid, item = target
    try:
        raw = invoke.fetch(username, pid, P.M_DETAIL, {'id': item})
    except catalog.SourceNotFound as e:
        return jsonify({'success': False, 'error': str(e)}), 404
    except catalog.SourceGated as e:
        return jsonify({'success': False, 'error': str(e),
                        'code': 'ERR_GATED', 'plugin_id': pid}), 403
    except SourceError as e:
        return error_response(e, pid)

    cleaned = contracts.clean_detail(raw)
    if cleaned is None:
        return jsonify({'success': False, 'error': '源返回的详情不合法'}), 502
    return jsonify({
        'success': True,
        'plugin_id': pid,
        'u': P.build_src_uri(pid, item),
        'detail': publicize_detail(cleaned),
        'in_library': external_media.has(username, pid, item),
    })


@bp.route('/preview', methods=['GET'])
@require_login
def preview():
    username = session.get('username') or ''
    target, err = _target_or_error(request.args)
    if err:
        return err
    pid, item = target
    try:
        raw = invoke.fetch(username, pid, P.M_PREVIEW, {'id': item})
    except catalog.SourceNotFound as e:
        return jsonify({'success': False, 'error': str(e)}), 404
    except catalog.SourceGated as e:
        return jsonify({'success': False, 'error': str(e),
                        'code': 'ERR_GATED', 'plugin_id': pid}), 403
    except SourceError as e:
        return error_response(e, pid)

    return jsonify({
        'success': True,
        'plugin_id': pid,
        'u': P.build_src_uri(pid, item),
        'preview': publicize_preview(contracts.clean_preview(raw)),
    })
