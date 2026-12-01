"""超分服务管理：启动 / 停止 PC 端 ESPCN 推流子进程，并汇报状态。

单一职责：
  - 以子进程方式拉起 backend.superres_stream.main（WebRTC 推流服务）
  - 仅用标准库（subprocess / threading / os / json / urllib），保证本模块零重依赖
  - 监控子进程存活；进程退出自动置空
  - 通过 urllib 代理子进程的 /stats 接口（不引入 requests）

子进程负责实际的 ESPCN 推理与 WebRTC 推流；
本模块只负责生命周期管理与状态透传。
"""
from __future__ import annotations

import os
import sys
import json
import time
import threading
import subprocess
import urllib.request
import urllib.error
import logging

logger = logging.getLogger('superres.service')

_REPO_ROOT = os.path.dirname(os.path.dirname(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

# 单例状态
_lock = threading.Lock()
_process = None
_config = {}
_monitor = None
_log_path = os.path.join(_REPO_ROOT, 'mods', 'espcn_models', '.superres.log')


def _resolve_model_file(model_id: str):
    from .model_manager import resolve_weight_file
    return resolve_weight_file(model_id)


def start(source: str, model_id: str, scale: int = 2, device: str = 'cuda',
          backend: str = 'auto', fps: int = 30, max_width: int = 0,
          port: int = 8080) -> dict:
    """启动超分推流子进程。返回 {success, port, error}。"""
    global _process, _config, _monitor
    if not source:
        return {"success": False, "error": "未提供视频源（source）"}
    if not model_id:
        return {"success": False, "error": "未选择模型"}

    weight = _resolve_model_file(model_id)
    if not weight:
        return {"success": False, "error": f"模型 [{model_id}] 未安装或找不到权重文件"}

    with _lock:
        if _process is not None and _process.poll() is None:
            stop()

        cmd = [
            sys.executable, '-m', 'backend.superres_stream.main',
            '--source', source,
            '--model', weight,
            '--scale', str(scale),
            '--device', device,
            '--backend', backend,
            '--fps', str(fps),
            '--max-width', str(max_width),
            '--port', str(port),
        ]
        env = dict(os.environ)
        env['PYTHONPATH'] = _REPO_ROOT + os.pathsep + env.get('PYTHONPATH', '')

        try:
            os.makedirs(os.path.dirname(_log_path), exist_ok=True)
            _process = subprocess.Popen(
                cmd, cwd=_REPO_ROOT, env=env,
                stdout=open(_log_path, 'a', encoding='utf-8'),
                stderr=subprocess.STDOUT,
            )
        except Exception as e:  # noqa: BLE001
            return {"success": False, "error": f"启动失败: {str(e)[:160]}"}

        _config = {
            'source': source, 'model_id': model_id, 'weight': weight,
            'scale': scale, 'device': device, 'backend': backend,
            'fps': fps, 'max_width': max_width, 'port': port,
            'pid': _process.pid, 'started_at': time.time(),
        }
        _monitor = threading.Thread(target=_watch, name='sr-watch', daemon=True)
        _monitor.start()
        logger.info("超分子进程已启动 pid=%s port=%s", _process.pid, port)
        return {"success": True, "port": port, "pid": _process.pid}


def _watch():
    global _process
    p = _process
    if p is None:
        return
    p.wait()
    with _lock:
        if _process is p:
            logger.warning("超分子进程已退出 (pid=%s)", p.pid)
            _process = None


def stop() -> dict:
    global _process
    with _lock:
        p = _process
        if p is None:
            return {"success": True, "stopped": False}
        try:
            p.terminate()
            try:
                p.wait(timeout=8)
            except subprocess.TimeoutExpired:
                p.kill()
        except Exception as e:  # noqa: BLE001
            return {"success": False, "error": str(e)[:160]}
        _process = None
    return {"success": True, "stopped": True}


def is_running() -> bool:
    with _lock:
        return _process is not None and _process.poll() is None


def status() -> dict:
    with _lock:
        base = dict(_config)
    base['running'] = is_running()
    if base.get('started_at'):
        base['uptime'] = int(time.time() - base['started_at'])
    base['stats'] = _fetch_stats(base.get('port')) if base.get('running') else None
    return base


def _fetch_stats(port) -> dict | None:
    if not port:
        return None
    url = f"http://127.0.0.1:{port}/stats"
    try:
        with urllib.request.urlopen(url, timeout=2) as resp:
            return json.loads(resp.read().decode('utf-8'))
    except (urllib.error.URLError, ValueError, OSError):
        return None
