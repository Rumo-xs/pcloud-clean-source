# -*- coding: utf-8 -*-
"""管理员：监听端口 / 局域网访问开关。

只动 `server_config.json` 里的两个键：
    port  监听端口（默认 5000）
    host  '0.0.0.0' = 允许局域网访问；'127.0.0.1' = 仅本机

改完必须**重启**才生效（socket 已经绑上了），接口返回 `restart_required` 让前端提示。
"""
from flask import current_app, jsonify, request, session

from src.control.security.decorators import require_admin

from backend.api.admin.routes.user import admin_bp

LOCAL_HOSTS = ('127.0.0.1', 'localhost')


def _snapshot(cfg):
    conf = cfg.get_server_config()
    host = (conf.get('host') or '0.0.0.0').strip()
    try:
        port = int(conf.get('port') or 5000)
    except (TypeError, ValueError):
        port = 5000
    return {'port': port, 'host': host, 'lan': host not in LOCAL_HOSTS}


@admin_bp.route('/network', methods=['GET'])
@require_admin
def network_get():
    return jsonify(_snapshot(current_app.config['CONFIG_MANAGER']))


@admin_bp.route('/network', methods=['POST'])
@require_admin
def network_set():
    token = request.headers.get('X-CSRF-Token') or request.form.get('csrf_token')
    if not token or token != session.get('csrf_token'):
        return jsonify({'error': 'CSRF 验证失败', 'code': 'ERR_CSRF'}), 403

    body = request.get_json(silent=True) or {}
    update = {}

    if 'port' in body:
        try:
            port = int(body['port'])
        except (TypeError, ValueError):
            return jsonify({'success': False, 'error': '端口必须是数字'}), 400
        if not 1024 <= port <= 65535:
            return jsonify({'success': False, 'error': '端口范围 1024–65535'}), 400
        update['port'] = port

    if 'lan' in body:
        update['host'] = '0.0.0.0' if body['lan'] else '127.0.0.1'

    if not update:
        return jsonify({'success': False, 'error': '没有要修改的项'}), 400

    cfg = current_app.config['CONFIG_MANAGER']
    cfg.save_server_config(update)
    data = _snapshot(cfg)
    data.update({'success': True, 'restart_required': True})
    return jsonify(data)
