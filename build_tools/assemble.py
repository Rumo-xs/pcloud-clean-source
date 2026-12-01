# -*- coding: utf-8 -*-
"""把 edist/app + edist/runtime + frontend/web 组装成绿色发布目录。

产物：`edist/Smedia-<version>/`
    smedia.bat / smedia.exe     启动器（thin launcher，只做 Popen，不含业务代码）
    app/                        Cython 产物
    runtime/                    解释器 + 核心依赖 + packs/
    frontend/web/               Jinja 模板与静态资源
    external/  mods/            空目录 + README（插件/模型，用户自备）
    VERSION                     各层版本
注意：**不创建 data/** —— 首次运行时由 ensure_dirs() 建，构建不接触用户数据。

用法：
    .venv/Scripts/python.exe build_tools/assemble.py
    .venv/Scripts/python.exe build_tools/assemble.py --exe   # 额外用 PyInstaller 打 smedia.exe
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import time

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
EDIST = os.path.join(PROJECT_ROOT, 'edist')
APP = os.path.join(EDIST, 'app')
RT = os.path.join(EDIST, 'runtime')
WEB = os.path.join(PROJECT_ROOT, 'frontend', 'web')
VERSION = '1.0.0'
DIST = os.path.join(EDIST, 'Smedia-' + VERSION)

BAT = r'''@echo off
chcp 65001 >nul
setlocal
set "ROOT=%~dp0"
set "ROOT=%ROOT:~0,-1%"
set "SMEDIA_HOME=%ROOT%"

rem 无参数 = 日常启动：交给 Electron 外壳，后端由它用 pythonw 无窗体拉起。
rem 这样双击后不会留下一个常驻的黑命令行窗口。
if "%~1"=="" (
    if exist "%ROOT%\ui\smedia-ui.exe" (
        start "" "%ROOT%\ui\smedia-ui.exe"
        exit /b 0
    )
)

rem 带参数 = CLI/诊断模式（--doctor / --serve 等），保留控制台输出
"%ROOT%\runtime\python.exe" "%ROOT%\runtime\boot.py" %*
exit /b %ERRORLEVEL%
'''

LAUNCHER = r'''# -*- coding: utf-8 -*-
"""smedia.exe 的实现体：**只做进程编排**，不含任何业务代码。

为什么不在 exe 里 import backend：exe 内置的 Python 与 runtime/ 是两套解释器，
业务 pyd 必须由 runtime/python.exe 加载（ABI 与 site 语义都在那边）。

职责：
  --headless / --no-window  → 直接前台跑后端（NAS / 开机自启）
  其他                      → 起后端（自动挑空闲端口）→ 等端口就绪 → 起 ui/smedia-ui.exe
                              → 窗口关闭后优雅停后端（CTRL_BREAK，失败再 taskkill /T）
"""
import json
import os
import socket
import subprocess
import sys
import time

CREATE_NEW_PROCESS_GROUP = 0x00000200

# PyInstaller --noconsole 下 sys.stderr 是 None，本文件里的 sys.stderr.write 会直接崩。
# 用空实现兜住，保证双击时没有黑窗也不会因为写日志而失败。
if sys.stderr is None:
    class _NullStream(object):
        def write(self, *_a):
            return 0
        def flush(self):
            pass
    sys.stderr = _NullStream()
if sys.stdout is None:
    sys.stdout = _NullStream()


def _root():
    if getattr(sys, 'frozen', False):
        return os.path.dirname(os.path.abspath(sys.executable))
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _arg(args, name, default=None):
    if name in args:
        i = args.index(name)
        if i + 1 < len(args):
            return args[i + 1]
    for a in args:
        if a.startswith(name + '='):
            return a.split('=', 1)[1]
    return default


def _port_free(port):
    s = socket.socket()
    try:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        s.bind(('0.0.0.0', port))
        return True
    except OSError:
        return False
    finally:
        s.close()


RESERVED_PORTS = (5001, 8090, 1984)   # stream_ws / webrtc / go2rtc：不能当主端口


def _configured_port(root):
    """读管理界面里保存的端口（server_config.json）。

    启动器必须在起后端**之前**知道端口，才能拼出窗口 URL；
    读不到就退回 5000。端口被占用时 _pick_port 会顺延，属于预期行为。
    """
    path = os.path.join(root, 'data', 'join', 'cx_join', 'server_config.json')
    try:
        with open(path, 'r', encoding='utf-8') as f:
            port = int(json.load(f).get('port') or 5000)
        return port if 1024 <= port <= 65535 else 5000
    except Exception:
        return 5000


def _pick_port(preferred):
    for p in range(preferred, preferred + 20):
        if p in RESERVED_PORTS:
            continue
        if _port_free(p):
            return p
    return preferred


def _wait_ready(port, proc, timeout=90.0):
    t0 = time.time()
    while time.time() - t0 < timeout:
        if proc.poll() is not None:
            return False
        s = socket.socket()
        s.settimeout(0.4)
        try:
            s.connect(('127.0.0.1', port))
            return True
        except OSError:
            time.sleep(0.35)
        finally:
            s.close()
    return False


def _stop(proc):
    if proc is None or proc.poll() is not None:
        return
    try:
        proc.send_signal(2 if os.name != 'nt' else 1)   # SIGINT / CTRL_C_EVENT
        proc.wait(timeout=8)
        return
    except Exception:
        pass
    try:
        subprocess.run(['taskkill', '/T', '/F', '/PID', str(proc.pid)],
                       capture_output=True)
    except Exception:
        try:
            proc.kill()
        except Exception:
            pass


def _sweep(root):
    """兜底清扫：杀掉所有可执行文件路径落在本安装目录内的进程。

    为什么必须有这一步：给后端发 CTRL_BREAK 时，它常常来不及跑 finally
    （实测 stream_ws 子进程会变成孤儿），而 `taskkill /T` 对"父进程已经退出"的树无效。
    按 exe 路径扫是唯一可靠、又不误伤系统上其他程序的收尾方式。
    """
    try:
        import psutil
    except Exception:
        return 0
    root_norm = os.path.normcase(os.path.abspath(root)) + os.sep
    me = os.getpid()
    killed = 0
    for proc in psutil.process_iter(['pid', 'exe']):
        try:
            exe = os.path.normcase(proc.info.get('exe') or '')
            if proc.pid == me or not exe.startswith(root_norm):
                continue
            proc.kill()
            killed += 1
        except Exception:
            pass
    return killed


def main():
    root = _root()
    py = os.path.join(root, 'runtime', 'python.exe')
    boot = os.path.join(root, 'runtime', 'boot.py')
    if not os.path.isfile(py):
        sys.stderr.write('[X] 缺少 runtime/python.exe\n')
        return 2

    args = sys.argv[1:]
    passthrough = [a for a in args if a in ('--doctor', '--version', '--help', '-h')]
    if passthrough:
        return subprocess.call([py, boot] + passthrough, cwd=root)

    no_window = ('--headless' in args) or ('--no-window' in args)
    if no_window:
        return subprocess.call([py, boot] + args, cwd=root)

    try:
        base = int(_arg(args, '--port', '') or 0) or _configured_port(root)
    except ValueError:
        base = _configured_port(root)
    port = _pick_port(base)

    backend_args = [a for a in args if a not in ('--ui', '--no-window')]
    backend_args += ['--port', str(port)]
    proc = subprocess.Popen([py, boot] + backend_args, cwd=root,
                            creationflags=CREATE_NEW_PROCESS_GROUP)
    url = 'http://127.0.0.1:%d' % port
    if not _wait_ready(port, proc, 120.0):
        sys.stderr.write('[X] 后端启动失败或超时\n')
        _stop(proc)
        return 3

    ui = os.path.join(root, 'ui', 'smedia-ui.exe')
    if not os.path.isfile(ui):
        import webbrowser
        webbrowser.open(url)
        return proc.wait()

    # 剥掉 ELECTRON_RUN_AS_NODE：某些 IDE/终端会全局设置它，
    # 一旦继承，smedia-ui.exe 会退化成纯 Node（`app` 为 undefined，静默退出）。
    env = {k: v for k, v in os.environ.items() if k.upper() != 'ELECTRON_RUN_AS_NODE'}
    env['SMEDIA_HOME'] = root
    env['SMEDIA_URL'] = url
    uiproc = subprocess.Popen([ui], cwd=os.path.join(root, 'ui'), env=env)
    try:
        uiproc.wait()
    except KeyboardInterrupt:
        pass
    _stop(proc)
    left = _sweep(root)
    if left:
        sys.stderr.write('[i] 已清理 %d 个残留子进程\n' % left)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
'''

EXTERNAL_README = '''# external/ —— 插件层（L2/L3）

与程序本体、模型权重互不绑定，可单独增删/替换，升级程序不覆盖本目录。

- `Plugin/<id>/head.json` + `plugin_src/`：插件（TTS / ASR / 影视源 / 外部书院）
- `bin/`：外部二进制（ffmpeg / go2rtc / aria2 等），缺失时对应能力降级

放置后重启 Smedia 生效。插件加载失败只影响该插件，主程序照常启动。
'''

MODS_README = '''# mods/ —— 模型层（L4）

模型权重不在安装包内，按需放到这里：

    mods/funasr_models/     Fun-ASR
    mods/whisper_models/    faster-whisper / openai-whisper
    mods/translate_models/  本地翻译
    mods/espcn_models/      超分

本目录缺失时程序仍可启动，本地识别/超分能力在设置页显示为「未安装」。
'''


def _copy_tree(src, dst, label):
    if not os.path.isdir(src):
        print('  [skip] %s 不存在: %s' % (label, src))
        return 0
    t = time.time()
    shutil.copytree(src, dst, dirs_exist_ok=True,
                    ignore=shutil.ignore_patterns('__pycache__', '*.pyc'))
    n = sum(len(f) for _r, _d, f in os.walk(dst))
    print('  %-10s %5d 文件  %5.1fs' % (label, n, time.time() - t))
    return n


SIDE_FILES = [
    'backend/_venv_guard.py',
    'backend/entry/stream_ws_server.py',
    'backend/entry/launcher.py',
    'src/__init__.py',
]


def sync_sidecars(dst_app):
    """把 `__init__.py` 与白名单桩文件从**源码树**同步进产物。

    为什么在 assemble 里做而不是只靠 cython_build：`cython_build --no-side`（增量重编）
    不会刷新这些文件，曾导致 routes/__init__.py 是旧的、新蓝图没注册（线上 404）。
    覆盖写不触发删除阈值（copy2 是截断写）。
    """
    n = 0
    for cur, dirs, names in os.walk(os.path.join(PROJECT_ROOT, 'backend')):
        dirs[:] = [d for d in dirs if d != '__pycache__']
        for name in names:
            if name != '__init__.py':
                continue
            src = os.path.join(cur, name)
            rel = os.path.relpath(src, PROJECT_ROOT)
            dst = os.path.join(dst_app, rel)
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            shutil.copy2(src, dst)
            n += 1
    for rel in SIDE_FILES:
        src = os.path.join(PROJECT_ROOT, rel)
        if not os.path.isfile(src):
            continue
        dst = os.path.join(dst_app, rel)
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        shutil.copy2(src, dst)
        n += 1
    return n


def build_exe():
    """用 PyInstaller 打 thin launcher（不含业务代码）。"""
    work = os.path.join(EDIST, 'build', 'pyi')
    os.makedirs(work, exist_ok=True)
    src = os.path.join(work, 'launcher_cli.py')
    with open(src, 'w', encoding='utf-8', newline='\n') as f:
        f.write(LAUNCHER)
    cmd = [sys.executable if os.path.basename(sys.executable).lower().startswith('python')
           else os.path.join(PROJECT_ROOT, '.venv', 'Scripts', 'python.exe'),
           '-m', 'PyInstaller', '--noconfirm', '--onefile', '--noconsole',
           '--name', 'smedia', '--distpath', work, '--workpath', os.path.join(work, 'w'),
           '--specpath', work, '--hidden-import', 'psutil', src]
    # 应用图标：和 Electron 壳共用同一份 ico，双击时不再是 PyInstaller 的默认图标
    icon = os.path.join(PROJECT_ROOT, 'ui', 'build', 'icon.ico')
    if os.path.isfile(icon):
        cmd += ['--icon', icon]
    else:
        print('  [warn] 找不到 ui/build/icon.ico，smedia.exe 将使用默认图标')
    print('  构建 smedia.exe ...')
    r = subprocess.run(cmd, cwd=work)
    exe = os.path.join(work, 'smedia.exe')
    if r.returncode == 0 and os.path.isfile(exe):
        shutil.copy2(exe, os.path.join(DIST, 'smedia.exe'))
        print('  smedia.exe  %.1f MB' % (os.path.getsize(exe) / 1e6))
        return True
    print('  [warn] PyInstaller 失败，保留 smedia.bat')
    return False


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument('--exe', action='store_true', help='额外用 PyInstaller 打 smedia.exe')
    args = ap.parse_args(argv)

    if not os.path.isdir(APP):
        raise SystemExit('缺少 edist/app，请先跑 build_tools/cython_build.py')
    if not os.path.isdir(RT):
        raise SystemExit('缺少 edist/runtime，请先跑 build_tools/stage_runtime.py')

    if os.path.isdir(DIST):
        # 不整目录改名/删除：本机策略会拒绝对含 data/ 的目录做 rename（WinError 5/32），
        # 而且删 660MB 目录会撞安全删除阈值。改为原地覆盖 + 清掉构建期日志。
        print('  [note] 目标已存在，原地覆盖（不动 data/）')
        for junk in os.listdir(DIST):
            if junk.endswith('.log'):
                try:
                    os.remove(os.path.join(DIST, junk))
                except OSError:
                    pass
    else:
        os.makedirs(DIST, exist_ok=True)

    print('组装 -> %s' % DIST)
    _copy_tree(APP, os.path.join(DIST, 'app'), 'app')
    print('  sidecars  %5d 文件  （__init__.py / 桩文件，从源码树同步）'
          % sync_sidecars(os.path.join(DIST, 'app')))
    _copy_tree(RT, os.path.join(DIST, 'runtime'), 'runtime')
    _copy_tree(WEB, os.path.join(DIST, 'frontend', 'web'), 'frontend')

    # Electron 壳：只复制 electron-builder 的 --dir 产物，不带 node_modules
    ui_src = os.path.join(PROJECT_ROOT, 'ui', 'release', 'win-unpacked')
    if os.path.isdir(ui_src):
        _copy_tree(ui_src, os.path.join(DIST, 'ui'), 'ui(electron)')
    else:
        print('  [skip] ui/release/win-unpacked 不存在（未打 Electron 壳）')

    for name, readme in (('external', EXTERNAL_README), ('mods', MODS_README)):
        d = os.path.join(DIST, name)
        os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, 'README.md'), 'w', encoding='utf-8', newline='\n') as f:
            f.write(readme)

    # 能力包目录（L2）：空目录也要在，--doctor 才显示"存在/可写"而不是"缺失"
    os.makedirs(os.path.join(DIST, 'runtime', 'packs'), exist_ok=True)
    os.makedirs(os.path.join(DIST, 'external', 'Plugin'), exist_ok=True)

    with open(os.path.join(DIST, 'smedia.bat'), 'w', encoding='utf-8', newline='\r\n') as f:
        f.write(BAT)
    if args.exe:
        build_exe()

    ver = {
        'product': 'Smedia',
        'version': VERSION,
        'layers': {
            'l1_program': {'app': 'cython-pyd', 'runtime': 'cpython-3.12.6',
                           'frontend': 'jinja', 'ui': 'electron'},
            'l2_packs': 'runtime/packs (可选，含 torch 等本地模型依赖)',
            'l3_plugins': 'external/Plugin',
            'l4_models': 'mods',
            'l5_data': 'data (首次运行创建)',
        },
        'built_at': time.strftime('%Y-%m-%dT%H:%M:%S'),
    }
    with open(os.path.join(DIST, 'VERSION'), 'w', encoding='utf-8', newline='\n') as f:
        json.dump(ver, f, ensure_ascii=False, indent=2)

    total = 0
    for cur, _d, names in os.walk(DIST):
        for n in names:
            p = os.path.join(cur, n)
            try:
                total += os.path.getsize(p)
            except OSError:
                pass
    print('-' * 60)
    print('完成：%s  (%.1f MB)' % (DIST, total / 1e6))
    print('启动：cd "%s" && smedia.bat --doctor' % DIST)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
