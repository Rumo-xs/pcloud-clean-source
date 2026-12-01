"""路径解析工具：逻辑路径 → 物理路径，+ 安全 join 防穿越

零 Flask 依赖。
"""
from __future__ import annotations

import os
import re


class SecurityError(Exception):
    """路径越权异常：safe_join 检测到 ../ 穿越 base_dir 时抛出"""
    pass


_LOGICAL_PREFIX_RE = re.compile(r'^@?(\d+)(/|\\)')


def _get_project_root() -> str:
    """项目根目录。

    唯一事实源是 src.base.paths.PROJECT_ROOT（即 data/ 的父目录）。
    历史上这里靠"向上找到一个含 backend/ 的目录"，打包后模块位于
    `app/backend/core/video/` 时，会先命中 `app/backend` 从而把根判成 `app/`
    → 逻辑路径 @0/xxx 解析到 app/data/media（错位且静默）。
    """
    try:
        from src.base.paths import PROJECT_ROOT
        return PROJECT_ROOT
    except Exception:
        pass
    here = os.path.abspath(os.path.dirname(__file__))
    parts = here.split(os.sep)
    for i in range(len(parts) - 1, -1, -1):
        candidate = os.sep.join(parts[:i + 1])
        if os.path.isdir(os.path.join(candidate, 'data', 'media')):
            return candidate
    return os.path.abspath(os.path.join(here, '..', '..', '..', '..'))


def resolve_physical_path(logical_path: str) -> str:
    """把 @盘符开头、或旧的 N/ 开头的逻辑路径解析为真实物理绝对路径。

    规则：
      @0/xxx  → data/media/user0/xxx
      0/xxx   → data/media/user0/xxx
      @12/xxx → data/media/user12/xxx
      其他普通路径 → 当作项目根下相对路径（或本身已是绝对路径则直接返回规范化结果）

    Returns:
        os.path.abspath 规范化后的真实物理路径
    """
    if not logical_path:
        return os.path.abspath(_get_project_root())

    if os.path.isabs(logical_path):
        return os.path.abspath(logical_path)

    logical_path = logical_path.replace('\\', '/')
    m = _LOGICAL_PREFIX_RE.match(logical_path)
    if m:
        user_id = m.group(1)
        rest = logical_path[m.end():]
        root = _get_project_root()
        base = os.path.join(root, 'data', 'media', f'user{user_id}')
        if rest:
            return os.path.abspath(os.path.join(base, rest))
        return os.path.abspath(base)

    root = _get_project_root()
    return os.path.abspath(os.path.join(root, logical_path))


def safe_join(base_dir: str, *paths: str) -> str:
    """安全路径拼接：保证结果路径不会跑出 base_dir 之外（防 ../../ 穿越）。

    Args:
        base_dir: 作为根的基准目录（绝对路径）
        *paths: 要拼接的相对路径片段

    Returns:
        规范化后的绝对路径（始终位于 base_dir 之下）

    Raises:
        SecurityError: 若拼接结果跑出 base_dir 之外
    """
    if not base_dir:
        raise SecurityError("base_dir 不能为空")

    base = os.path.abspath(base_dir)
    if not paths:
        return base

    candidate = os.path.abspath(os.path.join(base, *paths))

    base_norm = base.rstrip(os.sep) + os.sep
    cand_norm = candidate + ('' if candidate.endswith(os.sep) else os.sep)

    if not cand_norm.startswith(base_norm) and candidate != base.rstrip(os.sep):
        raise SecurityError(f"路径越权：拼接结果 {candidate} 不在 {base} 之下")

    return candidate
