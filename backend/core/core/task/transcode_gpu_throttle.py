"""转码 GPU 节流器：超限时挂起 ffmpeg 进程让出显卡时间片。

从 transcode_gpu_guard.py 拆出（单文件 ≤300 行）。占用超限按「占空比」让出
（运行占比 = 上限/实测），显存超限则整段暂停等待释放。

实测（RTX 3060 Laptop 6GB，ffmpeg 7.1，1080p 60s 源，h264_nvenc）：
- 40% 占空比 → GPU 占用均值 11%→5%，速度 364→160 fps（代价线性可控）
- 上限 80% → 耗时 1.12x；上限 50% → 1.59x（让出 4.0s）；上限 20% → 4.16x（让出 19.9s）

两条硬经验：
1. 判据必须是 max(gpu, encoder, decoder) —— 转码时 utilization.gpu 只有 8~11%，
   而 encoder=100%/decoder=51%（NVENC/NVDEC 是独立硬件引擎，gpu 读数不统计）。
2. 必须带滞回（低于上限 70% 才退出节流）：刚让出后的采样常读到挂起期的低值，
   不留滞回会反复进出节流，实测占空比只能到目标的一半。
"""
import logging
import threading

from .transcode_gpu_guard import sample_gpu

_log = logging.getLogger('transcode')


class GPUThrottle(threading.Thread):
    """周期采样 GPU，超限时挂起 ffmpeg 进程让出 GPU 时间片（Windows: psutil suspend/resume）。

    - 占用超限（判据 = max(gpu, encoder, decoder)）：按占空比让出（运行占比 = 上限/实测），
      实测 40% 占空比时 GPU 占用均值 11%→5%、速度 364→160 fps，代价线性可控。
    - 显存超限：整段暂停等待其它进程释放，连续超限 MEM_GIVEUP 次后放弃（防止基线本身超限导致饿死）。
    """

    PERIOD = 0.3        # 采样周期：NVML 单次 0.06ms，可以密采；nvidia-smi 兜底时会按缓存稀释
    MEM_GIVEUP = 20     # 连续显存超限次数上限，超过后只按占用率节流（防基线超限饿死）

    def __init__(self, pid: int, util_limit: int, mem_limit_mb: int, tag: str = ''):
        super().__init__(daemon=True, name=f'GpuThrottle-{pid}')
        self.pid = pid
        self.util_limit = util_limit
        self.mem_limit_mb = mem_limit_mb
        self.tag = tag or str(pid)
        self.held_ms = 0        # 累计让出时长（供日志与排查）
        self._stop = threading.Event()
        self._proc = None
        self._mem_over = 0
        self._mode = False       # 节流模式（带滞回）
        self._duty = 1.0         # 最近一次计算出的运行占比
        self._active = pid > 0 and util_limit > 0

    def run(self):
        if not self._active:
            return
        try:
            import psutil
            self._proc = psutil.Process(self.pid)
        except Exception as e:
            _log.warning(f"[GPU] 节流器无法接管进程 {self.pid}({self.tag}): {e}")
            return

        while not self._stop.wait(self.PERIOD):
            st = sample_gpu()
            if not st['ok']:
                continue
            _log.debug(f"[GPU] 采样 job={self.tag}: gpu={st['util']} enc={st['enc']} "
                       f"dec={st['dec']} load={st['load']} 显存={st['mem_used']}/{self.mem_limit_mb}MB")
            if self.mem_limit_mb > 0 and st['mem_used'] > self.mem_limit_mb:
                self._mem_over += 1
                if self._mem_over > self.MEM_GIVEUP:
                    continue    # 基线就超限（如浏览器常驻占满）→ 放弃显存暂停，避免任务永不前进
                self._hold(1.0, f"显存 {st['mem_used']}MB > 上限 {self.mem_limit_mb}MB")
                continue
            self._mem_over = 0
            load = st['load']   # max(gpu, encoder, decoder)：NVENC 只在后两者显形
            if load > self.util_limit and load > 0:
                self._mode = True
                self._duty = max(0.1, min(1.0, self.util_limit / float(load)))
            elif load < self.util_limit * 0.7:
                # 滞回：低于上限 70% 才退出节流。刚让出后的采样常读到挂起期的低值，
                # 判据不留滞回会反复进出节流，实测占空比只能到目标的一半。
                self._mode = False

            if self._mode:
                # 一轮 = 运行 PERIOD + 让出 hold，令 hold/(PERIOD+hold) = 1-duty
                hold = max(0.05, min(2.0, self.PERIOD * (1.0 - self._duty) / self._duty))
                self._hold(hold, f"显卡占用 {load}%(gpu {st['util']}/enc {st['enc']}/dec {st['dec']}) "
                                 f"> 上限 {self.util_limit}%，让出 {int(hold * 1000)}ms"
                                 f"（运行占比 {self._duty:.0%}）")

    def _hold(self, seconds: float, reason: str):
        """挂起 ffmpeg seconds 秒，然后恢复。"""
        try:
            self._proc.suspend()
            self.held_ms += int(seconds * 1000)
            _log.debug(f"[GPU] 让出 {int(seconds * 1000)}ms ({reason}) job={self.tag}")
            if self._stop.wait(seconds):
                return
        except Exception as e:
            _log.debug(f"[GPU] 节流异常（已忽略）job={self.tag}: {e}")
        finally:
            try:
                self._proc.resume()
            except Exception:
                pass

    def stop(self):
        """结束节流并确保进程恢复运行（进程可能已退出，异常一律吞掉）。"""
        self._stop.set()
        if self._proc is not None:
            try:
                self._proc.resume()
            except Exception:
                pass
