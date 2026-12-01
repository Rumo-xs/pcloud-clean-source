"""系统监控路由：访问日志、系统资源、磁盘占用、应用日志、硬件信息。

所有子路由文件共用 user.py 中定义的 admin_bp 实例。
FR-8 合规：routes 层禁 subprocess/ffmpeg/sqlite3/open('w'/'a')。
应用日志读取仅用 open('r')，FR-8 允许。

日志路径**唯一来源**是 src.base.paths（= data/log）。此前这里用
`_LOG_BASE = <routes>/../../../compat` 复刻旧目录结构（旧代码在 backend/compat/api_grop/），
搬目录后锚点失效 → 后台「查看日志」读到的是不存在的 backend/compat/...，必须走 paths。
"""
import os
import logging

from flask import request, jsonify, Response

from src.base.paths import LOG_APP_FILE, LOG_APP_JSON_FILE
from src.control.security.csrf import validate_csrf
from src.control.security.decorators import require_admin

from backend.api.admin.routes.user import admin_bp
from backend.api.admin.services import system_service as ss

logger = logging.getLogger('admin')


@admin_bp.route('/access_log')
@require_admin
def get_access_log_route():
    limit = request.args.get('limit', 100, type=int)
    return jsonify(ss.get_access_log()[-limit:])


@admin_bp.route('/access_log/clear', methods=['POST'])
@validate_csrf
@require_admin
def clear_access_log():
    ss.clear_access_log()
    return jsonify({'success': True})


@admin_bp.route('/access_log/export')
@require_admin
def export_access_log():
    csv_data = ss.build_access_log_csv()
    return Response(
        csv_data,
        mimetype='text/csv',
        headers={'Content-Disposition': 'attachment; filename=access_log.csv'},
    )


@admin_bp.route('/monitor/system')
@require_admin
def monitor_system():
    try:
        return jsonify(ss.get_system_info())
    except Exception as e:
        return jsonify({'error': str(e)}), 500


@admin_bp.route('/monitor/disk_usage')
@require_admin
def monitor_disk_usage():
    try:
        return jsonify(ss.get_disk_usage())
    except Exception as e:
        return jsonify({'error': str(e)}), 500


@admin_bp.route('/hardware')
@require_admin
def hardware_info():
    try:
        return jsonify(ss.get_hardware_info())
    except Exception as e:
        return jsonify({'error': str(e)}), 500


@admin_bp.route('/logs')
@require_admin
def get_logs():
    lines = request.args.get('lines', 200, type=int)
    # 优先文本日志（易读），其次结构化 JSONL（两者都在 data/log 下，见 src.base.paths）
    possible_log_files = [LOG_APP_FILE, LOG_APP_JSON_FILE]
    log_file = None
    for f in possible_log_files:
        if os.path.exists(f) and os.path.getsize(f) > 0:
            log_file = f
            break
    # 如果都没找到，取第一个路径用于报错
    if not log_file:
        log_file = possible_log_files[0]
    try:
        if not os.path.exists(log_file):
            return jsonify({'logs': [], 'error': '日志文件不存在: ' + log_file})
        with open(log_file, 'r', encoding='utf-8') as f:
            all_lines = f.readlines()
        recent = all_lines[-lines:] if len(all_lines) > lines else all_lines
        return jsonify({'logs': [l.strip() for l in recent], 'log_file': log_file})
    except Exception as e:
        return jsonify({'error': str(e), 'log_file': log_file}), 500
