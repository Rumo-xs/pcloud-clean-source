# -*- coding: utf-8 -*-
"""运行时定位：区分「开发态源码树」与「打包态 app/ + runtime/」。

三个概念别混：

- **code_root()** 业务代码根。开发态 = 项目根；打包态 = `<dist>/app`。
  用"本文件向上三层"计算，两种布局都成立，**不依赖环境变量**。
- **app_root()** 数据与配置的根（即 `paths.PROJECT_ROOT`）。
  打包态由 `runtime/boot.py` 设 `SMEDIA_HOME=<dist>`；开发态回落到 code_root()。
- **python_exe()** 起子进程用的解释器。打包态后端本身就是
  `<dist>/runtime/python.exe` 跑的（不是 PyInstaller 冻结进程），
  所以 `sys.executable` 已经正确；本函数只是把这条约定收口，避免各处手写。

注意：`backend/` 是命名空间包（无 `__init__.py`），本模块只依赖标准库，
不得 import 任何项目内模块 —— 它在 `paths.py` 的最早期被调用。
"""
from __future__ import annotations

import os
import subprocess
import sys

# .../backend/core/base/runtime.py
# 注意：dirname 次数要按「目录」数，不是按 __file__ 数 —— 少一层会退到 backend/，
# 导致 PROJECT_ROOT 变成 backend 目录、external/Plugin 全部扫不到（实测 2026-10-24）。
_HERE = os.path.dirname(os.path.abspath(__file__))                      # .../backend/core/base
_CODE_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(_HERE)))   # 项目根 / <dist>/app


def is_frozen() -> bool:
    """是否运行在"冻结"环境（PyInstaller 等）。本项目后端**不走冻结**，留给 launcher 判断。"""
    return os.environ.get('SMEDIA_FROZEN') == '1' or getattr(sys, 'frozen', False)


def code_root() -> str:
    """业务代码根（含 backend/、frontend/ 的那一层）。"""
    return _CODE_ROOT


def app_root() -> str:
    """数据与配置根。`SMEDIA_HOME` 优先，否则等于 code_root()。"""
    env = os.environ.get('SMEDIA_HOME')
    if env:
        return os.path.abspath(env)
    return _CODE_ROOT


def python_exe() -> str:
    """子进程解释器：打包态是 runtime/python.exe，开发态是当前解释器。"""
    return sys.executable or 'python'


def spawn_module(module: str, args=None, **kwargs) -> subprocess.Popen:
    """以 `python -m <module>` 起子进程（cwd 默认 code_root，保证相对路径可解析）。"""
    cmd = [python_exe(), '-m', module] + [str(a) for a in (args or [])]
    kwargs.setdefault('cwd', code_root())
    return subprocess.Popen(cmd, **kwargs)


def spawn_script(script: str, args=None, **kwargs) -> subprocess.Popen:
    """以 `python <script>` 起子进程。"""
    cmd = [python_exe(), script] + [str(a) for a in (args or [])]
    kwargs.setdefault('cwd', code_root())
    return subprocess.Popen(cmd, **kwargs)


def describe() -> dict:
    """给 `--doctor` 用的自检信息。"""
    packs = os.path.join(app_root(), 'runtime', 'packs')
    return {
        'code_root': code_root(),
        'app_root': app_root(),
        'python_exe': python_exe(),
        'frozen': is_frozen(),
        'smedia_home_env': os.environ.get('SMEDIA_HOME', ''),
        'runtime_packs': packs if os.path.isdir(packs) else '(未安装能力包)',
    }


__all__ = ['is_frozen', 'code_root', 'app_root', 'python_exe',
           'spawn_module', 'spawn_script', 'describe']
