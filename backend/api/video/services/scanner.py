"""视频目录扫描服务：递归扫描 + 缓存 + 用户路径解析。

FR-8 合规：services 层禁 from flask import request/jsonify/session。
本模块仅使用 os/threading/FileManager（无 Flask 请求对象）；目录遍历统一委托
backend.api.file.services.tree_search.search_tree（最新方案）。
"""
import os
import time
import threading

from src.core.file.file_manager import FileManager
from src.core.file.tree_search import search_tree, strip_base_prefix

# 视频扩展名（供目录树签名计数使用，与 video_inventory.VIDEO_EXTS 保持一致）
VIDEO_EXTS = tuple(ext.lower() for ext in [
    '.mp4', '.mkv', '.avi', '.mov', '.flv', '.wmv', '.webm', '.m4v', '.ts',
    '.mpeg', '.mpg', '.3gp', '.f4v', '.m2ts', '.mts',
])

# ===== 目录扫描缓存 =====
_dir_cache = {}  # key -> {'data': [...], 'root_mtime': top_mtime, 'timestamp': time}
_dir_cache_lock = threading.Lock()
DIR_CACHE_TTL = 60  # 秒（缩短缓存时间，提高即时性）
DIR_CACHE_MAX = 64  # 缓存条目上限，超限裁剪最旧条目，防止内存膨胀


def _get_dir_mtime(base_path):
    """获取目录树的最大 mtime（用于判断是否变化）"""
    max_mtime = 0
    try:
        for entry in os.scandir(base_path):
            try:
                if entry.is_dir(follow_symlinks=False):
                    sub_mtime = _get_dir_mtime(entry.path)
                    if sub_mtime > max_mtime:
                        max_mtime = sub_mtime
                else:
                    st = entry.stat(follow_symlinks=False)
                    if st.st_mtime > max_mtime:
                        max_mtime = st.st_mtime
            except (OSError, PermissionError):
                continue
    except (OSError, PermissionError):
        pass
    return max_mtime


def _get_dir_sig(base_path):
    """获取目录树结构签名（用于可靠检测文件增删/替换）。

    原 _get_dir_mtime 只取最大 mtime，新文件 mtime 若小于历史最大值则检测不到变化。
    本函数改为收集目录树中「每个目录的 mtime 排序列表 + 视频文件计数」做签名：
    - 新增/删除/替换文件都会更新其所在目录的 mtime，从而改变签名；
    - 目录 mtime 变化与具体文件 mtime 大小无关，因此可覆盖"新文件 mtime 较小"的场景。
    返回形如 "dir_mtimes|video_count" 的字符串，稳定且可比较。
    """
    import hashlib
    dir_mtimes = []
    video_count = 0
    try:
        for root, dirs, files in os.walk(base_path):
            try:
                dir_mtimes.append(os.stat(root).st_mtime)
            except (OSError, PermissionError):
                pass
            for d in dirs:
                p = os.path.join(root, d)
                try:
                    dir_mtimes.append(os.stat(p).st_mtime)
                except (OSError, PermissionError):
                    pass
            for f in files:
                if f.lower().endswith(VIDEO_EXTS):
                    video_count += 1
    except (OSError, PermissionError):
        pass
    dir_mtimes.sort()
    h = hashlib.md5()
    for m in dir_mtimes:
        h.update(str(m).encode())
    return f"{h.hexdigest()}|{video_count}"


def _scan_directory(base, prefix, keyword, exts):
    """使用公共引擎扫描目录，返回 [(name, full_path, rel_path)] 列表。

    遍历委托 tree_search.search_tree（scandir 迭代 DFS + 线程池分片）；
    语义微调：关键词仅匹配文件名（原实现同时匹配父路径），当前调用方均传空
    关键词，无行为差异。缓存层（_get_cached_scan）保持不变。
    """
    if not os.path.isdir(base):
        return []
    items = search_tree([(base, prefix)], keyword, exts=exts, dirs=False,
                        timeout=3600.0, max_results=10 ** 9)
    results = []
    for it in items:
        path = it['path']
        inner = strip_base_prefix(path)
        results.append((it['name'], os.path.join(base, inner.replace('/', os.sep)), path))
    return results


def _get_top_mtime(base_path):
    """仅取顶层条目的最大 mtime（O(顶层条目数)），用于廉价的缓存失效检测。

    替代 `_get_dir_mtime` 的全树遍历：单层新增/删除/替换会刷新该目录 mtime，
    深层文件变动则由 TTL 到期后的强制重扫兜底，换取每次列表请求 O(1) 级命中。
    """
    max_mtime = 0.0
    try:
        with os.scandir(base_path) as it:
            for e in it:
                try:
                    st = e.stat(follow_symlinks=False)
                    if st.st_mtime > max_mtime:
                        max_mtime = st.st_mtime
                except (OSError, PermissionError):
                    continue
    except (OSError, PermissionError):
        pass
    return max_mtime


def _get_cached_scan(abs_base, prefix, keyword, exts):
    """带缓存的目录扫描：TTL 内且顶层 mtime 未变则 O(顶层条目) 直接命中缓存。

    缓存失效或不存在时才深度扫描；扫描后写回新的 root_mtime 并裁剪超限条目。
    """
    cache_key = (abs_base, keyword)
    now = time.time()

    with _dir_cache_lock:
        cached = _dir_cache.get(cache_key)
        root_mtime = _get_top_mtime(abs_base)
        if cached and (now - cached['timestamp']) < DIR_CACHE_TTL and root_mtime == cached['root_mtime']:
            return cached['data']

    # 缓存失效或不存在，重新扫描
    raw_items = _scan_directory(abs_base, prefix, keyword, exts)
    root_mtime = _get_top_mtime(abs_base)

    with _dir_cache_lock:
        _dir_cache[cache_key] = {
            'data': raw_items,
            'root_mtime': root_mtime,
            'timestamp': now
        }
        # 超限裁剪最旧条目，防内存膨胀
        if len(_dir_cache) > DIR_CACHE_MAX:
            stale = sorted(_dir_cache, key=lambda k: _dir_cache[k]['timestamp'])
            for stale_key in stale[:len(_dir_cache) - DIR_CACHE_MAX]:
                del _dir_cache[stale_key]

    return raw_items


def _get_user_allowed_paths(user_info):
    return FileManager._get_allowed_paths(user_info)


def _find_actual_file(user_info, rel_path):
    """使用统一的路径解析（支持 @<i>/ 前缀）"""
    return FileManager.resolve_path(user_info, rel_path)
