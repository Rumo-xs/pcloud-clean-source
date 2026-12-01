"""引擎管理路由：引擎/翻译模型/ASR 云端/统一模型/分词后端 的查询、安装卸载与状态。

所有子路由文件共用 user.py 中定义的 admin_bp 实例。
FR-8 合规：routes 层禁 subprocess/ffmpeg/sqlite3/open('w'/'a')（已下沉 engine_service）。
"""
import logging

from flask import request, jsonify, current_app, session

from src.control.security.csrf import validate_csrf
from src.control.security.decorators import require_admin

from backend.api.admin.routes.user import admin_bp
from backend.api.admin.services import engine_service as es
from backend.api.admin.services.system_service import log_access

logger = logging.getLogger('admin')


# ========== 引擎管理 ==========

@admin_bp.route('/engine')
@require_admin
def get_all_engines():
    try:
        return jsonify(es.query_all_engines())
    except Exception as e:
        logger.error(f"get_all_engines 异常: {e}", exc_info=True)
        return jsonify({'error': str(e)}), 500


@admin_bp.route('/engine/status')
@require_admin
def engine_status():
    try:
        return jsonify(es.query_engine_status())
    except Exception as e:
        return jsonify({'error': str(e)}), 500


@admin_bp.route('/engine/install', methods=['POST'])
@validate_csrf
@require_admin
def install_engine():
    data = request.get_json() or {}
    engine = data.get('engine', '')
    if not engine:
        return jsonify({'error': '请指定引擎'}), 400
    es.install_engine_async(engine)
    return jsonify({'success': True, 'message': f'正在后台安装 {engine}，请稍后刷新状态'})


@admin_bp.route('/engine/uninstall', methods=['POST'])
@validate_csrf
@require_admin
def uninstall_engine():
    data = request.get_json() or {}
    engine = data.get('engine', '')
    if not engine:
        return jsonify({'error': '请指定引擎'}), 400
    es.uninstall_engine_async(engine)
    return jsonify({'success': True, 'message': f'正在后台卸载 {engine}，请稍后刷新状态'})


@admin_bp.route('/engine/model/download', methods=['POST'])
@validate_csrf
@require_admin
def download_engine_model():
    data = request.get_json() or {}
    engine = data.get('engine', '')
    model = data.get('model', '')
    source = data.get('source', 'auto')
    if not engine or not model:
        return jsonify({'error': '请指定引擎和模型'}), 400
    es.download_engine_model_async(engine, model, source)
    return jsonify({'success': True, 'message': f'正在后台下载 {engine}/{model}，请稍后刷新状态'})


@admin_bp.route('/engine/model/delete', methods=['POST'])
@validate_csrf
@require_admin
def delete_engine_model():
    data = request.get_json() or {}
    engine = data.get('engine', '')
    model = data.get('model', '')
    if not engine or not model:
        return jsonify({'error': '请指定引擎和模型'}), 400
    try:
        ok = es.remove_engine_model(engine, model)
        return jsonify({'success': ok})
    except Exception as e:
        return jsonify({'error': str(e)}), 500


@admin_bp.route('/engine/mirrors')
@require_admin
def get_mirrors():
    return jsonify(es.get_engine_mirrors())


# ========== 翻译模型管理 ==========

@admin_bp.route('/translate/models')
@require_admin
def translate_models():
    try:
        return jsonify(es.query_translate_models())
    except Exception as e:
        return jsonify({'error': str(e)}), 500


@admin_bp.route('/translate/model/download', methods=['POST'])
@validate_csrf
@require_admin
def download_translate_model():
    data = request.get_json() or {}
    model_key = data.get('model', 'm2m100')
    source = data.get('source', 'auto')
    es.install_translate_model_async(model_key, source)
    return jsonify({'success': True, 'message': f'正在后台下载 {model_key} 翻译模型'})


@admin_bp.route('/translate/model/delete', methods=['POST'])
@validate_csrf
@require_admin
def delete_translate_model():
    data = request.get_json() or {}
    model_key = data.get('model', '')
    ok, err = es.remove_translate_model(model_key)
    if ok:
        return jsonify({'success': True})
    return jsonify({'error': err}), 404


# ========== ASR 云端配置 ==========

@admin_bp.route('/asr/cloud/providers')
@require_admin
def asr_cloud_providers():
    try:
        return jsonify(es.list_asr_cloud_providers())
    except Exception as e:
        return jsonify({'error': str(e)}), 500


@admin_bp.route('/asr/cloud/config', methods=['GET', 'POST'])
@validate_csrf
@require_admin
def asr_cloud_config():
    cfg_mgr = current_app.config.get('CONFIG_MANAGER')
    if not cfg_mgr:
        return jsonify({'error': '配置管理器未就绪'}), 500

    if request.method == 'GET':
        cfg = cfg_mgr.get_server_config()
        return jsonify({
            'success': True,
            'asr_mode': cfg.get('asr_mode', 'local'),
            'enabled': cfg.get('asr_cloud_enabled', False),
            'provider': cfg.get('asr_cloud_provider', 'qwen_asr'),
            'configs': cfg.get('asr_cloud_configs', {}),
        })

    data = request.get_json() or {}
    cfg = cfg_mgr.get_server_config()
    if 'asr_mode' in data:
        cfg['asr_mode'] = data['asr_mode']
    if 'enabled' in data:
        cfg['asr_cloud_enabled'] = data['enabled']
    if 'provider' in data:
        cfg['asr_cloud_provider'] = data['provider']
    if 'configs' in data:
        cfg['asr_cloud_configs'] = data['configs']
    cfg_mgr.save_server_config(cfg)

    subtitle_mgr = current_app.config.get('_get_subtitle_manager')() if current_app.config.get('_get_subtitle_manager') else current_app.config.get('SUBTITLE_MANAGER')
    if subtitle_mgr:
        try:
            subtitle_mgr._init_engine()
        except Exception:
            pass

    return jsonify({'success': True})


@admin_bp.route('/asr/cloud/test', methods=['POST'])
@validate_csrf
@require_admin
def asr_cloud_test():
    data = request.get_json() or {}
    provider = data.get('provider', '')
    config = data.get('config', {})
    return jsonify(es.test_asr_cloud(provider, config))


# ========== 统一模型管理 ==========

@admin_bp.route('/models/registry')
@require_admin
def models_registry():
    try:
        return jsonify(es.list_models_registry())
    except Exception as e:
        return jsonify({'error': str(e)}), 500


@admin_bp.route('/models/mirrors')
@require_admin
def models_mirrors():
    try:
        return jsonify(es.get_models_mirrors())
    except Exception as e:
        return jsonify({'error': str(e)}), 500


@admin_bp.route('/models/install', methods=['POST'])
@validate_csrf
@require_admin
def models_install():
    data = request.get_json() or {}
    engine_id = data.get('engine_id', '')
    return jsonify(es.install_model(engine_id))


@admin_bp.route('/models/uninstall', methods=['POST'])
@validate_csrf
@require_admin
def models_uninstall():
    data = request.get_json() or {}
    engine_id = data.get('engine_id', '')
    return jsonify(es.uninstall_model(engine_id))


@admin_bp.route('/models/download', methods=['POST'])
@validate_csrf
@require_admin
def models_download():
    data = request.get_json() or {}
    engine_id = data.get('engine_id', '')
    model_size = data.get('model_size', '')
    source = data.get('source', 'auto')
    return jsonify(es.download_model(engine_id, model_size, source))


@admin_bp.route('/models/delete', methods=['POST'])
@validate_csrf
@require_admin
def models_delete():
    data = request.get_json() or {}
    engine_id = data.get('engine_id', '')
    model_size = data.get('model_size', '')
    return jsonify(es.delete_model(engine_id, model_size))


# ========== 分词引擎管理 ==========

@admin_bp.route('/segmenter/status')
@require_admin
def segmenter_status():
    """检查分词后端安装状态（含安装进度）"""
    try:
        return jsonify(es.get_segmenter_status())
    except Exception as e:
        return jsonify({'error': str(e)}), 500


@admin_bp.route('/segmenter/install', methods=['POST'])
@validate_csrf
@require_admin
def segmenter_install():
    """异步安装分词后端（pip install），不阻塞请求，实时记录日志"""
    data = request.get_json() or {}
    backend = (data.get('backend') or '').strip()
    if backend not in es._VALID_SEGMENTER_BACKENDS:
        return jsonify({'error': '不支持的分词后端'}), 400

    try:
        es.start_segmenter_install(backend)
    except RuntimeError as e:
        # 已在安装中 → 409
        return jsonify({'error': str(e)}), 409

    log_access(session.get('username', 'admin'), f'安装分词后端 {backend}', request.remote_addr)
    return jsonify({'success': True, 'message': f'正在安装 {backend}，可查看实时日志'})


@admin_bp.route('/segmenter/progress/<backend>')
@require_admin
def segmenter_progress(backend):
    """查询分词后端安装进度（含日志尾部）"""
    if backend not in es._VALID_SEGMENTER_BACKENDS:
        return jsonify({'error': '不支持的分词后端'}), 400
    return jsonify(es.get_segmenter_progress(backend))


@admin_bp.route('/segmenter/uninstall', methods=['POST'])
@validate_csrf
@require_admin
def segmenter_uninstall():
    """同步卸载分词后端（pip uninstall）"""
    data = request.get_json() or {}
    backend = (data.get('backend') or '').strip()
    if backend not in es._VALID_SEGMENTER_BACKENDS:
        return jsonify({'error': '不支持的分词后端'}), 400

    result = es.uninstall_segmenter(backend)
    if result.get('ok'):
        # 安装进程正常结束（无论返回码）都记访问日志
        log_access(session.get('username', 'admin'), f'卸载分词后端 {backend}', request.remote_addr)
        if result['returncode'] == 0:
            return jsonify({'success': True, 'message': result['message']})
        return jsonify({'success': False, 'error': result['error']})
    # 超时或异常 → 500，不记访问日志
    return jsonify({'success': False, 'error': result['error']}), 500
