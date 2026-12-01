"""视频元数据增量增强模块。

在保留原有标签和元数据的基础上，智能补充缺失字段。
策略：读取全行 → 检测缺失 → 智能刮削 → 合并（保留原有）→ 完整写回

写回安全约束：
unified_inventory.batch_upsert_unified 使用 INSERT OR REPLACE，会重写整行所有列。
因此写回必须基于 query_unified 返回的完整记录做合并，禁止只传部分字段，
否则 size/mtime/thumbnail_url/duration 等未传字段会被清零。
"""
import json
import time
import logging
from typing import Dict, List

logger = logging.getLogger('meta_enhancer')

# 仅当原值为空时才用新值填充的标量字段
_SCALAR_FIELDS = (
    'title', 'code', 'actors', 'author', 'year', 'description', 'poster_url',
)


def parse_tags(tags_field) -> List[str]:
    """解析 tags 字段，统一返回字符串列表。

    兼容三种输入：已反序列化的 list（query_unified 返回值）、JSON 字符串、分号分隔串。
    """
    if not tags_field:
        return []

    if isinstance(tags_field, list):
        return [str(t).strip() for t in tags_field if t and str(t).strip()]

    if isinstance(tags_field, str):
        val = tags_field.strip()
        if not val:
            return []
        try:
            parsed = json.loads(val)
            if isinstance(parsed, list):
                return [str(t).strip() for t in parsed if t and str(t).strip()]
        except (json.JSONDecodeError, TypeError, ValueError):
            pass
        return [t.strip() for t in val.split(';') if t.strip()]

    return []


def merge_meta(existing: Dict, enhanced: Dict) -> Dict:
    """合并元数据：保留原有值，仅补充缺失字段。tags 合并去重。

    Args:
        existing: 统一库存中的完整记录
        enhanced: 智能刮削产出的元数据（tags 可为 JSON 串或列表）

    Returns:
        合并后的 dict，其中 tags 为 list（交由 upsert 统一序列化）
    """
    merged = dict(existing)

    for field in _SCALAR_FIELDS:
        old_val = (existing.get(field) or '').strip() if isinstance(existing.get(field), str) else existing.get(field)
        new_val = enhanced.get(field) or ''
        if not old_val and new_val:
            merged[field] = new_val
            logger.info('补充字段 %s', field)

    existing_tags = parse_tags(existing.get('tags'))
    enhanced_tags = parse_tags(enhanced.get('tags'))

    # 保持原有顺序，追加未出现过的新标签
    merged_tags = list(existing_tags)
    added = [t for t in enhanced_tags if t not in merged_tags]
    merged_tags.extend(added)
    merged['tags'] = merged_tags

    merged['_tags_added'] = len(added)

    return merged


def check_missing_fields(username: str, rel_path: str) -> Dict:
    """检查指定视频缺失的元数据字段（供前端决定是否展示增强按钮）。"""
    from backend.core.base.storage import unified_inventory as ui

    records = ui.query_unified(
        username=username, domain='video',
        filters={'rel_path': rel_path}, limit=1,
    )
    if not records:
        return {'success': False, 'error': '视频不存在'}

    rec = records[0]
    missing = []
    title = (rec.get('title') or '').strip()
    if not title or title == (rec.get('name') or '').strip():
        missing.append('title')
    for field in ('code', 'actors', 'author', 'year', 'description'):
        if not (rec.get(field) or '').strip():
            missing.append(field)
    if not parse_tags(rec.get('tags')):
        missing.append('tags')

    return {
        'success': True,
        'missing_fields': missing,
        'existing': {
            'rel_path': rec.get('rel_path', ''),
            'title': rec.get('title', ''),
            'code': rec.get('code', ''),
            'actors': rec.get('actors', ''),
            'author': rec.get('author', ''),
            'year': rec.get('year', ''),
            'tags': parse_tags(rec.get('tags')),
        },
    }


def enhance_single_video(
    username: str,
    rel_path: str,
    config_manager=None,
    force: bool = False,
) -> Dict:
    """增强单个视频的元数据（保留原有标签，仅补充缺失字段）。

    Args:
        username: 用户名
        rel_path: 统一库存中的 rel_path
        config_manager: 配置管理器（AI 解析需要）
        force: 为 True 时即使元数据完整也重新刮削合并

    Returns:
        {'success': bool, 'merged': dict, 'changes': dict} 或 {'success': False, 'error': str}
    """
    from backend.core.base.storage import unified_inventory as ui
    from backend.core.core.guaxiao.smart_scraper import smart_scrape_video

    records = ui.query_unified(
        username=username, domain='video',
        filters={'rel_path': rel_path}, limit=1,
    )
    if not records:
        return {'success': False, 'error': '视频不存在于统一库存'}

    existing = records[0]

    missing = check_missing_fields(username, rel_path).get('missing_fields', [])
    if not missing and not force:
        return {
            'success': True,
            'merged': existing,
            'changes': {'skipped': True, 'reason': 'complete'},
        }

    # 智能刮削按文件名做纯 AI 解析，无需真实磁盘路径
    meta = smart_scrape_video(rel_path, username, config_manager)
    if not meta.get('scraped'):
        return {
            'success': False,
            'error': f'刮削未获取到元数据 (source={meta.get("source")})',
            'meta': meta,
        }

    merged = merge_meta(existing, meta)

    # 记录变更统计（在写回前基于合并结果计算）
    changes = {
        'skipped': False,
        'title_changed': (merged.get('title') or '') != (existing.get('title') or ''),
        'code_added': bool(merged.get('code')) and not (existing.get('code') or '').strip(),
        'actors_added': bool(merged.get('actors')) and not (existing.get('actors') or '').strip(),
        'author_added': bool(merged.get('author')) and not (existing.get('author') or '').strip(),
        'tags_added': merged.get('_tags_added', 0),
        'source': meta.get('source', ''),
    }

    if merged.get('scraped') or changes['code_added'] or changes['actors_added'] or changes['tags_added']:
        merged['scraped'] = 1

    record = {k: v for k, v in merged.items() if not k.startswith('_')}
    record['rel_path'] = rel_path
    record['domain'] = 'video'

    try:
        ui.batch_upsert_unified(username, 'video', [record])
        logger.info('元数据增强写回成功: %s', rel_path)
    except Exception as e:
        logger.error('元数据增强写回失败 %s: %s', rel_path, e)
        return {'success': False, 'error': f'写回数据库失败: {e}', 'changes': changes}

    merged.pop('_tags_added', None)
    return {'success': True, 'merged': merged, 'changes': changes}


def batch_enhance_videos(
    username: str,
    rel_paths: List[str],
    config_manager=None,
    force: bool = False,
    callback=None,
) -> List[Dict]:
    """批量增强视频元数据。

    Args:
        callback: 进度回调 (current, total, result)
    """
    results = []
    total = len(rel_paths)

    for idx, rel_path in enumerate(rel_paths, start=1):
        result = enhance_single_video(username, rel_path, config_manager, force)
        results.append(result)

        if callback:
            callback(idx, total, result)

        # 命中外部 API 时限速，避免被封
        if result.get('changes', {}).get('source') in ('ai',):
            time.sleep(0.5)

    return results
