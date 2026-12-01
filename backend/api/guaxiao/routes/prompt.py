"""提示词路由：获取翻译提示词预设列表。

FR-8 合规：routes 层禁 subprocess/ffmpeg/ffprobe/sqlite3/open('w'/'a')。
"""
import logging

from flask import jsonify

from src.control.security.decorators import require_login

from backend.api.guaxiao.routes.status import guaxiao_bp

logger = logging.getLogger('guaxiao')


@guaxiao_bp.route('/api/guaxiao/prompts', methods=['GET'])
@require_login
def guaxiao_list_prompts():
    """获取翻译提示词预设列表（仅返回名称和分类，供刮削翻译选择）"""
    from src.base.config.config_manager import ConfigManager
    server_cfg = ConfigManager().get_server_config()
    prompts = server_cfg.get('translate_prompts', {})
    defaults_by_cat = server_cfg.get('translate_default_prompt_by_category', {}) or {}
    global_default = server_cfg.get('translate_default_prompt', '')

    result = []
    for name, raw in prompts.items():
        if isinstance(raw, str):
            cat = 'general'
        elif isinstance(raw, dict):
            cat = raw.get('category', 'general')
        else:
            cat = 'general'
        result.append({'name': name, 'category': cat})

    return jsonify({
        'success': True,
        'prompts': result,
        'defaults_by_category': defaults_by_cat,
        'global_default': global_default,
    })
