"""插件管理 API（/api/plugin/*）—— 只做「发现与展示」，不认识任何具体插件。

全部接口都容忍插件缺失：发现不到插件返回空列表/404，不抛未捕获异常。
插件专属的账号/自检/翻译等端点由插件自己的蓝图提供（见各插件 plugin_src/routes.py），
本文件不再为某个插件单独开路由。

插件可在 `plugin_src/__init__.py` 里提供两个可选出口，本文件统一调用：
- `capabilities_snapshot(available)`：能力快照（挂在 status 的 capabilities[<id>] 下）
- `plugin_detail()`：详情页补充字段（账号状态、运维动作清单等）
"""
from __future__ import annotations

import logging

from flask import Blueprint, jsonify, request

from src.control.security.decorators import require_login

from backend.api.plugin.adapters import load_adapter
from backend.api.plugin.registry import get_plugin, get_plugins

_log = logging.getLogger('plugin_routes')

bp = Blueprint('plugin_api', __name__)


def _hook(plugin_id: str, name: str):
    """取插件提供的可选钩子函数（没有 → None）。"""
    mod = load_adapter(plugin_id)
    fn = getattr(mod, name, None) if mod is not None else None
    return fn if callable(fn) else None


@bp.route('/api/plugin/status', methods=['GET'])
@require_login
def plugin_status():
    """列出全部已发现插件 + 各插件自报的能力快照。"""
    plugins = get_plugins()
    capabilities: dict = {}
    for p in plugins:
        fn = _hook(p.id, 'capabilities_snapshot')
        if fn is None:
            continue
        try:
            capabilities[p.id] = fn(bool(p.available))
        except Exception as e:
            _log.debug('插件能力快照失败 [%s]: %s', p.id, e)
            capabilities[p.id] = {'available': False}
    return jsonify({
        'success': True,
        'plugins': [p.to_dict() for p in plugins],
        'capabilities': capabilities,
    })


@bp.route('/api/plugin/detail', methods=['GET'])
@require_login
def plugin_detail():
    """单个插件详情（插件可补充账号状态等需触网的字段，失败不影响主体信息）。"""
    plugin_id = (request.args.get('id') or '').strip()
    p = get_plugin(plugin_id)
    if p is None:
        return jsonify({'success': False, 'error': '插件不存在: ' + plugin_id}), 404
    data = p.to_dict()
    fn = _hook(p.id, 'plugin_detail')
    if fn is not None:
        try:
            data.update(fn() or {})
        except Exception as e:
            _log.debug('插件详情补充失败 [%s]: %s', p.id, e)
    return jsonify({'success': True, 'plugin': data})
