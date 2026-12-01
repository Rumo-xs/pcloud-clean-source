"""GET /api/source/installed —— 已启用外部影视源的列表（UI 由能力驱动生成）。

前端对此接口的用法（`frontend/web/js/video_source.js`）：
  - 影视库页加载时调一次：拿到 `sources` → 给根容器加 `.source-ready` → 入口显形；
    返回空数组 → 入口整组隐藏，页面与改动前完全一致；
  - 用户点「外部影视源」tab 时再调一次 `?probe=1`：额外做**后台预热**
    （插件目录加载实测 8~37s，必须从点击那一刻提前到入口出现那一刻）。

本接口不 spawn 插件（`probe=1` 除外，且预热是异步的）—— 只读静态 manifest
与已存在会话的能力，因此耗时与插件无关。
"""
from __future__ import annotations

import logging

from flask import Blueprint, jsonify, request, session

from src.control.security.decorators import require_login

from backend.api.source.services import catalog, prefs
from src.core.source_host import pool
from src.core.source_host import protocol as P

_log = logging.getLogger('source_routes')

bp = Blueprint('source_installed', __name__)


@bp.route('/installed', methods=['GET'])
@require_login
def installed():
    username = session.get('username') or ''
    visible, gated = catalog.list_for(username)
    probe = request.args.get('probe') == '1'
    warmed = []

    if probe:
        # 惰性回收机会点：没有后台调度器，回收搭在探测链路上（零额外线程）
        pool.reap_idle()
        if visible:
            warmed = catalog.warm(visible, limit=1)

    sources = [catalog.describe(mf) for mf in visible]
    _log.debug('installed: 可见 %d / 拦下 %d（probe=%s）',
               len(sources), len(gated), probe)
    resp = jsonify({
        'success': True,
        'protocol_version': P.PROTOCOL_VERSION,
        'host_version': P.HOST_VERSION,
        'sources': sources,
        'gated': [catalog.describe_gated(mf) for mf in gated],
        'prefs': {'allow_adult': prefs.allow_adult(username)},
        'warmed': warmed,
    })
    resp.headers['Cache-Control'] = 'no-store'
    return resp
