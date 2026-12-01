try:
    import psutil
    HAS_PSUTIL = True
except ImportError:
    HAS_PSUTIL = False
import os
import time
import logging

from src.core.file.tree_search import search_tree

logger = logging.getLogger(__name__)


class SystemMonitor:
    @staticmethod
    def get_system_info():
        if not HAS_PSUTIL:
            return {
                'cpu': {'percent': 0, 'count': 0, 'frequency': None},
                'memory': {'total': 0, 'available': 0, 'percent': 0},
                'disk': {'total': 0, 'free': 0, 'percent': 0},
                'network': {'bytes_sent': 0, 'bytes_recv': 0},
                'gpu': None,
                'process': {'pid': os.getpid(), 'cpu_percent': 0, 'memory_mb': 0, 'threads': 0, 'uptime': 0},
            }
        cpu_percent = psutil.cpu_percent(interval=0.5)
        cpu_count = psutil.cpu_count()
        cpu_freq = psutil.cpu_freq()

        memory = psutil.virtual_memory()
        disk = psutil.disk_usage('/')

        net_io = psutil.net_io_counters()

        # 获取 GPU 信息（如果有）
        gpu_info = None
        try:
            import torch
            if torch.cuda.is_available():
                gpu_info = {
                    'name': torch.cuda.get_device_name(0),
                    'memory_total': torch.cuda.get_device_properties(0).total_mem,
                    'memory_used': torch.cuda.memory_allocated(0),
                }
        except Exception:
            logger.warning("GPU 信息获取失败")

        # 进程信息
        process = psutil.Process(os.getpid())
        process_info = {
            'pid': process.pid,
            'cpu_percent': process.cpu_percent(interval=0.1),
            'memory_mb': process.memory_info().rss / 1024 / 1024,
            'threads': process.num_threads(),
            'uptime': time.time() - process.create_time(),
        }

        return {
            'cpu': {
                'percent': cpu_percent,
                'count': cpu_count,
                'frequency': cpu_freq.current if cpu_freq else None,
            },
            'memory': {
                'total': memory.total,
                'available': memory.available,
                'percent': memory.percent,
            },
            'disk': {
                'total': disk.total,
                'free': disk.free,
                'percent': disk.percent,
            },
            'network': {
                'bytes_sent': net_io.bytes_sent,
                'bytes_recv': net_io.bytes_recv,
            },
            'gpu': gpu_info,
            'process': process_info,
        }

    @staticmethod
    def get_directory_sizes(paths):
        """获取多个目录的大小（遍历统一委托 tree_search，条目 size 累加）"""
        result = {}
        for path in paths:
            if os.path.isdir(path):
                items = search_tree([(path, '')], '', timeout=30.0, max_results=10 ** 9)
                result[path] = sum(it.get('size', 0) for it in items)
            else:
                result[path] = 0
        return result
