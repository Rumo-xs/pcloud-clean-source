"""流式识别 WebSocket 服务进程管理器。

职责：主服务启动时拉起 stream_ws_server.py 子进程，退出时终止。
模式：参考 go2rtc_manager.py 的进程管理方式。
端口：固定 5001（由 STREAM_WS_PORT 环境变量可覆盖）。
"""
from __future__ import annotations

import logging
import os
import subprocess
import sys
import threading
import time

from src.base.paths import PROJECT_ROOT

_log = logging.getLogger('stream_ws_manager')

# WS 服务端口（固定 5001）
DEFAULT_PORT = 5001
# 启动脚本路径：按本模块位置定位（dev 与打包态 app/backend/... 都成立）。
# 不能用 PROJECT_ROOT —— 打包后它是数据根，业务代码在 <dist>/app 下。
_THIS_DIR = os.path.dirname(os.path.abspath(__file__))                 # backend/core/core/file
_CODE_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(_THIS_DIR)))  # backend
WS_SERVER_SCRIPT = os.path.join(_CODE_ROOT, 'entry', 'stream_ws_server.py')
# 启动等待超时（秒）
START_TIMEOUT = 10


class StreamWsManager:
    """流式识别 WS 服务进程管理器。"""

    def __init__(self):
        self.process: subprocess.Popen | None = None
        self.port: int = DEFAULT_PORT
        self.running: bool = False

    @property
    def is_available(self) -> bool:
        """检查 WS 服务是否在运行。"""
        if not self.running or not self.process:
            return False
        if self.process.poll() is not None:
            self.running = False
            return False
        return True

    @property
    def public_url(self) -> str:
        """对外可访问的 WS URL 前缀。"""
        return f'ws://0.0.0.0:{self.port}'

    def start(self, port: int | None = None) -> bool:
        """启动 WS 服务子进程。

        参数：
            port: 端口号，None 时用默认 5001
        返回：是否启动成功
        """
        if self.is_available:
            _log.info('WS 服务已在运行（端口 %d）', self.port)
            return True

        self.port = port or DEFAULT_PORT

        if not os.path.isfile(WS_SERVER_SCRIPT):
            _log.error('WS 服务脚本不存在: %s', WS_SERVER_SCRIPT)
            return False

        # 用当前 Python 解释器启动子进程
        env = os.environ.copy()
        env['STREAM_WS_PORT'] = str(self.port)

        try:
            self.process = subprocess.Popen(
                [sys.executable, WS_SERVER_SCRIPT],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                cwd=PROJECT_ROOT,
                env=env,
                creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == 'win32' else 0,
            )
        except Exception as e:
            _log.exception('启动 WS 服务失败: %s', e)
            self.running = False
            return False

        # 后台线程读取子进程输出（避免管道阻塞）
        threading.Thread(
            target=self._read_output,
            args=(self.process.stdout, 'stdout'),
            daemon=True,
        ).start()
        threading.Thread(
            target=self._read_output,
            args=(self.process.stderr, 'stderr'),
            daemon=True,
        ).start()

        # 等待启动（检查进程是否立即退出）
        # 注意：不能用 is_available——它要求 self.running=True，而 running 在下方才置位，
        # 用它判定会永远误报"启动后立即退出"
        time.sleep(1.5)
        if self.process.poll() is not None:
            _log.error('WS 服务启动后立即退出（exit=%s）', self.process.returncode)
            self.running = False
            return False

        self.running = True
        _log.info('WS 服务已启动，端口 %d（PID %d）', self.port, self.process.pid)
        return True

    def stop(self) -> None:
        """停止 WS 服务子进程。"""
        if self.process and self.process.poll() is None:
            try:
                self.process.terminate()
                self.process.wait(timeout=5)
                _log.info('WS 服务已停止')
            except subprocess.TimeoutExpired:
                _log.warning('WS 服务终止超时，强制 kill')
                try:
                    self.process.kill()
                    self.process.wait(timeout=2)
                except Exception:
                    pass
            except Exception as e:
                _log.exception('停止 WS 服务异常: %s', e)
        self.process = None
        self.running = False

    def _read_output(self, pipe, stream_name: str) -> None:
        """读取子进程输出并写入日志。"""
        try:
            for line in iter(pipe.readline, b''):
                text = line.decode('utf-8', errors='replace').rstrip()
                if text:
                    _log.info('[WS %s] %s', stream_name, text)
        except Exception:
            pass
        finally:
            try:
                pipe.close()
            except Exception:
                pass


# 全局单例
stream_ws = StreamWsManager()
