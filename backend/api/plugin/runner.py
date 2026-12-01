"""插件子进程执行器：以 JSON 契约运行外部 CLI。

外部应用契约（与插件的 CLI 手册一致）：
- 追加 `--json` 后 stdout 只输出一个 JSON 对象；
- 进度/日志/警告走 stderr；
- 输出 UTF-8；退出码 0=成功 / 1=业务错误 / 2=参数错误。
本模块负责进程生命周期管理（超时、取消杀进程树、stderr 收集、stdout JSON 解析），
不解析任何具体插件业务（业务解析在 plugins/* 适配模块）。
"""
from __future__ import annotations

import json
import locale
import logging
import os
import subprocess
import threading
import time
from typing import Callable, Optional

_log = logging.getLogger('plugin_runner')

MAX_STDERR_KEEP = 200          # 保留 stderr 最大行数
DEFAULT_ENCODING = 'utf-8'
KILL_WAIT_SECONDS = 5


def decode_output(raw: bytes) -> str:
    """子进程输出解码：UTF-8 优先，失败回退系统本地编码。

    为什么需要回退：Windows 下 Python 程序（含 PyInstaller 打包含 exe）在 stdout
    被重定向到管道时不会用 UTF-8，而是退回 cp936 —— 此时 JSON 信封本身合法，
    但所有中文字段会整片变成替换字符（曾把某引擎的 4 个音色名全变乱码）。
    """
    if not raw:
        return ''
    try:
        return raw.decode('utf-8')
    except UnicodeDecodeError:
        pass
    cands = []
    try:
        cands.append(locale.getpreferredencoding(False))
    except Exception:
        pass
    cands.extend(['gbk', 'cp936', 'utf-8'])
    for enc in cands:
        if not enc:
            continue
        try:
            return raw.decode(enc)
        except (UnicodeDecodeError, LookupError):
            continue
    return raw.decode('utf-8', errors='replace')


class PluginError(RuntimeError):
    """插件调用失败：code/exit_code/stderr 均可选，message 面向用户已整理。"""

    def __init__(self, message: str, *, exit_code: Optional[int] = None,
                 stderr: str = ''):
        super().__init__(message)
        self.exit_code = exit_code
        self.stderr = stderr


def _kill_tree(proc: subprocess.Popen) -> None:
    """终止子进程及其子进程树（Windows taskkill /T/F；其它平台组信号）。"""
    if proc.poll() is not None:
        return
    try:
        if os.name == 'nt':
            subprocess.run(
                ['taskkill', '/PID', str(proc.pid), '/T', '/F'],
                capture_output=True, timeout=KILL_WAIT_SECONDS,
            )
        else:
            import signal
            os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
    except Exception:
        try:
            proc.kill()
        except Exception:
            pass


def run_json(
    exe: str,
    *args: str,
    timeout: float = 60.0,
    log_tag: str = 'plugin',
    progress_cb: Optional[Callable[[str], None]] = None,
    cancelled_check: Optional[Callable[[], bool]] = None,
    unwrap: bool = True,
    raw_args: bool = False,
    env: Optional[dict] = None,
) -> dict:
    """以 JSON 契约运行外部命令，返回解析后的 dict。

    成功/失败均只返回 stdout 中 JSON 对象本身（含 ok 字段由调用方判定）；
    进程异常（找不到/超时/输出非法）抛 PluginError。
    stderr 会按行回调 progress_cb（若有）并追加到日志（前 MAX_STDERR_KEEP 行）。

    unwrap=True（默认）：返回 {ok:true, data:{...}} 信封里的 data（CLI 插件通用风格）；
    unwrap=False：直接返回整个 JSON 对象（xso / 平铺契约风格）。
    raw_args=True：不自动在命令尾追加 --json（用于「python xso.py search … --json」
    形态，--json 由调用方在 args 中显式提供）。
    env：子进程环境变量（None=继承父进程）；插件自身用 PATH/FFMPEG 等定位外部
    工具时，调用方可显式注入（如把 FFMPEG 指向项目自带 ffmpeg）。
    """
    if not os.path.isfile(exe):
        raise PluginError(f'可执行文件不存在: {exe}')
    cmd = [exe]
    cmd.extend(str(a) for a in args)
    if not raw_args:
        cmd.append('--json')
    _log.info('%s 执行: %s', log_tag, ' '.join(cmd))

    stderr_lines: list[str] = []
    stderr_lock = threading.Lock()

    def _append_stderr(line: str):
        with stderr_lock:
            stderr_lines.append(line)
            if len(stderr_lines) > MAX_STDERR_KEEP:
                del stderr_lines[:len(stderr_lines) - MAX_STDERR_KEEP]
        if progress_cb:
            try:
                progress_cb(line)
            except Exception:
                pass

    # stdout 缓冲（字节累积）。若不及时排空 stdout 管道，子进程写 >4KB
    # （Windows 匿名管道默认缓冲）就会永久阻塞——长转写 JSON 常达几十 KB，
    # 曾导致某插件 exe「转写完成但不退出、直到外层超时被杀」。
    stdout_chunks: list[bytes] = []
    stdout_lock = threading.Lock()

    def _read_stdout():
        try:
            while True:
                chunk = proc.stdout.read(65536)
                if not chunk:
                    break
                with stdout_lock:
                    stdout_chunks.append(chunk)
        except Exception:
            pass

    try:
        proc = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            stdin=subprocess.DEVNULL,
            cwd=os.path.dirname(exe) or None,
            env=env,
        )
    except OSError as e:
        raise PluginError(f'启动插件失败: {e}') from e

    # stderr 读取线程（防管道写满阻塞）
    def _reader():
        try:
            for raw in proc.stderr:
                line = decode_output(raw).rstrip('\r\n')
                if line:
                    _append_stderr(line)
        except Exception:
            pass

    t = threading.Thread(target=_reader, daemon=True)
    t.start()
    # stdout 同样立即排空（关键修复：进程常因大 JSON 写满管道而卡死）
    t_out = threading.Thread(target=_read_stdout, daemon=True)
    t_out.start()

    deadline = time.monotonic() + max(timeout, 1.0)
    timed_out = False
    while proc.poll() is None:
        if cancelled_check and cancelled_check():
            _kill_tree(proc)
            proc.wait(timeout=KILL_WAIT_SECONDS)
            raise PluginError('任务已被取消', exit_code=-1,
                              stderr='\n'.join(stderr_lines))
        if time.monotonic() > deadline:
            timed_out = True
            _kill_tree(proc)
            proc.wait(timeout=KILL_WAIT_SECONDS)
            break
        time.sleep(0.1)

    # 等两个管道读线程收尾（kill 后管道 EOF，读线程很快结束）
    t.join(timeout=5)
    t_out.join(timeout=5)
    with stdout_lock:
        raw_stdout_bytes = b''.join(stdout_chunks)
    raw_stdout = decode_output(raw_stdout_bytes)
    stderr_text = '\n'.join(stderr_lines)

    def _parse_stdout(raise_on_missing: bool, unwrap: bool = True):
        """尝试解析 stdout JSON；成功返回 data，失败按需抛错。"""
        raw = (raw_stdout or '').strip()
        if not raw:
            if raise_on_missing:
                raise PluginError(
                    f'插件未返回 JSON（退出码 {proc.returncode}）',
                    exit_code=proc.returncode, stderr=stderr_text,
                )
            return None
        try:
            obj = json.loads(raw)
        except json.JSONDecodeError as e:
            if raise_on_missing:
                raise PluginError(
                    f'插件输出不是合法 JSON: {e}',
                    exit_code=proc.returncode, stderr=stderr_text,
                ) from e
            return None
        if not isinstance(obj, dict):
            if raise_on_missing:
                raise PluginError('插件输出 JSON 顶层应为对象',
                                  exit_code=proc.returncode, stderr=stderr_text)
            return None
        if not obj.get('ok'):
            err = str(obj.get('error') or '未知错误')
            hint = stderr_text.strip()
            if hint and len(hint) > 200:
                hint = hint[-200:]
            if hint:
                err = f'{err}（{hint}）'
            if raise_on_missing:
                raise PluginError(err, exit_code=proc.returncode, stderr=stderr_text)
            return None
        if not unwrap:
            return obj
        return obj.get('data') or {}

    if timed_out:
        # 兜底：进程到点未退出，但 stdout 已包含完整 ok JSON（如“写完结果后未退出”）
        # → 视为成功，不丢结果；否则才报超时。
        data = _parse_stdout(raise_on_missing=False, unwrap=unwrap)
        if data is not None:
            _log.warning('%s: 进程超时但 stdout 结果完整，按成功处理', log_tag)
            return data
        raise PluginError(
            f'插件执行超时（>{timeout:.0f}s）。可尝试改用较短音频或在插件管理页检查服务',
            exit_code=None, stderr=stderr_text,
        )

    return _parse_stdout(raise_on_missing=True, unwrap=unwrap)


def run_stdin(
    exe: str,
    *args: str,
    stdin_text: str = '',
    timeout: float = 60.0,
    log_tag: str = 'plugin',
    progress_cb: Optional[Callable[[str], None]] = None,
    cancelled_check: Optional[Callable[[], bool]] = None,
) -> str:
    """以管道脚本驱动交互式命令，返回完整 stdout 文本（人读格式，调用方自行解析）。

    用于无 --json 契约的子命令（如 xso browse 书库浏览）：stdin_text 按
    「一行一个指令」喂给子进程，写完即关闭 stdin。stdout/stderr 排空与
    超时/取消杀树逻辑与 run_json 相同；不做任何 JSON 解析。
    """
    if not os.path.isfile(exe):
        raise PluginError(f'可执行文件不存在: {exe}')
    cmd = [exe]
    cmd.extend(str(a) for a in args)
    _log.info('%s 执行(stdin %dB): %s', log_tag, len(stdin_text), ' '.join(cmd))

    stderr_lines: list[str] = []
    stderr_lock = threading.Lock()

    def _append_stderr(line: str):
        with stderr_lock:
            stderr_lines.append(line)
            if len(stderr_lines) > MAX_STDERR_KEEP:
                del stderr_lines[:len(stderr_lines) - MAX_STDERR_KEEP]
        if progress_cb:
            try:
                progress_cb(line)
            except Exception:
                pass

    stdout_chunks: list[bytes] = []
    stdout_lock = threading.Lock()

    def _read_stdout():
        try:
            while True:
                chunk = proc.stdout.read(65536)
                if not chunk:
                    break
                with stdout_lock:
                    stdout_chunks.append(chunk)
        except Exception:
            pass

    try:
        proc = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            stdin=subprocess.PIPE,
            cwd=os.path.dirname(exe) or None,
        )
    except OSError as e:
        raise PluginError(f'启动插件失败: {e}') from e

    try:
        proc.stdin.write(stdin_text.encode(DEFAULT_ENCODING))
        proc.stdin.flush()
    except Exception:
        pass
    finally:
        try:
            proc.stdin.close()
        except Exception:
            pass

    def _reader():
        try:
            for raw in proc.stderr:
                line = decode_output(raw).rstrip('\r\n')
                if line:
                    _append_stderr(line)
        except Exception:
            pass

    t = threading.Thread(target=_reader, daemon=True)
    t.start()
    t_out = threading.Thread(target=_read_stdout, daemon=True)
    t_out.start()

    deadline = time.monotonic() + max(timeout, 1.0)
    timed_out = False
    while proc.poll() is None:
        if cancelled_check and cancelled_check():
            _kill_tree(proc)
            proc.wait(timeout=KILL_WAIT_SECONDS)
            raise PluginError('任务已被取消', exit_code=-1,
                              stderr='\n'.join(stderr_lines))
        if time.monotonic() > deadline:
            timed_out = True
            _kill_tree(proc)
            proc.wait(timeout=KILL_WAIT_SECONDS)
            break
        time.sleep(0.1)

    t.join(timeout=5)
    t_out.join(timeout=5)
    with stdout_lock:
        raw_stdout = decode_output(b''.join(stdout_chunks))
    stderr_text = '\n'.join(stderr_lines)

    if timed_out:
        raise PluginError(
            f'插件执行超时（>{timeout:.0f}s）',
            exit_code=proc.returncode, stderr=stderr_text,
        )
    return raw_stdout
