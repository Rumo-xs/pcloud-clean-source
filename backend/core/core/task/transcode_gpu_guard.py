"""转码 GPU 资源保护：显存/利用率限制 + ffmpeg 进程节流。

设计依据（2026-10-13 实测，RTX 3060 Laptop 6GB + ffmpeg 7.1，脚本 _tmp_gpu_guard/probe.py）：

| 场景（60s 1080p / 30s 4K 源，h264_nvenc -preset p4） | 显存增量 | GPU util 均值/峰值 | 速度 |
|---|---|---|---|
| 1080p 零拷贝（NVDEC→NVENC）              | 311 MiB | 11% / 22% | 364 fps |
| 1080p 零拷贝 + -extra_hw_frames 2 -surfaces 4 | 319 MiB | 10% / 20% | 360 fps |
| 1080p 零拷贝 + 40% 占空比节流             | 323 MiB |  5% / 21% | 160 fps |
| 4K 零拷贝                                 | 847 MiB |  9% / 28% | 201 fps |
| 4K 零拷贝 + -extra_hw_frames 2 -surfaces 4 | 885 MiB |  9% / 30% | 200 fps |
| 4K CPU 解码 + NVENC（关 hwaccel）         | 484 MiB | 34% / 43% | 193 fps |

由此定下三条策略（不做无效功）：
1. `-extra_hw_frames` / `-surfaces` 实测对显存无可测影响（差值在噪声内）→ **不加这两个参数**。
   显存大头是 CUDA context + 帧池，命令行压不下去。
2. 真正能压显存的是**并发路数**与**关掉 hwaccel 零拷贝**（4K 847→484 MiB，省 43%，
   代价是 GPU util 9%→34%，因为帧要经 PCIe 上传）→ 显存紧张时自动降级为 CPU 解码。
3. 真正能压 GPU 占用的是**进程节流**：挂起 ffmpeg 让出时间片，
   40% 占空比 → util 均值 11%→5%，速度线性下降（364→160 fps），代价可控且可预测。

⚠️ 判据必须用 max(gpu, encoder, decoder)，不能只看 utilization.gpu：
   1080p 零拷贝转码中实测 utilization.gpu=8~11%，而 encoder=100%、decoder=51%。
   NVENC/NVDEC 是独立于 CUDA 核心的专用引擎，utilization.gpu 不统计它们 ——
   只看 gpu 读数做节流，对零拷贝转码等于完全没有保护（已实测踩到：保护开关几乎不影响耗时）。
"""
import logging
import shutil
import subprocess
import threading
import time

_log = logging.getLogger('transcode')

_SAMPLE_TTL = 0.3          # 采样结果进程级共享，避免多任务各跑各的
_sample_lock = threading.Lock()
_sample = {'at': 0.0, 'data': None}

_SMI_QUERY = ['--query-gpu=utilization.gpu,utilization.encoder,utilization.decoder,'
              'memory.used,memory.total',
              '--format=csv,noheader,nounits']

# NVML 直读（venv 自带 pynvml）：单次 0.06ms，比 nvidia-smi 子进程（约 400ms）快三个数量级，
# 因此节流周期可以做到 0.5s 而不给系统添负担。NVML 不可用时才回退子进程。
_nvml = {'ready': False, 'failed': False, 'handle': None, 'lib': None}


def _nvml_init() -> bool:
    """惰性初始化 NVML（只做一次，失败则永久回退 nvidia-smi）"""
    if _nvml['ready'] or _nvml['failed']:
        return _nvml['ready']
    try:
        import warnings
        with warnings.catch_warnings():
            warnings.simplefilter('ignore')     # pynvml 已弃用警告，与本项目无关
            import pynvml
        pynvml.nvmlInit()
        _nvml['handle'] = pynvml.nvmlDeviceGetHandleByIndex(0)
        _nvml['lib'] = pynvml
        _nvml['ready'] = True
    except Exception as e:
        _log.info(f"NVML 不可用（回退 nvidia-smi 采样）: {e}")
        _nvml['failed'] = True
    return _nvml['ready']


def _nvml_read() -> dict:
    """通过 NVML 读取，失败返回 None（由调用方回退）"""
    if not _nvml_init():
        return None
    try:
        lib = _nvml['lib']
        h = _nvml['handle']
        util = lib.nvmlDeviceGetUtilizationRates(h).gpu
        try:
            enc = lib.nvmlDeviceGetEncoderUtilization(h)[0]
        except Exception:
            enc = 0
        try:
            dec = lib.nvmlDeviceGetDecoderUtilization(h)[0]
        except Exception:
            dec = 0
        mem = lib.nvmlDeviceGetMemoryInfo(h)
        return {
            'ok': True, 'util': int(util), 'enc': int(enc), 'dec': int(dec),
            'load': max(int(util), int(enc), int(dec)),
            'mem_used': int(mem.used // 1048576), 'mem_total': int(mem.total // 1048576),
        }
    except Exception as e:
        _log.debug(f"NVML 读取失败: {e}")
        return None


def sample_gpu(force: bool = False) -> dict:
    """采样 GPU 状态（进程级缓存 _SAMPLE_TTL 秒）。

    返回 {'ok', 'util', 'enc', 'dec', 'load', 'mem_used', 'mem_total'}
    load = max(gpu, encoder, decoder) —— 转码对显卡的真实占用。

    为什么不能直接看 utilization.gpu（2026-10-13 实测，1080p 零拷贝转码中）：
        utilization.gpu=8~11%  utilization.encoder=100%  utilization.decoder=51%
    NVENC/NVDEC 是独立于 CUDA 核心的专用硬件引擎，utilization.gpu 只统计 CUDA 核，
    「显卡占用」读数几乎为零 → 用它当节流判据等于没有保护。
    ok=False 表示 NVIDIA 卡不可用/采样失败（此时所有限制都不得拦截任务）。
    """
    now = time.time()
    with _sample_lock:
        data = _sample['data']
        if data is not None and not force and now - _sample['at'] < _SAMPLE_TTL:
            return dict(data)
        result = {'ok': False, 'util': 0, 'enc': 0, 'dec': 0, 'load': 0,
                  'mem_used': 0, 'mem_total': 0}
        nv = _nvml_read()
        if nv:
            result = nv
        else:
            result = _smi_read(result)
        _sample['data'] = result
        _sample['at'] = now
        return dict(result)


def _smi_read(fallback: dict) -> dict:
    """nvidia-smi 子进程采样（NVML 不可用时的兜底，返回 fallback 表示采样失败）"""
    smi = shutil.which('nvidia-smi')
    if not smi:
        return fallback
    try:
        out = subprocess.run([smi] + _SMI_QUERY, capture_output=True,
                             text=True, timeout=5, encoding='utf-8', errors='replace')
        line = (out.stdout or '').strip().split('\n')[0]
        parts = [p.strip() for p in line.split(',')]
        if len(parts) >= 5:
            util = int(float(parts[0]))
            enc = int(float(parts[1]))
            dec = int(float(parts[2]))
            return {
                'ok': True,
                'util': util,
                'enc': enc,
                'dec': dec,
                'load': max(util, enc, dec),
                'mem_used': int(float(parts[3])),
                'mem_total': int(float(parts[4])),
            }
    except Exception as e:
        _log.debug(f"nvidia-smi 采样失败: {e}")
    return fallback


def gpu_status_snapshot(force: bool = True) -> dict:
    """实时 GPU 快照（设置页展示用，force 强制刷新不读缓存）"""
    st = sample_gpu(force=force)
    out = {
        'available': st['ok'],
        'util': st['util'],
        'enc': st['enc'],
        'dec': st['dec'],
        'load': st['load'],
        'mem_used': st['mem_used'],
        'mem_total': st['mem_total'],
    }
    out['mem_limit'] = GPUGuard(_DefaultSettings()).mem_limit(st['mem_total'])
    return out


class _DefaultSettings:
    """读取真实设置前的兜底（避免快照接口依赖转码管理器实例）"""
    gpu_guard_enabled = True
    gpu_util_limit = 80
    gpu_mem_limit_mb = 0
    gpu_max_concurrent = 1


def est_job_mem_mb(width: int, height: int, hwaccel: bool) -> int:
    """预估单路转码的显存占用（MB），按实测反推的保守公式。

    零拷贝：300（CUDA context）+ 帧池 58 帧 × 帧大小 → 1080p≈471 / 4K≈984（实测 311/847，留余量）
    CPU 解码：350 + 12 帧 × 帧大小 → 1080p≈385 / 4K≈492（实测 4K 484）
    """
    w = width if width > 0 else 1920
    h = height if height > 0 else 1080
    frame_mb = w * h * 1.5 / 1048576.0
    return int(300 + frame_mb * 58) if hwaccel else int(350 + frame_mb * 12)


class GPUGuard:
    """从转码设置派生的 GPU 限制策略（准入判定 + 节流器工厂）"""

    def __init__(self, settings):
        self.enabled = bool(getattr(settings, 'gpu_guard_enabled', True))
        self.util_limit = self._clamp(getattr(settings, 'gpu_util_limit', 80), 10, 100)
        self.mem_limit_mb = max(0, int(getattr(settings, 'gpu_mem_limit_mb', 0) or 0))
        self.max_concurrent = self._clamp(getattr(settings, 'gpu_max_concurrent', 1), 1, 8)

    @staticmethod
    def _clamp(v, lo, hi):
        try:
            return max(lo, min(hi, int(v)))
        except (TypeError, ValueError):
            return lo

    def mem_limit(self, mem_total: int) -> int:
        """显存上限（MB）。0 = 自动：显卡总显存的 60%。"""
        if self.mem_limit_mb > 0:
            return self.mem_limit_mb
        return int(mem_total * 0.6) if mem_total > 0 else 0

    def admit_ok(self, need_mb: int = 0) -> bool:
        """启动前准入：显存余量是否放得下这一路（采样失败一律放行）。"""
        if not self.enabled:
            return True
        st = sample_gpu()
        if not st['ok']:
            return True
        limit = self.mem_limit(st['mem_total'])
        if limit <= 0:
            return True
        return st['mem_used'] + need_mb <= limit

    def hwaccel_allowed(self, width: int, height: int) -> bool:
        """显存余量是否够跑零拷贝（不够则关 hwaccel，走 CPU 解码省 43% 显存）。"""
        if not self.enabled:
            return True
        st = sample_gpu()
        if not st['ok']:
            return True
        limit = self.mem_limit(st['mem_total'])
        if limit <= 0:
            return True
        return st['mem_used'] + est_job_mem_mb(width, height, True) <= limit

    def throttle_for(self, pid: int, tag: str = ''):
        """为某路 ffmpeg 创建节流器（未启用/无 GPU 时返回空转对象）。

        延迟导入避免与 transcode_gpu_throttle 形成循环 import。
        """
        from .transcode_gpu_throttle import GPUThrottle
        if not self.enabled or pid <= 0:
            return GPUThrottle(0, 0, 0, tag)
        st = sample_gpu()
        limit = self.mem_limit(st['mem_total'])
        return GPUThrottle(pid, self.util_limit, limit, tag)


def gpu_job_admit(settings, jobs, job) -> bool:
    """worker 准入判定：软编码任务不受限；GPU 任务受「并发路数 + 显存余量」约束。

    jobs 传 TranscodeManager.jobs 的当前快照即可（这里只做统计）。
    """

    def _gpu(codec):
        return 'nvenc' in (codec or '') or 'qsv' in (codec or '')

    if not _gpu(job.video_codec):
        return True
    guard = GPUGuard(settings)
    if not guard.enabled:
        return True
    running = sum(1 for j in jobs.values() if j.status == 'running' and _gpu(j.video_codec))
    if running >= guard.max_concurrent:
        _log.debug(f"GPU 转码已达并发上限 {guard.max_concurrent}，任务 {job.job_id} 排队等待")
        return False
    # 按默认 1080p 预留粗判（执行前还会按真实分辨率二次判定是否关零拷贝）
    return guard.admit_ok(est_job_mem_mb(0, 0, True))
