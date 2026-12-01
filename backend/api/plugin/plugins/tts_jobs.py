"""TTS 合成作业队列：把慢引擎的合成移出 HTTP 请求线程。

为什么必须有这一层：DeepSeek 单段合成 5~15s，且音色是账号级必须全局串行。
若在请求线程里直等，几次并发预取（前端预取 + 正在播的那句）就会占满 waitress
的工作线程池（默认 4）—— 实测 `waitress.queue: Task queue depth` 一路涨到 8，
**整站请求（含其它页面）全部排队**。

模型：请求只做「查缓存 → 提交作业 → 立即返回」；前端按 `retry_after` 重试 /synth，
命中缓存即得音频。作业按 (缓存目录, 缓存键) 去重，同一段文本只会真正合成一次。

**每引擎一条独立队列 + 独立 worker**：否则 DeepSeek 积压几段（每段十几秒）会把
vivo 那种 1 秒级的合成一起堵住 —— 实测 vivo 的作业被压在 6 个 deepseek 作业之后。
"""
from __future__ import annotations

import itertools
import logging
import queue
import threading
import time

_log = logging.getLogger('tts_jobs')

# 作业优先级：0 = 用户正在等这一句（播放/试听），1 = 预取。
# 用 PriorityQueue 而非 FIFO：用户跳到未预取的位置时，新作业不能排在几个预取作业
# 后面干等（每个十几秒）；同优先级仍按提交顺序（序号）出队。
PRIO_PLAY = 0
PRIO_PREFETCH = 1
_SEQ = itertools.count()

KEEP_SECONDS = 600.0        # 终态作业记录保留时长
ERROR_RETRY_AFTER = 30.0    # 失败后多久允许重新提交（防同一坏段打满云端配额）

_JOBS: dict = {}
_LOCK = threading.Lock()
_QUEUES: dict = {}          # engine -> queue.Queue
_RUNNING: set = set()       # 正在执行作业的引擎（让路判断需要，队列空 ≠ 空闲）
_WORKER_LOCK = threading.Lock()


def _job_id(cache_dir: str, key: str) -> str:
    # 缓存键不含用户，而缓存目录是按用户分的 —— 不去重跨用户会串目录
    return '%s|%s' % (cache_dir or '', key)


def _ensure_worker(engine: str) -> queue.Queue:
    with _WORKER_LOCK:
        q = _QUEUES.get(engine)
        if q is not None:
            return q
        q = queue.PriorityQueue()
        _QUEUES[engine] = q
        threading.Thread(target=_loop, args=(engine, q),
                         name='tts-synth-%s' % engine, daemon=True).start()
        return q


def _loop(engine: str, q: queue.PriorityQueue) -> None:
    while True:
        _prio, _seq, job = q.get()
        with _WORKER_LOCK:
            _RUNNING.add(engine)
        try:
            _run(job)
        except Exception as e:          # 兜底：worker 绝不允许因单条作业死掉
            _log.warning('tts 合成作业异常: %s', e)
            _set(job['id'], 'error', str(e))
        finally:
            with _WORKER_LOCK:
                _RUNNING.discard(engine)
            q.task_done()
            _sweep()


def _run(job: dict) -> None:
    from backend.api.plugin.plugins import tts_engines as TE
    try:
        TE.synth_cache(job['engine'], job['text'], job['voice'],
                       fmt=job['fmt'], cache_dir=job['cache_dir'])
        _set(job['id'], 'done', '')
    except Exception as e:
        _log.warning('tts 合成失败 engine=%s voice=%s: %s',
                     job['engine'], job['voice'], e)
        _set(job['id'], 'error', str(e))


def _set(jid: str, state: str, err: str) -> None:
    with _LOCK:
        j = _JOBS.get(jid)
        if j is not None:
            j['state'] = state
            j['err'] = err or ''
            j['ts'] = time.time()


def _sweep() -> None:
    now = time.time()
    with _LOCK:
        for k in [k for k, v in _JOBS.items()
                  if v['state'] != 'pending' and now - v['ts'] > KEEP_SECONDS]:
            _JOBS.pop(k, None)


def submit(engine: str, text: str, voice: str, fmt: str,
           cache_dir: str, key: str, priority: int = PRIO_PLAY) -> dict:
    """提交（或复用同键在飞 / 刚失败的）作业；返回作业状态视图。

    priority：PRIO_PLAY（默认，用户正在等）会插到已排队的预取作业之前。
    """
    jid = _job_id(cache_dir, key)
    now = time.time()
    with _LOCK:
        j = _JOBS.get(jid)
        if j and j['state'] == 'pending':
            return dict(j)
        if j and j['state'] == 'error' and now - j['ts'] < ERROR_RETRY_AFTER:
            return dict(j)              # 刚失败：短期内不再重提，把错误交给调用方
        _JOBS[jid] = {'id': jid, 'key': key, 'engine': engine,
                      'state': 'pending', 'err': '', 'ts': now}
        job = dict(_JOBS[jid])
    _ensure_worker(engine).put(
        (priority, next(_SEQ),
         {'id': jid, 'engine': engine, 'text': text, 'voice': voice,
          'fmt': fmt, 'cache_dir': cache_dir}))
    return job


def state(key: str, cache_dir: str) -> dict:
    with _LOCK:
        j = _JOBS.get(_job_id(cache_dir, key))
        return dict(j) if j else {'state': 'unknown', 'key': key, 'err': ''}


def busy() -> bool:
    """是否有正在排队或正在执行的交互式作业（听书在等某一句）。

    批量任务（整章预读）在每段之前据此**让路**：否则它长时间占住串行合成通道，
    用户继续听书时每句都要排在预读剩余段之后等十几秒。
    注意「队列空」不等于「空闲」—— 当前那一句已被 worker 取走正在合成时，
    队列是空的，所以要把 RUNNING 也算进去。
    """
    with _WORKER_LOCK:
        if _RUNNING:
            return True
        return any(q.qsize() > 0 for q in _QUEUES.values())


def stats() -> dict:
    with _WORKER_LOCK:
        pend = {e: q.qsize() for e, q in _QUEUES.items()}
        running = sorted(_RUNNING)
    with _LOCK:
        total = len(_JOBS)
        pending = sum(1 for v in _JOBS.values() if v['state'] == 'pending')
    return {'jobs': total, 'pending': pending, 'queues': pend, 'running': running}
