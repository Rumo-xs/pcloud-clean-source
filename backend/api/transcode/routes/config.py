"""转码配置路由：获取 + 更新转码设置。

复用 task.py 中的 transcode_bp 实例。
FR-8 合规：routes 层禁 subprocess/ffmpeg/sqlite3/open('w')。
"""
from flask import request, jsonify

from src.control.security.decorators import require_login, require_permission

from backend.api.transcode.routes.task import transcode_bp, _get_manager


@transcode_bp.route('/settings', methods=['GET'])
@require_login
@require_permission('video')
def get_settings():
    """获取转码设置"""
    mgr = _get_manager()
    if not mgr:
        return jsonify({'error': '转码服务未启用'}), 503
    settings = mgr.get_settings_dict()
    # 附加上 GPU 管线 Beta 配置（来自全局 server config）
    from flask import current_app
    cfg = current_app.config.get('CONFIG_MANAGER')
    if cfg:
        srv = cfg.get_server_config()
        settings['hls_gpu_pipeline_beta'] = srv.get('hls_gpu_pipeline_beta', False)
    return jsonify({
        'success': True,
        'settings': settings
    })


@transcode_bp.route('/settings', methods=['POST'])
@require_login
@require_permission('video')
def update_settings():
    """更新转码设置"""
    mgr = _get_manager()
    if not mgr:
        return jsonify({'error': '转码服务未启用'}), 503

    data = request.get_json(silent=True) or {}
    allowed_keys = [
        'max_concurrent', 'gpu_enabled',
        'gpu_guard_enabled', 'gpu_util_limit', 'gpu_mem_limit_mb', 'gpu_max_concurrent',
        'default_output_format', 'default_codec',
        'default_bitrate_mode', 'default_bitrate_value',
        'default_crf_value', 'default_slim_level',
        'default_output_dir', 'default_temp_dir',
        'default_delete_source',
    ]

    settings = {}
    for k in allowed_keys:
        if k in data:
            if k == 'max_concurrent':
                settings[k] = max(1, min(8, int(data[k])))
            elif k == 'gpu_max_concurrent':
                settings[k] = max(1, min(8, int(data[k])))
            elif k == 'gpu_util_limit':
                settings[k] = max(10, min(100, int(data[k])))
            elif k == 'gpu_mem_limit_mb':
                # 0 = 自动（显卡总显存 60%）；手动值下限 512MB，避免误设导致任务永不放行
                v = int(data[k])
                settings[k] = 0 if v <= 0 else max(512, v)
            elif k in ('gpu_enabled', 'gpu_guard_enabled', 'default_delete_source'):
                settings[k] = bool(data[k])
            else:
                settings[k] = data[k]

    try:
        mgr.save_settings(settings)

        # 处理 GPU 管线 Beta 配置（存入全局 server config）
        from flask import current_app
        cfg = current_app.config.get('CONFIG_MANAGER')
        if 'hls_gpu_pipeline_beta' in data and cfg:
            srv = cfg.get_server_config()
            srv['hls_gpu_pipeline_beta'] = bool(data['hls_gpu_pipeline_beta'])
            cfg.save_server_config(srv)
            hls_mgr = current_app.config.get('HLS_MANAGER')
            if hls_mgr:
                hls_mgr.gpu_pipeline_beta = bool(data['hls_gpu_pipeline_beta'])

        # 重新获取完整配置（含 GPU 管线状态）
        final_settings = mgr.get_settings_dict()
        if cfg:
            srv = cfg.get_server_config()
            final_settings['hls_gpu_pipeline_beta'] = srv.get('hls_gpu_pipeline_beta', False)
        return jsonify({'success': True, 'settings': final_settings})
    except Exception as e:
        return jsonify({'error': str(e)}), 500


__all__ = ['get_settings', 'update_settings']
