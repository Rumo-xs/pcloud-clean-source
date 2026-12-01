"""流式识别会话管理。

职责：维护每个流式识别请求的状态机，支持并发会话和中途停止。
状态流转：pending → running → done/stopped/error
线程安全：每个会话独立线程执行识别，主线程仅做调度。
"""
from __future__ import annotations

import logging
import threading
import uuid
from dataclasses import dataclass, field
from enum import Enum
from typing import Callable, Optional

_log = logging.getLogger('mtxt_stream_session')


class SessionState(Enum):
    """会话状态。"""
    PENDING = 'pending'       # 已创建，未开始
    RUNNING = 'running'       # 识别中
    DONE = 'done'             # 正常完成
    STOPPED = 'stopped'       # 用户主动停止
    ERROR = 'error'           # 异常终止


@dataclass
class StreamSession:
    """单个流式识别会话。"""
    session_id: str
    audio_path: str                  # 音频文件绝对路径
    start_ms: int                    # 起始时间
    end_ms: int                      # 结束时间（-1 表示到末尾）
    engine: str = 'funasr'
    language: str = 'zh'
    state: SessionState = SessionState.PENDING
    # 回调：每段识别完调用，参数为 segment dict
    on_segment: Optional[Callable[[dict], None]] = None
    # 回调：会话结束时调用，参数为最终状态和汇总文本
    on_done: Optional[Callable[[SessionState, str], None]] = None
    # 累积的完整文本
    accumulated_text: str = ''
    # 段计数
    segment_count: int = 0
    # 错误信息
    error_msg: str = ''
    # 内部：停止标志
    _stop_flag: threading.Event = field(default_factory=threading.Event)
    # 内部：工作线程
    _thread: Optional[threading.Thread] = None

    def stop(self) -> None:
        """请求停止识别（异步，不阻塞）。"""
        self._stop_flag.set()
        _log.info('会话 %s 请求停止', self.session_id)

    @property
    def is_stopped(self) -> bool:
        return self._stop_flag.is_set()

    def to_dict(self) -> dict:
        """序列化为前端可用的状态信息。"""
        return {
            'session_id': self.session_id,
            'state': self.state.value,
            'segment_count': self.segment_count,
            'accumulated_text': self.accumulated_text,
            'error': self.error_msg,
            'engine': self.engine,
            'language': self.language,
        }


class SessionManager:
    """会话管理器：创建、查询、停止会话。"""

    def __init__(self):
        self._sessions: dict[str, StreamSession] = {}
        self._lock = threading.Lock()

    def create_session(
        self,
        audio_path: str,
        start_ms: int,
        end_ms: int,
        engine: str = 'funasr',
        language: str = 'zh',
        on_segment: Optional[Callable[[dict], None]] = None,
        on_done: Optional[Callable[[SessionState, str], None]] = None,
    ) -> StreamSession:
        """创建新会话。"""
        session_id = uuid.uuid4().hex[:16]
        session = StreamSession(
            session_id=session_id,
            audio_path=audio_path,
            start_ms=start_ms,
            end_ms=end_ms,
            engine=engine,
            language=language,
            on_segment=on_segment,
            on_done=on_done,
        )
        with self._lock:
            self._sessions[session_id] = session
        _log.info('创建会话 %s engine=%s lang=%s', session_id, engine, language)
        return session

    def get(self, session_id: str) -> Optional[StreamSession]:
        """获取会话。"""
        with self._lock:
            return self._sessions.get(session_id)

    def stop(self, session_id: str) -> bool:
        """停止会话。返回是否找到并停止。"""
        session = self.get(session_id)
        if session is None:
            return False
        session.stop()
        return True

    def remove(self, session_id: str) -> None:
        """移除已结束的会话。"""
        with self._lock:
            self._sessions.pop(session_id, None)

    def list_active(self) -> list[dict]:
        """列出所有活跃会话。"""
        with self._lock:
            return [s.to_dict() for s in self._sessions.values()
                    if s.state in (SessionState.PENDING, SessionState.RUNNING)]

    def cleanup_ended(self, max_keep: int = 50) -> None:
        """清理已结束会话，保留最近 max_keep 个。"""
        with self._lock:
            ended = [(sid, s) for sid, s in self._sessions.items()
                     if s.state in (SessionState.DONE, SessionState.STOPPED, SessionState.ERROR)]
            if len(ended) > max_keep:
                # 按 session_id 排序，移除最早的（简化处理）
                ended.sort(key=lambda x: x[0])
                for sid, _ in ended[:-max_keep]:
                    self._sessions.pop(sid, None)


# 全局单例
_session_manager: SessionManager | None = None
_session_lock = threading.Lock()


def get_session_manager() -> SessionManager:
    """获取全局会话管理器单例。"""
    global _session_manager
    if _session_manager is None:
        with _session_lock:
            if _session_manager is None:
                _session_manager = SessionManager()
    return _session_manager
