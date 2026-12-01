# -*- coding: utf-8 -*-
"""能力包路由：/api/aihub/packs（列表 / 安装 / 卸载 / 开关）。

权限：一律要求登录；**写操作仅管理员**（装的是可执行依赖，等同改程序本体）。
CSRF：沿用 aihub 的 X-CSRF-Token 约定（全局 csrf_guard 也会校验，这里显式再确认一次）。
"""
from __future__ import annotations

from flask import Blueprint, jsonify, request

from src.control.security.decorators import require_login

from backend.api.aihub import packs
from .summary import _check_csrf, _is_admin

bp = Blueprint('aihub_packs', __name__)


def _deny_write():
    if not _is_admin():
        return jsonify({'success': False, 'error': '仅管理员可管理能力包'}), 403
    if not _check_csrf():
        return jsonify({'success': False, 'error': 'CSRF 验证失败', 'code': 'ERR_CSRF'}), 403
    return None


@bp.route('/api/aihub/packs', methods=['GET'])
@require_login
def packs_list():
    data = packs.list_packs()
    data['is_admin'] = _is_admin()
    return jsonify({'success': True, **data})


@bp.route('/api/aihub/packs/install', methods=['POST'])
@require_login
def packs_install():
    denied = _deny_write()
    if denied:
        return denied
    body = request.get_json(silent=True) or {}
    pack_id = str(body.get('id') or '').strip()
    if not pack_id:
        return jsonify({'success': False, 'error': '缺少 id'}), 400
    res = packs.install(pack_id)
    return jsonify({'success': res['ok'], **({'error': res.get('error')} if not res['ok'] else {})}), \
        (200 if res['ok'] else 400)


@bp.route('/api/aihub/packs/uninstall', methods=['POST'])
@require_login
def packs_uninstall():
    denied = _deny_write()
    if denied:
        return denied
    body = request.get_json(silent=True) or {}
    pack_id = str(body.get('id') or '').strip()
    if not pack_id:
        return jsonify({'success': False, 'error': '缺少 id'}), 400
    res = packs.uninstall(pack_id)
    return jsonify({'success': res['ok'], **({'error': res.get('error')} if not res['ok'] else {})}), \
        (200 if res['ok'] else 400)


@bp.route('/api/aihub/packs/toggle', methods=['POST'])
@require_login
def packs_toggle():
    denied = _deny_write()
    if denied:
        return denied
    body = request.get_json(silent=True) or {}
    pack_id = str(body.get('id') or '').strip()
    if not pack_id:
        return jsonify({'success': False, 'error': '缺少 id'}), 400
    res = packs.set_enabled(pack_id, bool(body.get('enabled', True)))
    return jsonify({'success': res['ok'], **({'error': res.get('error')} if not res['ok'] else {})}), \
        (200 if res['ok'] else 400)
