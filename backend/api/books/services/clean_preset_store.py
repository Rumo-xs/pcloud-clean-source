"""书籍文件名清洗规则预设的持久化（每用户多套命名预设 + 一个当前生效）。

单一职责：只负责 JSON 读写与 CRUD，不含清洗算法、不含 Flask、不含 sqlite3。
存储位置：join/user_data/{username}/Bookmetadata/clean_presets.json
"""
import os
import json
import time
import uuid
import logging
import threading

from backend.api.books.services.meta_service import _get_user_metadata_dir
from backend.api.books.services.name_cleaner import DEFAULT_RULE, normalize_rule

logger = logging.getLogger('book_meta')

PRESET_FILENAME = 'clean_presets.json'
MAX_PRESETS = 30

_store_lock = threading.RLock()

# 规则中允许持久化的字段（防止前端塞入脏字段）
_RULE_KEYS = tuple(DEFAULT_RULE.keys())


def _get_preset_path(username):
    return os.path.join(_get_user_metadata_dir(username), PRESET_FILENAME)


def _new_id():
    return uuid.uuid4().hex[:12]


def _build_default_preset():
    preset = {k: DEFAULT_RULE[k] for k in _RULE_KEYS}
    preset = normalize_rule(preset)
    preset['id'] = _new_id()
    preset['name'] = '默认规则'
    preset['updated_at'] = time.time()
    return preset


def _sanitize_preset(raw):
    """规整单个预设：保留 id/name/updated_at + 规则字段。"""
    normalized = normalize_rule(raw if isinstance(raw, dict) else {})
    preset = {k: normalized[k] for k in _RULE_KEYS}
    preset['id'] = str((raw or {}).get('id') or '').strip() or _new_id()
    preset['updated_at'] = (raw or {}).get('updated_at') or time.time()
    return preset


def _read_raw(username):
    path = _get_preset_path(username)
    if not os.path.isfile(path):
        return None
    try:
        with open(path, 'r', encoding='utf-8') as f:
            data = json.load(f)
        return data if isinstance(data, dict) else None
    except Exception as e:
        logger.warning('读取清洗预设失败 %s: %s', path, e)
        return None


def _write_raw(username, data):
    path = _get_preset_path(username)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


def load_store(username):
    """读取完整存储；文件缺失或损坏时自动落地一份默认预设。"""
    with _store_lock:
        raw = _read_raw(username)
        presets = []
        if raw:
            for item in (raw.get('presets') or []):
                presets.append(_sanitize_preset(item))
        if not presets:
            presets = [_build_default_preset()]
        active_id = str((raw or {}).get('active_id') or '').strip()
        if active_id not in [p['id'] for p in presets]:
            active_id = presets[0]['id']
        store = {'active_id': active_id, 'presets': presets}
        if raw is None:
            try:
                _write_raw(username, store)
            except Exception as e:
                logger.warning('初始化清洗预设失败: %s', e)
        return store


def get_active_rule(username, preset_id=''):
    """返回指定（或当前生效）预设的规则 dict；找不到时回退到生效预设。"""
    store = load_store(username)
    target = str(preset_id or '').strip() or store['active_id']
    for preset in store['presets']:
        if preset['id'] == target:
            return preset
    return store['presets'][0]


def create_preset(username, name='', base_rule=None):
    with _store_lock:
        store = load_store(username)
        if len(store['presets']) >= MAX_PRESETS:
            return None, f'预设数量已达上限（{MAX_PRESETS}）'
        preset = _sanitize_preset(base_rule or {})
        preset['id'] = _new_id()
        preset['name'] = str(name or '').strip() or f"新规则 {len(store['presets']) + 1}"
        preset['updated_at'] = time.time()
        store['presets'].append(preset)
        _write_raw(username, store)
        return preset, ''


def update_preset(username, preset_id, patch):
    with _store_lock:
        store = load_store(username)
        for idx, preset in enumerate(store['presets']):
            if preset['id'] != preset_id:
                continue
            merged = dict(preset)
            for key in _RULE_KEYS:
                if key in (patch or {}):
                    merged[key] = patch[key]
            updated = _sanitize_preset(merged)
            updated['id'] = preset_id
            updated['updated_at'] = time.time()
            store['presets'][idx] = updated
            _write_raw(username, store)
            return updated, ''
        return None, '预设不存在'


def delete_preset(username, preset_id):
    with _store_lock:
        store = load_store(username)
        if len(store['presets']) <= 1:
            return False, '至少保留一套预设'
        remain = [p for p in store['presets'] if p['id'] != preset_id]
        if len(remain) == len(store['presets']):
            return False, '预设不存在'
        store['presets'] = remain
        if store['active_id'] == preset_id:
            store['active_id'] = remain[0]['id']
        _write_raw(username, store)
        return True, ''


def set_active(username, preset_id):
    with _store_lock:
        store = load_store(username)
        if preset_id not in [p['id'] for p in store['presets']]:
            return False, '预设不存在'
        store['active_id'] = preset_id
        _write_raw(username, store)
        return True, ''
