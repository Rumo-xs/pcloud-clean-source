"""mtxt 知识库管理路由。

单一职责：HTTP 接口层，参数校验后委托 KnowledgeStore。
挂在 mtxt_bp 下，所有接口需登录，写操作需 CSRF 校验。

接口分组：
- GET  /api/mtxt/knowledge/list       条件查询替换对列表
- GET  /api/mtxt/knowledge/stats      统计信息
- POST /api/mtxt/knowledge/to_hotword 转热词（把替换对新词加入热词库）
- POST /api/mtxt/knowledge/toggle     启用/禁用替换对
- POST /api/mtxt/knowledge/delete     删除替换对
"""
from __future__ import annotations

import logging

from flask import request, session, jsonify

from src.control.security.decorators import require_login
from src.control.security.csrf import validate_csrf

from backend.api.mtxt.routes.workshop import mtxt_bp
from backend.core.core.mtxt.knowledge_store import KnowledgeStore
from backend.core.core.mtxt.hotword_store import HotwordStore, CATEGORY_OTHER, SOURCE_AUTO_EXTRACT

_log = logging.getLogger('mtxt_knowledge_route')


def _username() -> str:
    return session.get('username', '')


def _store() -> KnowledgeStore:
    return KnowledgeStore.get_store(_username())


def _ok(data=None, msg='成功') -> tuple:
    return jsonify({'success': True, 'data': data, 'msg': msg}), 200


def _fail(msg: str, code: int = 400) -> tuple:
    return jsonify({'success': False, 'error': msg}), code


@mtxt_bp.route('/api/mtxt/knowledge/list', methods=['GET'])
@require_login
def knowledge_list():
    """条件查询替换对列表。

    Query 参数：
        keyword    关键词搜索（可选）
        min_count  最小出现次数（默认 1）
        enabled    启用状态筛选（'true'/'false'，可选）
        is_hotword 是否已转热词（'true'/'false'，可选）
        limit      每页数量（默认 500）
        offset     偏移量（默认 0）
    """
    keyword = request.args.get('keyword', '').strip()
    try:
        min_count = int(request.args.get('min_count', '1'))
        limit = int(request.args.get('limit', '500'))
        offset = int(request.args.get('offset', '0'))
    except ValueError:
        return _fail('min_count/limit/offset 必须为整数')

    enabled = None
    enabled_str = request.args.get('enabled', '').strip().lower()
    if enabled_str == 'true':
        enabled = True
    elif enabled_str == 'false':
        enabled = False

    is_hotword = None
    hotword_str = request.args.get('is_hotword', '').strip().lower()
    if hotword_str == 'true':
        is_hotword = True
    elif hotword_str == 'false':
        is_hotword = False

    store = _store()
    items = store.list_all(
        keyword=keyword, min_count=min_count, enabled=enabled,
        is_hotword=is_hotword, limit=limit, offset=offset,
    )
    total = store.count()
    return _ok({'items': items, 'total': total})


@mtxt_bp.route('/api/mtxt/knowledge/stats', methods=['GET'])
@require_login
def knowledge_stats():
    """返回知识库统计信息。"""
    return _ok(_store().stats())


@mtxt_bp.route('/api/mtxt/knowledge/to_hotword', methods=['POST'])
@require_login
@validate_csrf
def knowledge_to_hotword():
    """把替换对转为热词。

    把替换对的"新词"(replaced)加入热词库，并标记该替换对 is_hotword=1。
    后续识别时该词将获得更高权重。

    Body JSON: {id, category?, priority?}
    - category: 热词分类（默认 other）
    - priority: 热词优先级（默认 7，高于普通热词的 5）
    """
    data = request.get_json(silent=True) or {}
    try:
        pair_id = int(data.get('id', 0))
    except (ValueError, TypeError):
        return _fail('id 必须为整数')
    if pair_id <= 0:
        return _fail('id 不能为空')

    store = _store()
    # 查询替换对详情
    items = store.list_all(min_count=1, limit=10000)
    pair = next((it for it in items if it['id'] == pair_id), None)
    if not pair:
        return _fail('替换对不存在')

    if pair['is_hotword']:
        return _fail('该替换对已转为热词')

    # 把新词加入热词库
    category = data.get('category', CATEGORY_OTHER)
    try:
        priority = int(data.get('priority', 7))
    except (ValueError, TypeError):
        priority = 7

    try:
        hw_store = HotwordStore.get_store(_username())
        hw_store.add(
            word=pair['replaced'],
            category=category,
            priority=priority,
            source=SOURCE_AUTO_EXTRACT,
            note=f'从知识库转换（原词: {pair["original"]}）',
        )
    except Exception as e:
        _log.exception('转热词失败')
        return _fail(f'加入热词库失败: {e}')

    # 标记知识库中的替换对
    store.mark_as_hotword(pair_id)
    _log.info('知识库替换对转热词: id=%d, word=%s', pair_id, pair['replaced'])
    return _ok(None, f'已将「{pair["replaced"]}」加入热词库')


@mtxt_bp.route('/api/mtxt/knowledge/toggle', methods=['POST'])
@require_login
@validate_csrf
def knowledge_toggle():
    """启用/禁用替换对。

    Body JSON: {id, enabled: true/false}
    """
    data = request.get_json(silent=True) or {}
    try:
        pair_id = int(data.get('id', 0))
    except (ValueError, TypeError):
        return _fail('id 必须为整数')
    enabled = bool(data.get('enabled', True))
    if not _store().update(pair_id, enabled=enabled):
        return _fail('替换对不存在')
    return _ok(None, '状态已更新')


@mtxt_bp.route('/api/mtxt/knowledge/delete', methods=['POST'])
@require_login
@validate_csrf
def knowledge_delete():
    """删除替换对。

    Body JSON: {id}
    """
    data = request.get_json(silent=True) or {}
    try:
        pair_id = int(data.get('id', 0))
    except (ValueError, TypeError):
        return _fail('id 必须为整数')
    if not _store().delete(pair_id):
        return _fail('替换对不存在')
    return _ok(None, '替换对已删除')
