"""站点管理路由：内置站点查询/设置 + 自定义站点 CRUD + 测试。

FR-8 合规：routes 层禁 subprocess/ffmpeg/ffprobe/sqlite3/open('w'/'a')。
_validate_custom_site 为纯验证函数，保留在本文件内。
"""
import re
import time
import logging

from flask import request, jsonify

from src.control.security.decorators import require_login
from src.control.security.csrf import validate_csrf
from src.core.file.poster_searcher import CustomSiteSearcher

from backend.api.guaxiao.routes.status import guaxiao_bp
from backend.api.guaxiao.services.config import _get_guaxiao_config, _save_guaxiao_config
from backend.api.guaxiao.services.poster import DEFAULT_POSTER_SITES

logger = logging.getLogger('guaxiao')

_RULE_FIELDS = ['title', 'poster', 'actors', 'tags', 'description',
                'director', 'publisher', 'release_date', 'code']


def _validate_custom_site(data):
    """校验自定义网站配置（纯验证函数，无 Flask 依赖）。"""
    name = (data.get('name') or '').strip()
    url_template = (data.get('url_template') or '').strip()
    if not name:
        return None, '网站名称不能为空'
    if not url_template:
        return None, 'URL 模板不能为空'
    if '{keyword}' not in url_template and '{keyword_lower}' not in url_template:
        return None, 'URL 模板必须包含 {keyword} 或 {keyword_lower} 占位符'

    # 详情页规则
    detail_rules = {}
    raw_detail = data.get('detail_rules') or data.get('rules') or {}
    if isinstance(raw_detail, dict):
        for k in _RULE_FIELDS:
            v = (raw_detail.get(k) or '').strip()
            if v:
                try:
                    re.compile(v)
                except re.error as e:
                    return None, f'{k} 正则表达式错误: {e}'
                detail_rules[k] = v

    # 搜索规则（两阶段模式）
    search_rules = {}
    raw_search = data.get('search_rules') or {}
    if isinstance(raw_search, dict):
        result_url = (raw_search.get('result_url') or '').strip()
        if result_url:
            try:
                re.compile(result_url)
            except re.error as e:
                return None, f'search_rules.result_url 正则表达式错误: {e}'
            search_rules['result_url'] = result_url

    cfg = {
        'id': (data.get('id') or '').strip() or f'custom_{int(time.time()*1000)}',
        'name': name,
        'url_template': url_template,
        'detail_rules': detail_rules,
        'search_rules': search_rules,
        'verify_ssl': bool(data.get('verify_ssl', True)),
        'timeout': int(data.get('timeout') or 12),
        'headers': data.get('headers') or {},
    }
    return cfg, None


@guaxiao_bp.route('/api/guaxiao/sites', methods=['GET'])
@require_login
def get_poster_sites():
    """获取已启用的海报搜索网站。

    2026-10-25：内置预置站点全部清空（用户要求"预设网址一个不留"）。
    现在这里只剩用户自己添加的自定义站点；`all_sites` 恒为空数组，
    前端据此不渲染任何内置勾选项。
    """
    guaxiao = _get_guaxiao_config()
    sites = guaxiao.get('poster_sites', DEFAULT_POSTER_SITES)
    custom_sites = guaxiao.get('custom_sites', [])
    return jsonify({
        'success': True,
        'sites': sites,
        'custom_sites': custom_sites,
        'all_sites': []
    })


@guaxiao_bp.route('/api/guaxiao/sites', methods=['POST'])
@validate_csrf
@require_login
def set_poster_sites():
    """设置启用的海报搜索网站"""
    data = request.get_json() or {}
    sites = data.get('sites', [])
    if not isinstance(sites, list):
        return jsonify({'success': False, 'error': '参数错误'})

    # 内置站点白名单（2026-10-25 清空：预置站点全部移除，只接受自定义站点）
    builtin_keys = set()
    guaxiao = _get_guaxiao_config()
    custom_ids = {c.get('id') for c in guaxiao.get('custom_sites', []) if c.get('id')}

    # 过滤：保留内置站点 + 已配置的自定义站点
    valid_sites = []
    for s in sites:
        if s in builtin_keys or s in custom_ids:
            valid_sites.append(s)

    guaxiao['poster_sites'] = valid_sites
    _save_guaxiao_config(guaxiao)
    return jsonify({'success': True, 'sites': valid_sites})


@guaxiao_bp.route('/api/guaxiao/custom_sites', methods=['GET'])
@require_login
def list_custom_sites():
    """获取所有自定义解析网站"""
    guaxiao = _get_guaxiao_config()
    return jsonify({
        'success': True,
        'sites': guaxiao.get('custom_sites', []),
        'rule_fields': _RULE_FIELDS,
    })


@guaxiao_bp.route('/api/guaxiao/custom_sites', methods=['POST'])
@validate_csrf
@require_login
def save_custom_site():
    """添加或更新自定义解析网站"""
    data = request.get_json() or {}
    cfg, err = _validate_custom_site(data)
    if err:
        return jsonify({'success': False, 'error': err})

    guaxiao = _get_guaxiao_config()
    custom_sites = guaxiao.get('custom_sites', [])

    # 更新或新增
    idx = next((i for i, c in enumerate(custom_sites) if c.get('id') == cfg['id']), None)
    if idx is not None:
        custom_sites[idx] = cfg
    else:
        custom_sites.append(cfg)

    guaxiao['custom_sites'] = custom_sites
    if _save_guaxiao_config(guaxiao):
        return jsonify({'success': True, 'site': cfg, 'message': '保存成功'})
    return jsonify({'success': False, 'error': '保存失败'})


@guaxiao_bp.route('/api/guaxiao/custom_sites/<site_id>', methods=['POST'])
@validate_csrf
@require_login
def delete_custom_site(site_id):
    """删除自定义解析网站"""
    guaxiao = _get_guaxiao_config()
    custom_sites = guaxiao.get('custom_sites', [])
    new_list = [c for c in custom_sites if c.get('id') != site_id]
    if len(new_list) == len(custom_sites):
        return jsonify({'success': False, 'error': '网站不存在'})

    guaxiao['custom_sites'] = new_list
    # 同时从 poster_sites 中移除
    guaxiao['poster_sites'] = [s for s in guaxiao.get('poster_sites', []) if s != site_id]
    if _save_guaxiao_config(guaxiao):
        return jsonify({'success': True, 'message': '删除成功'})
    return jsonify({'success': False, 'error': '删除失败'})


@guaxiao_bp.route('/api/guaxiao/custom_sites/test', methods=['POST'])
@validate_csrf
@require_login
def test_custom_site():
    """测试自定义解析网站，返回解析结果"""
    data = request.get_json() or {}
    keyword = (data.get('keyword') or '').strip()
    if not keyword:
        return jsonify({'success': False, 'error': '请输入测试关键词'})

    cfg, err = _validate_custom_site(data)
    if err:
        return jsonify({'success': False, 'error': err})

    try:
        searcher = CustomSiteSearcher(cfg)
        results = searcher.search(keyword)
        # 返回调试信息
        request_url = cfg['url_template'].replace('{keyword}', keyword)
        has_search_rules = bool(cfg.get('search_rules'))
        has_detail_rules = bool(cfg.get('detail_rules'))
        return jsonify({
            'success': True,
            'results': results,
            'count': len(results),
            'request_url': request_url,
            'debug': {
                'url_template': cfg['url_template'],
                'verify_ssl': cfg['verify_ssl'],
                'timeout': cfg['timeout'],
                'has_search_rules': has_search_rules,
                'has_detail_rules': has_detail_rules,
                'search_rules_keys': list((cfg.get('search_rules') or {}).keys()),
                'detail_rules_keys': list((cfg.get('detail_rules') or {}).keys()),
                'detail_rules': cfg.get('detail_rules'),
                'search_rules': cfg.get('search_rules'),
            }
        })
    except Exception as e:
        logger.error(f'测试自定义网站出错: {e}')
        return jsonify({'success': False, 'error': f'测试失败: {e}'})
