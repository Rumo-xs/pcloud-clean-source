import sys
import os
import logging

logger = logging.getLogger(__name__)


def detect_platform():
    if sys.platform.startswith('win'):
        return 'windows'
    elif sys.platform == 'darwin':
        return 'macos'
    elif sys.platform.startswith('linux'):
        return 'linux'
    return 'unknown'


def detect_cpu_count():
    try:
        return os.cpu_count() or 4
    except Exception:
        logger.warning("检测CPU核心数失败，默认返回4")
        return 4


def detect_memory_gb():
    try:
        import psutil
        mem = psutil.virtual_memory()
        return mem.total / (1024 ** 3)
    except ImportError:
        pass
    try:
        if sys.platform == 'darwin':
            import subprocess
            result = subprocess.run(
                ['sysctl', '-n', 'hw.memsize'],
                capture_output=True, text=True
            )
            return int(result.stdout.strip()) / (1024 ** 3)
        elif sys.platform.startswith('linux'):
            with open('/proc/meminfo', 'r') as f:
                for line in f:
                    if line.startswith('MemTotal:'):
                        return int(line.split()[1]) / (1024 ** 2)
        elif sys.platform.startswith('win'):
            import ctypes
            kernel32 = ctypes.windll.kernel32
            mem_info = ctypes.c_ulonglong()
            kernel32.GetPhysicallyInstalledSystemMemory(ctypes.byref(mem_info))
            return mem_info.value / (1024 ** 2)
    except Exception:
        logger.warning("检测内存大小失败")
    return 8.0


def is_wsl():
    try:
        with open('/proc/version', 'r') as f:
            version = f.read().lower()
            return 'microsoft' in version or 'wsl' in version
    except OSError:
        return False


def get_optimal_batch_size(device_type='cpu'):
    cpu_count = detect_cpu_count()
    memory_gb = detect_memory_gb()

    if device_type == 'cuda':
        if memory_gb >= 32:
            return 64
        elif memory_gb >= 16:
            return 32
        elif memory_gb >= 8:
            return 16
        else:
            return 8
    elif device_type == 'mps':
        if memory_gb >= 32:
            return 32
        elif memory_gb >= 16:
            return 16
        else:
            return 8
    else:
        if cpu_count >= 16:
            return 16
        elif cpu_count >= 8:
            return 8
        else:
            return 4


def get_optimal_beam_size(device_type='cpu'):
    memory_gb = detect_memory_gb()

    if device_type == 'cuda':
        if memory_gb >= 16:
            return 5
        elif memory_gb >= 8:
            return 3
        else:
            return 2
    elif device_type == 'mps':
        if memory_gb >= 16:
            return 3
        else:
            return 2
    else:
        return 2


def get_optimal_max_length(device_type='cpu'):
    memory_gb = detect_memory_gb()

    if memory_gb >= 16:
        return 512
    elif memory_gb >= 8:
        return 256
    else:
        return 128


def get_platform_info():
    return {
        'platform': detect_platform(),
        'cpu_count': detect_cpu_count(),
        'memory_gb': round(detect_memory_gb(), 1),
        'is_wsl': is_wsl(),
    }
