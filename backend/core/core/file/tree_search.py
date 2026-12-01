"""公共目录树搜索引擎（core 中台）：统一最新方案（scandir DFS + 正则剪枝 + 线程池分片 + 超时/上限）。

供 api 各域（file、misc 全局搜索等）与 core 模块（music、subtitle 等）注入扩展名/目录匹配策略
统一调用，避免各处各自 os.walk/os.scandir 重复实现。无 Flask 依赖（FR-8：services 层合规），
无项目内依赖，任何层均可引用且不引入循环导入。

对外入口：search_tree() / strip_base_prefix()
"""
import os
import re
import time
import threading
from concurrent.futures import ThreadPoolExecutor


def strip_base_prefix(path):
    """去除结果 path 中的 '@<idx>/' 多基目录前缀，返回相对子路径；无前缀原样返回。"""
    if path.startswith('@') and '/' in path:
        return path.split('/', 1)[1]
    return path


def search_tree(search_bases, keyword="", exts=None, dirs=False,
                timeout=5.0, max_results=100, recursive=True, skip_dir=None):
    """递归搜索目录树（scandir 迭代 DFS + 预编译正则 + 直接子目录分片并发）。

    search_bases: [(abs_dir, base_prefix), ...]，base_prefix 自动补 '/'。
    keyword:      子串关键词（空串=全量收集）；不区分大小写，C 层正则匹配零 Python 分配。
    exts:         文件扩展名白名单（如 ('.mp4', '.mkv')），None 表示不过滤；目录恒下钻。
    dirs:         True 目录名参与匹配并作为结果收集；False 只搜/只收集文件。
    timeout:      秒，超时自动停止（stop_event + deadline 双保险）。
    max_results:  全局结果上限，达到即止。
    recursive:    True 递归子目录；False 仅扫描各基目录的直接条目（顶层文件/目录收集）。
    skip_dir:     可调用 dir_name -> bool，命中则跳过该目录（不下钻、不收集）；None 不跳过。

    返回最多 max_results 条结果，统一 schema：
        {'name', 'path', 'type'('dir'/'file'), 'size', 'modified'}
    path 为相对基目录路径（含 base_prefix，如 '@0/sub/a.mp4'），正斜杠分隔。
    """
    kw_re = re.compile(re.escape(keyword), re.IGNORECASE) if keyword else None
    # 规范化前缀，保证以 '/' 结尾（已结尾则不重复拼接），简化后续 path 拼接；
    # exts 兼容 set/list 输入，统一为 tuple 供 DirEntry.endswith 使用
    search_bases = [(b, ('' if not p else (p if p.endswith('/') else p + '/'))) for b, p in search_bases]
    if exts and not isinstance(exts, (tuple, list)):
        exts = tuple(exts)
    deadline = time.time() + timeout
    stop = threading.Event()
    results = []
    lock = threading.Lock()

    def _scan_subtree(root, prefix, max_items):
        """scandir 迭代式深度扫描一棵子树，返回本地结果（单线程任务单元）。

        显式栈 (path, prefix) 防深目录栈溢出；DirEntry.stat() 一次调用取 size/mtime
        并命中条目内部缓存，避免重复系统调用。recursive=False 时不入栈子任务。
        """
        local = []
        stack = [(root, prefix)] if recursive else []
        while stack and not stop.is_set():
            if time.time() > deadline:
                stop.set()
                break
            cur, cur_prefix = stack.pop()
            try:
                entries = os.scandir(cur)
            except (OSError, PermissionError):
                continue
            with entries:
                for e in entries:
                    if stop.is_set():
                        break
                    try:
                        is_dir = e.is_dir(follow_symlinks=False)
                        is_file = (not is_dir) and e.is_file(follow_symlinks=False)
                    except OSError:
                        continue
                    if not is_dir and not is_file:
                        continue  # 符号链接等非常规条目，防止递归环
                    if not is_dir and exts and not e.name.lower().endswith(exts):
                        continue  # 扩展名白名单过滤
                    if is_dir and skip_dir is not None and skip_dir(e.name):
                        continue  # 跳过无关目录（不下钻不收集）
                    child_prefix = cur_prefix + e.name + '/'
                    if kw_re is not None and kw_re.search(e.name) is None:
                        if is_dir:
                            stack.append((e.path, child_prefix))  # 名称未命中的目录仍下钻
                        continue
                    if is_dir:
                        if dirs:  # 目录名命中且调用方需要收集目录条目
                            try:
                                mtime = e.stat().st_mtime
                            except OSError:
                                mtime = 0
                            local.append({'name': e.name, 'path': cur_prefix + e.name,
                                          'type': 'dir', 'size': 0, 'modified': mtime})
                        stack.append((e.path, child_prefix))
                    else:
                        try:
                            st = e.stat()
                            size, mtime = st.st_size, st.st_mtime
                        except OSError:
                            size, mtime = 0, 0
                        local.append({'name': e.name, 'path': cur_prefix + e.name,
                                      'type': 'file', 'size': size, 'modified': mtime})
                    if len(local) >= max_items:
                        stop.set()
                        break
        return local

    pool = ThreadPoolExecutor(max_workers=min((os.cpu_count() or 4), 8))
    futures = []
    try:
        # 顶层条目：目录提交为子任务并行扫，文件在主线程直接收集
        for base_dir, base_prefix in search_bases:
            try:
                top = os.scandir(base_dir)
            except (OSError, PermissionError):
                continue
            with top:
                for e in top:
                    if stop.is_set():
                        break
                    try:
                        is_dir = e.is_dir(follow_symlinks=False)
                    except OSError:
                        continue
                    if is_dir:
                        if skip_dir is not None and skip_dir(e.name):
                            continue  # 跳过无关目录（不下钻不收集）
                        if dirs and (kw_re is None or kw_re.search(e.name)):
                            try:
                                mtime = e.stat().st_mtime
                            except OSError:
                                mtime = 0
                            with lock:
                                if len(results) >= max_results:
                                    stop.set()
                                    break
                                results.append({'name': e.name, 'path': base_prefix + e.name,
                                                'type': 'dir', 'size': 0, 'modified': mtime})
                        futures.append(pool.submit(
                            _scan_subtree, e.path, base_prefix + e.name + '/', max_results))
                    elif (not exts or e.name.lower().endswith(exts)) \
                            and (kw_re is None or kw_re.search(e.name)):
                        try:
                            st = e.stat()
                            size, mtime = st.st_size, st.st_mtime
                        except OSError:
                            size, mtime = 0, 0
                        with lock:
                            if len(results) >= max_results:
                                stop.set()
                                break
                            results.append({'name': e.name, 'path': base_prefix + e.name,
                                            'type': 'file', 'size': size, 'modified': mtime})

        # 等待任务完成或到达 deadline；超时后由 stop 促使未完成任务快速自检退出
        for fut in futures:
            try:
                local = fut.result(timeout=max(0.0, deadline - time.time()))
            except Exception:
                break
            if local:
                with lock:
                    results.extend(local)
                    if len(results) >= max_results:
                        stop.set()
    finally:
        stop.set()
        pool.shutdown(wait=True)

    # 全局截断：返回固定上限内的结果（与调用方约定同一对象，避免重复拷贝）
    return results[:max_results]