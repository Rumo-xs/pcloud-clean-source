"""流式识别业务编排。

职责：串联引擎、会话、事件推送。
- 启动会话：创建会话 → 起工作线程执行识别 → 每段通过回调推送
- 停止会话：设置停止标志，工作线程尽快结束
- 推送事件：通过 on_segment/on_done 回调，由 WS 层转为 socketio.emit

与现有任务队列解耦：流式识别独立运行，结果落地由调用方决定。
"""
from __future__ import annotations

import logging
import threading
from typing import Callable, Optional

from backend.api.mtxt.services.streaming.engine_base import (
    StreamConfig, get_engine,
)
from backend.api.mtxt.services.streaming.stream_session import (
    SessionManager, SessionState, StreamSession, get_session_manager,
)

_log = logging.getLogger('mtxt_stream_service')


def start_stream(
    audio_path: str,
    start_ms: int,
    end_ms: int,
    engine: str = 'funasr',
    language: str = 'zh',
    on_segment: Optional[Callable[[dict], None]] = None,
    on_done: Optional[Callable[[SessionState, str], None]] = None,
    config_extra: Optional[dict] = None,
) -> str:
    """启动流式识别会话。

    参数：
        audio_path: 音频文件绝对路径
        start_ms: 起始时间（毫秒），0 表示从头
        end_ms: 结束时间（毫秒），-1 表示到末尾
        engine: 引擎名称（funasr）
        language: 语言代码
        on_segment: 段回调，参数为 {text, start_ms, end_ms, index, error}
        on_done: 完成回调，参数为 (最终状态, 汇总文本)
        config_extra: 引擎特定参数

    返回：session_id
    """
    mgr = get_session_manager()
    session = mgr.create_session(
        audio_path=audio_path,
        start_ms=start_ms,
        end_ms=end_ms,
        engine=engine,
        language=language,
        on_segment=on_segment,
        on_done=on_done,
    )

    # 起工作线程执行识别
    thread = threading.Thread(
        target=_run_session,
        args=(session, config_extra or {}),
        name=f'stream-{session.session_id}',
        daemon=True,
    )
    session._thread = thread
    thread.start()
    return session.session_id


def _run_session(session: StreamSession, config_extra: dict) -> None:
    """工作线程：执行流式识别（不抛异常，异常转为 ERROR 状态）。"""
    session.state = SessionState.RUNNING
    _log.info('会话 %s 开始识别 audio=%s', session.session_id, session.audio_path)

    try:
        engine = get_engine(session.engine)
        if engine is None:
            session.error_msg = f'未知引擎: {session.engine}'
            session.state = SessionState.ERROR
            _notify_done(session)
            return

        if not engine.is_available():
            session.error_msg = f'引擎 {session.engine} 不可用（模型未安装）'
            session.state = SessionState.ERROR
            _notify_done(session)
            return

        config = StreamConfig(
            engine=session.engine,
            language=session.language,
            extra=config_extra,
        )

        for seg in engine.recognize_stream(
            audio_path=session.audio_path,
            start_ms=session.start_ms,
            end_ms=session.end_ms,
            config=config,
            stop_check=lambda: session.is_stopped,
        ):
            if session.is_stopped:
                session.state = SessionState.STOPPED
                _log.info('会话 %s 已停止', session.session_id)
                break

            # 累积文本
            if seg.text:
                if session.accumulated_text and not session.accumulated_text.endswith('\n'):
                    session.accumulated_text += '\n'
                session.accumulated_text += seg.text

            session.segment_count += 1

            # 推送段事件
            if session.on_segment:
                try:
                    session.on_segment({
                        'text': seg.text,
                        'start_ms': seg.start_ms,
                        'end_ms': seg.end_ms,
                        'index': seg.segment_index,
                        'error': seg.error,
                        'is_final': seg.is_final,
                    })
                except Exception as e:
                    _log.exception('会话 %s on_segment 回调异常: %s', session.session_id, e)

            if seg.error:
                _log.warning('会话 %s 段 %d 错误: %s',
                             session.session_id, seg.segment_index, seg.error)

        else:
            # 正常结束（未 break）
            session.state = SessionState.DONE

    except Exception as e:
        _log.exception('会话 %s 异常', session.session_id)
        session.error_msg = str(e)
        session.state = SessionState.ERROR

    _notify_done(session)


def _notify_done(session: StreamSession) -> None:
    """通知会话结束。"""
    if session.on_done:
        try:
            session.on_done(session.state, session.accumulated_text)
        except Exception as e:
            _log.exception('会话 %s on_done 回调异常: %s', session.session_id, e)

    # 清理已结束会话
    mgr = get_session_manager()
    mgr.cleanup_ended()

    _log.info('会话 %s 结束 state=%s segments=%d text_len=%d',
              session.session_id, session.state.value,
              session.segment_count, len(session.accumulated_text))


def stop_stream(session_id: str) -> bool:
    """停止流式识别会话。"""
    mgr = get_session_manager()
    return mgr.stop(session_id)


def get_session_status(session_id: str) -> Optional[dict]:
    """获取会话状态。"""
    mgr = get_session_manager()
    session = mgr.get(session_id)
    return session.to_dict() if session else None
