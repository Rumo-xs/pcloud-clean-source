"""单个影视源插件的会话（进程 + 握手 + 调用 + 熔断）。

一个 `SourceSession` 对应**一个插件子进程**（规范 §1.2：每插件单实例，
避免登录态分裂）。会话是懒启动的：宿主启动时不拉起任何插件，
第一次真正调用才 spawn（`installed` 只读静态 manifest，不触发）。

并发：请求在 transport 层多路复用，但按插件限并发 4（规范 §7）。
失败：连续失败达阈值 → 冷却窗口内直接拒（同 DeepSeek 禁言熔断思路），
避免"插件坏了 → 每次请求都等满超时"把 waitress 的 4 个线程拖干。
"""
from __future__ import annotations

import logging
import threading
import time

from src.core.source_host import protocol as P
from src.core.source_host.manifest import SourceManifest
from src.core.source_host.transport_stdio import StdioTransport, TransportError

_log = logging.getLogger('source_host.session')


class SourceError(RuntimeError):
    """面向用户的源调用失败（message 已可展示，action 供 UI 决定重试策略）。"""

    def __init__(self, message: str, *, plugin_id: str = '', code=None,
                 action: str = '', retryable: bool = False, timeout: bool = False):
        super().__init__(message)
        self.plugin_id = plugin_id
        self.code = code
        self.action = action
        self.retryable = retryable
        self.timeout = timeout

    @property
    def rpc_code(self):
        return self.code

    def to_dict(self) -> dict:
        return {'error': str(self), 'code': self.code, 'action': self.action,
                'plugin_id': self.plugin_id}


class SourceSession:
    """一个 v1 影视源插件的常驻会话。线程安全。"""

    def __init__(self, mf: SourceManifest):
        self.mf = mf
        self.plugin_id = mf.plugin_id
        self._tp: StdioTransport | None = None
        self._ready_lock = threading.Lock()
        self._sem = threading.Semaphore(P.MAX_CONCURRENCY)
        self._server_info: dict = {}
        self._quota: dict = {}
        self._granted: dict = {}          # 三路交集后的运行时能力
        self._dynamic: dict = {}          # initialize 返回的原始能力
        self._started_at = 0.0
        self._last_used = 0.0
        self._fail_streak = 0
        self._cooldown_until = 0.0
        self._warmed = False
        self._last_error = ''

    # ===== 状态 =====

    @property
    def started(self) -> bool:
        return self._tp is not None and self._tp.alive

    @property
    def idle_seconds(self) -> float:
        return 0.0 if not self._last_used else max(0.0, time.time() - self._last_used)

    @property
    def cooling(self) -> bool:
        return time.time() < self._cooldown_until

    def capabilities(self) -> dict:
        """运行时能力 = manifest ∩ initialize ∩ 宿主白名单（未握手时退化为静态交集）。"""
        if self._granted:
            return dict(self._granted)
        return P.intersect_capabilities(self.mf.capabilities, P.HOST_GRANTED)

    def supports(self, key: str) -> bool:
        return bool(self.capabilities().get(key))

    def status(self) -> dict:
        """给 `/api/source/installed` 用的运行时状态快照（不触发任何调用）。"""
        return {
            'running': self.started,
            'idle_seconds': round(self.idle_seconds, 1),
            'server_info': dict(self._server_info),
            'quota_hint': dict(self._quota),
            'cooldown': round(max(0.0, self._cooldown_until - time.time()), 1),
            'last_error': self._last_error,
        }

    # ===== 握手 =====

    def ensure_ready(self, timeout: float = 20.0):
        """确保子进程已起且 initialize 已握手（幂等，线程安全）。"""
        if self.started:
            return self
        if self.cooling:
            raise SourceError('源处于冷却中（连续失败熔断），请稍后重试',
                              plugin_id=self.plugin_id, action='backoff', retryable=True)
        if not self.mf.compatible:
            raise SourceError(self.mf.unavailable_reason or '插件不可用',
                              plugin_id=self.plugin_id, action='incompatible')
        with self._ready_lock:
            if self.started:
                return self
            cmd = self.mf.build_command()
            if not cmd:
                raise SourceError('插件启动命令为空（transport.exec 未解析成功）',
                                  plugin_id=self.plugin_id, action='incompatible')
            tp = StdioTransport(cmd, self.mf.dir, self.mf.child_env(),
                                tag='source[%s]' % self.plugin_id)
            try:
                tp.start(on_log=self._on_plugin_log)
            except OSError as e:
                raise SourceError('启动插件失败: %s' % e, plugin_id=self.plugin_id,
                                  action='incompatible') from e
            self._tp = tp
            try:
                self._handshake(timeout)
            except Exception:
                self._drop('握手失败')
                raise
            self._started_at = self._last_used = time.time()
            return self

    def _handshake(self, timeout: float):
        result = self._raw_call(P.M_INITIALIZE, {
            'protocol_version': P.PROTOCOL_VERSION,
            'host': {'name': P.HOST_NAME, 'version': P.HOST_VERSION, 'locale': 'zh-CN'},
            'capabilities': {'proxy_fetch': False},
        }, timeout=timeout)
        if not isinstance(result, dict):
            raise SourceError('initialize 未返回对象', plugin_id=self.plugin_id)
        remote = result.get('protocol_version')
        if not P.majors_compatible(remote, P.PROTOCOL_VERSION):
            raise SourceError('协议主版本不兼容：插件 %s / 宿主 %s'
                              % (remote, P.PROTOCOL_VERSION),
                              plugin_id=self.plugin_id, action='incompatible')
        self._server_info = result.get('server_info') or {}
        self._quota = result.get('quota_hint') or {}
        self._dynamic = result.get('capabilities') or {}
        self._granted = P.intersect_capabilities(
            self.mf.capabilities, self._dynamic, P.HOST_GRANTED)
        self._tp.notify(P.M_INITIALIZED, {})
        _log.info('source[%s] 握手完成 proto=%s 能力=%s',
                  self.plugin_id, remote, sorted(self._granted))

    def _on_plugin_log(self, params: dict):
        level = str(params.get('level') or 'info').lower()
        msg = str(params.get('message') or '')
        log = _log.error if level == 'error' else (
            _log.warning if level == 'warn' else _log.debug)
        log('source[%s] %s %s', self.plugin_id, level, msg)

    # ===== 调用 =====

    def call(self, method: str, params: dict | None = None, timeout: float | None = None):
        """带配额/熔断的调用入口。"""
        self.ensure_ready()
        if self.cooling:
            raise SourceError('源处于冷却中，请稍后重试', plugin_id=self.plugin_id,
                              action='backoff', retryable=True)
        if not self._sem.acquire(timeout=max(1.0, P.timeout_for(method))):
            raise SourceError('源并发已满，请稍后重试', plugin_id=self.plugin_id,
                              action='busy', retryable=True)
        try:
            out = self._raw_call(method, params or {}, timeout)
        finally:
            self._sem.release()
        self._fail_streak = 0
        self._last_used = time.time()
        return out

    def _raw_call(self, method: str, params: dict, timeout: float | None):
        tp = self._tp
        if tp is None:
            raise SourceError('会话未启动', plugin_id=self.plugin_id)
        try:
            return tp.request(method, params, timeout=timeout)
        except TransportError as e:
            self._on_failure(e, method)
            raise self._as_source_error(e, method) from e

    def _on_failure(self, err: TransportError, method: str):
        self._last_error = str(err)
        self._fail_streak += 1
        # 插件日志走 stderr 是规范要求，崩溃时这几行往往是唯一线索
        tail = self._tp.stderr_tail(4) if self._tp is not None else ''
        _log.warning('source[%s] %s 失败(%d/%d): %s%s', self.plugin_id, method,
                     self._fail_streak, P.FAILURE_TRIP, err,
                     ('｜stderr: ' + tail) if tail else '')
        if err.timeout or err.rpc_code in (None, P.INTERNAL_ERROR):
            self._drop('调用失败: %s' % err)
        if self._fail_streak >= P.FAILURE_TRIP:
            self._cooldown_until = time.time() + P.COOLDOWN_SECONDS
            self._fail_streak = 0
            _log.error('source[%s] 连续失败达阈值，冷却 %ds',
                       self.plugin_id, P.COOLDOWN_SECONDS)

    def _as_source_error(self, err: TransportError, method: str) -> SourceError:
        code = err.rpc_code
        action = P.RPC_ACTIONS.get(code, '')
        retryable = code in (P.UPSTREAM_LIMIT, P.EXPIRED) or err.timeout
        hint = P.RPC_MESSAGES.get(code, '')
        text = str(err) or hint or '调用失败'
        return SourceError('%s：%s' % (method, text), plugin_id=self.plugin_id,
                           code=code, action=action, retryable=retryable,
                           timeout=bool(err.timeout))

    def _drop(self, reason: str):
        """丢弃当前子进程（下次调用重新 spawn）。"""
        tp, self._tp = self._tp, None
        if tp is not None:
            try:
                tp.close(graceful=False)
            except Exception:
                pass
        _log.info('source[%s] 会话已丢弃: %s', self.plugin_id, reason)

    # ===== 便捷方法 =====

    def health(self, timeout: float | None = None) -> dict:
        result = self.call(P.M_HEALTH, {}, timeout=timeout)
        return result if isinstance(result, dict) else {}

    def warmup(self):
        """后台预热：把插件的目录加载从"用户点击那一刻"提前到"入口出现那一刻"。

        为什么需要：插件在 `initialize` 里刻意不做网络（否则宿主判超时），
        目录加载推迟到第一次 browse/search —— 那一下会慢 8~37s，用户会以为坏了。
        `installed` 接口探测到源后调用本方法，慢的这一下就发生在后台。
        """
        if self._warmed or self.started:
            return False
        self._warmed = True
        method = P.M_FILTERS if self.supports('filters') else P.M_HEALTH

        def _run():
            try:
                self.call(method, {}, timeout=60.0)
            except Exception as e:
                _log.info('source[%s] 预热失败（不影响后续调用）: %s', self.plugin_id, e)

        threading.Thread(target=_run, name='source-warm-%s' % self.plugin_id,
                         daemon=True).start()
        return True

    def close(self, graceful: bool = True):
        tp, self._tp = self._tp, None
        if tp is not None:
            try:
                tp.close(graceful=graceful)
            except Exception as e:
                _log.debug('source[%s] 关闭异常: %s', self.plugin_id, e)
            _log.info('source[%s] 会话关闭（存活 %.0fs）', self.plugin_id,
                      time.time() - self._started_at if self._started_at else 0)
