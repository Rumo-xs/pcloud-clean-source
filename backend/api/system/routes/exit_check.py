# -*- coding: utf-8 -*-
"""退出前检查：有没有正在跑的后台任务（转码 / 字幕 / 识别 / 刮削）。

为什么要这个接口：PC 窗口点 × 直接退出会把正在跑的转码、字幕任务一起掐断，
用户下次打开只能看到一堆"失败"的任务。Electron 在 `close` 事件里先问这里，
有任务就弹确认框，用户确认才真退出。

设计约束：
- **绝不为统计触发懒加载**：SubtitleManager 首次构造要 import torch（15s），
  这里只读 `app.config` 里已经存在的实例，没加载就算 0。
- **绝不因为统计失败而拦截退出**：任何异常都吞掉，返回空列表。
- 响应结构固定为 `{success, busy, total, items:[{kind,label,running,pending}]}`，
  前端只展示，不参与判断（判断用 `busy`）。
"""
from __future__ import annotations

import logging

from flask import Blueprint, current_app, jsonify

from src.control.security.decorators import require_login

bp = Blueprint('system', __name__)
bp_url_prefix = '/api/system'

_log = logging.getLogger('api_system')

# 视作"还在跑"的转码状态（不同版本里字段值可能叫 queued/waiting）
_ACTIVE = ('running', 'pending', 'queued', 'waiting', 'processing')


def _transcode_item(app):
    mgr = app.config.get('TRANSCODE_MANAGER')
    if not mgr:
        return None
    try:
        jobs = mgr.get_job_list(status_filter='', limit=500) or []
    except Exception as e:
        _log.debug('读取转码任务失败（忽略）: %s', e)
        return None
    running = pending = 0
    for job in jobs:
        status = str((job or {}).get('status') or '').lower()
        if status == 'running':
            running += 1
        elif status in _ACTIVE:
            pending += 1
    if not running and not pending:
        return None
    return {'kind': 'transcode', 'label': '视频转码', 'running': running, 'pending': pending}


def _subtitle_item(app):
    mgr = app.config.get('SUBTITLE_MANAGER')      # 只读已加载实例，不触发懒加载
    if mgr is None:
        return None
    running = pending = 0
    # 队列对象的属性名各版本不一，逐个试；都没有就当作空闲
    for attr in ('task_queue', 'queue', 'tasks', 'jobs'):
        obj = getattr(mgr, attr, None)
        if obj is None:
            continue
        try:
            if hasattr(obj, 'qsize'):
                pending += int(obj.qsize())
            seq = list(obj) if not isinstance(obj, dict) else list(obj.values())
            for it in seq:
                status = str((it or {}).get('status') if isinstance(it, dict) else '').lower()
                if status == 'running':
                    running += 1
                elif status in _ACTIVE:
                    pending += 1
        except Exception:
            continue
        break
    if not running and not pending:
        return None
    return {'kind': 'subtitle', 'label': '字幕任务', 'running': running, 'pending': pending}


def _mtxt_item(app):
    """有声小说加工坊：任务表在 MTXT 服务里，字段不稳定，用最保守的方式数 running。"""
    svc = app.config.get('MTXT_SERVICE') or app.config.get('MTXT_TASK_SERVICE')
    if svc is None:
        return None
    try:
        tasks = svc.list_tasks() if hasattr(svc, 'list_tasks') else []
    except Exception:
        return None
    running = sum(1 for t in tasks if str((t or {}).get('status') or '').lower() in ('running', 'processing'))
    pending = sum(1 for t in tasks if str((t or {}).get('status') or '').lower() in ('pending', 'queued', 'waiting'))
    if not running and not pending:
        return None
    return {'kind': 'mtxt', 'label': '有声小说合成', 'running': running, 'pending': pending}


@bp.route('/exit-check', methods=['GET'])
@require_login
def exit_check():
    """返回后台任务摘要。`busy=true` 表示退出会打断任务。"""
    app = current_app._get_current_object()
    items = []
    for probe in (_transcode_item, _subtitle_item, _mtxt_item):
        try:
            item = probe(app)
        except Exception as e:            # 统计失败绝不影响退出流程
            _log.debug('%s 统计失败（忽略）: %s', probe.__name__, e)
            item = None
        if item:
            items.append(item)
    total = sum(i['running'] + i['pending'] for i in items)
    return jsonify({'success': True, 'busy': total > 0, 'total': total, 'items': items})
