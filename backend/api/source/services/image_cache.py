"""封面代理的磁盘缓存与图片规整。

为什么封面必须由宿主代理（规范 §6.2）：
  - 图床普遍**禁带 Referer**（连 `Referer: http://127.0.0.1/` 都拒），浏览器直连必然 403；
  - 前端直连带防盗链的 CDN 会把源站 URL 与用户 IP 暴露出去，也不受缓存控制。

两条规整（都不是某个源的私货，而是把 CDN 常见畸形数据补成浏览器能认的形态）：

1. **剥 Referer** —— 走代理时一律不下发（`fetch.clean_headers` 只管过滤危险头，
   这里显式删掉 Referer）。
2. **JPEG SOI 修补** —— 部分 CDN 会把 JPEG 的起始标记 `FFD8` 抹掉，体前留若干字节噪声。
   浏览器据此判定"不是图片"。这里做保守修复：只有在**声明是 jpeg**、
   且开头不是任何已知图片签名、但**前 2KB 内出现 JPEG 段标记**时才补 `FFD8`。
   条件收紧是为了绝不误伤正常图片。

缓存：磁盘 LRU，预算 300MB（规范 §6.2）。文件名 = `sha1(url)`，另存一个 `.meta`
放 content-type —— 不用扩展名推断类型（同一 URL 可能协商出不同类型）。
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import time

from src.base.paths import DATA_DIR
from src.core.source_host import fetch

_log = logging.getLogger('source_host.image')

CACHE_DIR = os.path.join(DATA_DIR, 'tmp', 'source_img')
MAX_BYTES = 300 * 1024 * 1024
MAX_IMAGE_BYTES = 8 * 1024 * 1024
KEEP_DAYS = 30

_SIGNATURES = (b'\xff\xd8\xff', b'\x89PNG', b'GIF8', b'BM', b'II*\x00', b'MM\x00*')
_RECOVERY_MARKERS = (b'\xff\xdb', b'\xff\xc0', b'\xff\xc2', b'\xff\xc1')
_SCAN_WINDOW = 2048


def _key(url: str) -> str:
    return hashlib.sha1(url.encode('utf-8')).hexdigest()


def _paths(url: str):
    k = _key(url)
    return os.path.join(CACHE_DIR, k + '.bin'), os.path.join(CACHE_DIR, k + '.meta')


def _looks_like_jpeg(content_type: str, url: str) -> bool:
    if 'jpeg' in (content_type or '') or 'jpg' in (content_type or ''):
        return True
    path = (url or '').split('?')[0].lower()
    return path.endswith('.jpg') or path.endswith('.jpeg')


def repair_image(data: bytes, content_type: str, url: str = '') -> tuple:
    """图片签名规整。返回 `(bytes, content_type)`。"""
    if not data:
        return data, content_type
    if any(data.startswith(sig) for sig in _SIGNATURES):
        return data, content_type
    if not _looks_like_jpeg(content_type, url):
        return data, content_type
    head = data[:_SCAN_WINDOW]
    pos = -1
    for marker in _RECOVERY_MARKERS:
        found = head.find(marker)
        if found >= 0 and (pos < 0 or found < pos):
            pos = found
    if pos < 0:
        return data, content_type
    _log.info('图片缺少 JPEG 起始标记，已补回 SOI（跳过前 %d 字节）', pos)
    return b'\xff\xd8' + data[pos:], 'image/jpeg'


def read_cache(url: str):
    """读缓存命中返回 `(bytes, content_type)`，否则 None。"""
    bin_path, meta_path = _paths(url)
    try:
        if not (os.path.isfile(bin_path) and os.path.isfile(meta_path)):
            return None
        if time.time() - os.path.getmtime(bin_path) > KEEP_DAYS * 86400:
            return None
        with open(meta_path, encoding='utf-8') as f:
            meta = json.load(f)
        with open(bin_path, 'rb') as f:
            return f.read(), meta.get('content_type') or 'application/octet-stream'
    except Exception as e:
        _log.debug('读图片缓存失败 %s: %s', url, e)
        return None


def write_cache(url: str, data: bytes, content_type: str) -> None:
    """原子写缓存（先临时文件再 replace），并在超预算时清一轮。"""
    bin_path, meta_path = _paths(url)
    try:
        os.makedirs(CACHE_DIR, exist_ok=True)
        tmp = bin_path + '.tmp'
        with open(tmp, 'wb') as f:
            f.write(data)
        os.replace(tmp, bin_path)
        with open(meta_path, 'w', encoding='utf-8') as f:
            json.dump({'url': url, 'content_type': content_type, 'ts': time.time()}, f)
    except Exception as e:
        _log.debug('写图片缓存失败 %s: %s', url, e)
        return
    if _dir_size() > MAX_BYTES:
        sweep()


def _dir_size() -> int:
    total = 0
    try:
        for name in os.listdir(CACHE_DIR):
            try:
                total += os.path.getsize(os.path.join(CACHE_DIR, name))
            except OSError:
                continue
    except OSError:
        return 0
    return total


def sweep() -> int:
    """按 mtime 从旧到新删，直到降到预算的 80%。返回删掉的条目数。"""
    entries = []
    try:
        for name in os.listdir(CACHE_DIR):
            path = os.path.join(CACHE_DIR, name)
            try:
                entries.append((os.path.getmtime(path), path))
            except OSError:
                continue
    except OSError:
        return 0
    entries.sort()
    target = int(MAX_BYTES * 0.8)
    size, removed = _dir_size(), 0
    for _mtime, path in entries:
        if size <= target:
            break
        try:
            size -= os.path.getsize(path)
            os.remove(path)
            removed += 1
        except OSError:
            continue
    if removed:
        _log.info('图片缓存清理：删除 %d 个文件，余 %.1f MB', removed, size / 1048576)
    return removed


def get_image(url: str, headers=None) -> tuple:
    """取图（缓存优先）。返回 `(data, content_type)`；失败抛 `fetch.FetchError`。"""
    cached = read_cache(url)
    if cached:
        return cached
    safe_headers = dict(headers or {})
    safe_headers.pop('Referer', None)          # 图床禁带 Referer
    safe_headers.pop('referer', None)
    data, content_type, final_url = fetch.fetch_bytes(
        url, headers=safe_headers, max_bytes=MAX_IMAGE_BYTES, timeout=15.0)
    data, content_type = repair_image(data, content_type, final_url or url)
    if not content_type:
        content_type = 'application/octet-stream'
    if data:
        write_cache(url, data, content_type)
    return data, content_type
