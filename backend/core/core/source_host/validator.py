"""列表/表单类契约的归一（协议规范 §4.1 `Item`、§3 第 4 项 `filters`）。

与 `contracts.py` 的分工：这里管**列表与表单**（一屏几十条、形状简单、
需要"坏一条丢一条"而不是整页失败）；`contracts.py` 管**详情/播放/预览**
（单条、字段多、有硬性可播放判定）。

原则：能修的修（类型/越界/超量），不能修的**丢弃该条并记日志**（不抛，
避免一条坏数据让整页失败）。宿主永不解析 `extra`。
"""
from __future__ import annotations

import logging

from src.core.source_host.coerce import int_or, item_id_ok, number, text

_log = logging.getLogger('source_host.validator')

ITEM_TYPES = ('movie', 'tv', 'anime', 'documentary', 'variety', 'short', 'other')
MAX_ID_LEN = 128
MAX_BADGES = 3

# 筛选表单的合法控件类型与规模上限
FILTER_TYPES = ('select', 'multiselect', 'chips', 'range', 'text')
MAX_FILTER_GROUPS = 10
MAX_FILTER_OPTIONS = 120
MAX_FILTER_KEYS = 12
MAX_FILTER_VALUE_LEN = 120


def clean_cover(raw):
    """封面归一成 `{url, needs_proxy}`；无 URL 返回 None。"""
    if isinstance(raw, str):
        raw = {'url': raw}
    if not isinstance(raw, dict):
        return None
    url = text(raw.get('url'))
    if not url:
        return None
    return {'url': url, 'needs_proxy': bool(raw.get('needs_proxy'))}


def clean_item(raw):
    """单条 Item 归一；id 非法返回 None（调用方丢弃并计数）。"""
    if not isinstance(raw, dict):
        return None
    iid = raw.get('id')
    if not item_id_ok(iid, MAX_ID_LEN):
        _log.warning('丢弃非法 Item.id: %r', iid)
        return None
    item = {
        'id': iid,
        'title': text(raw.get('title'), 300) or iid,
        'original_title': text(raw.get('original_title'), 300),
        'year': None,
        'type': text(raw.get('type')).lower() or 'other',
        'score': None,
        'badges': [],
        'cover': clean_cover(raw.get('cover')),
        'expires_at': 0,
        'extra': raw.get('extra') if isinstance(raw.get('extra'), dict) else {},
    }
    year = number(raw.get('year'))
    if year and 1900 <= year <= 2200:
        item['year'] = int(year)
    if item['type'] not in ITEM_TYPES:
        item['type'] = 'other'
    score = number(raw.get('score'))
    if score is not None and 0 <= score <= 10:
        item['score'] = round(score, 1)
    badges = raw.get('badges')
    if isinstance(badges, list):
        item['badges'] = [text(b, 24) for b in badges if text(b, 24)][:MAX_BADGES]
    item['expires_at'] = max(0, int_or(raw.get('expires_at')))
    return item


def clean_page(result) -> dict:
    """把 `search` / `browse` / `catalog.page` 的 result 归一成统一分页结构。

    只对**已声明能力**的字段做归一；`next_cursor` 原样透传（宿主不解析游标语义）。
    """
    if not isinstance(result, dict):
        return {'items': [], 'next_cursor': None, 'has_more': False, 'total': 0}
    dropped = 0
    items = []
    for raw in (result.get('items') or []):
        clean = clean_item(raw)
        if clean is None:
            dropped += 1
            continue
        items.append(clean)
    if dropped:
        _log.warning('本页丢弃 %d 条非法 Item', dropped)
    cursor = result.get('next_cursor')
    total = number(result.get('total'))
    return {
        'items': items,
        'next_cursor': None if cursor in (None, '') else str(cursor),
        'has_more': bool(result.get('has_more')) or cursor not in (None, ''),
        'total': int(total) if total and total > 0 else len(items),
    }


def clean_filter_groups(result) -> list:
    """把 `source.filters` 的 result 归一成动态筛选表单 schema（规范 §3 第 4 项）。

    宿主**不猜测**表单语义：声明几组就渲染几组，`type` 不在白名单的组直接丢弃，
    避免第三方插件往 UI 里塞任意结构的"幽灵控件"。选项数量做上限保护。
    """
    if not isinstance(result, dict):
        return []
    groups = []
    for raw in (result.get('groups') or []):
        if not isinstance(raw, dict):
            continue
        key = text(raw.get('key'), 48)
        if not key:
            continue
        ftype = text(raw.get('type')).lower() or 'select'
        if ftype not in FILTER_TYPES:
            _log.warning('丢弃未知筛选控件类型 %r（key=%s）', ftype, key)
            continue
        group = {
            'key': key,
            'label': text(raw.get('label'), 48) or key,
            'type': ftype,
            'options': [],
        }
        for opt in (raw.get('options') or [])[:MAX_FILTER_OPTIONS]:
            if isinstance(opt, dict):
                value, label = text(opt.get('value'), 120), text(opt.get('label'), 80)
            else:
                value = label = text(opt, 120)
            if not label:
                continue
            group['options'].append({'value': value, 'label': label})
        groups.append(group)
        if len(groups) >= MAX_FILTER_GROUPS:
            break
    return groups


def clean_filters(raw) -> dict:
    """归一前端回传的筛选值：只保留扁平的 `{key: 短字符串}`。

    ⚠ 边界说明：这里只保证**形状**合法（嵌套对象/超长值/超量键一律丢弃），
    **不校验语义** —— 键是否被插件认识由插件自己决定（规范 §10 要求插件
    不得因 params 多了字段而报错）。宿主替插件做语义校验会引入"宿主必须
    知道每个源的分类体系"的耦合，正是本协议要消除的东西。
    """
    if not isinstance(raw, dict):
        return {}
    out: dict = {}
    for key, value in raw.items():
        if len(out) >= MAX_FILTER_KEYS:
            break
        k = text(key, 48)
        if not k:
            continue
        if isinstance(value, (dict, list, tuple, set)) or value is None:
            continue
        out[k] = text(value, MAX_FILTER_VALUE_LEN)
    return out
