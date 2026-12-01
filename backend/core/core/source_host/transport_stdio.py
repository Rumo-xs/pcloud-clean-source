"""NDJSON / stdio 传输层（协议 v1 主传输）—— 进程生命周期与帧归位。

与 `backend/api/plugin/runner.py` 的本质差别 —— 这里**不能**复用 `run_json()`：
  - `run_json()` 是"一次性收完 stdout 再整体 json.loads + 要求 ok 信封"，
    而 v1 插件是**长驻进程**，且在响应之前会先吐 `$/log` 通知帧；
  - 因此必须**按 id 归位响应、消化通知**，否则必然帧错位（实测踩过：
    第一次 initialize 读到的其实是后续调用的结果，表现为 `proto=None`、`caps={}`）。

纪律：
  - stdout 只允许 NDJSON；任何非 JSON 行记为诊断（不丢、不阻塞）
  - 请求多路复用（并发 id），响应可乱序、可迟到（迟到即丢）
  - 插件的反向调用只允许 `host/getConfig`，其它一律 `-32601`
  - 超时**不**杀进程（插件内部的长任务可能仍在跑），由 session 层重建会话
"""
from __future__ import annotations

import json
import logging
import os
import subprocess
import threading
from collections import deque

from src.core.source_host import protocol as P
from src.core.source_host.frames import Waiter, decode_frame, encode_frame

_log = logging.getLogger('source_host.stdio')

_STDERR_KEEP = 80
_KILL_WAIT = 5.0


class TransportError(RuntimeError):
    """传输/协议级失败：携带远端错误码，供上层映射成用户文案与 HTTP 状态。"""

    def __init__(self, message: str, *, rpc_code=None, data=None, timeout=False):
        super().__init__(message)
        self.rpc_code = rpc_code
        self.data = data
        self.timeout = timeout


class StdioTransport:
    """一个插件子进程的 NDJSON 会话（不含业务语义，只搬运帧）。"""

    def __init__(self, cmd: list, cwd: str, env: dict, tag: str = 'source'):
        self._cmd = list(cmd)
        self._cwd = cwd
        self._env = env
        self.tag = tag
        self._proc = None
        self._rid = 0
        self._live = {}                      # id -> Waiter
        self._lock = threading.Lock()        # 保护 _rid / _live / _stderr / 写帧
        self._stderr = deque(maxlen=_STDERR_KEEP)
        self._alive = False
        self._death = ''
        self._on_log = None

    # ===== 状态 =====

    @property
    def alive(self) -> bool:
        return self._alive and self._proc is not None and self._proc.poll() is None

    @property
    def death_reason(self) -> str:
        return self._death

    @property
    def pid(self):
        return self._proc.pid if self._proc else None

    def stderr_tail(self, limit: int = 6) -> str:
        """最后若干行 stderr（崩溃诊断用；插件日志走 stderr 是规范要求）。"""
        with self._lock:
            return '\n'.join(list(self._stderr)[-limit:])

    # ===== 生命周期 =====

    def start(self, on_log=None):
        """拉起子进程并开始读帧。失败抛 OSError（调用方转成用户文案）。"""
        if self._proc is not None:
            return self
        flags = getattr(subprocess, 'CREATE_NO_WINDOW', 0) if os.name == 'nt' else 0
        self._on_log = on_log
        _log.info('%s spawn: %s (cwd=%s)', self.tag, ' '.join(self._cmd), self._cwd)
        self._proc = subprocess.Popen(
            self._cmd, cwd=self._cwd or None, env=self._env or None,
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            creationflags=flags,
        )
        self._alive = True
        for fn in (self._read_stdout, self._read_stderr):
            threading.Thread(target=fn, name='%s-%s' % (self.tag, fn.__name__),
                             daemon=True).start()
        return self

    def _read_stdout(self):
        try:
            for raw in self._proc.stdout:
                line = decode_frame(raw).strip()
                if not line:
                    continue
                try:
                    self._route(json.loads(line))
                except json.JSONDecodeError:
                    _log.warning('%s 非 JSON 帧: %s', self.tag, line[:200])
                    self._note('非 JSON 帧: ' + line[:200])
        except Exception as e:                      # 管道断开
            self._death = self._death or ('stdout 读取中断: %s' % e)
        finally:
            code = self._proc.returncode if self._proc else '?'
            tail = self.stderr_tail(3)
            self._die('插件进程已退出（退出码 %s）%s' % (code, ('；' + tail) if tail else ''))

    def _read_stderr(self):
        try:
            for raw in self._proc.stderr:
                line = decode_frame(raw).rstrip('\r\n')
                if line.strip():
                    self._note(line)
        except Exception:
            pass

    def _note(self, line: str):
        with self._lock:
            self._stderr.append(line)

    def _die(self, reason: str):
        """进程不可用：唤醒全部在途请求，避免调用方白等到超时。"""
        self._alive = False
        self._death = self._death or reason
        with self._lock:
            pending, self._live = self._live, {}
        for waiter in pending.values():
            waiter.put({'error': {'code': P.INTERNAL_ERROR, 'message': self._death}})

    # ===== 帧路由 =====

    def _route(self, msg):
        if not isinstance(msg, dict):
            return
        method, rid = msg.get('method'), msg.get('id')
        if method == P.M_LOG:
            self._emit_log(msg.get('params') or {})
            return
        if method:                                  # 插件的反向调用 / 未知通知
            if rid is not None:
                self._answer_reverse(rid, method, msg.get('params') or {})
            return
        if rid is None:
            return
        with self._lock:
            waiter = self._live.pop(rid, None)
        if waiter is not None:
            waiter.put(msg)

    def _emit_log(self, params: dict):
        if self._on_log:
            try:
                self._on_log(params)
            except Exception:
                pass

    def _answer_reverse(self, rid, method, params):
        """插件反向调用（规范 §3）：只允许本表内的 method；P1 只实现 getConfig。"""
        if method != P.M_GET_CONFIG:
            self._write({'jsonrpc': '2.0', 'id': rid,
                         'error': {'code': P.METHOD_NOT_FOUND,
                                   'message': 'reverse call not allowed: %s' % method}})
            return
        # 凭据槽尚未接入 credential_box：回"未配置"让插件走自身默认实现，
        # 而不是让插件卡在等宿主回包上（规范要求凭据只走句柄，绝不下发明文）。
        key = str(params.get('key') or '')
        _log.debug('%s host/getConfig key=%s（P1 未接入凭据槽）', self.tag, key)
        self._write({'jsonrpc': '2.0', 'id': rid,
                     'result': {'key': key, 'value': None, 'found': False}})

    # ===== 收发 =====

    def _write(self, obj) -> None:
        with self._lock:
            if self._proc is None or self._proc.stdin is None:
                raise TransportError('插件进程未启动')
            try:
                self._proc.stdin.write(encode_frame(obj))
                self._proc.stdin.flush()
            except Exception as e:
                raise TransportError('写入插件失败（进程可能已退出）: %s' % e) from e

    def request(self, method: str, params: dict | None = None, timeout: float | None = None):
        """发一个请求并等结果（多路复用；响应按 id 归位）。"""
        if not self.alive:
            raise TransportError(self._death or '插件进程不可用')
        limit = P.timeout_for(method) if timeout is None else timeout
        with self._lock:
            self._rid += 1
            rid = self._rid
            waiter = Waiter()
            self._live[rid] = waiter
        try:
            self._write({'jsonrpc': '2.0', 'id': rid, 'method': method,
                         'params': params or {}})
        except Exception:
            with self._lock:
                self._live.pop(rid, None)
            raise
        msg = waiter.get(limit)
        if msg is None:
            with self._lock:
                self._live.pop(rid, None)
            self.notify(P.M_CANCEL, {'id': rid})
            raise TransportError('调用 %s 超时（%.0fs）' % (method, limit), timeout=True)
        err = msg.get('error')
        if isinstance(err, dict):
            raise TransportError(str(err.get('message') or 'plugin error'),
                                 rpc_code=err.get('code'), data=err.get('data'))
        return msg.get('result')

    def notify(self, method: str, params: dict | None = None) -> bool:
        """发一个通知（无 id，不期待响应）。失败返回 False，不抛。"""
        try:
            self._write({'jsonrpc': '2.0', 'method': method, 'params': params or {}})
            return True
        except Exception:
            return False

    # ===== 收尾 =====

    def close(self, graceful: bool = True) -> None:
        proc = self._proc
        if proc is None:
            return
        if graceful and self.alive:
            try:
                self.request(P.M_SHUTDOWN, {}, timeout=P.TIMEOUTS[P.M_SHUTDOWN])
            except Exception:
                pass
            self.notify(P.M_EXIT, {})
            try:
                proc.wait(timeout=_KILL_WAIT)
            except Exception:
                pass
        self._kill(proc)
        self._die('会话已关闭')

    def _kill(self, proc) -> None:
        if proc is None or proc.poll() is not None:
            return
        try:
            if os.name == 'nt':
                subprocess.run(['taskkill', '/PID', str(proc.pid), '/T', '/F'],
                               capture_output=True, timeout=_KILL_WAIT)
            else:
                proc.kill()
        except Exception:
            try:
                proc.kill()
            except Exception:
                pass
        try:
            proc.wait(timeout=_KILL_WAIT)
        except Exception:
            pass
