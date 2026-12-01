"""流式识别 WebSocket 服务（独立进程）。

职责：在端口 5001 提供 WebSocket 服务，处理流式识别请求。
通信协议：
- 客户端 emit('stream_start', {audio_path, start_ms, end_ms, engine, language})
- 服务端 emit('stream_segment', {text, start_ms, end_ms, index, error})
- 服务端 emit('stream_done', {state, text, segment_count})
- 客户端 emit('stream_stop', {session_id})
- 服务端 emit('stream_status', {session_id, state, ...})

独立进程原因：主服务用 Waitress，不支持 WebSocket。
主服务启动时拉起本进程，主服务退出时一并终止。
"""
from __future__ import annotations

import logging
import os
import sys

# 确保项目根目录在 sys.path
_PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..'))
if _PROJECT_ROOT not in sys.path:
    sys.path.insert(0, _PROJECT_ROOT)

from flask import Flask
from flask_socketio import SocketIO

from src.base.paths import LOG_DIR
from src.control.security.decorators import require_login  # noqa: F401  保留用于未来鉴权
from src.core.file.file_manager import FileManager

from backend.api.mtxt.services.streaming.stream_service import (
    start_stream, stop_stream, get_session_status,
)
from backend.api.mtxt.services.streaming.stream_session import SessionState

_log = logging.getLogger('mtxt_stream_ws')

# Flask 应用 + SocketIO
# async_mode 不指定：让 flask-socketio 自动选择已安装的异步引擎（eventlet/gevent），
# 若都未安装则回退到 werkzeug 开发服务器（配合 allow_unsafe_werkzeug=True）
app = Flask(__name__)
app.config['SECRET_KEY'] = '<SET_VIA_ENV_PCLOUD_WS_SECRET>'
socketio = SocketIO(
    app,
    cors_allowed_origins='*',      # 允许跨域（主服务 HTTP 5000 → WS 5001）
    logger=False,
    engineio_logger=False,
)


def _resolve_user_path(username: str, audio_path_raw: str) -> str | None:
    """解析用户音频路径（支持 @i/sub/path 相对路径）。

    复用主服务的 FileManager 逻辑，但 WS 进程独立，需自行获取用户信息。
    此处简化：依赖传入的 username，从 USER_MANAGER 查询允许目录。
    """
    if not audio_path_raw:
        return None

    # 绝对路径直接检查
    if os.path.isabs(audio_path_raw):
        if os.path.isfile(audio_path_raw):
            return audio_path_raw
        return None

    # 相对路径：通过 FileManager 解析
    from flask import current_app
    um = current_app.config.get('USER_MANAGER')
    if um is None or not username:
        return None
    info = um.get_user_info(username)
    if not info:
        return None
    try:
        real = FileManager.resolve_path(info, audio_path_raw)
        if real and os.path.isfile(real) and um.check_path_allowed(username, real):
            return real
    except Exception as e:
        _log.warning('解析音频路径失败 rel=%s err=%s', audio_path_raw, e)
    return None


@socketio.on('connect')
def _on_connect():
    """客户端连接。"""
    _log.info('WebSocket 客户端连接')
    socketio.emit('stream_connected', {'msg': '流式识别服务已连接'})


@socketio.on('disconnect')
def _on_disconnect():
    """客户端断开。"""
    _log.info('WebSocket 客户端断开')


@socketio.on('stream_start')
def _on_stream_start(data):
    """开始流式识别。

    data: {audio_path, start_ms, end_ms, engine, language, username}
    """
    if not isinstance(data, dict):
        socketio.emit('stream_error', {'error': '参数格式错误'})
        return

    audio_path_raw = data.get('audio_path', '').strip()
    username = data.get('username', '').strip()
    start_ms = int(data.get('start_ms', 0))
    end_ms = int(data.get('end_ms', -1))
    engine = data.get('engine', 'funasr')
    language = data.get('language', 'zh')
    config_extra = data.get('config_extra') or {}

    # 解析音频路径
    audio_path = _resolve_user_path(username, audio_path_raw)
    if not audio_path:
        socketio.emit('stream_error', {
            'error': f'音频文件不存在或无权访问: {audio_path_raw}',
        })
        return

    # 段回调：通过 socketio 推送给所有客户端（简化：不绑定 sid）
    def on_segment(seg: dict):
        socketio.emit('stream_segment', seg)

    def on_done(state: SessionState, text: str):
        socketio.emit('stream_done', {
            'state': state.value,
            'text': text,
            'segment_count': 0,  # 由 status 接口提供准确值
        })

    try:
        session_id = start_stream(
            audio_path=audio_path,
            start_ms=start_ms,
            end_ms=end_ms,
            engine=engine,
            language=language,
            on_segment=on_segment,
            on_done=on_done,
            config_extra=config_extra,
        )
        socketio.emit('stream_started', {
            'session_id': session_id,
            'audio_path': audio_path_raw,
        })
        _log.info('流式识别已启动 session=%s audio=%s', session_id, audio_path)
    except Exception as e:
        _log.exception('启动流式识别失败')
        socketio.emit('stream_error', {'error': str(e)})


@socketio.on('stream_stop')
def _on_stream_stop(data):
    """停止流式识别。"""
    if not isinstance(data, dict):
        return
    session_id = data.get('session_id', '').strip()
    if not session_id:
        socketio.emit('stream_error', {'error': '缺少 session_id'})
        return
    ok = stop_stream(session_id)
    socketio.emit('stream_stopped', {
        'session_id': session_id,
        'success': ok,
    })


@socketio.on('stream_status')
def _on_stream_status(data):
    """查询会话状态。"""
    if not isinstance(data, dict):
        return
    session_id = data.get('session_id', '').strip()
    if not session_id:
        socketio.emit('stream_error', {'error': '缺少 session_id'})
        return
    status = get_session_status(session_id)
    if status is None:
        socketio.emit('stream_error', {'error': '会话不存在', 'session_id': session_id})
        return
    socketio.emit('stream_status_reply', status)


def _init_user_manager():
    """初始化 USER_MANAGER（从主服务的配置加载）。"""
    try:
        from src.control.access.user_manager import UserManager
        um = UserManager()
        app.config['USER_MANAGER'] = um
        _log.info('USER_MANAGER 初始化成功')
    except Exception as e:
        _log.warning('USER_MANAGER 初始化失败（路径解析可能受限）: %s', e)


def main():
    """WS 服务入口。"""
    # 日志配置
    log_file = os.path.join(LOG_DIR, 'stream_ws.log')
    logging.basicConfig(
        level=logging.INFO,
        format='%(asctime)s [%(levelname)s] %(name)s: %(message)s',
        handlers=[
            logging.FileHandler(log_file, encoding='utf-8'),
            logging.StreamHandler(sys.stdout),
        ],
    )

    _init_user_manager()

    port = int(os.environ.get('STREAM_WS_PORT', '5001'))
    _log.info('流式识别 WebSocket 服务启动于端口 %d', port)
    socketio.run(app, host='0.0.0.0', port=port, allow_unsafe_werkzeug=True)


if __name__ == '__main__':
    main()
