"""外部书签：识别并导入视频**同级目录**里的 `<视频名>_bookmarks.json`。

## 用途
允许外部工具/脚本在视频文件所在目录投放一份书签 JSON，系统在播放时
（GET /api/video/bookmarks）惰性扫描并导入，来源标记 `source='external'`。
格式规范见 `docs/外部书签格式.md`。

## 合并语义（"外部权威、手工优先"）
- 外部新增          → 导入，标记 source='external'
- 外部已存在(同 time+title) → 保留内部既有条目，不重复插入
- 外部已删除且原本是 external → 从内部同步移除
- source != 'external'（用户手动创建 / .join 导入）→ **永不触碰**

## FR-8
本模块不 import flask；JSON 读写与索引同步全部委托 `services.bookmarks`。
"""
import os
import re
import json
import time

from backend.api.video.services import bookmarks as bm

# 外部文件定位：与视频同目录、同基名（去扩展名）+ _bookmarks.json
EXTERNAL_SUFFIX = '_bookmarks.json'

# 常见外部字段别名 → 内部字段（宽松兼容，降低外部接入成本）
_ALIAS_TIME = ('time', 'start', 'startTime', 'start_time', 't', 'from', 'begin')
_ALIAS_END = ('end', 'endTime', 'end_time', 'to', 'stop')
_ALIAS_TITLE = ('title', 'name', 'label', 'text', 'chapter', 'comment')
_ALIAS_ID = ('id', 'uid', 'uuid')

# 导入节流：同一视频 N 秒内只扫一次磁盘（避免播放器反复拉取时重复 IO）
TTL_SEC = 60

_seen = {}          # {username: {video_path: last_scan_ts}}
_lock = None


def _get_lock():
    global _lock
    if _lock is None:
        import threading
        _lock = threading.Lock()
    return _lock


def external_path(video_dir, video_path):
    """外部书签 JSON 的预期路径；无法定位时返回 None。"""
    stem = os.path.splitext(os.path.basename(video_path or ''))[0]
    if not stem or not video_dir:
        return None
    return os.path.join(video_dir, stem + EXTERNAL_SUFFIX)


def _pick(d, keys):
    for k in keys:
        if k in d and d[k] is not None and d[k] != '':
            return d[k]
    return None


def to_seconds(value):
    """把时间字段归一为**秒**（float）。

    支持：数字（秒，> 100000 视为毫秒）、`HH:MM:SS.mmm`、`MM:SS`、数字字符串。
    无法解析返回 None。
    """
    if value is None:
        return None
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        v = float(value)
        return v / 1000.0 if v > 100000 else v
    s = str(value).strip()
    if not s:
        return None
    m = re.match(r'^(\d+):(\d{1,2}):(\d{1,2})(?:[.,](\d+))?$', s)
    if m:
        h, mi, sec, ms = m.groups()
        return int(h) * 3600 + int(mi) * 60 + int(sec) + float('0.' + (ms or '0').ljust(3, '0')[:3])
    m = re.match(r'^(\d+):(\d{1,2})(?:[.,](\d+))?$', s)
    if m:
        mi, sec, ms = m.groups()
        return int(mi) * 60 + int(sec) + float('0.' + (ms or '0').ljust(3, '0')[:3])
    try:
        v = float(s)
        return v / 1000.0 if v > 100000 else v
    except ValueError:
        return None


def parse_doc(doc):
    """把外部书签 JSON 解析为归一后的列表 [{id,time,end,title}]（宽进严出）。

    接受顶层形态：
      1) {"bookmarks": [...]}（推荐，与系统内部一致；也认 chapters/items/marks）
      2) [...]（裸数组）
    单条支持 `"MM:SS 标题"` 字符串简写。
    非法条目静默跳过。
    """
    if isinstance(doc, dict):
        raw = None
        for k in ('bookmarks', 'chapters', 'items', 'marks'):
            if isinstance(doc.get(k), list):
                raw = doc[k]
                break
        if raw is None:
            raw = []
    elif isinstance(doc, list):
        raw = doc
    else:
        return []

    out = []
    for it in raw:
        if isinstance(it, str):
            m = re.match(r'^\s*([0-9:.]+)\s+(.+?)\s*$', it)
            if m:
                sec = to_seconds(m.group(1))
                if sec is not None and sec >= 0:
                    out.append({'id': None, 'time': sec, 'end': None, 'title': m.group(2)})
            continue
        if not isinstance(it, dict):
            continue
        t = to_seconds(_pick(it, _ALIAS_TIME))
        if t is None or t < 0:
            continue
        end = to_seconds(_pick(it, _ALIAS_END))
        if end is not None and end <= t:
            end = None
        out.append({
            'id': _pick(it, _ALIAS_ID),
            'time': t,
            'end': end,
            'title': str(_pick(it, _ALIAS_TITLE) or '').strip(),
        })
    return out


def load(video_dir, video_path):
    """读取外部书签文件；返回 (items, path)。不存在/不可解析返回 ([], path)。"""
    path = external_path(video_dir, video_path)
    if not path or not os.path.isfile(path):
        return [], path
    try:
        with open(path, 'r', encoding='utf-8', errors='replace') as f:
            doc = json.load(f)
    except Exception:
        return [], path
    return parse_doc(doc), path


def _dedup_key(t, title):
    try:
        return (round(float(t or 0), 3), str(title or '').strip())
    except (TypeError, ValueError):
        return None


def sync(username, video_path, video_dir, force=False):
    """扫描外部书签并幂等并入内部书签（JSON + 索引）。

    返回 {'scanned','added','removed','total','path'}；异常一律吞掉并返回
    scanned=False，保证绝不影响书签读取主流程。
    """
    result = {'scanned': False, 'added': 0, 'removed': 0, 'total': 0, 'path': None}
    if not video_path or not video_dir:
        return result

    now = time.time()
    with _get_lock():
        per_user = _seen.setdefault(username, {})
        if not force and (now - per_user.get(video_path, 0)) < TTL_SEC:
            return result
        per_user[video_path] = now

    try:
        items, path = load(video_dir, video_path)
        result['path'] = path
        doc = bm.load_doc(username, video_path)
        existing = doc.get('bookmarks') or []

        if not items:
            # 外部文件缺失/为空 → 移除此前由外部导入的条目（用户自建保留）
            kept = [it for it in existing
                    if (it.get('source') or bm.SOURCE_MANUAL) != bm.SOURCE_EXTERNAL]
            removed = len(existing) - len(kept)
            if removed:
                doc['bookmarks'] = kept
                bm._save_doc(username, video_path, doc)
            result.update(scanned=True, removed=removed, total=len(kept))
            return result

        exist_keys = {_dedup_key(it.get('time'), it.get('title')) for it in existing}
        ext_keys = set()
        merged = list(existing)
        added = 0
        for it in items:
            k = _dedup_key(it['time'], it['title'])
            if k is None:
                continue
            ext_keys.add(k)
            if k in exist_keys:
                continue          # 已有（可能是用户改过的）→ 保留既有，不重复插
            merged.append(bm._norm_item(it['time'], it['title'], it.get('end'),
                                        item_id=it.get('id'), source=bm.SOURCE_EXTERNAL))
            exist_keys.add(k)
            added += 1

        # 外部已删除的旧导入项同步移除
        kept = []
        removed = 0
        for it in merged:
            if (it.get('source') or bm.SOURCE_MANUAL) == bm.SOURCE_EXTERNAL:
                if _dedup_key(it.get('time'), it.get('title')) not in ext_keys:
                    removed += 1
                    continue
            kept.append(it)

        if added or removed:
            doc['bookmarks'] = kept
            bm._save_doc(username, video_path, doc)
        result.update(scanned=True, added=added, removed=removed,
                      total=len(kept) if (added or removed) else len(merged))
        return result
    except Exception:
        return result


def resolve_dir(user, video_path):
    """按用户 allowed 根解析视频所在绝对目录；失败返回 None。"""
    try:
        from backend.api.video.services.scanner import _find_actual_file
        real = _find_actual_file(user, video_path)
        if real and os.path.isfile(real):
            return os.path.dirname(real)
    except Exception:
        pass
    return None
