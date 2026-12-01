"""外部影视源的用户偏好（按用户，服务端持久化）。

为什么不能是 query 参数：内容分级开关若由前端拼 `?adult=1` 决定，
任何脚本都能绕过 —— 那不是"用户显式开启"，只是一个 UI 提示位。
因此开关落在 `join/user_data/<username>/source_settings.json`（协议规范 §7）。

`UserDataManager` 按**进程单例**复用：它内部为每个用户维护一把写锁，
每次请求新建实例会让这把锁失效（并发写同一用户的 JSON 会互相覆盖）。
"""
from __future__ import annotations

import logging
import threading

from src.base.storage.user_data import UserDataManager

_log = logging.getLogger('source_prefs')

_DEFAULT = {'allow_adult': False}

_lock = threading.Lock()
_udm = None


def _store() -> UserDataManager:
    global _udm
    if _udm is None:
        with _lock:
            if _udm is None:
                _udm = UserDataManager()
    return _udm


def get(username: str) -> dict:
    """读偏好（任何异常都退回默认值，绝不让偏好读取拖垮接口）。"""
    try:
        return _store().get_source_settings(username)
    except Exception as e:
        _log.warning('读取影视源偏好失败 %s: %s', username, e)
        return dict(_DEFAULT)


def save(username: str, patch: dict) -> dict:
    """按白名单合并写入，返回写入后的完整设置。"""
    current = get(username)
    if 'allow_adult' in patch:
        current['allow_adult'] = bool(patch['allow_adult'])
    try:
        _store().save_source_settings(username, current)
    except Exception as e:
        _log.error('保存影视源偏好失败 %s: %s', username, e)
        raise
    return current


def allow_adult(username: str) -> bool:
    return bool(get(username).get('allow_adult'))
