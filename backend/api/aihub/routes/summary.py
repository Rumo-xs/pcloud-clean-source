"""backend.api.aihub.routes：统一状态 summary + 白名单配置写入。"""
from flask import Blueprint, jsonify, request, session, current_app

from src.control.security.decorators import require_login

from backend.api.aihub import catalog

bp = Blueprint('aihub_api', __name__)

# 允许通过统一中心页写入的配置键（白名单，杜绝整表覆盖）
ALLOWED_CONFIG_KEYS = {
    'subtitle_enabled', 'subtitle_engine', 'subtitle_model',
    'subtitle_device', 'subtitle_format', 'subtitle_output_dir',
    'asr_mode',                        # local | cloud
    'translate_mode',                  # local | api
    'translate_target',                # zh/en/ja…
    'translate_ja_model',              # nllb200 | m2m100
    'mtxt_default_engine',             # auto/funasr/whisper/cloud_asr/<插件引擎 id>
}


def _is_admin() -> bool:
    return session.get('role') == 'admin'


def _check_csrf() -> bool:
    token = request.headers.get('X-CSRF-Token') or request.form.get('csrf_token')
    return bool(token and token == session.get('csrf_token'))


@bp.route('/api/aihub/summary', methods=['GET'])
@require_login
def aihub_summary():
    """中心页只读快照：识别引擎/翻译/模型状态 + 诊断 + 角色。"""
    try:
        data = catalog.build_summary()
    except Exception as e:
        catalog._cache = None  # 出错时清缓存，允许下次重试
        return jsonify({'success': False, 'error': f'构建状态失败: {e}'}), 500
    data['is_admin'] = _is_admin()
    return jsonify({'success': True, **data})


@bp.route('/api/aihub/config', methods=['POST'])
@require_login
def aihub_config():
    """统一写入口：仅管理员可写白名单键（与 /api/admin/config 同一配置源）。"""
    if not _is_admin():
        return jsonify({'success': False, 'error': '仅管理员可修改引擎与模型配置'}), 403
    if not _check_csrf():
        return jsonify({'success': False, 'error': 'CSRF 验证失败', 'code': 'ERR_CSRF'}), 403

    body = request.get_json(silent=True) or {}
    updates = body.get('updates') or {}
    if not isinstance(updates, dict):
        return jsonify({'success': False, 'error': 'updates 必须是对象'}), 400

    cfg_mgr = current_app.config.get('CONFIG_MANAGER')
    if not cfg_mgr:
        return jsonify({'success': False, 'error': '配置管理器未就绪'}), 500

    cfg = cfg_mgr.get_server_config()
    changed = {}
    for key, val in updates.items():
        if key not in ALLOWED_CONFIG_KEYS:
            continue
        cfg[key] = val
        changed[key] = val
    cfg_mgr.save_server_config(cfg)

    # 引擎/翻译相关热更新（与 admin /config 行为一致）
    try:
        get_mgr = current_app.config.get('_get_subtitle_manager')
        subtitle_mgr = get_mgr() if get_mgr else current_app.config.get('SUBTITLE_MANAGER')
        if subtitle_mgr is not None:
            subtitle_mgr._init_engine()
            ja_model = cfg.get('translate_ja_model', 'nllb200')
            if hasattr(subtitle_mgr, 'translator') and subtitle_mgr.translator:
                subtitle_mgr.translator.set_ja_model(ja_model)
    except Exception:
        pass

    return jsonify({'success': True, 'changed': changed})
