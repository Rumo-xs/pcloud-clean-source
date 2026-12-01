# -*- coding: utf-8 -*-
"""服务管理器：启动 / 停止 / 重启 / 状态查询，start.bat 的全部逻辑实现。

用法：
    python manage.py            交互菜单（双击 start.bat 进入的就是这个）
    python manage.py start      清理残留后启动服务（独立控制台窗口）
    python manage.py stop       三层清理：服务窗口包装进程 → 端口监听 → 命令行兜底
    python manage.py restart    停止（等 2 秒）后再启动
    python manage.py status     窗口 + 端口 双重状态检测
"""
import os
import socket
import subprocess
import sys
import time

import psutil

PROJECT_ROOT = os.path.dirname(os.path.abspath(__file__))
VENV_PYTHON = os.path.join(PROJECT_ROOT, '.venv', 'Scripts', 'python.exe')
PYVENV_CFG = os.path.join(PROJECT_ROOT, '.venv', 'pyvenv.cfg')
GO2RTC_YAML_MARK = os.path.join('data', 'go2rtc.yaml')  # 本项目专属配置，用于精确识别

WIN_TITLE = 'PyCloud-Server'
SRV_PORT = 5000
# 启动含 torch/模型/刮削索引同步，实测冷启动约 55~70s 才 bind 端口；
# 原 30s 会让 manage.py start 报「未就绪」假失败（服务其实稍后才起来）。
PORT_WAIT_SECONDS = 120


# ---------- venv 自包含校验 ----------

def check_venv():
    """校验 .venv 完整性：Scripts 解释器 + 内置 base 解释器 + 版本一致性。"""
    if not os.path.isfile(VENV_PYTHON):
        print('[X] venv not found: %s' % VENV_PYTHON)
        print('    Run: python -m venv .venv')
        print('    Then: .venv\\Scripts\\pip install -r requirements.txt')
        return False
    base_python = os.path.join(PROJECT_ROOT, '.venv', 'base', 'python.exe')
    if not os.path.isfile(base_python):
        print('[X] venv base python not found: %s' % base_python)
        print('    修复：把一套 Python 3.12 安装目录整体复制为 .venv\\base，')
        print('    并确认 .venv\\pyvenv.cfg 的 home 指向 .venv\\base 绝对路径。')
        return False
    venv_ver = _venv_version()
    cfg_ver = _cfg_version()
    if venv_ver and cfg_ver and venv_ver != cfg_ver:
        print('[!] base version mismatch: pyvenv.cfg=%s, venv=%s' % (cfg_ver, venv_ver))
    print('[+] venv OK: %s' % (venv_ver or 'unknown'))
    return True


def _venv_version():
    try:
        out = subprocess.run(
            [VENV_PYTHON, '--version'], capture_output=True, text=True, timeout=15
        )
        return out.stdout.strip().split()[-1] if out.stdout else None
    except Exception:
        return None


def _cfg_version():
    try:
        with open(PYVENV_CFG, encoding='utf-8') as fh:
            for line in fh:
                if line.strip().startswith('version'):
                    return line.split('=', 1)[1].strip()
    except OSError:
        pass
    return None


# ---------- 状态检测 ----------

def port_listener_pid():
    """返回监听 SRV_PORT 的进程 PID，未监听返回 None。"""
    try:
        for conn in psutil.net_connections(kind='tcp'):
            if conn.status == psutil.CONN_LISTEN and conn.laddr.port == SRV_PORT:
                return conn.pid
    except psutil.AccessDenied:
        pass
    return None


def status_text():
    pid = port_listener_pid()
    if pid:
        return 'running (pid %s, port %d)' % (pid, SRV_PORT), pid
    return 'stopped', None


# ---------- 进程清理 ----------

def _iter_targets():
    """枚举所有属于本项目的服务进程（含三层：cmd 包装、python 服务、go2rtc）。

    匹配原则：命令行里出现本项目专属路径/入口，避免误杀同名软件与其他项目。
    不能按窗口标题杀：Windows Terminal 下标题归属宿主进程，会连带其他终端标签。
    """
    myself = os.getpid()
    for proc in psutil.process_iter(['pid', 'name', 'cmdline']):
        try:
            name = (proc.info['name'] or '').lower()
            cmdline = ' '.join(proc.info['cmdline'] or [])
            if proc.info['pid'] == myself or not cmdline:
                continue
            if name == 'cmd.exe' and 'web_main.py' in cmdline:
                yield proc  # [1/3] 服务窗口的 cmd /k 包装进程
            elif name == 'python.exe' and any(
                mark in cmdline for mark in ('web_main.py', 'stream_ws', 'launcher.py')
            ) and PROJECT_ROOT in cmdline:
                yield proc  # [3/3] python 服务进程
            elif name == 'go2rtc.exe' and 'go2rtc' in cmdline and (
                GO2RTC_YAML_MARK in cmdline or 'go2rtc.yaml' in cmdline
            ):
                yield proc  # [3/3] go2rtc（仅本项目 yaml）
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue


def _kill_tree(proc):
    """先杀子进程树再杀自身，等价于 taskkill /T /F。"""
    try:
        children = proc.children(recursive=True)
        for child in children:
            try:
                child.kill()
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                pass
        proc.kill()
    except (psutil.NoSuchProcess, psutil.AccessDenied):
        pass


def wait_port_free(timeout=20):
    deadline = time.time() + timeout
    while time.time() < deadline:
        if port_listener_pid() is None:
            return True
        time.sleep(1)
    return port_listener_pid() is None


def stop():
    """三层清理：窗口包装进程 → 端口监听进程 → 命令行兜底（含 go2rtc）。"""
    print('    [1-3] matching & killing project processes...')
    killed = 0
    for proc in list(_iter_targets()):
        print('        kill pid %d (%s)' % (proc.pid, proc.name()))
        _kill_tree(proc)
        killed += 1
    # 端口层兜底：覆盖命令行不含标记但占用端口的残留进程
    pid = port_listener_pid()
    if pid and pid != os.getpid():
        try:
            proc = psutil.Process(pid)
            print('        kill port listener pid %d (%s)' % (pid, proc.name()))
            _kill_tree(proc)
            killed += 1
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            pass
    print('    waiting for port %d release...' % SRV_PORT)
    ok = wait_port_free()
    print('    [+] cleanup done (%d killed, port %s)' % (
        killed, 'free' if ok else 'STILL BUSY'))
    return ok


# ---------- 启动 ----------

# 服务子进程必须清掉的解释器级环境变量。
# 理由：PYTHONPATH / PYTHONSTARTUP / PYTHONHOME 会从**调用方**继承进服务进程。
# 实测踩坑（2026-09-22）：在带 PYTHONPATH 的 shell（如 IDE / Agent 终端）里执行
# manage.py start，服务会加载调用方注入的 sitecustomize.py，其 os.remove 劫持
# 在启动期批量清理临时文件时触发 SystemExit(1) —— 服务窗口一闪即退，且**没有任何
# 错误输出**（日志停在启动中途），极难排查。服务进程只应依赖项目自带 venv。
_ENV_STRIP = ('PYTHONPATH', 'PYTHONSTARTUP', 'PYTHONHOME', 'PYTHONUSERBASE')


def _clean_env():
    env = dict(os.environ)
    for k in _ENV_STRIP:
        env.pop(k, None)
    return env


def start():
    text, pid = status_text()
    if pid:
        print('[!] Already %s' % text)
        return False
    stop()  # 清理残留，防端口抢占
    print('[*] Starting server (window: %s)...' % WIN_TITLE)
    # cmd /k + title：服务在独立控制台窗口运行，异常退出时窗口保留便于诊断；
    # cwd 已是项目根，用相对路径避免嵌套引号（Popen 会把内层 " 转义成 \" 导致 cmd 解析失败）
    # CREATE_BREAKAWAY_FROM_JOB：脱离启动器所在的 Job Object。否则从 IDE / Agent
    # 终端 / 计划任务里启动时，启动器一退出服务就被连带回收（表现为「启动成功但
    # 几十秒后端口消失、日志无报错」）。若 Job 不允许 breakaway 则创建失败，降级重试。
    cmd = ['cmd', '/k', 'title %s & chcp 65001 >nul & .venv\\Scripts\\python.exe web_main.py' % WIN_TITLE]
    _flags = subprocess.CREATE_NEW_CONSOLE | getattr(subprocess, 'CREATE_BREAKAWAY_FROM_JOB', 0)
    try:
        subprocess.Popen(cmd, creationflags=_flags, cwd=PROJECT_ROOT, env=_clean_env())
    except OSError:
        subprocess.Popen(cmd, creationflags=subprocess.CREATE_NEW_CONSOLE,
                         cwd=PROJECT_ROOT, env=_clean_env())
    print('[*] Waiting for port %d ready...' % SRV_PORT)
    deadline = time.time() + PORT_WAIT_SECONDS
    while time.time() < deadline:
        pid = port_listener_pid()
        if pid:
            print('[+] Started OK: running (pid %s, port %d)' % (pid, SRV_PORT))
            return True
        time.sleep(1)
    print('[X] Port %d not ready in %ds, check the %s window' % (SRV_PORT, PORT_WAIT_SECONDS, WIN_TITLE))
    return False


# ---------- 命令入口 ----------

def restart():
    print('[*] Restarting...')
    stop()
    time.sleep(2)
    return start()


def show_status():
    text, pid = status_text()
    print('  Port  %d : %s' % (SRV_PORT, 'pid %s' % pid if pid else 'not listening'))
    print('  Overall : %s' % text)


MENU = """
============================================================
  PyCloud Media Server - Console
============================================================
  [1] Start    [2] Stop    [3] Restart    [4] Status    [0] Exit
------------------------------------------------------------"""


def menu():
    while True:
        print(MENU)
        print('  Status: %s' % status_text()[0])
        choice = input('Select: ').strip()
        if choice == '1':
            start()
        elif choice == '2':
            stop()
        elif choice == '3':
            restart()
        elif choice == '4':
            show_status()
        elif choice == '0':
            return
        else:
            print('Invalid input')


def main():
    if not check_venv():
        sys.exit(2)
    cmd = sys.argv[1] if len(sys.argv) > 1 else ''
    if cmd == 'start':
        sys.exit(0 if start() else 1)
    if cmd == 'stop':
        sys.exit(0 if stop() else 1)
    if cmd == 'restart':
        sys.exit(0 if restart() else 1)
    if cmd == 'status':
        show_status()
        sys.exit(0)
    menu()


if __name__ == '__main__':
    main()
