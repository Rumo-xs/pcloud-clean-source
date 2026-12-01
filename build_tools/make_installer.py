# -*- coding: utf-8 -*-
"""把发布目录打成单文件安装包 `Smedia-Setup-<ver>.exe`。

原理（不依赖 Inno/NSIS —— 本机没有，也不想去装）：
    1. 载荷压成 `payload.zip`（deflate）；
    2. `installer_stub.py` 用 PyInstaller 打成 ~12MB 的控制台/GUI stub；
    3. stub.exe + payload.zip **首尾拼接**。
运行期 `zipfile.ZipFile(sys.executable)` 能从 exe 末尾读 zip
（ZIP 格式允许前面有任意前缀数据），所以载荷不会被二次压缩，
也能边解边报进度，不需要先解包到临时目录。

用法：
    .venv/Scripts/python.exe build_tools/make_installer.py
    .venv/Scripts/python.exe build_tools/make_installer.py --src <目录> --out <exe>   # 小载荷自测
"""
from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import time
import zipfile

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DIST = os.path.join(PROJECT_ROOT, 'edist', 'Smedia-1.0.0')
WORK = os.path.join(PROJECT_ROOT, 'edist', 'build', 'installer')
VERSION = '1.0.0'

# 这些目录/文件**不进安装包**：
#   data/      —— 运行期生成（含管理员密码哈希、API Key、用户数据），装完第一次启动会重建
#   huanchun/  —— 运行时缓存
#   *.log      —— 构建/调试日志
EXCLUDE_DIRS = {'data', 'huanchun', '__pycache__', '.git'}
EXCLUDE_EXT = {'.log', '.pyc', '.pyo'}

# 路径级排除（相对 src 的前缀）。仅按目录名排除不够，这个插件必须整目录剔除：
# 合规要求——迅雷字幕源只能以「用户自行侧载」的形式存在，
# 一旦随安装包分发，等于换个形式内嵌，等于没改。
EXCLUDE_REL_PREFIX = {
    os.path.join('external', 'Plugin', 'xunlei_subtitle'),
    os.path.join('external', 'bin', '_disabled'),
}


def build_payload(src: str, out_zip: str) -> tuple[int, int]:
    files = 0
    raw = 0
    t0 = time.time()
    with zipfile.ZipFile(out_zip, 'w', zipfile.ZIP_DEFLATED, compresslevel=6) as z:
        for cur, dirs, names in os.walk(src):
            dirs[:] = [d for d in dirs if d not in EXCLUDE_DIRS]
            for name in names:
                if os.path.splitext(name)[1].lower() in EXCLUDE_EXT:
                    continue
                path = os.path.join(cur, name)
                rel = os.path.relpath(path, src)
                if any(rel == p or rel.startswith(p + os.sep) for p in EXCLUDE_REL_PREFIX):
                    continue
                z.write(path, rel, compress_type=zipfile.ZIP_DEFLATED)
                files += 1
                raw += os.path.getsize(path)
    packed = os.path.getsize(out_zip)
    print('  载荷 %d 个文件  %.1f MB → 压缩后 %.1f MB  (%.0fs)'
          % (files, raw / 1e6, packed / 1e6, time.time() - t0))
    return files, packed


def build_stub(out_exe: str) -> str:
    src = os.path.join(PROJECT_ROOT, 'build_tools', 'installer_stub.py')
    work = os.path.join(WORK, 'pyi')
    os.makedirs(work, exist_ok=True)
    cmd = [sys.executable, '-m', 'PyInstaller', '--noconfirm', '--onefile', '--windowed',
           '--name', 'smedia-setup', '--distpath', work, '--workpath',
           os.path.join(work, 'w'), '--specpath', work, src]
    print('  构建 stub ...')
    r = subprocess.run(cmd, cwd=work, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    if r.returncode != 0:
        tail = r.stdout.decode('utf-8', 'replace').splitlines()[-12:]
        raise SystemExit('PyInstaller 失败:\n' + '\n'.join(tail))
    exe = os.path.join(work, 'smedia-setup.exe')
    if not os.path.isfile(exe):
        raise SystemExit('stub 未生成')
    shutil.copy2(exe, out_exe)
    print('  stub %.1f MB' % (os.path.getsize(exe) / 1e6))
    return out_exe


def concat(stub: str, payload: str, out: str) -> None:
    with open(out, 'wb') as f:
        for part in (stub, payload):
            with open(part, 'rb') as src:
                shutil.copyfileobj(src, f, 1024 * 1024)
    print('  安装包 %.1f MB' % (os.path.getsize(out) / 1e6))


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument('--src', default=DIST, help='要打包的目录（默认发布目录）')
    ap.add_argument('--out', default=os.path.join(PROJECT_ROOT, 'edist',
                                                  'Smedia-Setup-%s.exe' % VERSION))
    args = ap.parse_args(argv)

    if not os.path.isdir(args.src):
        raise SystemExit('源目录不存在: %s' % args.src)
    os.makedirs(WORK, exist_ok=True)

    payload = os.path.join(WORK, 'payload.zip')
    stub = os.path.join(WORK, 'stub.exe')
    print('构建安装包：%s' % args.src)
    build_payload(args.src, payload)
    build_stub(stub)
    concat(stub, payload, args.out)
    print('完成：%s' % args.out)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
