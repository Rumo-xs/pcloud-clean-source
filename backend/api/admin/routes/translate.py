"""翻译 API 配置与提示词预设路由。

所有子路由文件共用 user.py 中定义的 admin_bp 实例。
FR-8 合规：routes 层禁 subprocess/ffmpeg/sqlite3/open('w'/'a')。
"""
import logging

from flask import request, jsonify, current_app

from src.control.security.csrf import validate_csrf
from src.control.security.decorators import require_admin

from backend.api.admin.routes.user import admin_bp
from backend.api.admin.services import engine_service as es

logger = logging.getLogger('admin')

# ===== 提示词预设管理 =====
# 用途分类常量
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
    """将旧格式（纯字符串）转为新格式 {content, category}"""
    if isinstance(value, str):
        return {'content': value, 'category': 'general'}
    if isinstance(value, dict):
        return {
            'content': value.get('content', ''),
            'category': value.get('category', 'general'),
        }
    return {'content': '', 'category': 'general'}


def _get_prompt_content(prompts, name):
    """安全获取提示词内容（兼容新旧格式）"""
    if name not in prompts:
        return ''
    return _normalize_prompt_entry(prompts[name]).get('content', '')


@admin_bp.route('/translate/api/providers')
@require_admin
def translate_api_providers():
    try:
        return jsonify(es.list_translate_api_providers())
    except Exception as e:
        return jsonify({'error': str(e)}), 500


@admin_bp.route('/translate/api/config', methods=['GET', 'POST'])
@validate_csrf
@require_admin
def translate_api_config():
    cfg_mgr = current_app.config.get('CONFIG_MANAGER')
    if not cfg_mgr:
        return jsonify({'error': '配置管理器未就绪'}), 500

    if request.method == 'GET':
        cfg = cfg_mgr.get_server_config()
        return jsonify({
            'success': True,
            'enabled': cfg.get('translate_api_enabled', False),
            'provider': cfg.get('translate_api_provider', 'deepseek'),
            'configs': cfg.get('translate_api_configs', {}),
        })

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


@admin_bp.route('/translate/api/test', methods=['POST'])
@validate_csrf
@require_admin
def translate_api_test():
    data = request.get_json() or {}
    provider = data.get('provider', '')
    config = data.get('config', {})
    return jsonify(es.test_translate_api(provider, config))


@admin_bp.route('/translate/prompts', methods=['GET', 'POST'])
@validate_csrf
@require_admin
def translate_prompts():
    cfg_mgr = current_app.config.get('CONFIG_MANAGER')
    if not cfg_mgr:
        return jsonify({'error': '配置管理器未就绪'}), 500

    if request.method == 'GET':
        cfg = cfg_mgr.get_server_config()
        prompts = cfg.get('translate_prompts', {})
        category_filter = request.args.get('category', '').strip()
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
        # 附带分类列表和各分类默认值
        defaults_by_cat = cfg.get('translate_default_prompt_by_category', {}) or {}
        return jsonify({
            'success': True,
            'prompts': result,
            'categories': PROMPT_CATEGORIES,
            'defaults_by_category': defaults_by_cat,
            'global_default': cfg.get('translate_default_prompt', ''),
        })

    data = request.get_json() or {}
    cfg = cfg_mgr.get_server_config()
    prompts = cfg.get('translate_prompts', {})

    action = data.get('action', '')
    if action == 'add':
        name = data.get('name', '').strip()
        content = data.get('content', '').strip()
        category = data.get('category', 'general').strip() or 'general'
        if not name:
            return jsonify({'success': False, 'error': '预设名称不能为空'})
        prompts[name] = {'content': content, 'category': category}
        cfg['translate_prompts'] = prompts
        cfg_mgr.save_server_config(cfg)
        return jsonify({'success': True})

    elif action == 'delete':
        name = data.get('name', '')
        if name in prompts:
            del prompts[name]
            # 清理各分类中对该预设的引用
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

    elif action == 'update':
        name = data.get('name', '')
        content = data.get('content', '').strip()
        category = data.get('category', '').strip()
        if name in prompts:
            entry = _normalize_prompt_entry(prompts[name])
            entry['content'] = content
            if category:
                entry['category'] = category
            prompts[name] = entry
            cfg['translate_prompts'] = prompts
            cfg_mgr.save_server_config(cfg)
        return jsonify({'success': True})

    elif action == 'set_default':
        name = data.get('name', '')
        cfg['translate_default_prompt'] = name if name in prompts else ''
        cfg_mgr.save_server_config(cfg)
        return jsonify({'success': True})

    elif action == 'set_default_by_category':
        category = data.get('category', '').strip()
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


@admin_bp.route('/translate/prompts/default', methods=['GET'])
@require_admin
def translate_prompt_default():
    cfg_mgr = current_app.config.get('CONFIG_MANAGER')
    if not cfg_mgr:
        return jsonify({'error': '配置管理器未就绪'}), 500

    cfg = cfg_mgr.get_server_config()
    prompts = cfg.get('translate_prompts', {})
    category = request.args.get('category', '').strip()

    if category:
        # 按分类查询默认预设
        defaults_by_cat = cfg.get('translate_default_prompt_by_category', {}) or {}
        name = defaults_by_cat.get(category, '')
        # 若分类未设置默认，回退到全局默认
        if not name:
            name = cfg.get('translate_default_prompt', '')
        content = _get_prompt_content(prompts, name) if name else ''
        return jsonify({
            'success': True,
            'default': name,
            'content': content,
            'category': category,
        })

    default_name = cfg.get('translate_default_prompt', '')
    content = _get_prompt_content(prompts, default_name) if default_name else ''
    return jsonify({
        'success': True,
        'default': default_name,
        'content': content,
    })
