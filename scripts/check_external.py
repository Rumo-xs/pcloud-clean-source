# -*- coding: utf-8 -*-
"""external/ 资产安全校验（三道检查）。

A. **源码树零二进制**：backend / frontend / src / scripts / tools 下不得出现
   .exe / .dll / .so / .dylib / .pyd（历史事故：backend/core/core/go2rtc.exe 19.7MB 入库半年）。
B. **external/bin 完整性**：顶层 *.exe 的 sha256 必须与 bin/MANIFEST.sha256 一致
   （防被替换成别的二进制 / 传输损坏）。
C. **插件目录契约**：head.json 的 id 必须等于目录名；声明的 ui.assets 目录必须存在。

用法：
    .venv\\Scripts\\python.exe scripts\\check_external.py           # 检查（有违规 → 退出码 1）
    .venv\\Scripts\\python.exe scripts\\check_external.py --update  # 记录当前 bin/ 的 sha256 基线
    .venv\\Scripts\\python.exe scripts\\check_external.py --quiet   # 只报问题
"""
from __future__ import annotations

import hashlib
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

EXTERNAL = os.path.join(ROOT, 'external')
BIN_DIR = os.path.join(EXTERNAL, 'bin')
PLUGIN_DIR = os.path.join(EXTERNAL, 'Plugin')
MANIFEST = os.path.join(BIN_DIR, 'MANIFEST.sha256')

# 源码树：这些目录下出现二进制即违规
SOURCE_DIRS = ['backend', 'frontend', 'src', 'scripts', 'tools']
BIN_EXT = ('.exe', '.dll', '.so', '.dylib', '.pyd')
SKIP_DIRS = {'__pycache__', 'node_modules', '.venv', '.git', '.trash', 'vendor'}

problems: list = []


def sha256_of(path: str) -> str:
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for chunk in iter(lambda: f.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()


def check_source_tree() -> None:
    """A. 源码树不得有可执行文件。"""
    for d in SOURCE_DIRS:
        base = os.path.join(ROOT, d)
        if not os.path.isdir(base):
            continue
        for dp, dn, fn in os.walk(base):
            dn[:] = [x for x in dn if x not in SKIP_DIRS]
            for name in fn:
                if name.lower().endswith(BIN_EXT):
                    rel = os.path.relpath(os.path.join(dp, name), ROOT).replace('\\', '/')
                    problems.append('源码树内出现二进制: %s' % rel)


def bin_exes() -> list:
    if not os.path.isdir(BIN_DIR):
        return []
    return sorted(n for n in os.listdir(BIN_DIR)
                  if n.lower().endswith('.exe') and os.path.isfile(os.path.join(BIN_DIR, n)))


def write_manifest() -> int:
    """--update：记录当前 bin/ 顶层 exe 的 sha256。"""
    lines = []
    for name in bin_exes():
        lines.append('%s  %s' % (sha256_of(os.path.join(BIN_DIR, name)), name))
    os.makedirs(BIN_DIR, exist_ok=True)
    with open(MANIFEST, 'w', encoding='utf-8', newline='\n') as f:
        f.write('# external/bin 二进制完整性基线（scripts/check_external.py --update 生成）\n')
        f.write('# 格式: sha256  filename\n')
        f.write('\n'.join(lines) + ('\n' if lines else ''))
    print('[update] 已记录 %d 个二进制 → %s' % (len(lines), os.path.relpath(MANIFEST, ROOT)))
    return 0


def load_manifest() -> dict:
    if not os.path.isfile(MANIFEST):
        return {}
    out = {}
    with open(MANIFEST, 'r', encoding='utf-8') as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith('#'):
                continue
            parts = line.split('  ', 1)
            if len(parts) == 2:
                out[parts[1].strip()] = parts[0].strip()
    return out


def check_bin() -> None:
    """B. bin/ 顶层 exe 与基线一致。"""
    if not os.path.isdir(BIN_DIR):
        problems.append('external/bin 不存在（缺少第三方工具目录）')
        return
    manifest = load_manifest()
    exes = bin_exes()
    if not exes:
        problems.append('external/bin 下没有任何 exe（工具未部署？）')
        return
    if not manifest:
        problems.append('缺少 external/bin/MANIFEST.sha256（先跑一次 --update 建立基线）')
        return
    for name in exes:
        want = manifest.get(name)
        got = sha256_of(os.path.join(BIN_DIR, name))
        if want is None:
            problems.append('bin 中有未登记基线的新二进制: %s' % name)
        elif want != got:
            problems.append('bin 二进制与基线不一致（可能被替换/损坏）: %s' % name)
    for name in manifest:
        if name not in exes:
            problems.append('基线里登记但文件已缺失: %s' % name)


def check_plugins() -> None:
    """C. 插件目录与 head.json 契约一致。"""
    if not os.path.isdir(PLUGIN_DIR):
        return
    for entry in sorted(os.listdir(PLUGIN_DIR)):
        pdir = os.path.join(PLUGIN_DIR, entry)
        if not os.path.isdir(pdir) or entry.startswith('.'):
            continue
        head = os.path.join(pdir, 'head.json')
        legacy = os.path.join(pdir, 'plugin.json')
        mf = head if os.path.isfile(head) else (legacy if os.path.isfile(legacy) else '')
        if not mf:
            problems.append('插件缺少 head.json: %s' % entry)
            continue
        try:
            with open(mf, 'r', encoding='utf-8') as f:
                data = json.load(f)
        except Exception as e:
            problems.append('插件清单无法解析: %s (%s)' % (entry, e))
            continue
        pid = str(data.get('id') or '').strip()
        if pid != entry:
            problems.append('插件 id 与目录名不一致: %s != %s' % (pid, entry))
        ui = data.get('ui') if isinstance(data.get('ui'), dict) else {}
        assets = str(ui.get('assets') or '').strip('/')
        if assets and not os.path.isdir(os.path.join(pdir, assets)):
            problems.append('插件声明的 ui.assets 目录不存在: %s/%s' % (entry, assets))
        for e in ui.get('entries') or []:
            if not isinstance(e, dict):
                continue
            rel = str(e.get('path') or '').strip('/')
            if rel and assets and not os.path.isfile(os.path.join(pdir, assets, rel)):
                problems.append('插件 ui.entries 指向的文件不存在: %s/%s/%s' % (entry, assets, rel))


def main() -> int:
    argv = sys.argv[1:]
    if '--update' in argv:
        return write_manifest()

    quiet = '--quiet' in argv
    check_source_tree()
    check_bin()
    check_plugins()

    if problems:
        print('[FAIL] 发现 %d 个问题：' % len(problems))
        for p in problems:
            print('  - ' + p)
        return 1

    if not quiet:
        print('[OK] 源码树零二进制；external/bin 完整性通过（%d 个）；插件契约通过' % len(bin_exes()))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
