# -*- coding: utf-8 -*-
"""组装基础 runtime：解释器 + 核心依赖（**不含 torch**）。

依赖清单不手写，靠"实际 import 图"：
在项目 venv 里真跑一次 `create_app()`，把落在 site-packages 下的顶层包收集起来。
手写白名单一定会漏（`aiortc` 拉进来的 `av`/`pylibsrtp`/`google_crc32c` 就是典型）。

能力包（torch/funasr/onnxruntime）不进这里，见 docs 的 L2 设计。

用法：
    .venv/Scripts/python.exe build_tools/stage_runtime.py
    .venv/Scripts/python.exe build_tools/stage_runtime.py --no-copy   # 只算依赖清单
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
RT = os.path.join(EDIST, 'runtime')                 # 产物
VENV_BASE = os.path.join(PROJECT_ROOT, '.venv', 'base')
PY = os.path.join(PROJECT_ROOT, '.venv', 'Scripts', 'python.exe')

# 启动时不一定 import、但运行时一定会用到的（按需补）
EXTRA_IMPORTS = [
    'waitress', 'flask_compress', 'sqlalchemy', 'requests', 'PIL', 'bs4', 'lxml',
    'yaml', 'psutil', 'Crypto', 'Cryptodome', 'aiohttp', 'av', 'aiortc', 'flask', 'jinja2',
    'werkzeug', 'click', 'itsdangerous', 'markupsafe', 'blinker', 'cachelib',
    'aria2p', 'qrcode', 'charset_normalizer', 'urllib3', 'certifi', 'idna',
    # aiortc 的 DTLS 栈：不在 create_app 主链上时也要带上
    'OpenSSL', 'OpenSSL.SSL', 'cryptography', 'pylibsrtp', 'google_crc32c',
    # stream_ws_server 子进程（app 内脚本拉起）依赖
    'flask_socketio', 'engineio', 'socketio', 'simple_websocket', 'pynvml',
]

# 明确不进基础包（能力包 / 未使用的重型依赖）
DENY = {
    'torch', 'torchaudio', 'torchvision', 'funasr', 'faster_whisper', 'whisper',
    'transformers', 'sentencepiece', 'ctranslate2', 'onnxruntime', 'onnxruntime_gpu',
    'cv2', 'sklearn', 'scipy', 'numba', 'llvmlite', 'sympy', 'PyQt5', 'jieba',
    'pandas', 'matplotlib', 'IPython', 'notebook',
}
# 注意：numpy **不能**排除 —— PyAV/aiortc 的帧转换（frame.to_ndarray）依赖它，
# WebRTC 播放主链路会直接失败（实测 2026-10-24）。torch 那条线由能力包带 numpy。

TRACE = r'''
import json, os, site, sys
sys.path.insert(0, %(root)r)
from backend.entry.web_main import create_app
create_app()
for name in %(extra)r:
    try:
        __import__(name)
    except Exception:
        pass
sp = None
for p in list(site.getsitepackages()) + [site.getusersitepackages()]:
    if p and os.path.basename(p).rstrip('\\\\/').lower() == 'site-packages' and os.path.isdir(p):
        sp = p
        break
if not sp:            # 兜底：取第一个包含 site-packages 的路径
    for p in site.getsitepackages():
        if 'site-packages' in p.lower():
            sp = p
            break
sp = os.path.normcase(sp or '')
# 保留真实大小写：Windows 上 `from OpenSSL import SSL` 找不到 `openssl/` 目录
# （实测 2026-10-24：normcase 生成的小写目录名会让 import 直接 ModuleNotFoundError）
_real = {}
try:
    for _n in os.listdir(sp):
        _real[_n.lower()] = _n
except Exception:
    pass
tops = set()
for m in list(sys.modules.values()):
    f = getattr(m, '__file__', None) or ''
    if not f:
        continue
    nf = os.path.normcase(os.path.abspath(f))
    if not nf.startswith(sp + os.sep):
        continue
    rel = nf[len(sp) + 1:]
    first = rel.split(os.sep)[0]
    if first.endswith('.dist-info') or first.endswith('.egg-info'):
        continue
    tops.add(_real.get(first, first))
print('__TRACE__' + json.dumps(sorted(tops)))
'''


def trace():
    """返回 (site-packages 路径, [顶层名])。"""
    code = TRACE % {'root': PROJECT_ROOT, 'extra': EXTRA_IMPORTS}
    out = subprocess.run([PY, '-c', code], cwd=PROJECT_ROOT,
                         capture_output=True, text=True, encoding='utf-8', errors='replace')
    line = ''
    for ln in (out.stdout or '').splitlines():
        if ln.startswith('__TRACE__'):
            line = ln[len('__TRACE__'):]
    if not line:
        print('[FAIL] 依赖追踪失败，stderr 尾部：')
        print((out.stderr or '')[-2000:])
        raise SystemExit(1)
    tops = json.loads(line)
    sp = None
    for p in [os.path.join(PROJECT_ROOT, '.venv', 'Lib', 'site-packages')]:
        if os.path.isdir(p):
            sp = p
    return sp, tops


def copy_base():
    """解释器 + 标准库 + DLLs。"""
    if not os.path.isdir(VENV_BASE):
        raise SystemExit('缺少自包含 base 解释器: %s' % VENV_BASE)
    n = 0
    for item in ('python.exe', 'pythonw.exe', 'python3.dll', 'python312.dll',
                 'vcruntime140.dll', 'vcruntime140_1.dll'):
        src = os.path.join(VENV_BASE, item)
        if os.path.isfile(src):
            shutil.copy2(src, os.path.join(RT, item))
            n += 1
    for sub in ('DLLs', 'Lib'):
        src = os.path.join(VENV_BASE, sub)
        dst = os.path.join(RT, sub)
        shutil.copytree(src, dst, dirs_exist_ok=True,
                        ignore=shutil.ignore_patterns('__pycache__', '*.pyc', 'site-packages'))
        n += 1
    os.makedirs(os.path.join(RT, 'Lib', 'site-packages'), exist_ok=True)
    return n


def copy_pkgs(sp, tops):
    dst_root = os.path.join(RT, 'Lib', 'site-packages')
    os.makedirs(dst_root, exist_ok=True)

    # 大小写修复：Windows 上 copytree 合并进已存在的小写同名目录时**不会改大小写**，
    # 于是 `openssl/` 会一直留着，`from OpenSSL import SSL` 直接 ModuleNotFoundError
    # （CPython 的 FileFinder 按精确名匹配）。这里做一次两步 rename 纠正。
    existing = {n.lower(): n for n in os.listdir(dst_root)}
    for top in tops:
        real = existing.get(top.lower())
        if real and real != top:
            src = os.path.join(dst_root, real)
            tmp = src + '__casefix'
            try:
                os.rename(src, tmp)
                os.rename(tmp, os.path.join(dst_root, top))
                print('  大小写修正: %s -> %s' % (real, top))
            except OSError as e:
                print('  [warn] 大小写修正失败 %s: %s' % (real, e))

    copied, size, skipped = [], 0, []
    for top in tops:
        if top.lower().replace('-', '_') in DENY or top.lower() in DENY:
            skipped.append(top)
            continue
        src = os.path.join(sp, top)
        if not os.path.exists(src):
            continue
        dst = os.path.join(dst_root, top)
        if os.path.isdir(src):
            shutil.copytree(src, dst, dirs_exist_ok=True,
                            ignore=shutil.ignore_patterns('__pycache__', '*.pyc', 'tests', 'test'))
            for cur, _d, names in os.walk(dst):
                size += sum(os.path.getsize(os.path.join(cur, f)) for f in names
                            if os.path.isfile(os.path.join(cur, f)))
        else:
            shutil.copy2(src, dst)
            size += os.path.getsize(dst)
        copied.append(top)

    # 伴随目录：
    # 1) `<pkg>.libs` —— 只装 DLL，不产生 Python 模块，sys.modules 里看不到
    #    （PyAV 的 ffmpeg DLL 全在 av.libs，漏了就是 ImportError: DLL load failed）
    # 2) 所有 *.dist-info —— importlib.metadata 版本查询要用
    copied_set = set(copied)
    for name in sorted(os.listdir(sp)):
        path = os.path.join(sp, name)
        if os.path.isfile(path):
            # .pth 会被 site 处理（如 _pynvml_redirector.pth），不复制就等于没装
            if name.endswith('.pth'):
                shutil.copy2(path, os.path.join(dst_root, name))
                copied.append(name)
            continue
        if not os.path.isdir(path):
            continue
        is_companion = any(name.startswith(t + '.') and
                           not name.endswith('.dist-info') for t in copied_set)
        if not (is_companion or name.endswith('.dist-info')):
            continue
        dst = os.path.join(dst_root, name)
        shutil.copytree(path, dst, dirs_exist_ok=True,
                        ignore=shutil.ignore_patterns('__pycache__', '*.pyc'))
        for cur, _d, names in os.walk(dst):
            size += sum(os.path.getsize(os.path.join(cur, f)) for f in names
                        if os.path.isfile(os.path.join(cur, f)))
        copied.append(name)
    return copied, skipped, size


def ensure_pip():
    """把 pip 放进 runtime —— 能力包安装要用 `python -m pip install --target`。

    为什么不用 ensurepip：base 解释器自带 ensurepip 的 bundled wheel 版本偏旧，
    而且它见到残留的 `pip-*.dist-info` 会误判"已安装"然后直接跳过（实测：
    dist-info 在、`pip/` 目录不在 → `-m pip` 报 No module named pip）。
    直接复制项目 venv 的 pip 最稳，版本也与应用一致。
    """
    src_sp = os.path.join(PROJECT_ROOT, '.venv', 'Lib', 'site-packages')
    dst_sp = os.path.join(RT, 'Lib', 'site-packages')
    n = 0
    src = os.path.join(src_sp, 'pip')
    if os.path.isdir(src):
        shutil.copytree(src, os.path.join(dst_sp, 'pip'), dirs_exist_ok=True,
                        ignore=shutil.ignore_patterns('__pycache__', '*.pyc'))
        n += 1
    for name in os.listdir(src_sp):
        if name.startswith('pip-') and name.endswith('.dist-info'):
            shutil.copytree(os.path.join(src_sp, name), os.path.join(dst_sp, name),
                            dirs_exist_ok=True)
            n += 1
    return n


def write_boot():
    boot = os.path.join(RT, 'boot.py')
    with open(boot, 'w', encoding='utf-8', newline='\n') as f:
        f.write('''# -*- coding: utf-8 -*-
"""Smedia 启动垫片：挂载能力包 → 定位业务代码 → 交给 backend.entry.server.main()。

顺序不能变：能力包必须在任何业务 import 之前 addsitedir，
否则 `import torch` 会先失败并被缓存成 ImportError。
pack.json 里 `enabled=false` 的包只跳过挂载，不删文件（设置页的开关）。
"""
import json
import os
import site
import sys

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
os.environ.setdefault('SMEDIA_HOME', _ROOT)

_PACKS = os.path.join(_ROOT, 'runtime', 'packs')
if os.path.isdir(_PACKS):
    for _name in sorted(os.listdir(_PACKS)):
        if _name.startswith('.') or _name.startswith('_'):
            continue
        _dir = os.path.join(_PACKS, _name)
        _sp = os.path.join(_dir, 'Lib', 'site-packages')
        if not os.path.isdir(_sp):
            continue
        _enabled = True
        try:
            with open(os.path.join(_dir, 'pack.json'), 'r', encoding='utf-8') as _f:
                _enabled = bool(json.load(_f).get('enabled', True))
        except Exception:
            # 没有 pack.json（半删/半装的残留）→ 不挂载。宁可不加载，
            # 也不要把一个残缺目录塞进 sys.path（会 import 到一半的包）。
            _enabled = False
        if _enabled:
            site.addsitedir(_sp)

sys.path.insert(0, os.path.join(_ROOT, 'app'))
os.chdir(_ROOT)          # 相对路径缓存（huanchun/…）依赖 CWD=数据根

from backend.entry.server import main   # noqa: E402

raise SystemExit(main(sys.argv[1:]))
''')
    return boot


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument('--no-copy', action='store_true')
    ap.add_argument('--clean', action='store_true')
    args = ap.parse_args(argv)

    t0 = time.time()
    sp, tops = trace()
    print('依赖追踪：%d 个顶层包（site-packages=%s）' % (len(tops), sp))
    deny_hit = [t for t in tops if t.lower().replace('-', '_') in DENY]
    if deny_hit:
        print('按规则排除：%s' % ', '.join(sorted(deny_hit)))

    if args.clean and os.path.isdir(RT):
        shutil.rmtree(RT, ignore_errors=True)
    if not args.no_copy:
        os.makedirs(RT, exist_ok=True)
        n = copy_base()
        copied, skipped, size = copy_pkgs(sp, tops)
        n_pip = ensure_pip()
        boot = write_boot()
        print('解释器/标准库：%d 项；pip：%d 项' % (n, n_pip))
        print('依赖包：%d 个，%.1f MB' % (len(copied), size / 1e6))
        print('被排除：%s' % (', '.join(skipped) or '无'))
        print('boot.py：%s' % boot)

    rep = os.path.join(EDIST, 'build', 'runtime_report.json')
    os.makedirs(os.path.dirname(rep), exist_ok=True)
    with open(rep, 'w', encoding='utf-8') as f:
        json.dump({'tops': tops, 'deny': sorted(DENY), 'seconds': round(time.time() - t0, 1)},
                  f, ensure_ascii=False, indent=2)
    print('耗时 %.1fs  报告 %s' % (time.time() - t0, rep))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
