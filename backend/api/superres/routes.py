"""超分路由：设置 / 模型管理 / 启停 / 状态。

单一职责：把 HTTP 请求映射到 model_manager 与 superres_service，
自身不做业务计算。所有重依赖（torch/av/hf/requests）均由被调用模块延迟导入，
本文件顶层仅需 Flask 与标准库，确保 discover_blueprints 可安全导入本域。
"""
from __future__ import annotations

from functools import wraps
from flask import Blueprint, request, jsonify, session, current_app

superres_bp = Blueprint('superres', __name__, url_prefix='/api/superres')
bp = superres_bp
bp_url_prefix = '/api/superres'


def require_login(f):
    @wraps(f)
    def decorated(*args, **kwargs):
        if 'username' not in session:
            return jsonify({'error': '未登录'}), 401
        return f(*args, **kwargs)
    return decorated


def _get_udm():
    return current_app.config.get('USER_DATA_MANAGER')


# ========== 设置 ==========
@superres_bp.route('/settings', methods=['GET'])
@require_login
def get_settings():
    udm = _get_udm()
    if not udm:
        return jsonify({'error': '服务未启用'}), 503
    return jsonify({'success': True, 'settings': udm.get_superres_settings(session['username'])})


@superres_bp.route('/settings', methods=['POST'])
@require_login
def save_settings():
    udm = _get_udm()
    if not udm:
        return jsonify({'error': '服务未启用'}), 503
    data = request.get_json(silent=True) or {}
    udm.save_superres_settings(session['username'], data)
    return jsonify({'success': True})


# ========== 模型管理 ==========
@superres_bp.route('/models', methods=['GET'])
@require_login
def list_models():
    from .model_manager import list_models, download_status
    return jsonify({
        'success': True,
        'models': list_models(),
        'download': download_status(),
    })


@superres_bp.route('/models/download', methods=['POST'])
@require_login
def download_model():
    from .model_manager import download_model
    data = request.get_json(silent=True) or {}
    model_id = data.get('model_id', '')
    source = data.get('source', 'auto')
    custom_repo = data.get('custom_repo') or None
    custom_url = data.get('custom_url') or None
    if not (model_id or custom_repo or custom_url):
        return jsonify({'success': False, 'error': '请选择预设模型或填写自定义仓库/地址'}), 400
    result = download_model(model_id, source, custom_repo, custom_url)
    if not result.get('started'):
        return jsonify({'success': False, 'error': result.get('error')}), 400
    return jsonify({'success': True, 'model_id': result.get('model_id')})


@superres_bp.route('/models/uninstall', methods=['POST'])
@require_login
def uninstall_model():
    from .model_manager import uninstall_model
    data = request.get_json(silent=True) or {}
    model_id = data.get('model_id', '')
    if not model_id:
        return jsonify({'success': False, 'error': '缺少 model_id'}), 400
    result = uninstall_model(model_id)
    if not result.get('success'):
        return jsonify({'success': False, 'error': result.get('error')}), 400
    return jsonify({'success': True})


# ========== 启停 ==========
@superres_bp.route('/start', methods=['POST'])
@require_login
def start():
    from . import superres_service
    udm = _get_udm()
    settings = udm.get_superres_settings(session['username']) if udm else {}
    data = request.get_json(silent=True) or {}

    source = data.get('source') or settings.get('default_source') or ''
    model_id = data.get('model_id') or settings.get('model_id') or ''
    scale = int(data.get('scale', settings.get('scale', 2)))
    device = data.get('device', settings.get('device', 'cuda'))

    # 若所选模型在预设里声明了固定 scale（如 anujdutt9 x3），强制使用该 scale：
    # 模型结构由 scale 决定（conv3 输出通道数 = 1*scale^2），必须用原生倍率加载。
    from .model_manager import PRESET_MODELS
    for m in PRESET_MODELS:
        if m.get('id') == model_id and m.get('scale'):
            scale = int(m['scale'])
            break
    backend = data.get('backend', settings.get('backend', 'auto'))
    fps = int(data.get('fps', settings.get('fps', 30)))
    max_width = int(data.get('max_width', settings.get('max_width', 0)))
    port = int(data.get('port', settings.get('port', 8080)))

    result = superres_service.start(
        source=source, model_id=model_id, scale=scale, device=device,
        backend=backend, fps=fps, max_width=max_width, port=port,
    )
    if not result.get('success'):
        return jsonify({'success': False, 'error': result.get('error')}), 400
    return jsonify({'success': True, 'port': result.get('port'), 'pid': result.get('pid')})


@superres_bp.route('/stop', methods=['POST'])
@require_login
def stop():
    from . import superres_service
    result = superres_service.stop()
    return jsonify({'success': True, **result})


@superres_bp.route('/status', methods=['GET'])
@require_login
def status():
    from . import superres_service
    return jsonify({'success': True, **superres_service.status()})
