"""源的可见性判定与描述 —— UI 由能力驱动的落点。

协议规范 §10：最终能力 = `manifest.capabilities ∩ initialize.capabilities ∩ 宿主白名单`。
本模块不自己算这个交集（那是 `source_host.protocol.intersect_capabilities` 的唯一职责），
只负责：**哪些源对这一位用户可见**、**怎么把它描述给前端**。

内容分级（规范 §7）：`content_class: adult` 的源默认不加载 —— 注意这里是
"不加载"而非"加载后隐藏"：被拦下的源**不会**出现在 `sources` 里，
只在 `gated` 里留一条带原因的记录，好让设置页能提示"有 N 个源待开启"。
"""
from __future__ import annotations

import logging

from src.core.source_host import manifest as M
from src.core.source_host import pool
from src.core.source_host import protocol as P

from backend.api.source.services import prefs

_log = logging.getLogger('source_catalog')


class SourceNotFound(ValueError):
    """插件 id 不存在或未声明协议 v1。"""


class SourceGated(PermissionError):
    """源存在但被内容分级拦下（需用户在设置页显式开启）。"""


def list_for(username: str) -> tuple[list, list]:
    """返回 `(可见源, 被分级拦下的源)`；两者都是 manifest 列表。

    顺序：兼容且可用的源在前（前端默认选中 `sources[0]`）。
    """
    allow = prefs.allow_adult(username)
    visible, gated = [], []
    for mf in M.discover():
        if mf.is_adult and not allow:
            gated.append(mf)
            continue
        visible.append(mf)
    visible.sort(key=lambda m: (not m.compatible, m.plugin_id))
    return visible, gated


def describe(mf, runtime: dict | None = None) -> dict:
    """把一个源描述给前端（静态 manifest + 可选运行时状态 + 有效能力）。"""
    session = pool.peek(mf.plugin_id)
    caps = (session.capabilities() if session
            else P.intersect_capabilities(mf.capabilities, P.HOST_GRANTED))
    data = mf.to_dict()
    data['capabilities'] = caps
    data['available'] = bool(mf.compatible)
    data['runtime'] = runtime if runtime is not None else (session.status() if session else {
        'running': False, 'idle_seconds': 0.0, 'server_info': {}, 'quota_hint': {},
        'cooldown': 0.0, 'last_error': '',
    })
    return data


def describe_gated(mf) -> dict:
    """被分级拦下的源：只给足以让设置页提示的最少信息。"""
    return {
        'id': mf.plugin_id,
        'name': mf.name or mf.plugin_id,
        'content_class': mf.content_class,
        'reason': 'adult',
        'hint': '该源标记为成人内容，需在设置中显式开启后才会加载',
    }


def require(username: str, plugin_id: str):
    """按 id 取一个**该用户可见**的源；不存在 → SourceNotFound，被拦截 → SourceGated。"""
    pid = (plugin_id or '').strip()
    if not pid:
        raise SourceNotFound('缺少 plugin_id')
    mf = M.get(pid)
    if mf is None or not mf.compatible:
        raise SourceNotFound('未找到可用的影视源: %s' % pid)
    if mf.is_adult and not prefs.allow_adult(username):
        raise SourceGated('源 %s 为成人内容，需在设置中显式开启' % pid)
    return mf


def warm(candidates: list, limit: int = 1) -> list:
    """后台预热前 N 个可用源，把"目录加载"从用户点击那一刻提前。

    为什么必须提前：插件被要求在 `initialize` 里不触网（否则宿主判超时），
    真正的目录加载落在第一次 browse/search —— 实测那一下要 8~37s（冷缓存），
    用户点进"外部影视源"会看到长时间空白。预热是**异步**的，不影响本接口耗时。
    """
    warmed = []
    for mf in candidates:
        if len(warmed) >= limit:
            break
        if not mf.compatible:
            continue
        try:
            if pool.get_session(mf).warmup():
                warmed.append(mf.plugin_id)
        except Exception as e:
            _log.info('预热 %s 失败（忽略）: %s', mf.plugin_id, e)
    return warmed
