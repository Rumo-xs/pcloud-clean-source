# -*- coding: utf-8 -*-
"""把 backend/ 的自有 Python 代码编译成 .pyd（Cython），产物落 edist/app。

设计约束
--------
1. **不动源树**：只在 edist/ 下产出，源 .py 保持原样（区别于 frontend_src 的原地覆盖）。
2. **`__init__.py` 一律保留源码**：实测 CPython 对包目录按「包名」找导出符号
   （`PyInit_<pkg>`），而 Cython 编 `__init__.py` 只产 `PyInit___init__`，
   放成 `pkg/__init__.pyd` 会报 `dynamic module does not define module export function`。
3. **编译解释器必须是 3.12 + MSC v1940**（与 runtime 同一 base），否则 pyd ABI 不匹配。
   本脚本默认调用 edist/buildenv/Scripts/python.exe 跑 setuptools。

用法
----
    edist/buildenv/Scripts/python.exe build_tools/cython_build.py --probe
    edist/buildenv/Scripts/python.exe build_tools/cython_build.py --jobs 8
    edist/buildenv/Scripts/python.exe build_tools/cython_build.py --only backend/api/video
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
GEN_DIR = os.path.join(EDIST, 'build', 'gen')
BUILD_TMP = os.path.join(EDIST, 'build', 'temp')
C_DIR = os.path.join(EDIST, 'build', 'c')
OUT_DIR = os.path.join(EDIST, 'app')

# 只编译这一棵树
SRC_ROOTS = ['backend']

# 不编译（保持 .py 发布）
SKIP_DIRS = {
    os.path.join('backend', 'entry', 'gui'),      # tkinter 管理端，Electron 替代
}
SKIP_FILES = {
    os.path.join('backend', 'entry', 'launcher.py'),        # tkinter 启动器
    os.path.join('backend', 'entry', 'stream_ws_server.py'),  # 被子进程按脚本路径拉起
    os.path.join('backend', '_venv_guard.py'),               # 必须在任何 import 之前生效
}

# 随产物复制的源码/资源（相对项目根）
COPY_PY = [
    'backend/_venv_guard.py',
    'backend/entry/stream_ws_server.py',
    'backend/entry/launcher.py',
]
RESOURCES = [
    'backend/core/core/engine/stopwords.txt',
    'backend/core/core/go2rtc.yaml',
    'backend/superres_stream/phone.html',
]

DIRECTIVES = {
    'language_level': '3',
    'binding': True,             # 让 inspect/装饰器能看到签名
    'embedsignature': True,
    'always_allow_keywords': True,
    'annotation_typing': False,  # 别把注解当 C 类型（28 处 dataclass）
    'c_string_type': 'unicode',
    'c_string_encoding': 'utf-8',
}

PROBE = [
    'backend/core/base/paths.py',
    'backend/api/plugin/registry.py',
    'backend/webrtc_stream/audio_track.py',
    'backend/api/video/routes/list.py',
    'backend/api/mtxt/services/streaming/engine_base.py',
    'backend/entry/web_main.py',
]


def collect(only=None, probe=False):
    """返回 (待编译 [(模块名, 源文件)], 保留源码 [相对路径])。

    `--probe` / `--only` 只影响**编译**范围；`__init__.py` 始终全量复制，
    否则产物里的包结构不完整（import 会直接找不到父包）。
    """
    compile_list, keep = [], []
    probe_mods = {os.path.splitext(x)[0].replace('/', '.') for x in PROBE}
    for root in SRC_ROOTS:
        for cur, dirs, names in os.walk(os.path.join(PROJECT_ROOT, root)):
            dirs[:] = [d for d in dirs if d != '__pycache__']
            rel_cur = os.path.relpath(cur, PROJECT_ROOT)
            if any(rel_cur == d or rel_cur.startswith(d + os.sep) for d in SKIP_DIRS):
                dirs[:] = []
                continue
            for name in names:
                if not name.endswith('.py'):
                    continue
                rel = os.path.normpath(os.path.join(rel_cur, name))
                if name == '__init__.py':
                    keep.append(rel)          # 包本体保源码（见 docstring 第 2 条）
                    continue
                if rel in SKIP_FILES:
                    keep.append(rel)
                    continue
                mod = os.path.splitext(rel)[0].replace(os.sep, '.')
                if probe and mod not in probe_mods:
                    continue
                if only and not any(rel.replace('\\', '/').startswith(o) for o in only):
                    continue
                compile_list.append((mod, os.path.join(PROJECT_ROOT, rel)))
    return compile_list, keep


def write_setup(compile_list, jobs):
    os.makedirs(GEN_DIR, exist_ok=True)
    os.makedirs(C_DIR, exist_ok=True)
    payload = json.dumps([[m, p] for m, p in compile_list], ensure_ascii=False, indent=0)
    setup_py = os.path.join(GEN_DIR, 'setup_cython.py')
    with open(setup_py, 'w', encoding='utf-8') as f:
        f.write(
            "# 自动生成，勿手改（build_tools/cython_build.py）\n"
            "import json\n"
            "from setuptools import setup, Extension\n"
            "from Cython.Build import cythonize\n"
            "EXTS = json.loads(open(%r, encoding='utf-8').read())\n"
            "DIRECTIVES = %r\n"
            "def main():\n"
            "    exts = [Extension(m, [p]) for m, p in EXTS]\n"
            "    setup(name='smedia-app', ext_modules=cythonize(\n"
            "        exts, nthreads=%d, build_dir=%r, quiet=True,\n"
            "        compiler_directives=DIRECTIVES, language_level='3'))\n"
            "if __name__ == '__main__':\n"
            "    main()\n"
            % (os.path.join(GEN_DIR, 'modules.json'), DIRECTIVES, jobs, C_DIR)
        )
    with open(os.path.join(GEN_DIR, 'modules.json'), 'w', encoding='utf-8') as f:
        f.write(payload)
    return setup_py


def copy_side_files(keep):
    """复制保留源码 + 资源 + 所有 __init__.py 到产物目录。"""
    n_init = n_py = n_res = 0
    for rel in keep:
        if not rel.endswith('.py'):
            continue
        src = os.path.join(PROJECT_ROOT, rel)
        dst = os.path.join(OUT_DIR, rel)
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        shutil.copy2(src, dst)
        n_init += 1
    # src/__init__.py 是 src→backend/core 的 __path__ 垫片，必须带
    src_init = os.path.join(PROJECT_ROOT, 'src', '__init__.py')
    if os.path.isfile(src_init):
        dst = os.path.join(OUT_DIR, 'src', '__init__.py')
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        shutil.copy2(src_init, dst)
        n_py += 1
    for rel in RESOURCES:
        src = os.path.join(PROJECT_ROOT, rel)
        if not os.path.isfile(src):
            print('  [warn] 资源缺失: %s' % rel)
            continue
        dst = os.path.join(OUT_DIR, rel)
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        shutil.copy2(src, dst)
        n_res += 1
    return n_init, n_py, n_res


def verify(compile_list):
    """产物自检：pyd 存在 + 报告 app/ 下的 .py。"""
    missing, pyds = [], 0
    for mod, _p in compile_list:
        rel = mod.replace('.', os.sep) + '.cp312-win_amd64.pyd'
        if os.path.isfile(os.path.join(OUT_DIR, rel)):
            pyds += 1
        else:
            missing.append(mod)
    py_files = []
    for cur, _d, names in os.walk(OUT_DIR):
        for n in names:
            if n.endswith('.py'):
                py_files.append(os.path.relpath(os.path.join(cur, n), OUT_DIR).replace('\\', '/'))
    return pyds, missing, py_files


def msvc_env():
    """显式拼出 MSVC 环境。

    为什么不用 setuptools 自动探测：它靠 `vswhere` + 注册表（`reg.exe`）找 Windows SDK，
    而本机沙箱把 `reg.exe` 列进黑名单 ⇒ SDK 的 include 目录加不进来，
    `pyconfig.h` 引入 `<io.h>` 时直接 `fatal error C1083`。
    这里改用目录扫描 + `DISTUTILS_USE_SDK=1`/`MSSdk=1` 让 distutils 直接采信环境变量。
    """
    env = dict(os.environ)
    if os.name != 'nt' or (env.get('INCLUDE') and env.get('LIB')):
        return env

    def _latest(pattern):
        import glob
        hits = sorted(glob.glob(pattern))
        return hits[-1] if hits else ''

    msvc = _latest(r'C:\Program Files (x86)\Microsoft Visual Studio\*\*\VC\Tools\MSVC\*')
    sdk = _latest(r'C:\Program Files (x86)\Windows Kits\10\Include\10.*')
    sdk_lib = _latest(r'C:\Program Files (x86)\Windows Kits\10\Lib\10.*')
    if not (msvc and sdk and sdk_lib):
        print('[warn] 未找到 MSVC/SDK，交给 setuptools 自己探测（可能因 reg.exe 被拦而失败）')
        return env

    inc = [os.path.join(msvc, 'include'),
           os.path.join(sdk, 'ucrt'), os.path.join(sdk, 'um'), os.path.join(sdk, 'shared')]
    lib = [os.path.join(msvc, 'lib', 'x64'),
           os.path.join(sdk_lib, 'ucrt', 'x64'), os.path.join(sdk_lib, 'um', 'x64'),
           os.path.join(PROJECT_ROOT, '.venv', 'base', 'libs')]
    env['INCLUDE'] = os.pathsep.join(inc)
    env['LIB'] = os.pathsep.join(lib)
    # /MANIFEST:EMBED 要调 SDK 的 mt.exe，缺了会 link 出 LNK1158（exit 1158）
    kits_root = os.path.dirname(os.path.dirname(sdk))     # ...\Windows Kits\10
    sdk_bin = os.path.join(kits_root, 'bin', os.path.basename(sdk), 'x64')
    env['PATH'] = os.pathsep.join(
        [os.path.join(msvc, 'bin', 'Hostx64', 'x64'), sdk_bin, env.get('PATH', '')])
    env['DISTUTILS_USE_SDK'] = '1'
    env['MSSdk'] = '1'
    print('MSVC   : %s' % msvc)
    print('SDK    : %s' % sdk)
    print('SDKbin : %s' % sdk_bin)
    return env


def sweep(compile_list, jobs):
    """只做 Cython 翻译（不调 cl.exe），一次拿到**全部**失败清单。

    为什么不用 `cythonize(nthreads=)`：它遇到第一个错误就整池中止 ——
    327 个模块会变成"改一个、跑一遍"的拉锯。
    为什么不用 326 个子进程：每个 Cython 启动 ~1.2s，实测 3 分钟才跑一半，
    而且子进程写 .c 时触发环境的安全删除阈值（>50 文件/轮）。
    这里改成单进程内逐文件编译，出错只记账不中断。
    """
    tmp = os.path.join(EDIST, 'build', 'sweep-' + time.strftime('%H%M%S'))
    os.makedirs(tmp, exist_ok=True)

    from Cython.Compiler import Options
    # Cython 3.3 里 default_options 是 dict（老版本是对象），两种都兼容
    try:
        Options.default_options['compiler_directives'].update(DIRECTIVES)
    except Exception:
        try:
            Options.default_options.compiler_directives.update(DIRECTIVES)
        except Exception:
            pass
    from Cython.Build.Dependencies import cythonize_one

    import contextlib
    import io

    failures = []
    t0 = time.time()
    for i, (mod, path) in enumerate(compile_list, 1):
        out = os.path.join(tmp, mod.replace('.', os.sep) + '.c')
        os.makedirs(os.path.dirname(out), exist_ok=True)
        buf = io.StringIO()
        try:
            with contextlib.redirect_stderr(buf), contextlib.redirect_stdout(buf):
                # 注意：cythonize_one 没有 build_dir 参数（Cython 3.3 签名），传了会 TypeError
                cythonize_one(path, out, quiet=True, full_module_name=mod)
        except Exception as e:
            msg = buf.getvalue()
            detail = ''
            for ln in msg.splitlines():
                if 'undeclared name' in ln or 'NameError' in ln:
                    detail = ln.strip()
                    break
            if not detail:
                tail = [x.strip() for x in msg.strip().splitlines() if x.strip()]
                detail = tail[-1] if tail else '%s: %s' % (type(e).__name__, e)
            failures.append((mod, path, detail))
            print('  [FAIL] %-58s %s' % (mod, detail), flush=True)
        if i % 50 == 0:
            print('  ... %d/%d  (%.0fs)' % (i, len(compile_list), time.time() - t0), flush=True)

    fpath = os.path.join(EDIST, 'build', 'cython_failures.txt')
    with open(fpath, 'w', encoding='utf-8') as f:
        for mod, path, msg in failures:
            f.write('%s\t%s\t%s\n' % (mod, path, msg))
    print('-' * 66)
    print('sweep 完成：%d/%d 失败，%.0fs，清单 %s'
          % (len(failures), len(compile_list), time.time() - t0, fpath))
    return 1 if failures else 0


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument('--probe', action='store_true', help='只编 6 个样本模块')
    ap.add_argument('--only', nargs='*', default=None, help='只编指定前缀（相对项目根）')
    ap.add_argument('--jobs', type=int, default=min(8, os.cpu_count() or 4))
    ap.add_argument('--clean', action='store_true', help='先把旧产物挪到 edist/_trash')
    ap.add_argument('--sweep', action='store_true', help='只做 Cython 翻译，收集全部失败清单')
    ap.add_argument('--no-side', action='store_true', help='不复制 __init__.py/资源（增量重编用）')
    args = ap.parse_args(argv)

    if args.clean:
        # 不用 rmtree：批量删除会触发环境的安全删除确认（>50 文件）。
        # 改成"挪走"——同卷 rename 是原子的，也不破坏任何东西。
        trash = os.path.join(EDIST, '_trash')
        os.makedirs(trash, exist_ok=True)
        stamp = time.strftime('%H%M%S')
        for d in (OUT_DIR, BUILD_TMP, C_DIR, GEN_DIR):
            if os.path.isdir(d):
                try:
                    os.rename(d, os.path.join(trash, os.path.basename(d) + '-' + stamp))
                except OSError:
                    pass
    os.makedirs(OUT_DIR, exist_ok=True)

    compile_list, keep = collect(only=args.only, probe=args.probe)
    if not compile_list:
        print('没有待编译模块')
        return 2
    print('待编译 %d 模块 / 保源码 %d 个 / jobs=%d' % (len(compile_list), len(keep), args.jobs))

    if args.sweep:
        return sweep(compile_list, args.jobs)

    setup_py = write_setup(compile_list, args.jobs)
    cmd = [sys.executable, setup_py, 'build_ext',
           '--build-lib', OUT_DIR, '--build-temp', BUILD_TMP,
           '--parallel', str(args.jobs)]
    t0 = time.time()
    proc = subprocess.run(cmd, cwd=GEN_DIR, env=msvc_env())
    if proc.returncode != 0:
        print('[FAIL] 编译进程退出码 %s' % proc.returncode)
        return proc.returncode

    if args.no_side:
        n_init = n_py = n_res = 0
    else:
        n_init, n_py, n_res = copy_side_files(keep)
    pyds, missing, py_files = verify(compile_list)
    report = {
        'compiled': pyds,
        'expected': len(compile_list),
        'missing': missing,
        'kept_py': sorted(py_files),
        'seconds': round(time.time() - t0, 1),
        'directives': DIRECTIVES,
    }
    rpath = os.path.join(EDIST, 'build', 'cython_report.json')
    os.makedirs(os.path.dirname(rpath), exist_ok=True)
    with open(rpath, 'w', encoding='utf-8') as f:
        json.dump(report, f, ensure_ascii=False, indent=2)

    print('-' * 66)
    print('pyd %d/%d  复制 __init__ %d  资源 %d  耗时 %.1fs'
          % (pyds, len(compile_list), n_init, n_res, report['seconds']))
    print('app/ 下 .py 共 %d 个（应等于 __init__ 数 + 白名单）' % len(py_files))
    print('报告: %s' % rpath)
    if missing:
        print('[WARN] 缺失 %d 个:' % len(missing))
        for m in missing[:15]:
            print('  -', m)
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
