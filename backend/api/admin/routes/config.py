"""服务器配置路由：读写、HLS/限速/扫描/语言切换。

所有子路由文件共用 user.py 中定义的 admin_bp 实例。
FR-8 合规：routes 层禁 subprocess/ffmpeg/sqlite3/open('w'/'a')。
"""
import threading
import logging

from flask import request, jsonify, current_app, session

from src.control.security.csrf import validate_csrf
from src.control.security.decorators import require_admin
from src.core.media.i18n import set_language, get_language, get_available_languages

from backend.api.admin.routes.user import admin_bp
from backend.api.admin.services.config_service import extract_scan_config, apply_scan_config
from backend.api.admin.services.system_service import log_access

logger = logging.getLogger('admin')


@admin_bp.route('/config', methods=['GET', 'POST'])
@require_admin
def config():
    cfg = current_app.config['CONFIG_MANAGER']
    if request.method == 'GET':
        return jsonify(cfg.get_server_config())
    token = request.headers.get('X-CSRF-Token') or request.form.get('csrf_token')
    if not token or token != session.get('csrf_token'):
        return jsonify({'error': 'CSRF 验证失败', 'code': 'ERR_CSRF'}), 403
    data = request.get_json()
    cfg.save_server_config(data)
    subtitle_mgr = current_app.config.get('_get_subtitle_manager')() if current_app.config.get('_get_subtitle_manager') else current_app.config.get('SUBTITLE_MANAGER')
    if subtitle_mgr:
        subtitle_mgr._init_engine()
        ja_model = data.get('translate_ja_model', 'nllb200')
        if hasattr(subtitle_mgr, 'translator') and subtitle_mgr.translator:
            subtitle_mgr.translator.set_ja_model(ja_model)
    hls_mgr = current_app.config.get('HLS_MANAGER')
    if hls_mgr:
        if hasattr(hls_mgr, 'stop_auto_monitor'):
            hls_mgr.stop_auto_monitor()
        if data.get('hls_auto_enabled') and hasattr(hls_mgr, 'start_auto_monitor'):
            hls_mgr.start_auto_monitor()
    return jsonify({'success': True})


@admin_bp.route('/config/hls', methods=['POST'])
@validate_csrf
@require_admin
def toggle_hls():
    cfg = current_app.config['CONFIG_MANAGER']
    data = request.get_json() or {}
    enabled = data.get('enabled', True)
    srv_cfg = cfg.get_server_config()
    srv_cfg['hls_enabled'] = enabled
    cfg.save_server_config(srv_cfg)
    log_access(session.get('username', 'admin'), f'{"启用" if enabled else "禁用"} HLS 服务', request.remote_addr)
    return jsonify({'success': True, 'hls_enabled': enabled})


@admin_bp.route('/config/speed', methods=['POST'])
@validate_csrf
@require_admin
def set_speed_limit():
    cfg = current_app.config['CONFIG_MANAGER']
    data = request.get_json() or {}
    srv_cfg = cfg.get_server_config()
    if 'download_speed_limit_kb' in data:
        srv_cfg['download_speed_limit_kb'] = max(0, int(data['download_speed_limit_kb']))
    cfg.save_server_config(srv_cfg)
    limit = srv_cfg['download_speed_limit_kb']
    log_access(session.get('username', 'admin'),
               f'下载限速设置: {limit}KB/s' if limit > 0 else '下载限速: 不限速',
               request.remote_addr)
    return jsonify({'success': True, 'download_speed_limit_kb': limit})


@admin_bp.route('/config/scan', methods=['GET', 'POST'])
@validate_csrf
@require_admin
def scan_config():
    cfg = current_app.config['CONFIG_MANAGER']
    scanner = current_app.config.get('MEDIA_SCANNER')
    if request.method == 'GET':
        srv_cfg = cfg.get_server_config()
        scan_cfg = extract_scan_config(srv_cfg)
        status = scanner.get_status() if scanner else {}
        return jsonify({'config': scan_cfg, 'status': status})
    data = request.get_json()
    srv_cfg = cfg.get_server_config()
    apply_scan_config(srv_cfg, data)
    cfg.save_server_config(srv_cfg)
    return jsonify({'success': True})


@admin_bp.route('/config/scan/trigger', methods=['POST'])
@validate_csrf
@require_admin
def trigger_scan():
    scanner = current_app.config.get('MEDIA_SCANNER')
    if not scanner:
        return jsonify({'error': '扫描器未初始化'}), 500
    threading.Thread(target=scanner.scan_now, daemon=True).start()
    return jsonify({'success': True, 'message': '扫描已触发'})


@admin_bp.route('/lang', methods=['GET', 'POST'])
def lang_switch():
    if request.method == 'GET':
        return jsonify({
            'current': get_language(),
            'available': get_available_languages(),
        })
    data = request.get_json() or {}
    lang = data.get('lang', 'zh')
    if lang not in get_available_languages():
        return jsonify({'error': '不支持的语言'}), 400
    set_language(lang)
    session['lang'] = lang
    return jsonify({'success': True, 'lang': lang})
