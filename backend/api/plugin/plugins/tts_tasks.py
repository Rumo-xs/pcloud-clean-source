"""TTS 整章后台预合成任务（进程内任务表 + worker）。

听书的可选加速能力：把整章文本按**引擎分段策略**切分后逐段合成进用户缓存，
前端播放到该段时直接命中缓存（无需等待云端往返）。
任务表进程内、重启即失；任务归属用户名 → 缓存写该用户的 .temp/tts 并登记其索引。
"""
from __future__ import annotations

import logging
import os
import threading
import time
import uuid

from backend.api.plugin.plugins import tts_cache_store as TCS
from backend.api.plugin.plugins import tts_engines as TE
from backend.api.plugin.plugins import tts_text as TX

_log = logging.getLogger('tts_tasks')

MAX_SEGMENTS = 60          # 单任务最多段数（一章通常 <60 段）
KEEP_SECONDS = 3600.0      # 已结束任务的保留时长
LOG_KEEP = 8               # 任务日志保留条数

_TASKS: dict = {}
_LOCK = threading.Lock()


def _cleanup() -> None:
    now = time.time()
    with _LOCK:
        for tid in [t for t, v in _TASKS.items()
                    if v.get('status') in ('done', 'error', 'cancelled')
                    and now - (v.get('ended_at') or 0) > KEEP_SECONDS]:
            _TASKS.pop(tid, None)


def _public(t: dict) -> dict:
    return {
        'id': t.get('id'),
        'status': t.get('status'),
        'engine': t.get('engine'),
        'voice': t.get('voice'),
        'fmt': t.get('fmt'),
        'segments': t.get('segments', 0),
        'done': t.get('done', 0),
        'cache_hits': t.get('cache_hits', 0),
        'error': t.get('error') or '',
        'log': (t.get('log') or [])[-LOG_KEEP:],
    }


def _yield_to_interactive(task: dict, max_wait: float = 20.0) -> None:
    """批量预读让路：交互式合成（正在听的那一句）排队时暂停推进。

    两条链路共用同一个串行合成通道（DeepSeek 音色是账号级的），预读若不让路，
    用户继续听书时每句都要排在预读的剩余段之后等十几秒。等待有上限，避免被
    持续预取的前端饿死。
    """
    from backend.api.plugin.plugins import tts_jobs as TJ
    waited = 0.0
    while waited < max_wait and TJ.busy() and not task.get('cancel'):
        time.sleep(0.3)
        waited += 0.3


def _worker(task: dict, segs: list, engine: str, voice: str, fmt: str) -> None:
    with _LOCK:
        task.update({'status': 'running', 'done': 0, 'log': [],
                     'started_at': time.time()})
    user = task.get('user') or 'default'
    try:
        db = TCS.db_path_for(user)
        cdir = TCS.tts_cache_dir_for(user)
        TCS.init_db(db)
    except Exception:
        db = cdir = None
    hits = 0
    for i, seg in enumerate(segs):
        if task.get('cancel'):
            with _LOCK:
                task['status'] = 'cancelled'
                task['ended_at'] = time.time()
            return
        _yield_to_interactive(task)
        if task.get('cancel'):
            with _LOCK:
                task['status'] = 'cancelled'
                task['ended_at'] = time.time()
            return
        try:
            res = TE.synth_cache(
                engine, seg, voice, fmt=fmt, cache_dir=cdir,
                cancelled_check=lambda: bool(task.get('cancel')))
            if db:
                try:
                    size = os.path.getsize(res['path'])
                    TCS.upsert(db, res.get('key') or '', res.get('voice') or voice,
                               res['fmt'], res['path'], size)
                except Exception:
                    pass
            with _LOCK:
                task['done'] = i + 1
                if res.get('cached'):
                    hits += 1
                task['last'] = res['path']
                task['log'].append('[%d/%d] %s %s' % (
                    i + 1, len(segs), res['fmt'],
                    'cache' if res.get('cached') else 'synth'))
        except Exception as e:
            _log.warning('tts 章节任务第 %d 段失败: %s', i + 1, e)
            with _LOCK:
                task['status'] = 'error'
                task['error'] = '第 %d 段失败: %s' % (i + 1, e)
                task['ended_at'] = time.time()
            return
    with _LOCK:
        task['status'] = 'done'
        task['cache_hits'] = hits
        task['ended_at'] = time.time()


def create(text: str, engine: str, voice: str, user: str, fmt: str = '') -> dict:
    """建任务并立刻起线程；返回公开任务视图（含总段数，前端可直接显示进度）。"""
    eng = TE.normalize(engine)
    v = TE.resolve_voice(eng, voice)
    segs = TX.split_segments(text, TE.suggest_chars(eng),
                             TE.agg_chars(eng))[:MAX_SEGMENTS]
    if not segs:
        raise ValueError('没有可朗读内容（整章均为空段/纯标点）')
    tid = uuid.uuid4().hex[:12]
    task = {
        'id': tid, 'status': 'queued', 'segments': len(segs), 'done': 0,
        'engine': eng, 'voice': v, 'fmt': TE.norm_fmt(eng, fmt),
        'log': [], 'cancel': False, 'user': user,
    }
    with _LOCK:
        _TASKS[tid] = task
    threading.Thread(target=_worker, args=(task, segs, eng, v, task['fmt']),
                     daemon=True).start()
    _cleanup()
    return _public(task)


def get(tid: str):
    with _LOCK:
        t = _TASKS.get(tid)
        return _public(t) if t else None


def cancel(tid: str):
    """返回 (ok, error)；任务不存在或已结束 → (False, 原因)。"""
    with _LOCK:
        t = _TASKS.get(tid)
        if t is None:
            return False, '任务不存在'
        if t.get('status') in ('done', 'error', 'cancelled'):
            return False, '任务已结束'
        t['cancel'] = True
    return True, ''
