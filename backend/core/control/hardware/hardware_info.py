"""
硬件信息检测模块
检测 CPU/GPU/内存信息，为资源分配提供依据
"""
import os
import re
import sys
import json
import time
import logging
import threading
import subprocess
from dataclasses import dataclass, field, asdict

from src.base.paths import BIN_DIR

_log = logging.getLogger('hardware_info')


@dataclass
class CPUInfo:
    cores_physical: int = 0        # 物理核心数
    cores_logical: int = 0         # 逻辑核心数（含超线程）
    usage_percent: float = 0.0     # 当前 CPU 使用率
    load_avg_1min: float = 0.0     # 1 分钟平均负载
    recommended_threads: int = 2   # FFmpeg 推荐线程数

@dataclass
class GPUInfo:
    available: bool = False       # 是否有可用 GPU
    name: str = ''                 # GPU 名称
    vram_total_mb: int = 0         # 显存总量 (MB)
    vram_used_mb: int = 0          # 显存已用 (MB)
    encoder_nvenc: bool = False    # 是否支持 NVENC 编码
    decoder_nvenc: bool = False    # 是否支持 NVDEC 解码
    encoder_vaapi: bool = False    # 是否支持 VAAPI
    encoder_qsv: bool = False      # 是否支持 Intel QSV

@dataclass
class MemoryInfo:
    total_mb: int = 0              # 总内存 (MB)
    available_mb: int = 0          # 可用内存 (MB)
    used_mb: int = 0               # 已用内存 (MB)
    usage_percent: float = 0.0     # 内存使用率

@dataclass
class SystemLoad:
    cpu: CPUInfo = None
    gpu: GPUInfo = None
    memory: MemoryInfo = None
    timestamp: float = 0.0


class HardwareDetector:
    """硬件检测器 (单例)"""

    _instance = None
    _lock = threading.Lock()

    def __new__(cls):
        with cls._lock:
            if cls._instance is None:
                cls._instance = super().__new__(cls)
                cls._instance._initialized = False
            return cls._instance

    def __init__(self):
        if self._initialized:
            return
        self._initialized = True
        self._cache = {}
        self._cache_lock = threading.Lock()
        self._detect_once()

    def _detect_once(self):
        """一次性检测静态硬件信息"""
        cpu = CPUInfo()
        gpu = GPUInfo()
        mem = MemoryInfo()

        # CPU 核心数
        try:
            cpu.cores_logical = os.cpu_count() or 1
            if sys.platform == 'win32':
                cpu.cores_physical = int(os.environ.get('NUMBER_OF_PROCESSORS', cpu.cores_logical))
            else:
                with open('/proc/cpuinfo') as f:
                    cores = set()
                    for line in f:
                        if line.startswith('core id'):
                            cores.add(line.strip().split(':')[-1].strip())
                    cpu.cores_physical = len(cores) or cpu.cores_logical
        except Exception:
            cpu.cores_logical = 4
            cpu.cores_physical = 2

        cpu.recommended_threads = max(1, cpu.cores_physical - 1)

        # GPU 检测
        self._detect_gpu(gpu)

        # 内存
        self._detect_memory(mem)

        self._static_info = SystemLoad(
            cpu=cpu, gpu=gpu, memory=mem,
            timestamp=time.time()
        )

    def _detect_gpu(self, gpu: GPUInfo):
        """检测 GPU 信息"""
        # 检查 nvidia-smi
        try:
            result = subprocess.run(
                ['nvidia-smi', '--query-gpu=name,memory.total,memory.used',
                 '--format=csv,noheader,nounits'],
                capture_output=True, text=True, timeout=5
            )
            if result.returncode == 0 and result.stdout.strip():
                parts = result.stdout.strip().split(',')
                gpu.available = True
                gpu.name = parts[0].strip()
                try:
                    gpu.vram_total_mb = int(parts[1].strip())
                    gpu.vram_used_mb = int(parts[2].strip())
                except (ValueError, IndexError):
                    pass
                gpu.encoder_nvenc = True
                gpu.decoder_nvenc = True
                _log.info("检测到 NVIDIA GPU: %s, 显存: %dMB", gpu.name, gpu.vram_total_mb)
                return
        except (FileNotFoundError, subprocess.TimeoutExpired):
            pass

        # 检查 FFmpeg 支持的编码器
        try:
            result = subprocess.run(
                [os.path.join(BIN_DIR, 'ffmpeg.exe'), '-encoders'],
                capture_output=True, text=True, timeout=5
            )
            output = result.stdout + result.stderr
            if 'h264_nvenc' in output:
                gpu.available = True
                gpu.encoder_nvenc = True
                gpu.name = 'NVIDIA (NVENC)'
                _log.info("检测到 NVIDIA NVENC 编码器")
            if 'h264_vaapi' in output:
                gpu.available = True
                gpu.encoder_vaapi = True
                if not gpu.name:
                    gpu.name = 'VAAPI'
            if 'h264_qsv' in output:
                gpu.available = True
                gpu.encoder_qsv = True
                if not gpu.name:
                    gpu.name = 'Intel QSV'
        except Exception:
            pass

        if not gpu.available:
            _log.info("未检测到可用 GPU 加速，使用 CPU 编码")

    def _detect_memory(self, mem: MemoryInfo):
        """检测内存信息"""
        try:
            if sys.platform == 'win32':
                import ctypes
                kernel32 = ctypes.windll.kernel32
                state = ctypes.create_unicode_buffer(256)
                kernel32.GlobalMemoryStatusEx(state)
                mem.total_mb = int(state.split()[1]) // (1024 * 1024)
                mem.available_mb = int(state.split()[3]) // (1024 * 1024)
            else:
                with open('/proc/meminfo') as f:
                    for line in f:
                        if line.startswith('MemTotal:'):
                            mem.total_mb = int(line.split()[1]) // 1024
                        elif line.startswith('MemAvailable:'):
                            mem.available_mb = int(line.split()[1]) // 1024
        except Exception:
            mem.total_mb = 8192
            mem.available_mb = 4096

        if mem.total_mb > 0:
            mem.used_mb = mem.total_mb - mem.available_mb
            mem.usage_percent = round((mem.used_mb / mem.total_mb) * 100, 1)

    def get_static_info(self) -> SystemLoad:
        """获取静态硬件信息（不变的部分）"""
        return self._static_info

    def get_dynamic_load(self) -> SystemLoad:
        """获取动态负载信息"""
        info = self._static_info

        # 获取当前 CPU 使用率
        cpu_usage = self._get_cpu_usage()
        mem_usage = self._get_memory_usage()

        return SystemLoad(
            cpu=CPUInfo(
                cores_physical=info.cpu.cores_physical,
                cores_logical=info.cpu.cores_logical,
                usage_percent=cpu_usage,
                recommended_threads=info.cpu.recommended_threads,
            ),
            gpu=info.gpu,
            memory=MemoryInfo(
                total_mb=info.memory.total_mb,
                available_mb=info.memory.available_mb,
                used_mb=info.memory.total_mb - mem_usage * info.memory.total_mb // 100 if info.memory.total_mb else 0,
                usage_percent=mem_usage,
            ),
            timestamp=time.time()
        )

    def _get_cpu_usage(self) -> float:
        """获取当前 CPU 使用率"""
        try:
            if sys.platform == 'win32':
                import ctypes
                kernel32 = ctypes.windll.kernel32
                idle, kernel, user = ctypes.c_ulonglong(), ctypes.c_ulonglong(), ctypes.c_ulonglong()
                kernel32.GetSystemTimes(ctypes.byref(idle), ctypes.byref(kernel), ctypes.byref(user))
                total1 = idle.value + kernel.value + user.value
                idle1 = idle.value
                time.sleep(0.1)
                kernel32.GetSystemTimes(ctypes.byref(idle), ctypes.byref(kernel), ctypes.byref(user))
                total2 = idle.value + kernel.value + user.value
                idle2 = idle.value
                delta_total = total2 - total1
                delta_idle = idle2 - idle1
                if delta_total > 0:
                    return round(100.0 * (1 - delta_idle / delta_total), 1)
            else:
                with open('/proc/stat') as f:
                    line = f.readline().strip().split()
                if line[0] == 'cpu':
                    vals = [int(v) for v in line[1:]]
                    total1 = sum(vals)
                    idle1 = vals[3]
                    time.sleep(0.1)
                    with open('/proc/stat') as f:
                        line = f.readline().strip().split()
                    vals = [int(v) for v in line[1:]]
                    total2 = sum(vals)
                    idle2 = vals[3]
                    return round(100.0 * (1 - (idle2 - idle1) / (total2 - total1)), 1)
        except Exception:
            pass
        return 0.0

    def _get_memory_usage(self) -> float:
        """获取当前内存使用率"""
        try:
            if sys.platform == 'win32':
                import ctypes
                state = ctypes.create_unicode_buffer(256)
                ctypes.windll.kernel32.GlobalMemoryStatusEx(state)
                vals = state.split()
                if len(vals) > 3:
                    total = int(vals[1])
                    avail = int(vals[3])
                    if total > 0:
                        return round(100.0 * (1 - avail / total), 1)
            else:
                with open('/proc/meminfo') as f:
                    total, avail = 0, 0
                    for line in f:
                        if line.startswith('MemTotal:'):
                            total = int(line.split()[1])
                        elif line.startswith('MemAvailable:'):
                            avail = int(line.split()[1])
                    if total > 0:
                        return round(100.0 * (1 - avail / total), 1)
        except Exception:
            pass
        return 0.0


# 全局单例
hw_detector = HardwareDetector()
