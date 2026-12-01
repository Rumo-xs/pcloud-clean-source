"""AI 校对结果持久化服务。

单一职责：把 AI 校对结果存储到用户数据目录（非 mtxt 文件），支持读写和状态更新。

存储路径：data/join/user_data/{username}/ai_proofread/{filename}.json
存储结构：
{
    "filename": "xxx.mtxt",
    "chapters": {
        "1": {
            "segments": [...],          # AI 返回的段落校对结果
            "summary": {...},            # 汇总统计
            "item_status": {             # 每条纠错项的处理状态
                "paragraph_id": {
                    "original||corrected": "pending|applied|ignored"
                }
            },
            "created_at": 1700000000,
            "updated_at": 1700000000
        }
    }
}
"""
from __future__ import annotations

import os
import json
import time
import logging
import threading

from src.base.paths import JOIN_USER_DATA_DIR

_log = logging.getLogger('mtxt_ai_proofread')

# 文件读写锁：防止并发写覆盖
_store_lock = threading.Lock()


def _get_store_dir(username: str) -> str:
    """获取用户 AI 校对结果存储目录。"""
    return os.path.join(JOIN_USER_DATA_DIR, username, 'ai_proofread')


def _get_store_path(username: str, filename: str) -> str:
    """获取指定 mtxt 文件的 AI 校对结果存储路径。

    filename 可能是 @i/sub/path/file.mtxt 形式，取 basename 作为存储文件名。
    """
    # 取 basename 并清理非法字符
    base = os.path.basename(filename.replace('\\', '/'))
    # 去掉 .mtxt 扩展名，加 .json
    if base.endswith('.mtxt'):
        base = base[:-5]
    return os.path.join(_get_store_dir(username), base + '.json')


def _safe_read_json(path: str) -> dict:
    """安全读取 JSON 文件，失败返回空 dict。"""
    try:
        with open(path, 'r', encoding='utf-8') as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError, OSError):
        return {}


def _safe_write_json(path: str, data: dict) -> bool:
    """安全写入 JSON 文件（原子写入）。"""
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        tmp = path + '.tmp'
        with open(tmp, 'w', encoding='utf-8') as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        os.replace(tmp, path)
        return True
    except Exception as e:
        _log.error('写入 AI 校对结果失败: %s, %s', path, e)
        return False


def save_proofread_result(username: str, filename: str, chapter_id: int,
                          segments: list, summary: dict) -> bool:
    """保存 AI 校对结果到用户数据目录。

    参数：
        username: 用户名
        filename: mtxt 文件名
        chapter_id: 章节 ID
        segments: AI 返回的段落校对结果列表
        summary: 汇总统计
    """
    store_path = _get_store_path(username, filename)
    with _store_lock:
        data = _safe_read_json(store_path)
        if 'chapters' not in data:
            data['chapters'] = {}
        ch_key = str(chapter_id)
        now = time.time()
        # 保留已有的 item_status（用户可能已处理部分项）
        old_chapter = data['chapters'].get(ch_key, {})
        old_status = old_chapter.get('item_status', {}) if isinstance(old_chapter, dict) else {}

        # 初始化新段落的 item_status
        item_status = {}
        for seg in segments:
            if not seg.get('has_error'):
                continue
            pid = str(seg.get('paragraph_id', ''))
            if not pid:
                continue
            item_status[pid] = {}
            for err in (seg.get('errors') or []):
                key = (err.get('original', '') or '') + '||' + (err.get('corrected', '') or '')
                # 保留已有状态，新项默认 pending
                item_status[pid][key] = old_status.get(pid, {}).get(key, 'pending')

        data['chapters'][ch_key] = {
            'segments': segments,
            'summary': summary,
            'item_status': item_status,
            'created_at': old_chapter.get('created_at', now) if isinstance(old_chapter, dict) else now,
            'updated_at': now,
        }
        data['filename'] = filename
        return _safe_write_json(store_path, data)


def load_proofread_result(username: str, filename: str, chapter_id: int = None) -> dict:
    """加载 AI 校对结果。

    参数：
        username: 用户名
        filename: mtxt 文件名
        chapter_id: 章节 ID（None 返回全部章节）

    返回：
        chapter_id=None: {"chapters": {...}, "filename": ...}
        chapter_id=int: {"segments": [...], "summary": {...}, "item_status": {...}}
        无数据返回空 dict。
    """
    store_path = _get_store_path(username, filename)
    data = _safe_read_json(store_path)
    if not data:
        return {}
    if chapter_id is None:
        return data
    return data.get('chapters', {}).get(str(chapter_id), {})


def update_item_status(username: str, filename: str, chapter_id: int,
                       paragraph_id: int, original: str, corrected: str,
                       status: str) -> bool:
    """更新单条纠错项的处理状态。

    参数：
        status: 'applied' | 'ignored' | 'pending'
    """
    store_path = _get_store_path(username, filename)
    with _store_lock:
        data = _safe_read_json(store_path)
        ch_key = str(chapter_id)
        chapter = data.get('chapters', {}).get(ch_key, {})
        if not chapter:
            return False
        item_status = chapter.get('item_status', {})
        pid = str(paragraph_id)
        if pid not in item_status:
            item_status[pid] = {}
        key = (original or '') + '||' + (corrected or '')
        item_status[pid][key] = status
        chapter['item_status'] = item_status
        chapter['updated_at'] = time.time()
        data['chapters'][ch_key] = chapter
        return _safe_write_json(store_path, data)


def clear_chapter_result(username: str, filename: str, chapter_id: int) -> bool:
    """清除指定章节的 AI 校对结果。"""
    store_path = _get_store_path(username, filename)
    with _store_lock:
        data = _safe_read_json(store_path)
        ch_key = str(chapter_id)
        if ch_key in data.get('chapters', {}):
            del data['chapters'][ch_key]
            return _safe_write_json(store_path, data)
        return True


def edit_item_corrected(username: str, filename: str, chapter_id: int,
                        paragraph_id: int, original: str,
                        old_corrected: str, new_corrected: str) -> bool:
    """编辑某条纠错项的 corrected 文本，并同步迁移 item_status 键。

    仅修改持久化存储中的 corrected 字段和 item_status 的键，
    不直接应用到句子。用户编辑后可在弹窗中再次"接受修改"应用。
    """
    store_path = _get_store_path(username, filename)
    with _store_lock:
        data = _safe_read_json(store_path)
        ch_key = str(chapter_id)
        chapter = data.get('chapters', {}).get(ch_key, {})
        if not chapter:
            return False
        segments = chapter.get('segments', []) or []
        pid_str = str(paragraph_id)
        updated = False
        old_key = (original or '') + '||' + (old_corrected or '')
        new_key = (original or '') + '||' + (new_corrected or '')

        # 更新 segments 中匹配项的 corrected
        for seg in segments:
            if str(seg.get('paragraph_id', '')) != pid_str:
                continue
            for err in (seg.get('errors') or []):
                if (err.get('original', '') or '') == (original or '') and \
                   (err.get('corrected', '') or '') == (old_corrected or ''):
                    err['corrected'] = new_corrected
                    updated = True

        # 同步迁移 item_status 键，并重置为 pending（编辑后需重新审核）
        if updated:
            item_status = chapter.get('item_status', {}) or {}
            pid_status = item_status.get(pid_str, {}) or {}
            if old_key in pid_status:
                # 编辑后状态重置为 pending，让用户重新决定
                del pid_status[old_key]
            pid_status[new_key] = 'pending'
            item_status[pid_str] = pid_status
            chapter['item_status'] = item_status
            chapter['updated_at'] = time.time()
            data['chapters'][ch_key] = chapter
            return _safe_write_json(store_path, data)
        return updated
