"""片库（侧载）—— `GET /api/source/library` · `POST /api/source/library` · `/library/remove`。

"加入片库"是规范 §5.2 的**模式 ②（sideload=explicit）**：用户点一下，把该条目的
`Item` 快照存进 per-user 的 `external_media` 表；列表页离线也能显示（快照自带标题/封面）。
**不写 `unified_files`** —— 理由见 `services/external_media.py`。

写请求一律要 CSRF（项目全局纪律）。删除是硬删（侧载条目没有历史价值）；
协议里"内容下架不自动清行"针对的是**插件报告 GONE** 的场景，那个留给 P4 的同步任务。
"""
from __future__ import annotations

import logging

from flask import Blueprint, jsonify, request, session

from src.control.security.decorators import require_login

from backend.api.source.routes._helpers import _check_csrf, csrf_error, publicize_item
from backend.api.source.services import catalog, external_media, invoke
from src.core.source_host import contracts, protocol as P, validator
from src.core.source_host.session import SourceError

_log = logging.getLogger('source_routes')

bp = Blueprint('source_library', __name__)


@bp.route('/library', methods=['GET'])
@require_login
def list_library():
    username = session.get('username') or ''
    plugin_id = (request.args.get('plugin_id') or '').strip()
    rows = external_media.list_items(username, plugin_id, limit=200)
    items = []
    for row in rows:
        pid = str(row.pop('_plugin_id', '') or plugin_id)
        item = publicize_item(row)
        item['plugin_id'] = pid
        item['u'] = P.build_src_uri(pid, str(row.get('id') or ''))
        items.append(item)
    return jsonify({
        'success': True,
        'total': external_media.count(username, plugin_id),
        'counts': {'total': external_media.count(username)},
        'items': items,
    })


@bp.route('/library', methods=['POST'])
@require_login
def add_library():
    username = session.get('username') or ''
    if not _check_csrf():
        return csrf_error()
    body = request.get_json(silent=True) or {}
    plugin_id = (body.get('plugin_id') or '').strip()
    item = body.get('item')
    if not plugin_id or not isinstance(item, dict):
        return jsonify({'success': False, 'error': '缺少 plugin_id 或 item'}), 400

    try:
        catalog.require(username, plugin_id)
    except catalog.SourceNotFound as e:
        return jsonify({'success': False, 'error': str(e)}), 404
    except catalog.SourceGated as e:
        return jsonify({'success': False, 'error': str(e),
                        'code': 'ERR_GATED'}), 403

    clean = validator.clean_item(item)
    if clean is None:
        return jsonify({'success': False, 'error': 'item 不合法（id 缺失或含非法字符）'}), 400

    _enrich_from_plugin(username, plugin_id, clean)
    external_media.upsert(username, plugin_id, clean)
    return jsonify({
        'success': True,
        'plugin_id': plugin_id,
        'item_id': clean['id'],
        'total': external_media.count(username, plugin_id),
    })


def _enrich_from_plugin(username: str, plugin_id: str, item: dict) -> None:
    """尽力用插件详情补全快照（失败忽略 —— 侧载不该因为详情不可用而失败）。

    封面优先取插件给的图库首图（比客户端传来的更可信）；标题也以插件为准。
    """
    try:
        raw = invoke.fetch(username, plugin_id, P.M_DETAIL, {'id': item['id']})
    except (SourceError, catalog.SourceNotFound, catalog.SourceGated) as e:
        _log.info('侧载补全详情失败（忽略）: %s', e)
        return
    detail = contracts.clean_detail(raw)
    if not detail:
        return
    item['title'] = detail.get('title') or item.get('title')
    if detail.get('original_title'):
        item['original_title'] = detail['original_title']
    if detail.get('synopsis'):
        item['extra'] = dict(item.get('extra') or {}, synopsis=detail['synopsis'][:1000])
    gallery = detail.get('gallery') or []
    if gallery:
        item['cover'] = {'url': gallery[0], 'needs_proxy': True}
    if detail.get('tags'):
        item['extra'] = dict(item.get('extra') or {}, tags=detail['tags'][:20])


@bp.route('/library/remove', methods=['POST'])
@require_login
def remove_library():
    username = session.get('username') or ''
    if not _check_csrf():
        return csrf_error()
    body = request.get_json(silent=True) or {}
    plugin_id = (body.get('plugin_id') or '').strip()
    item_id = (body.get('item_id') or body.get('id') or '').strip()
    if not plugin_id or not item_id:
        return jsonify({'success': False, 'error': '缺少 plugin_id 或 item_id'}), 400
    removed = external_media.remove(username, plugin_id, item_id)
    return jsonify({'success': True, 'removed': removed,
                    'total': external_media.count(username, plugin_id)})
