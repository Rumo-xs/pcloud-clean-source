# -*- coding: utf-8 -*-
"""虚拟环境守卫：确保项目只在本项目的 .venv 中运行。

用法：在每个入口脚本的**最顶部**（任何项目内 import 之前）调用：

    import sys, os
    p = os.path.dirname(os.path.abspath(__file__))
    sys.path.insert(0, p)
    from backend._venv_guard import ensure_venv
    ensure_venv(enforce=__name__ == '__main__')

判定口径是「必须是本项目的 .venv」，而不是「任意一个 venv」：
从别的项目的 venv 启动同样会被切换过来，避免装错依赖的 venv 被误用。

行为分三种：
  1. 已在项目 .venv     → 补设 VIRTUAL_ENV 环境变量后正常返回
  2. 系统 Python / 别的 venv，且 .venv 存在 → 用项目 venv 解释器重新执行当前脚本
  3. .venv 不存在       → 打印创建指引并硬退出（宁可不启动，也不用系统 Python）

被 import（而非直接执行）时传 enforce=False，只告警不切换，
避免 os.execv 打断 WSGI / 测试等以导入方式加载本模块的宿主进程。

注意：本模块只依赖标准库，且不得 import 项目内任何模块，
      否则在错误的解释器下会先于守卫失败。
"""
import os
import sys

# 本文件位于 backend/ ，向上一层即项目根目录
PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
VENV_DIR = os.path.join(PROJECT_ROOT, '.venv')
VENV_PYTHON = os.path.join(
    VENV_DIR, 'Scripts' if os.name == 'nt' else 'bin',
    'python.exe' if os.name == 'nt' else 'python'
)
# 自包含 base 解释器（3.12+ self-contained venv：内部自带 python.exe + 标准库，
# 不再依赖外部 Python 安装目录，如 E:\python）。
VENV_BASE_PYTHON = os.path.join(
    VENV_DIR, 'base',
    'python.exe' if os.name == 'nt' else os.path.join('bin', 'python')
)

# 防止 re-exec 无限循环
_REEXEC_FLAG = '_PCLOUD_VENV_REEXEC'


def _norm(path):
    try:
        return os.path.normcase(os.path.realpath(path))
    except Exception:
        return os.path.normcase(path)


def in_venv():
    """当前解释器是否处于**任意**虚拟环境中。"""
    try:
        return sys.prefix != sys.base_prefix
    except Exception:
        return False


def in_project_venv():
    """当前解释器是否正好是本项目的 .venv。

    Windows 下 `.venv\\Scripts\\python.exe` 是 venvlauncher 重定向器，
    真正的进程镜像会是 base 解释器（如 E:\\python\\python.exe），
    但 sys.prefix 仍然正确指向 .venv —— 因此只看 sys.prefix，不看镜像路径。
    """
    return _norm(sys.prefix) == _norm(VENV_DIR)


def _die(msg, code=2):
    sys.stderr.write('\n' + msg + '\n')
    try:
        sys.stderr.flush()
    except Exception:
        pass
    sys.exit(code)


def _warn(msg):
    sys.stderr.write('[!] ' + msg + '\n')
    try:
        sys.stderr.flush()
    except Exception:
        pass


def ensure_venv(enforce=True):
    """见模块 docstring。正常运行时无副作用；enforce 时异常不会返回（re-exec 或退出）。

    参数：
        enforce: True=强制切换到项目 venv；False=仅告警后返回（供被 import 时使用）。
    """
    if os.environ.get('SMEDIA_FROZEN') == '1' or getattr(sys, 'frozen', False):
        # 打包态：解释器自带依赖，没有（也不需要）.venv，直接放行
        return
    if in_project_venv():
        # 直接调用 .venv\Scripts\python.exe 时 VIRTUAL_ENV 不会被自动设置，
        # 这里补上，让裸 pip / 依赖该变量的工具在子进程中也指向 venv。
        os.environ.setdefault('VIRTUAL_ENV', sys.prefix)
        # 自包含 venv 要求内部 base 解释器存在；若缺失（如 .venv\base 被误删），
        # 启动器只会报晦涩的 No Python at ...，这里直接给出重建指引。
        if not os.path.isfile(VENV_BASE_PYTHON):
            _die(
                '[X] 项目 venv 缺少自包含 base 解释器，拒绝启动。\n'
                f'    缺失文件: {VENV_BASE_PYTHON}\n\n'
                '    修复：把一套 Python 3.12 安装目录整体复制为 .venv\\base，\n'
                '    必须包含 python.exe、python312.dll、Lib\\、DLLs\\ 等，\n'
                '    并确认 .venv\\pyvenv.cfg 的 home 指向 .venv\\base。\n'
                '    若 .venv\\Lib\\site-packages 也已损坏，再执行：\n'
                '      .venv\\Scripts\\python.exe -m pip install -r requirements.txt\n'
            )
        return

    cur = sys.executable or 'python'

    if not enforce:
        _warn(
            '当前不在项目虚拟环境中，建议改用：%s\n'
            '    当前解释器: %s\n    当前 sys.prefix: %s'
            % (VENV_PYTHON, cur, sys.prefix)
        )
        return

    # ── 情况 3：.venv 不存在，硬失败 ──
    if not os.path.isfile(VENV_PYTHON):
        _die(
            '[X] 拒绝使用非项目虚拟环境的解释器启动。\n'
            f'    当前解释器: {cur}\n'
            f'    未找到项目虚拟环境: {VENV_PYTHON}\n\n'
            '    请先创建并安装依赖：\n'
            f'      cd /d "{PROJECT_ROOT}"\n'
            '      python -m venv .venv\n'
            '      .venv\\Scripts\\python.exe -m pip install -r requirements.txt\n\n'
            '    之后请通过 start.bat / launcher.bat 启动。'
        )

    # ── 情况 2：切到项目 venv 重新执行 ──
    if os.environ.get(_REEXEC_FLAG) == '1':
        _die(
            '[X] 已尝试切换到 .venv 但当前 sys.prefix 仍不正确，终止以避免死循环。\n'
            f'    当前解释器: {cur}\n'
            f'    当前 sys.prefix: {sys.prefix}\n'
            f'    期望解释器: {VENV_PYTHON}'
        )
    os.environ[_REEXEC_FLAG] = '1'

    script = os.path.abspath(sys.argv[0]) if sys.argv and sys.argv[0] else ''
    if script and os.path.isfile(script):
        args = [VENV_PYTHON, script] + list(sys.argv[1:])
    else:  # 交互式 / -c / -m 等无脚本场景，退化为直接起主服务
        args = [VENV_PYTHON, os.path.join(PROJECT_ROOT, 'web_main.py')]

    sys.stderr.write(
        f'[!] 检测到非项目虚拟环境，正在切换到 .venv：\n'
        f'    {cur}\n'
        f'    sys.prefix {sys.prefix}\n'
        f' -> {VENV_PYTHON}\n'
    )
    try:
        sys.stderr.flush()
    except Exception:
        pass

    try:
        os.execv(VENV_PYTHON, args)  # Windows 下为「派生新进程 + 当前进程退出」
    except Exception:
        import subprocess
        sys.exit(subprocess.call(args))
