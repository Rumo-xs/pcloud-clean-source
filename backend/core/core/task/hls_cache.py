"""HLS 流媒体配置常量与缓存管理

从 hls_manager.py 拆分而来，提供：
- QUALITY_PROFILES：画质档位配置（标清/高清/原画）
- STREAMING_CONFIG：流式转码全局配置
- HLSManagerCacheMixin：HLSManager 的缓存清理与访问记录方法（混入 HLSManager）

常量置于此文件以避免 streaming_session.py 与 hls_transcoder.py 之间的循环导入。
"""
import os
import json
import shutil
import threading
import time

from src.core.file.tree_search import search_tree


# ===== 画质档位配置 =====
QUALITY_PROFILES = {
    '标清': {
        'label': '标清',
        'scale': '-2:480',
        'bitrate': '1500k',
        'maxrate': '1800k',
        'bufsize': '3600k',
        'subfolder': '480p',
        'priority': 1
    },
    '高清': {
        'label': '高清',
        'scale': '-2:720',
        'bitrate': '3000k',
        'maxrate': '3500k',
        'bufsize': '7000k',
        'subfolder': '720p',
        'priority': 2
    },
    '原画': {
        'label': '原画',
        'scale': None,
        'bitrate': '8000k',
        'maxrate': '10000k',
        'bufsize': '20000k',
        'subfolder': 'original',
        'priority': 3
    }
}

# ===== 流式转码全局配置 =====
STREAMING_CONFIG = {
    'segment_duration': 6,
    'initial_segments': 3,
    'preload_ahead': 30,
    'cache_expire_hours': 8,
    'seek_low_quality_first': True,
    'max_concurrent_transcodes': 3,
    'fast_start_segments': 2,
    'fast_start_bitrate': '1000k',
    'fast_start_scale': '-2:360'
}


# ===== 画质变体解析（sunshine/moonlight 式码率+帧率调节） =====
def resolve_profile(quality: str) -> dict:
    """解析画质档位，支持变体形式 '标清_2000k_30fps'。

    变体格式：<基础档位>_<码率如2000k>_<帧率如30fps>，二者均可选。
    返回基于基础档位克隆的 profile，覆盖 bitrate/maxrate/bufsize/fps，
    并使用独立缓存子目录（如 480p_2000k_30fps），避免与默认档位冲突。
    无法解析时返回 None。
    """
    parts = quality.split('_')
    base = parts[0]
    base_profile = QUALITY_PROFILES.get(base)
    if not base_profile:
        return None
    if len(parts) == 1:
        return base_profile

    variant = dict(base_profile)
    bitrate = None
    fps = None
    for p in parts[1:]:
        if len(p) > 1 and p.endswith('k') and p[:-1].isdigit():
            bitrate = p
        elif len(p) > 3 and p.endswith('fps') and p[:-3].isdigit():
            fps = int(p[:-3])
    if bitrate:
        kb = int(bitrate[:-1])
        variant['bitrate'] = bitrate
        variant['maxrate'] = f'{int(kb * 1.2)}k'
        variant['bufsize'] = f'{kb * 2}k'
    if fps:
        variant['fps'] = fps
    variant['subfolder'] = '_'.join([base_profile['subfolder']] + parts[1:])
    return variant


class HLSManagerCacheMixin:
    """HLSManager 缓存管理方法（混入 HLSManager）"""

    def _start_cache_cleanup_thread(self):
        def cleanup_worker():
            while True:
                time.sleep(3600)
                self._cleanup_expired_cache()

        t = threading.Thread(target=cleanup_worker, daemon=True, name='HLS-CacheCleanup')
        t.start()

    def _load_cache_access(self):
        try:
            if os.path.exists(self.cache_access_file):
                with open(self.cache_access_file, 'r', encoding='utf-8') as f:
                    self.cache_access = json.load(f)
            else:
                self.cache_access = {}
        except Exception:
            self.cache_access = {}

    def _save_cache_access(self):
        try:
            os.makedirs(os.path.dirname(self.cache_access_file), exist_ok=True)
            with open(self.cache_access_file, 'w', encoding='utf-8') as f:
                json.dump(self.cache_access, f, ensure_ascii=False)
        except Exception:
            pass

    def _update_cache_access(self, video_id, quality=None):
        with self.cache_access_lock:
            key = f"{video_id}/{quality}" if quality else video_id
            self.cache_access[key] = time.time()
            self._save_cache_access()

    def _cleanup_expired_cache(self):
        expire_seconds = STREAMING_CONFIG['cache_expire_hours'] * 3600
        current_time = time.time()

        with self.cache_access_lock:
            expired_keys = []
            for key, access_time in self.cache_access.items():
                if current_time - access_time > expire_seconds:
                    expired_keys.append(key)

            for key in expired_keys:
                parts = key.split('/')
                cache_path = os.path.join(self.cache_dir, *parts)
                if os.path.isdir(cache_path):
                    try:
                        shutil.rmtree(cache_path)
                        self.log(f"清理过期缓存: {key}")
                    except Exception as e:
                        self.log(f"清理失败 {key}: {e}")
                del self.cache_access[key]

            if expired_keys:
                self._save_cache_access()

    def _get_cache_size_bytes(self):
        total = 0
        try:
            # 遍历统一委托 tree_search（收集条目 size 累加，跳过缓存访问记录文件）
            items = search_tree([(self.cache_dir, '')], '', timeout=30.0, max_results=10 ** 9)
            for it in items:
                if it['name'] == '.cache_access.json':
                    continue
                total += it.get('size', 0)
        except Exception:
            pass
        return total

    def get_cache_info(self):
        return {
            'cache_dir': self.cache_dir,
            'max_size_gb': self.max_cache_size_gb,
            'current_size_gb': round(self._get_cache_size_bytes() / 1024**3, 2),
            'usage_percent': round(self._get_cache_size_bytes() / (self.max_cache_size_gb * 1024**3) * 100, 1),
            'gpu_available': self.gpu_available,
            'gpu_memory_mb': self.gpu_memory_mb,
            'gpu_pipeline_beta': getattr(self, 'gpu_pipeline_beta', False),
            'real_time_enabled': self.real_time_enabled,
            'streaming_sessions': len(self.streaming_sessions),
            'cache_expire_hours': STREAMING_CONFIG['cache_expire_hours'],
            'available': self.available
        }
