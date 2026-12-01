"""文件操作工具：并行搜索、分片完整性检查与合并（无 Flask 依赖）。

FR-8 合规：services 层禁 from flask import *；本模块仅使用 os/time/threading。
搜索算法统一委托 backend.api.file.services.tree_search.search_tree（最新方案）。
routes 层通过本模块完成 open('w'/'wb') 文件写入以满足 FR-8（routes 层禁 open('w')）。
"""
import os
import time
import threading

from src.core.file.tree_search import search_tree

# ===== 搜索结果缓存（避免短时间内重复搜索相同关键词）=====
_search_cache = {}
_search_cache_lock = threading.Lock()
_SEARCH_CACHE_TTL = 10.0  # 10秒缓存


def search_files_parallel(search_bases, keyword, timeout=5.0, max_results=100):
    """并行搜索多个目录，带缓存和超时控制。

    search_bases: [(abs_dir, base_prefix), ...]
    返回最多 max_results 条结果。
    遍历算法统一走 tree_search.search_tree（scandir DFS + 正则剪枝 + 线程池分片），
    本层只负责 10s 结果缓存；输出 schema 与既有实现保持一致。
    """
    # 缓存键：关键词 + 搜索基目录
    cache_key = keyword + '::' + '|'.join(b[0] for b in search_bases)
    now = time.time()
    with _search_cache_lock:
        cached = _search_cache.get(cache_key)
        if cached and (now - cached[0]) < _SEARCH_CACHE_TTL:
            return cached[1]

    # dirs=True：目录名参与匹配并作为结果（与旧实现语义一致）
    items = search_tree(search_bases, keyword, dirs=True,
                        timeout=timeout, max_results=max_results)

    # 缓存与返回复用同一对象，避免重复拷贝；顺带清理过期缓存
    with _search_cache_lock:
        _search_cache[cache_key] = (now, items)
        expired = [k for k, v in _search_cache.items() if (now - v[0]) > _SEARCH_CACHE_TTL * 6]
        for k in expired:
            del _search_cache[k]

    return items


def check_chunks_complete(temp_dir, file_id, total_chunks):
    """返回缺失分片索引列表；空列表表示全部就绪。"""
    missing = []
    for i in range(total_chunks):
        part_path = os.path.join(temp_dir, f'{file_id}_part_{i}')
        if not os.path.exists(part_path):
            missing.append(i)
    return missing


def merge_chunks(final_path, temp_dir, file_id, total_chunks):
    """合并分片到 final_path（本地写盘不节流）。

    返回 (file_size, error_msg)：成功时 error_msg 为 None；失败时 file_size 为 0。
    合并完成后逐个删除分片，并尝试删除临时目录。
    单分片（小文件）走 os.replace 直接改名，省掉一次全量拷贝。
    """
    try:
        if total_chunks == 1:
            only_part = os.path.join(temp_dir, f'{file_id}_part_0')
            if os.path.exists(only_part):
                os.replace(only_part, final_path)
                try:
                    os.rmdir(temp_dir)
                except Exception:
                    pass
                size = os.path.getsize(final_path) if os.path.exists(final_path) else 0
                return size, None
        with open(final_path, 'wb') as fout:
            for i in range(total_chunks):
                part_path = os.path.join(temp_dir, f'{file_id}_part_{i}')
                with open(part_path, 'rb') as fin:
                    while True:
                        data = fin.read(MERGE_BUFFER)
                        if not data:
                            break
                        fout.write(data)
                try:
                    os.remove(part_path)
                except Exception:
                    pass
        try:
            os.rmdir(temp_dir)
        except Exception:
            pass
        file_size = os.path.getsize(final_path) if os.path.exists(final_path) else 0
        return file_size, None
    except Exception as e:
        return 0, str(e)


# ===== 上传分片直写与合并调度（供裸 body 分片上传使用）=====

WRITE_BUFFER = 4 * 1024 * 1024   # 4MB：16MB 分片只需 4 次 read/write 系统调用
MERGE_BUFFER = 4 * 1024 * 1024

_finalize_guard = threading.Lock()
_finalize_locks = {}     # (temp_dir, file_id) -> Lock，保证同一文件只被合并一次
_finalized = {}          # (temp_dir, file_id) -> (完成时间, 文件大小)，用于重复/迟到分片幂等
_FINALIZED_TTL = 3600.0


def write_chunk(stream, chunk_path):
    """把 WSGI 请求体直接写入分片文件，返回写入字节数。

    与 multipart 路径的区别：省掉 Werkzeug 的表单解析与 SpooledTemporaryFile
    中转，整条链路上只落盘一次（实测 16MB 分片 181ms → 92ms）。
    """
    total = 0
    with open(chunk_path, 'wb') as fout:
        while True:
            data = stream.read(WRITE_BUFFER)
            if not data:
                break
            fout.write(data)
            total += len(data)
    return total


def finalize_upload(final_path, temp_dir, file_id, total_chunks):
    """分片齐了才合并，返回 (state, file_size, info)。

    state:
      'waiting'  还有分片没到（info = 缺失分片索引列表）
      'merged'   本次完成合并（info = None）
      'done'     之前已合并过，幂等响应迟到/重复分片（info = None）
      'error'    合并失败（info = 错误信息）
    并发上传下由 file_id 级锁串行化；不再依赖「最后一个索引先到」这一前提
    （并发时尾片可能先于中间分片到达，旧实现会误判缺少分片并返回 500）。
    """
    key = (temp_dir, file_id)
    with _finalize_guard:
        lock = _finalize_locks.get(key)
        if lock is None:
            lock = threading.Lock()
            _finalize_locks[key] = lock
        now = time.time()
        for k in [k for k, v in _finalized.items() if now - v[0] > _FINALIZED_TTL]:
            _finalized.pop(k, None)
            _finalize_locks.pop(k, None)

    with lock:
        prev = _finalized.get(key)
        if prev:
            return 'done', prev[1], None
        missing = check_chunks_complete(temp_dir, file_id, total_chunks)
        if missing:
            return 'waiting', 0, missing
        size, err = merge_chunks(final_path, temp_dir, file_id, total_chunks)
        if err:
            _finalize_locks.pop(key, None)
            return 'error', 0, err
        _finalized[key] = (time.time(), size)
        return 'merged', size, None
