"""mtxt 热词管理路由。

单一职责：HTTP 接口层，参数校验后委托 HotwordStore。
挂在 mtxt_bp 下，所有接口需登录，写操作需 CSRF 校验。

接口分组：
- GET  /api/mtxt/hotword/list      条件查询热词列表
- POST /api/mtxt/hotword/add       新增热词
- POST /api/mtxt/hotword/update    更新热词
- POST /api/mtxt/hotword/delete    删除热词
- POST /api/mtxt/hotword/batch_add 批量导入
- GET  /api/mtxt/hotword/stats     统计信息
"""
from __future__ import annotations

import logging

from flask import request, session, jsonify

from src.control.security.decorators import require_login
from src.control.security.csrf import validate_csrf

from backend.api.mtxt.routes.workshop import mtxt_bp
from backend.core.core.mtxt.hotword_store import (
    HotwordStore, ALL_CATEGORIES,
    CATEGORY_PERSON, CATEGORY_PLACE, CATEGORY_TERM, CATEGORY_PARTICLE, CATEGORY_OTHER,
    SOURCE_MANUAL, SOURCE_AUTO_EXTRACT, SOURCE_BOOK_META,
)

_log = logging.getLogger('mtxt_hotword_route')


def _username() -> str:
    """从 session 获取当前登录用户名。"""
    return session.get('username', '')


def _store() -> HotwordStore:
    """获取当前用户的热词库。"""
    return HotwordStore.get_store(_username())


def _ok(data=None, msg='成功') -> tuple:
    return jsonify({'success': True, 'data': data, 'msg': msg}), 200


def _fail(msg: str, code: int = 400) -> tuple:
    return jsonify({'success': False, 'error': msg}), code


# ===== 查询 =====

@mtxt_bp.route('/api/mtxt/hotword/list', methods=['GET'])
@require_login
def hotword_list():
    """条件查询热词列表。

    Query 参数：
        category  分类筛选（可选）
        source    来源筛选（可选）
        enabled   启用状态筛选（可选，'true'/'false'）
        keyword   关键词搜索（可选）
        limit     每页数量（默认 500）
        offset    偏移量（默认 0）
    """
    category = request.args.get('category', '').strip() or None
    source = request.args.get('source', '').strip() or None
    enabled_str = request.args.get('enabled', '').strip().lower()
    keyword = request.args.get('keyword', '').strip()
    try:
        limit = int(request.args.get('limit', '500'))
        offset = int(request.args.get('offset', '0'))
    except ValueError:
        return _fail('limit/offset 必须为整数')

    enabled = None
    if enabled_str == 'true':
        enabled = True
    elif enabled_str == 'false':
        enabled = False

    store = _store()
    items = store.list_all(
        category=category, source=source, enabled=enabled,
        keyword=keyword, limit=limit, offset=offset,
    )
    total = store.count(category=category, enabled=enabled)
    return _ok({'items': items, 'total': total})


@mtxt_bp.route('/api/mtxt/hotword/stats', methods=['GET'])
@require_login
def hotword_stats():
    """返回热词统计信息。"""
    return _ok(_store().stats())


@mtxt_bp.route('/api/mtxt/hotword/categories', methods=['GET'])
@require_login
def hotword_categories():
    """返回热词分类列表（供前端下拉框）。"""
    cats = [
        {'value': CATEGORY_PERSON, 'label': '人名'},
        {'value': CATEGORY_PLACE, 'label': '地名'},
        {'value': CATEGORY_TERM, 'label': '专业术语'},
        {'value': CATEGORY_PARTICLE, 'label': '语气词'},
        {'value': CATEGORY_OTHER, 'label': '其他'},
    ]
    return _ok(cats)


# ===== 写操作 =====

@mtxt_bp.route('/api/mtxt/hotword/add', methods=['POST'])
@require_login
@validate_csrf
def hotword_add():
    """新增热词。

    Body JSON: {word, category, priority, source, note}
    """
    data = request.get_json(silent=True) or {}
    word = (data.get('word') or '').strip()
    if not word:
        return _fail('热词不能为空')
    category = data.get('category', CATEGORY_OTHER)
    if category not in ALL_CATEGORIES:
        return _fail(f'无效分类: {category}')
    try:
        priority = int(data.get('priority', 5))
        if priority < 1 or priority > 10:
            return _fail('优先级需在 1-10 之间')
    except (ValueError, TypeError):
        return _fail('优先级必须为整数')

    source = data.get('source', SOURCE_MANUAL)
    note = data.get('note', '')
    try:
        item = _store().add(word, category=category, priority=priority,
                            source=source, note=note)
    except ValueError as e:
        return _fail(str(e))
    except Exception as e:
        _log.exception('添加热词失败')
        return _fail(f'添加失败: {e}')
    return _ok(item, '热词已添加')


@mtxt_bp.route('/api/mtxt/hotword/update', methods=['POST'])
@require_login
@validate_csrf
def hotword_update():
    """更新热词条目。

    Body JSON: {id, word?, category?, priority?, enabled?, note?}
    """
    data = request.get_json(silent=True) or {}
    try:
        hotword_id = int(data.get('id', 0))
    except (ValueError, TypeError):
        return _fail('id 必须为整数')
    if hotword_id <= 0:
        return _fail('id 不能为空')

    kwargs = {}
    for field in ('word', 'category', 'note'):
        if field in data:
            kwargs[field] = data[field]
    if 'priority' in data:
        try:
            kwargs['priority'] = int(data['priority'])
        except (ValueError, TypeError):
            return _fail('优先级必须为整数')
    if 'enabled' in data:
        kwargs['enabled'] = bool(data['enabled'])

    if not kwargs:
        return _fail('无更新字段')

    if not _store().update(hotword_id, **kwargs):
        return _fail('热词不存在或无变更')
    return _ok(None, '热词已更新')


@mtxt_bp.route('/api/mtxt/hotword/delete', methods=['POST'])
@require_login
@validate_csrf
def hotword_delete():
    """删除热词。

    Body JSON: {id}
    """
    data = request.get_json(silent=True) or {}
    try:
        hotword_id = int(data.get('id', 0))
    except (ValueError, TypeError):
        return _fail('id 必须为整数')
    if not _store().delete(hotword_id):
        return _fail('热词不存在')
    return _ok(None, '热词已删除')


@mtxt_bp.route('/api/mtxt/hotword/batch_add', methods=['POST'])
@require_login
@validate_csrf
def hotword_batch_add():
    """批量导入热词。

    Body JSON: {words: [{word, category, priority, source, note}, ...]}
    返回新增数量（已存在的跳过）。
    """
    data = request.get_json(silent=True) or {}
    words = data.get('words', [])
    if not isinstance(words, list) or not words:
        return _fail('words 必须为非空数组')

    # 校验并规范化每条数据
    normalized = []
    for w in words:
        if not isinstance(w, dict):
            continue
        word = (w.get('word') or '').strip()
        if not word:
            continue
        normalized.append({
            'word': word,
            'category': w.get('category', CATEGORY_OTHER),
            'priority': w.get('priority', 5),
            'source': w.get('source', SOURCE_MANUAL),
            'note': w.get('note', ''),
        })

    if not normalized:
        return _fail('无有效热词')

    added = _store().batch_add(normalized)
    return _ok({'added': added, 'total': len(normalized)},
               f'已导入 {added} 条热词')


@mtxt_bp.route('/api/mtxt/hotword/toggle', methods=['POST'])
@require_login
@validate_csrf
def hotword_toggle():
    """批量启用/禁用热词。

    Body JSON: {ids: [1,2,3], enabled: true/false}
    """
    data = request.get_json(silent=True) or {}
    ids = data.get('ids', [])
    enabled = bool(data.get('enabled', True))
    if not isinstance(ids, list) or not ids:
        return _fail('ids 必须为非空数组')

    store = _store()
    count_ok = 0
    for hid in ids:
        try:
            if store.update(int(hid), enabled=enabled):
                count_ok += 1
        except (ValueError, TypeError):
            pass
    return _ok({'updated': count_ok}, f'已更新 {count_ok} 条')
