"""智能刮削服务：纯 AI 解析（文件名 → 影片元数据）。

设计约束：
- 只使用 LLM 既有知识解析文件名；不联网抓取、不做哈希匹配、不读取视频文件
- 仅发送"清理后的文件名文本"，绝不发送路径/格式/大小/时长等物理元数据
- 请求开启 JSON Output（response_format=json_object），按批合并以复用稳定 system prompt
- 内存 LRU 结果缓存 + 规格词归一（1080p/4K 等），提升缓存命中率、节省 token
- 用户预设提示词仅在请求时只读复用（translate_prompts / translate_default_prompt_by_category），不修改任何配置
"""
import hashlib
import json
import logging
import os
import re
import threading
from collections import OrderedDict
from typing import Dict, List, Optional

from backend.core.core.file.name_clean import clean_video_name

logger = logging.getLogger('smart_scraper')

BATCH_SIZE = 8
_CACHE_MAX = 2000

# 视频物理规格词（分辨率/编码/来源/音频/容器），发送 AI 前剔除
_PHYSICAL_RE = re.compile(
    r'(?i)\b(?:2160p|1440p|1080p|720p|480p|4k|8k|fhd|uhd|hd|sd|'
    r'x264|x265|h\.?264|h\.?265|hevc|avc|10bit|8bit|hdr10\+?|hdr|sdr|'
    r'web-?dl|web-?rip|blu-?ray|bdrip|brrip|hdtv|dvdrip|hdrip|'
    r'aac|ac3|eac3|dts(?:-hd)?|flac|mp3|'
    r'mp4|mkv|avi|wmv|mov|m4v|rmvb)\b'
)

# 内存 LRU 结果缓存（key = 规范化文件名的 md5），仅进程内有效
_cache: 'OrderedDict[str, dict]' = OrderedDict()
_cache_lock = threading.Lock()

# 请求时读取的预设提示词分类（只读）
_PRESET_CATEGORIES = (
    ('scrape_title', '标题'),
    ('scrape_description', '简介'),
    ('scrape_tags', '标签'),
)

_SYSTEM_PROMPT = """你是影视/影片元数据解析专家。请解析我给出的视频文件名，结合你的知识推断影片元数据，并以 JSON 返回。

## 解析规则
1. 只依据文件名中的文字和你已掌握的知识推断；不确定的字段留空（空字符串或空数组），禁止编造
2. code：影片媒体编号，形如 ABC-123；文件名中没有则留空
3. title：简体中文标题；原标题为中文则保持，否则给出通用中文译名
4. actors：主演姓名数组（保留通用写法），最多 6 个
5. studio：制作厂商/片商/发行方；无法确定留空
6. year：4 位年份；无法确定留空
7. tags：3-8 个简体中文标签，概括题材与特征
8. description：1-2 句简体中文简介，客观概述内容

## 输出格式（只输出 JSON，不要任何其他文字）
{"items":[{"i":1,"code":"","title":"","actors":[],"studio":"","year":"","tags":[],"description":""}]}
items 的数量与顺序必须与输入编号一致，i 为对应编号。"""


def extract_code_from_filename(filename: str) -> Optional[str]:
    [REDACTED: 不适内容已移除]

    支持格式：
    - ABC-123, ABC_123, ABC123
    [REDACTED: 不适内容已移除]
    """
    name = os.path.splitext(filename)[0]
    name = name.replace('_', '-').replace('.', '-')

    patterns = [
        r'[A-Z]{2,5}-\d{3,5}',      # ABC-123
        r'[A-Z]{2,5}\d{3,5}',        # ABC123
        r'\d{4}-\d{3,5}',            # 1234-567
    ]

    for pattern in patterns:
        match = re.search(pattern, name.upper())
        if match:
            code = match.group(0)
            if '-' not in code and len(code) > 4:
                alpha = re.match(r'^([A-Z]+)', code)
                numeric = re.search(r'(\d+)$', code)
                if alpha and numeric:
                    code = f'{alpha.group(1)}-{numeric.group(1)}'
            return code

    return None


# ========== 文件名规范化与缓存 ==========

def _clean_for_ai(filename) -> str:
    """规范化文件名：去扩展名/域名前缀 → 去物理规格词 → 折叠分隔符。仅此文本会发送给 AI。"""
    name = clean_video_name(os.path.basename(filename or ''))
    if not name:
        return ''
    name = _PHYSICAL_RE.sub(' ', name)
    return re.sub(r'\s+', ' ', name).strip(' -_.[]()（）')


def _cache_key(clean_name: str) -> str:
    return hashlib.md5(clean_name.lower().encode('utf-8')).hexdigest()


def _cache_get(key: str) -> Optional[dict]:
    with _cache_lock:
        if key in _cache:
            _cache.move_to_end(key)
            return _cache[key]
    return None


def _cache_put(key: str, value: dict):
    with _cache_lock:
        _cache[key] = value
        _cache.move_to_end(key)
        while len(_cache) > _CACHE_MAX:
            _cache.popitem(last=False)


# ========== 提示词构建（固定契约 + 预设只读复用） ==========

def _read_preset_content(prompts: dict, name: str) -> str:
    raw = prompts.get(name) if name else None
    if isinstance(raw, str):
        return raw.strip()
    if isinstance(raw, dict):
        return (raw.get('content') or '').strip()
    return ''


def _build_preset_hints(translator) -> str:
    """请求时只读读取用户预设提示词，拼为附加要求（不修改任何配置）。"""
    cfg_mgr = getattr(translator, 'cfg_mgr', None)
    if not cfg_mgr:
        return ''
    cfg = cfg_mgr.get_server_config()
    prompts = cfg.get('translate_prompts', {}) or {}
    by_cat = cfg.get('translate_default_prompt_by_category', {}) or {}
    hints = []
    for cat, label in _PRESET_CATEGORIES:
        content = _read_preset_content(prompts, by_cat.get(cat, ''))
        if content:
            hints.append(f'【{label}偏好】{content}')
    return '\n'.join(hints)


def _build_system_prompt(translator) -> str:
    """构建稳定 system prompt：固定契约 + 预设要求（批次间逐字一致，命中厂商前缀缓存）。"""
    hints = _build_preset_hints(translator)
    if not hints:
        return _SYSTEM_PROMPT
    return _SYSTEM_PROMPT + '\n\n## 用户预设要求（请优先遵守）\n' + hints


def _build_user_msg(names: List[str]) -> str:
    lines = [f'{i}. {n}' for i, n in enumerate(names, 1)]
    return '请解析以下 %d 个视频文件名，只输出 JSON：\n%s' % (len(names), '\n'.join(lines))


# ========== 返回解析 ==========

def _norm_str(item: dict, key: str) -> str:
    val = item.get(key, '')
    if isinstance(val, (str, int, float)):
        return str(val).strip()
    return ''


def _norm_list(item: dict, key: str, limit: int) -> List[str]:
    val = item.get(key) or []
    if isinstance(val, str):
        val = [t.strip() for t in re.split(r'[,，;；]', val) if t.strip()]
    if not isinstance(val, list):
        return []
    res = [str(t).strip() for t in val if str(t).strip()]
    return res[:limit]


def _normalize_meta(item: dict) -> dict:
    return {
        'code': _norm_str(item, 'code'),
        'title': _norm_str(item, 'title'),
        'actors': _norm_list(item, 'actors', 6),
        'studio': _norm_str(item, 'studio'),
        'year': _norm_str(item, 'year'),
        'tags': _norm_list(item, 'tags', 8),
        'description': _norm_str(item, 'description'),
    }


def _parse_items(data, count: int) -> List[Optional[dict]]:
    """从 AI 返回中按编号 i 对齐出 count 条元数据（编号缺失时按数组顺序兜底）。"""
    out: List[Optional[dict]] = [None] * count
    items = data.get('items') if isinstance(data, dict) else None
    if not isinstance(items, list):
        return out
    for pos, item in enumerate(items):
        if not isinstance(item, dict):
            continue
        try:
            idx = int(item.get('i', 0)) - 1
        except (TypeError, ValueError):
            idx = -1
        if not (0 <= idx < count) or out[idx] is not None:
            idx = pos if 0 <= pos < count and out[pos] is None else -1
        if idx < 0:
            continue
        out[idx] = _normalize_meta(item)
    return out


# ========== 主入口 ==========

_SPLIT_MAX_DEPTH = 3


def _resolve_chunk(pendings, system_prompt, translator, out, depth=0):
    """解析一组 pending（按 key 去重 → 单次 AI 请求）；失败自动二分重试。

    out[key] = ('ok', meta) / ('failed', None) / ('error', None)
      - failed：AI 应答正常但该条目缺失（重试到单条仍缺）
      - error ：AI 请求/解析异常（超时、被拒、输出截断且无法抢救）
    """
    unique, seen = [], set()
    for p in pendings:
        if p['key'] in seen:
            continue
        seen.add(p['key'])
        unique.append(p)
    if not unique:
        return

    names = [p['clean'] for p in unique]
    req_error = False
    try:
        data = translator.chat_json(system_prompt, _build_user_msg(names))
        metas = _parse_items(data, len(names))
        logger.info('智能刮削 AI 批次：请求 %d 个文件名，解析出 %d 条',
                    len(names), sum(1 for m in metas if m))
    except Exception as e:
        logger.error('智能刮削 AI 请求失败（%d 个文件名）: %s', len(names), e)
        metas = [None] * len(names)
        req_error = True

    missing = []
    for p, meta in zip(unique, metas):
        if meta:
            _cache_put(p['key'], meta)
            out[p['key']] = ('ok', meta)
        else:
            missing.append(p)

    if not missing:
        return
    if depth >= _SPLIT_MAX_DEPTH or len(unique) == 1:
        for p in missing:
            out[p['key']] = ('error' if req_error else 'failed', None)
        return
    mid = (len(missing) + 1) // 2
    logger.info('智能刮削：%d 个未解析，二分重试', len(missing))
    _resolve_chunk(missing[:mid], system_prompt, translator, out, depth + 1)
    _resolve_chunk(missing[mid:], system_prompt, translator, out, depth + 1)


def smart_scrape_items(items: List[dict], translator, batch_size: int = BATCH_SIZE) -> List[dict]:
    """批量 AI 智能解析文件名。

    Args:
        items: [{'id': 视频ID, 'name': 视频文件名}]
        translator: AITranslator 实例（需具备 chat_json；cfg_mgr 可选）

    Returns:
        [{'id','name','ok','source','meta'}]，顺序与输入一致；
        source: ai / ai_cache / failed / error，解析失败时 meta 为 None
    """
    results: Dict[object, dict] = {}
    pending: List[dict] = []

    for it in items:
        vid_id = it.get('id')
        vid_name = it.get('name') or ''
        clean = _clean_for_ai(vid_name)
        if not clean:
            results[vid_id] = {'id': vid_id, 'name': vid_name, 'ok': False, 'source': 'failed', 'meta': None}
            continue
        key = _cache_key(clean)
        cached = _cache_get(key)
        if cached is not None:
            results[vid_id] = {'id': vid_id, 'name': vid_name, 'ok': True, 'source': 'ai_cache', 'meta': cached}
        else:
            pending.append({'id': vid_id, 'name': vid_name, 'clean': clean, 'key': key})

    if pending:
        system_prompt = _build_system_prompt(translator)
        out: Dict[str, tuple] = {}
        for start in range(0, len(pending), batch_size):
            _resolve_chunk(pending[start:start + batch_size], system_prompt, translator, out)

        for p in pending:
            status, meta = out.get(p['key'], ('failed', None))
            results[p['id']] = {
                'id': p['id'], 'name': p['name'],
                'ok': status == 'ok',
                'source': {'ok': 'ai', 'failed': 'failed', 'error': 'error'}[status],
                'meta': meta,
            }

    return [results[it.get('id')] for it in items]


# ========== 兼容包装（旧调用方：meta_enhancer / store shim / 旧路由） ==========

def _meta_to_legacy(meta: Optional[dict], source: str = 'ai') -> dict:
    """把 AI 元数据转换为旧版 smart_scrape_video 的返回结构。"""
    if not meta:
        return {'scraped': False, 'manual': True, 'source': 'failed'}
    return {
        'scraped': True,
        'manual': False,
        'source': source,
        'title': meta.get('title', ''),
        'code': meta.get('code', ''),
        'actors': ', '.join(meta.get('actors') or []),
        'author': meta.get('studio', ''),
        'year': meta.get('year', ''),
        'tags': json.dumps(meta.get('tags') or [], ensure_ascii=False),
        'description': meta.get('description', ''),
    }


def smart_scrape_video(video_path: str, username: str, config_manager=None) -> dict:
    """单条智能刮削（兼容旧调用方）：仅取文件名做 AI 解析，路径本身不会发送给 AI。"""
    from src.core.engine.ai_translator import AITranslator

    filename = os.path.basename(video_path or '')
    translator = AITranslator(config_manager=config_manager)
    res = smart_scrape_items([{'id': filename, 'name': filename}], translator)
    meta = res[0]['meta'] if res else None
    out = _meta_to_legacy(meta, source=res[0]['source'] if res else 'failed')
    out['filename'] = filename
    if not out['scraped']:
        out['title'] = clean_video_name(filename)
    logger.info('智能刮削单条 %s: source=%s', filename, out['source'])
    return out


def batch_smart_scrape(video_paths: List[str], username: str, config_manager=None,
                       callback=None) -> List[dict]:
    """批量智能刮削（兼容旧调用方）：文件名批量送 AI 解析。"""
    from src.core.engine.ai_translator import AITranslator

    items = [{'id': p, 'name': os.path.basename(p or '')} for p in video_paths]
    translator = AITranslator(config_manager=config_manager)
    res = smart_scrape_items(items, translator)
    out = []
    total = len(res)
    for idx, r in enumerate(res, start=1):
        legacy = _meta_to_legacy(r['meta'], source=r['source'])
        legacy['filename'] = r['name']
        if not legacy['scraped']:
            legacy['title'] = clean_video_name(r['name'])
        out.append(legacy)
        if callback:
            callback(idx, total, legacy)
    return out
