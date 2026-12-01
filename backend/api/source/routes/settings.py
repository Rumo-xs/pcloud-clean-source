"""GET/POST /api/source/settings —— 外部影视源的用户偏好（内容分级开关）。

为什么 P1 就要有它：`content_class: adult` 的源默认**不加载**（协议规范 §7），
只把 `?adult=1` 之类的 query 当开关不是"用户显式开启"（任何脚本都能拼），
所以开关必须落服务端、按用户存，并且写操作要过 CSRF。

设置页 UI 属 P4，本接口先让开关可用（同时也让 P1 的分级过滤可被真实验证）。
"""
from __future__ import annotations

import logging

from flask import Blueprint, jsonify, request, session

from src.control.security.decorators import require_login

from backend.api.source.routes._helpers import _check_csrf, csrf_error
from backend.api.source.services import catalog, prefs

_log = logging.getLogger('source_routes')

bp = Blueprint('source_settings', __name__)


@bp.route('/settings', methods=['GET'])
@require_login
def get_settings():
    username = session.get('username') or ''
    _visible, gated = catalog.list_for(username)
    return jsonify({
        'success': True,
        'prefs': prefs.get(username),
        'gated': [catalog.describe_gated(mf) for mf in gated],
    })


@bp.route('/settings', methods=['POST'])
@require_login
def save_settings():
    if not _check_csrf():
        return csrf_error()
    body = request.get_json(silent=True) or {}
    username = session.get('username') or ''
    try:
        saved = prefs.save(username, body)
    except Exception as e:
        _log.error('保存影视源偏好失败: %s', e)
        return jsonify({'success': False, 'error': '保存设置失败'}), 500
    _log.info('source prefs 更新 user=%s allow_adult=%s',
              username, saved.get('allow_adult'))
    return jsonify({'success': True, 'prefs': saved})
