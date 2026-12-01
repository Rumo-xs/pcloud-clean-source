"""影视源会话池：按 plugin_id 共享常驻子进程 + 空闲回收。

为什么必须有池：协议规定「每插件单进程实例」（登录态/Cookie/JWT 都活在进程里），
若每次请求都 spawn 一次，既丢会话又慢（影视源插件冷启动要重读 catalog）。
因此会话按 plugin_id 复用，并用 **exec 文件 mtime** 判插件是否被覆盖升级
（升级即重建，与 `plugins/vivo_runtime` 的 `(exe, mtime)` 共享纪律同源）。

回收策略是**惰性**的：没有后台调度器，回收发生在每次取会话与 `/installed` 探测时 ——
不额外起线程，也不会让常驻进程无限堆积（会话只在被用过之后才存在）。
"""
from __future__ import annotations

import atexit
import logging
import os
import threading

from src.core.source_host import protocol as P
from src.core.source_host.manifest import SourceManifest
from src.core.source_host.session import SourceSession

_log = logging.getLogger('source_host.pool')

_lock = threading.RLock()
_slots: dict[str, tuple] = {}          # plugin_id -> (SourceSession, exec_mtime)


def _mtime(path: str) -> float:
    try:
        return os.path.getmtime(path) if path and os.path.isfile(path) else 0.0
    except OSError:
        return 0.0


def get_session(mf: SourceManifest) -> SourceSession:
    """取（或建立）某源的会话；插件文件被覆盖升级时自动重建。"""
    if mf is None:
        raise ValueError('mf required')
    stamp = _mtime(mf.exec_path)
    with _lock:
        slot = _slots.get(mf.plugin_id)
        if slot is not None:
            session, old_stamp = slot
            if old_stamp == stamp:
                return session
            _log.info('source[%s] 插件文件已变化，重建会话', mf.plugin_id)
            _close(session)
        session = SourceSession(mf)
        _slots[mf.plugin_id] = (session, stamp)
        return session


def peek(plugin_id: str) -> SourceSession | None:
    """只取已存在的会话（不创建）—— 用于探测链路，绝不 spawn。"""
    with _lock:
        slot = _slots.get(plugin_id)
    return slot[0] if slot else None


def _close(session: SourceSession):
    try:
        session.close(graceful=True)
    except Exception as e:
        _log.debug('关闭会话异常: %s', e)


def reap_idle(idle_timeout: float = P.IDLE_TIMEOUT) -> list[str]:
    """回收空闲超时的会话（未被调用过/正在跑的会话不动）。"""
    reaped: list[str] = []
    with _lock:
        for pid, (session, _) in list(_slots.items()):
            if not session.started:
                continue
            if session.idle_seconds < idle_timeout:
                continue
            _slots.pop(pid, None)
            _close(session)
            reaped.append(pid)
    if reaped:
        _log.info('回收空闲影视源会话: %s', reaped)
    return reaped


def snapshot() -> dict:
    """所有活跃会话的状态（给 /api/source/installed?probe=1 用）。"""
    with _lock:
        return {pid: s.status() for pid, (s, _) in _slots.items()}


def close_all():
    """关闭全部会话（进程退出兜底，避免留下僵尸插件子进程）。"""
    with _lock:
        items = list(_slots.items())
        _slots.clear()
    for pid, (session, _) in items:
        _log.debug('关闭会话 %s', pid)
        _close(session)


atexit.register(close_all)
