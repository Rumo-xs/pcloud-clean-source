"""GET /api/source/filters —— 源声明的**动态筛选表单** schema。

协议设计要点：宿主不猜表单语义 —— 插件声明几组就渲染几组
（`select` / `multiselect` / `chips` / `range` / `text`）。
未声明 `filters` 能力的源返回空 `groups`，前端隐藏筛选行，
而不是硬编码一套"分类/地区/年份"的假设（那是"我们适配外部"的老路）。
"""
from __future__ import annotations

import logging

from flask import Blueprint, jsonify, request, session

from src.control.security.decorators import require_login

from backend.api.source.routes._helpers import error_response
from backend.api.source.services import catalog
from src.core.source_host import pool
from src.core.source_host import protocol as P
from src.core.source_host import validator
from src.core.source_host.session import SourceError

_log = logging.getLogger('source_routes')

bp = Blueprint('source_filters', __name__)


@bp.route('/filters', methods=['GET'])
@require_login
def filters():
    username = session.get('username') or ''
    plugin_id = (request.args.get('plugin_id') or '').strip()
    try:
        mf = catalog.require(username, plugin_id)
    except catalog.SourceNotFound as e:
        return jsonify({'success': False, 'error': str(e)}), 404
    except catalog.SourceGated as e:
        return jsonify({'success': False, 'error': str(e),
                        'code': 'ERR_GATED', 'plugin_id': plugin_id}), 403

    sess = pool.get_session(mf)
    if not sess.supports('filters'):
        return jsonify({'success': True, 'plugin_id': mf.plugin_id, 'groups': []})
    try:
        raw = sess.call(P.M_FILTERS, {})
    except SourceError as e:
        return error_response(e, plugin_id)
    groups = validator.clean_filter_groups(raw)
    return jsonify({'success': True, 'plugin_id': mf.plugin_id, 'groups': groups})
