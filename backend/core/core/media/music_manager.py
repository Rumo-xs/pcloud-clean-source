import os
import time
import threading

from src.core.file.tree_search import search_tree


class MusicManager:
    AUDIO_EXTS = {'.mp3', '.flac', '.wav', '.ogg', '.m4a', '.aac', '.wma', '.opus', '.ape', '.aiff'}

    def __init__(self):
        self._cache = {}
        self._cache_time = 0
        self._cache_ttl = 60

    def scan_directory(self, base_path, subdir=''):
        full_path = os.path.join(base_path, subdir) if subdir else base_path
        if not os.path.isdir(full_path):
            return []
        results = []
        try:
            for item in os.listdir(full_path):
                item_path = os.path.join(full_path, item)
                ext = os.path.splitext(item)[1].lower()
                if ext in self.AUDIO_EXTS:
                    try:
                        mtime = os.path.getmtime(item_path)
                    except OSError:
                        mtime = 0
                    try:
                        fsize = os.path.getsize(item_path)
                    except OSError:
                        fsize = 0
                    rel = os.path.join(subdir, item).replace('\\', '/') if subdir else item
                    results.append({
                        'name': item,
                        'path': rel,
                        'size': fsize,
                        'modified': mtime,
                        'type': 'audio',
                        'ext': ext[1:],
                    })
                elif os.path.isdir(item_path):
                    rel_dir = os.path.join(subdir, item).replace('\\', '/') if subdir else item
                    results.append({
                        'name': item,
                        'path': rel_dir,
                        'size': 0,
                        'modified': 0,
                        'type': 'dir',
                        'ext': '',
                    })
        except PermissionError:
            pass
        return results

    def get_audio_files(self, base_path, subdir='', recursive=True):
        cache_key = subdir or '/'
        now = time.time()
        if cache_key in self._cache and now - self._cache_time < self._cache_ttl:
            return self._cache[cache_key]

        full_path = os.path.join(base_path, subdir) if subdir else base_path
        if not os.path.isdir(full_path):
            return []

        files = []
        try:
            if recursive:
                # 遍历统一委托 tree_search.search_tree（scandir DFS + 线程池分片）
                items = search_tree([(base_path, '')], '', exts=tuple(self.AUDIO_EXTS), dirs=False,
                                    timeout=60.0, max_results=10 ** 9)
                for it in items:
                    files.append({
                        'name': it['name'],
                        'path': it['path'],
                        'size': it.get('size', 0),
                        'modified': it.get('modified', 0),
                        'ext': os.path.splitext(it['name'])[1][1:],
                    })
            else:
                files = [item for item in self.scan_directory(base_path, subdir) if item['type'] == 'audio']
        except PermissionError:
            pass

        self._cache[cache_key] = files
        self._cache_time = now
        return files

    def invalidate_cache(self):
        self._cache = {}
        self._cache_time = 0
