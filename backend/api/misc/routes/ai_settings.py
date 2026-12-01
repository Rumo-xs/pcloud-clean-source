"""AI管理设置API - 普通用户可访问的提示词预设管理和翻译API配置接口
与后台管理功能一致，但仅需登录权限
"""
from flask import Blueprint, request, jsonify, current_app, session
from src.base.config.config_manager import ConfigManager
from src.control.security.decorators import require_login
from src.control.security.csrf import validate_csrf

ai_bp = Blueprint('ai_settings', __name__)

PROMPT_CATEGORIES = [
    {'key': 'general', 'name': '通用'},
    {'key': 'subtitle', 'name': '字幕翻译'},
    {'key': 'scrape_title', 'name': '刮削-标题'},
    {'key': 'scrape_description', 'name': '刮削-简介'},
    {'key': 'scrape_tags', 'name': '刮削-标签'},
    {'key': 'book_title', 'name': '书籍-标题'},
    {'key': 'book_description', 'name': '书籍-简介'},
    {'key': 'book_tags', 'name': '书籍-标签'},
    {'key': 'proofread', 'name': 'AI校对'},
]


def _normalize_prompt_entry(value):
    if isinstance(value, str):
        return {'content': value, 'category': 'general'}
    if isinstance(value, dict):
        return {
            'content': value.get('content', ''),
            'category': value.get('category', 'general'),
        }
    return {'content': '', 'category': 'general'}


@ai_bp.route('/api/ai/prompts', methods=['GET'])
@require_login
def ai_list_prompts():
    """获取所有提示词预设"""
    cfg = ConfigManager().get_server_config()
    prompts = cfg.get('translate_prompts', {})
    category_filter = (request.args.get('category') or '').strip()
    result = []
    for name, raw in prompts.items():
        entry = _normalize_prompt_entry(raw)
        if category_filter and entry['category'] != category_filter:
            continue
        result.append({
            'name': name,
            'content': entry['content'],
            'category': entry['category'],
        })
    defaults_by_cat = cfg.get('translate_default_prompt_by_category', {}) or {}
    return jsonify({
        'success': True,
        'prompts': result,
        'categories': PROMPT_CATEGORIES,
        'defaults_by_category': defaults_by_cat,
        'global_default': cfg.get('translate_default_prompt', ''),
    })


@ai_bp.route('/api/ai/prompts', methods=['POST'])
@validate_csrf
@require_login
def ai_manage_prompts():
    """提示词预设CRUD：add/delete/update/set_default/set_default_by_category"""
    cfg_mgr = ConfigManager()
    data = request.get_json() or {}
    cfg = cfg_mgr.get_server_config()
    prompts = cfg.get('translate_prompts', {})
    action = data.get('action', '')

    if action == 'add':
        name = (data.get('name') or '').strip()
        content = (data.get('content') or '').strip()
        category = (data.get('category') or 'general').strip() or 'general'
        if not name:
            return jsonify({'success': False, 'error': '预设名称不能为空'})
        prompts[name] = {'content': content, 'category': category}
        cfg['translate_prompts'] = prompts
        cfg_mgr.save_server_config(cfg)
        return jsonify({'success': True})

    if action == 'delete':
        name = data.get('name', '')
        if name in prompts:
            del prompts[name]
            defaults_by_cat = cfg.get('translate_default_prompt_by_category', {}) or {}
            for k, v in list(defaults_by_cat.items()):
                if v == name:
                    defaults_by_cat[k] = ''
            cfg['translate_default_prompt_by_category'] = defaults_by_cat
            if cfg.get('translate_default_prompt') == name:
                cfg['translate_default_prompt'] = ''
            cfg['translate_prompts'] = prompts
            cfg_mgr.save_server_config(cfg)
        return jsonify({'success': True})

    if action == 'update':
        name = data.get('name', '')
        content = (data.get('content') or '').strip()
        category = (data.get('category') or '').strip()
        if name in prompts:
            entry = _normalize_prompt_entry(prompts[name])
            entry['content'] = content
            if category:
                entry['category'] = category
            prompts[name] = entry
            cfg['translate_prompts'] = prompts
            cfg_mgr.save_server_config(cfg)
        return jsonify({'success': True})

    if action == 'set_default':
        name = data.get('name', '')
        cfg['translate_default_prompt'] = name if name in prompts else ''
        cfg_mgr.save_server_config(cfg)
        return jsonify({'success': True})

    if action == 'set_default_by_category':
        category = (data.get('category') or '').strip()
        name = data.get('name', '')
        if not category:
            return jsonify({'success': False, 'error': '分类不能为空'})
        if name and name not in prompts:
            return jsonify({'success': False, 'error': '预设不存在'})
        defaults_by_cat = cfg.get('translate_default_prompt_by_category', {}) or {}
        defaults_by_cat[category] = name if name else ''
        cfg['translate_default_prompt_by_category'] = defaults_by_cat
        cfg_mgr.save_server_config(cfg)
        return jsonify({'success': True})

    return jsonify({'success': False, 'error': '无效的操作'})


@ai_bp.route('/api/ai/config', methods=['GET'])
@require_login
def ai_get_config():
    """获取翻译API配置"""
    cfg = ConfigManager().get_server_config()
    return jsonify({
        'success': True,
        'enabled': cfg.get('translate_api_enabled', False),
        'provider': cfg.get('translate_api_provider', 'deepseek'),
        'configs': cfg.get('translate_api_configs', {}),
    })


@ai_bp.route('/api/ai/config', methods=['POST'])
@validate_csrf
@require_login
def ai_save_config():
    """保存翻译API配置"""
    cfg_mgr = ConfigManager()
    data = request.get_json() or {}
    cfg = cfg_mgr.get_server_config()
    enabled = data.get('enabled')
    cfg['translate_api_enabled'] = False if enabled is None else bool(enabled)
    provider = data.get('provider')
    if provider:
        cfg['translate_api_provider'] = provider
    if 'configs' in data:
        cfg['translate_api_configs'] = data['configs']
    cfg_mgr.save_server_config(cfg)
    return jsonify({'success': True})


@ai_bp.route('/api/ai/test', methods=['POST'])
@validate_csrf
@require_login
def ai_test_config():
    """测试翻译API连接"""
    data = request.get_json() or {}
    provider = data.get('provider', '')
    config = data.get('config', {})
    try:
        from src.core.engine.ai_translator import AITranslator
        ai = AITranslator()
        ok, msg = ai.test_connection(provider, config)
        return jsonify({'success': ok, 'message': msg})
    except Exception as e:
        return jsonify({'success': False, 'message': str(e)})


@ai_bp.route('/api/ai/providers', methods=['GET'])
@require_login
def ai_providers():
    """获取翻译服务商列表"""
    try:
        from src.core.engine.ai_translator import PROVIDERS
        result = []
        for key, p in PROVIDERS.items():
            result.append({
                'key': key,
                'name': p['name'],
                'desc': p.get('desc', ''),
                'auth_fields': p.get('auth_fields', []),
                'free_quota': p.get('free_quota', ''),
            })
        return jsonify({'success': True, 'providers': result})
    except Exception as e:
        return jsonify({'error': str(e)}), 500


# ===== AI 校对优化选项 =====
# 配置项存储在 server_config.ai_proofread_options，由 AiProofreadService._get_options 读取
# 字段：batch_size(int), compact_prompt(bool), errors_only(bool)
#       reasoning_mode(str): auto=模型默认 | disabled=关闭思考 | low/medium/high=思考强度
#       max_tokens(int): 单次响应输出上限（推理模型思考也计入，需给足）

# 批次大小候选（前端下拉用）
_PROOFREAD_BATCH_CHOICES = [10, 20, 30, 40, 60, 80, 100]
_PROOFREAD_REASONING_CHOICES = ['auto', 'disabled', 'low', 'medium', 'high']
_DEFAULT_PROOFREAD_OPTIONS = {
    'batch_size': 30,
    'compact_prompt': False,
    'errors_only': False,
    'reasoning_mode': 'low',
    'max_tokens': 65536,
}


@ai_bp.route('/api/ai/proofread_options', methods=['GET'])
@require_login
def ai_get_proofread_options():
    """获取 AI 校对优化选项。"""
    cfg = ConfigManager().get_server_config()
    opts = cfg.get('ai_proofread_options', {})
    if not isinstance(opts, dict):
        opts = {}
    merged = dict(_DEFAULT_PROOFREAD_OPTIONS)
    merged.update({
        'batch_size': int(opts.get('batch_size', 30)),
        'compact_prompt': bool(opts.get('compact_prompt', False)),
        'errors_only': bool(opts.get('errors_only', False)),
        'reasoning_mode': str(opts.get('reasoning_mode', 'low')),
        'max_tokens': int(opts.get('max_tokens', 65536)),
    })
    if merged['reasoning_mode'] not in _PROOFREAD_REASONING_CHOICES:
        merged['reasoning_mode'] = 'low'
    return jsonify({
        'success': True,
        'options': merged,
        'batch_choices': _PROOFREAD_BATCH_CHOICES,
        'reasoning_choices': _PROOFREAD_REASONING_CHOICES,
    })


@ai_bp.route('/api/ai/proofread_options', methods=['POST'])
@validate_csrf
@require_login
def ai_save_proofread_options():
    """保存 AI 校对优化选项。

    Body JSON:
    - batch_size: int  批次大小（10-100）
    - compact_prompt: bool  压缩提示词
    - errors_only: bool  仅返回错误段落
    """
    cfg_mgr = ConfigManager()
    data = request.get_json() or {}
    cfg = cfg_mgr.get_server_config()

    new_opts = dict(_DEFAULT_PROOFREAD_OPTIONS)
    # 批次大小：限制范围
    try:
        bs = int(data.get('batch_size', 30))
    except (ValueError, TypeError):
        bs = 30
    bs = max(10, min(100, bs))
    new_opts['batch_size'] = bs
    new_opts['compact_prompt'] = bool(data.get('compact_prompt', False))
    new_opts['errors_only'] = bool(data.get('errors_only', False))
    # 思考模式：关闭思考 / 控制思考强度（auto/disabled/low/medium/high）
    rm = str(data.get('reasoning_mode', 'low'))
    if rm not in _PROOFREAD_REASONING_CHOICES:
        rm = 'low'
    new_opts['reasoning_mode'] = rm
    # 输出上限：单次响应 token（须容纳模型思考+正文，给足余量）
    try:
        mt = int(data.get('max_tokens', 65536))
    except (ValueError, TypeError):
        mt = 65536
    new_opts['max_tokens'] = max(4096, min(262144, mt))

    cfg['ai_proofread_options'] = new_opts
    cfg_mgr.save_server_config(cfg)
    return jsonify({'success': True, 'options': new_opts})
