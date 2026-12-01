"""GET /api/source/search —— 外部影视源的检索 / 浏览。

一个端点两种模式（对前端是同一个"加载更多"语义，故统一用 `cursor` 入参）：

| 入参 | 调用 | 分页契约 |
|---|---|---|
| `kw` 非空 | `source.search` | 协议规定用 `page`；本层把 `cursor` 当**页码**，回包给 `next_cursor = page+1` |
| `kw` 为空 | `source.browse` | 协议规定用 `cursor`；原样透传插件的 `next_cursor`（游标对宿主不透明） |

为什么空关键字走 browse 而不是 search：影视源插件复刻了 App 行为 ——
空关键字**故意不给结果**（App 此时展示热搜词），若照直转发，用户点进
"外部影视源"会看到一片空白。浏览模式才是"进入即有一屏内容"的正确语义。

⚠ 性能取舍（P1 已知边界）：这里是**同步等待**插件（10s 超时）。与 TTS 侧的
"绝不在请求线程直等"相比风险更低（无秒级轮询、无并发预取），但仍应在 P2
改成 job + 202 轮询 —— 见协议规范 §8。冷缓存下的长等待已由 `installed?probe=1`
的后台预热覆盖。
"""
from __future__ import annotations

import json
import logging

from flask import Blueprint, jsonify, request, session

from src.control.security.decorators import require_login

from backend.api.source.routes._helpers import (clamp_int, error_response,
                                                publicize_page)
from backend.api.source.services import catalog
from src.core.source_host import pool
from src.core.source_host import protocol as P
from src.core.source_host import validator
from src.core.source_host.session import SourceError

_log = logging.getLogger('source_routes')

bp = Blueprint('source_search', __name__)


@bp.route('/search', methods=['GET'])
@require_login
def search():
    username = session.get('username') or ''
    plugin_id = (request.args.get('plugin_id') or '').strip()
    keyword = (request.args.get('kw') or '').strip()
    cursor = (request.args.get('cursor') or '').strip()
    page_size = clamp_int(request.args.get('page_size'), 20, 1, 50)
    filters = validator.clean_filters(_json_arg('filters'))

    try:
        mf = catalog.require(username, plugin_id)
    except catalog.SourceNotFound as e:
        return jsonify({'success': False, 'error': str(e)}), 404
    except catalog.SourceGated as e:
        return jsonify({'success': False, 'error': str(e),
                        'code': 'ERR_GATED', 'plugin_id': plugin_id}), 403

    sess = pool.get_session(mf)
    try:
        if keyword:
            page = int(cursor) if cursor.isdigit() and int(cursor) > 0 else 1
            raw = sess.call(P.M_SEARCH, {'keyword': keyword, 'filters': filters,
                                         'page': page, 'page_size': page_size})
            page_obj = validator.clean_page(raw)
            # 统一回包游标：search 模式下游标就是下一页页码
            page_obj['next_cursor'] = str(page + 1) if page_obj['has_more'] else None
            mode = 'search'
        else:
            raw = sess.call(P.M_BROWSE, {'filters': filters, 'cursor': cursor or 0,
                                         'page_size': page_size})
            page_obj = validator.clean_page(raw)
            mode = 'browse'
    except SourceError as e:
        _log.warning('source.search 失败 plugin=%s kw=%r: %s', plugin_id, keyword, e)
        return error_response(e, plugin_id)

    return jsonify({
        'success': True,
        'plugin_id': mf.plugin_id,
        'mode': mode,
        'keyword': keyword,
        'filters': filters,
        **publicize_page(page_obj),
    })


def _json_arg(name: str):
    """取一个 JSON 编码的 query 参数（解析失败返回 None，绝不抛）。"""
    raw = request.args.get(name)
    if not raw:
        return None
    try:
        return json.loads(raw)
    except (ValueError, TypeError):
        return None
