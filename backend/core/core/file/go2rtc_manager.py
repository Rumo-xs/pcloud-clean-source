"""
go2rtc 进程管理器
负责启动/停止 go2rtc 流式服务器
"""
import os
import sys
import time
import json
import socket
import logging
import subprocess
import threading
import secrets
import string
import urllib.request
import urllib.parse

from src.base.paths import (
    BIN_DIR, DATA_DIR, JOIN_CX_DIR, HUANCHUN_HLS_DIR, SERVER_CONFIG_FILE, PROJECT_ROOT,
)

# 便携版配置查找位置：与 exe 同级，**不落在源码目录**
# （历史写法是 backend/core/PyCloud_Portable，属于源码树引用，已改）
_PORTABLE_CONFIG = os.path.join(PROJECT_ROOT, 'PyCloud_Portable', 'server_config.json')
_log = logging.getLogger('go2rtc')

DEFAULT_PORT = 1984
# go2rtc.exe **只**从 external/bin 加载：源码树内不放任何可执行文件
# （曾经在 backend/core/core/ 存过一份完全相同的副本，已迁走，见 external/README.md）
GO2RTC_EXE = os.path.join(BIN_DIR, 'go2rtc.exe')
# go2rtc.yaml 运行时写入，放 data/ 下
GO2RTC_YAML = os.path.join(DATA_DIR, 'go2rtc.yaml')


def _get_default_hls_dir():
    """从配置读取 HLS 缓存目录"""
    cfg_paths = [
        SERVER_CONFIG_FILE,
        _PORTABLE_CONFIG,
    ]
    for path in cfg_paths:
        if os.path.exists(path):
            try:
                with open(path, 'r', encoding='utf-8') as f:
                    cfg = json.load(f)
                d = cfg.get('hls_cache_dir', '')
                if d:
                    return os.path.abspath(d) if not os.path.isabs(d) else d
            except Exception:
                pass
    return HUANCHUN_HLS_DIR


def _get_host_ip():
    """获取本机局域网 IP"""
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.settimeout(0.5)
        s.connect(('10.254.254.254', 1))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except Exception:
        return '127.0.0.1'


DEFAULT_HLS_DIR = _get_default_hls_dir()
HOST_IP = _get_host_ip()


class Go2RTCManager:
    """go2rtc 进程管理器 (单例)"""

    _instance = None
    _lock = threading.Lock()

    def __new__(cls):
        with cls._lock:
            if cls._instance is None:
                cls._instance = super().__new__(cls)
                cls._instance._initialized = False
            return cls._instance

    def __init__(self):
        if self._initialized:
            return
        self._initialized = True
        self.process = None
        self.port = DEFAULT_PORT
        self.running = False

    @property
    def is_available(self):
        if not self.running or not self.process:
            return False
        if self.process.poll() is not None:
            self.running = False
            return False
        return True

    @property
    def api_url(self):
        return f'http://127.0.0.1:{self.port}'

    @property
    def public_url(self):
        return f'http://{HOST_IP}:{self.port}'

    def _find_free_port(self, start=1984, end=1994):
        for port in range(start, end + 1):
            try:
                s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
                s.bind(('127.0.0.1', port))
                s.close()
                return port
            except OSError:
                continue
        return None

    def _write_config(self):
        """生成 go2rtc.yaml 配置文件，指向 HLS 缓存目录"""
        hls_dir = DEFAULT_HLS_DIR
        os.makedirs(hls_dir, exist_ok=True)

        config = {
            'api': {
                'listen': f':{self.port}',
                'cors': True,
            },
            'hls': {
                'listen': f':{self.port}',
            },
        }

        # 将 HLS 缓存目录注册为流式源
        # go2rtc 支持通过文件路径直接创建流
        # 格式: {视频ID} = 文件路径
        # 但我们不在这里预配置，通过 API 动态添加

        with open(GO2RTC_YAML, 'w', encoding='utf-8') as f:
            json.dump(config, f, indent=2)

        _log.info("go2rtc.yaml 已写入 (port=%d, hls_dir=%s)", self.port, hls_dir)

    def start(self, port=None):
        """启动 go2rtc 进程"""
        if self.running:
            return True

        exe_path = GO2RTC_EXE
        if not os.path.exists(exe_path):
            _log.warning("go2rtc.exe 未找到: %s", exe_path)
            return False

        p = port or self._find_free_port()
        if not p:
            _log.error("无法找到可用端口")
            return False

        self.port = p
        self._write_config()

        cmd = [exe_path, '--config', GO2RTC_YAML]

        try:
            self.process = subprocess.Popen(
                cmd,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == 'win32' else 0
            )

            for _ in range(10):
                if self.process.poll() is not None:
                    break
                try:
                    req = urllib.request.Request(f'{self.api_url}/api/streams')
                    resp = urllib.request.urlopen(req, timeout=1)
                    if resp.status == 200:
                        self.running = True
                        _log.info("go2rtc 已启动: %s:%d", HOST_IP, self.port)
                        return True
                except Exception:
                    time.sleep(0.2)

            if self.process.poll() is not None:
                out, err = self.process.communicate(timeout=1)
                _log.error("go2rtc 启动失败:\n%s\n%s",
                          out.decode('utf-8', errors='replace') if out else '',
                          err.decode('utf-8', errors='replace') if err else '')
                return False

            _log.warning("go2rtc 启动超时，仍尝试使用")
            self.running = True
            return True

        except FileNotFoundError:
            _log.warning("go2rtc.exe 未找到")
            return False
        except Exception as e:
            _log.error("启动 go2rtc 异常: %s", e)
            return False

    def stop(self):
        """停止 go2rtc 进程，并清理本项目残留的孤儿 go2rtc.exe。

        单独 terminate 只能杀掉本 manager 追踪的 Popen；当服务曾被强杀、
        手动启动过 go2rtc，或经 GUI 路径遗留时，会存在不归本 manager 管的
        进程，必须再按命令行定向清扫（只匹配本项目 go2rtc.yaml，不误杀其他软件）。
        """
        if self.process and self.process.poll() is None:
            try:
                self.process.terminate()
                self.process.wait(timeout=5)
                _log.info("go2rtc 已停止")
            except Exception:
                try:
                    self.process.kill()
                except Exception:
                    pass
        self.running = False
        self.process = None
        self._kill_orphans()

    def _kill_orphans(self):
        """清理不归本 manager 管理的本项目 go2rtc.exe 残留进程。

        用 wmic 枚举所有 go2rtc.exe（与 start.bat 同一套机制），仅当命令行
        同时命中『go2rtc 本体』与『本项目 go2rtc.yaml』才定向终止，
        避免误杀其他软件的 go2rtc 实例。
        """
        if sys.platform != 'win32':
            return
        try:
            out = subprocess.run(
                ['wmic', 'process', 'where', "name='go2rtc.exe'",
                 'get', 'ProcessId,CommandLine', '/format:list'],
                capture_output=True, text=True, timeout=5,
                creationflags=subprocess.CREATE_NO_WINDOW,
            ).stdout
        except Exception:
            return
        pid, cmd = '', ''
        for raw in (out or '').splitlines():
            line = raw.strip()
            if line.lower().startswith('commandline='):
                cmd = line[len('commandline='):]
            elif line.lower().startswith('processid='):
                pid = line[len('processid='):].strip()
            elif not line and pid:
                self._try_kill(pid, cmd)
                pid, cmd = '', ''
        if pid:
            self._try_kill(pid, cmd)

    def _try_kill(self, pid, cmd):
        if not pid or not cmd:
            return
        c = cmd.replace('\\', '/').lower()
        if 'go2rtc' not in c or GO2RTC_YAML.replace('\\', '/').lower() not in c:
            return
        try:
            subprocess.run(['taskkill', '/T', '/F', '/PID', pid],
                           capture_output=True, timeout=5,
                           creationflags=subprocess.CREATE_NO_WINDOW)
            _log.info("已清理孤儿 go2rtc 进程 pid=%s", pid)
        except Exception:
            pass

    def get_hls_urls(self, video_path):
        """获取视频的 HLS 播放 URL (通过 go2rtc)"""
        if not self.is_available:
            return None

        # go2rtc 支持直接传入文件路径生成 HLS 流:
        # http://go2rtc:1984/api/hls/{base64encode(video_path)}.m3u8
        # 但 go2rtc 需要先注册流，通过 API: POST /api/streams
        # 我们返回公网 IP 地址供其他设备访问
        return {
            'base_url': self.public_url,
            'api_url': self.api_url,
        }


# 全局单例
go2rtc = Go2RTCManager()
