"""GPU 检测与并发工作线程调整

从 transcode_manager.py 拆分而来，提供：
- TranscodeGPUMixin：GPU 编码能力检测、工作线程数调整（混入 TranscodeManager）

IO 优化（2026-08-30）：
- _detect_gpu 每请求会跑 2~3 个 ffmpeg/nvidia-smi 子进程（约 0.4~0.6s），
  而 GPU 能力在运行期固定不变 → 结果进程级缓存（带 TTL + 线程锁），
  首次探测后缓存 _GPU_TTL 秒，避免每个 /api/transcode/settings 请求都阻塞在子进程。
"""
import shutil
import logging
import threading
import time
import subprocess

_log = logging.getLogger('transcode')

_GPU_TTL = 300  # GPU 探测结果缓存 5 分钟（能力固定，TTL 仅作兜底刷新）


class TranscodeGPUMixin:
    """GPU 检测与并发调整方法（混入 TranscodeManager）"""

    def _detect_gpu(self) -> dict:
        """检测 GPU 编码能力（结果缓存 _GPU_TTL 秒，避免每请求跑子进程）。

        缓存字段惰性初始化（getattr 兜底）：本 Mixin 不定义 __init__，
        避免依赖混入类被调 super().__init__() 的 MRO 链。
        """
        lock = getattr(self, '_gpu_lock', None)
        if lock is None:
            lock = self._gpu_lock = threading.Lock()
        with lock:
            cache = getattr(self, '_gpu_cache', None)
            at = getattr(self, '_gpu_cache_at', 0.0)
            now = time.time()
            if cache is not None and now - at < _GPU_TTL:
                return dict(cache)
            result = self._probe_gpu()
            self._gpu_cache = result
            self._gpu_cache_at = now
            return result

    def _probe_gpu(self) -> dict:
        """实际探测：ffmpeg 编码器 + 一次实编验证 + nvidia-smi 名称。"""
        result = {'available': False, 'encoders': [], 'name': ''}
        ffmpeg = self._get_ffmpeg_path()
        if not ffmpeg:
            return result
        try:
            out = subprocess.run(
                [ffmpeg, '-hide_banner', '-loglevel', 'error', '-encoders'],
                capture_output=True, text=True, timeout=10
            )
            output = out.stdout + out.stderr
            encoders = []
            if 'h264_nvenc' in output:
                encoders.append('h264_nvenc')
            if 'hevc_nvenc' in output:
                encoders.append('hevc_nvenc')
            if 'h264_qsv' in output:
                encoders.append('h264_qsv')
            if 'hevc_qsv' in output:
                encoders.append('hevc_qsv')
            result['encoders'] = encoders
            result['available'] = len(encoders) > 0

            if result['available']:
                try:
                    test = subprocess.run(
                        [ffmpeg, '-hide_banner', '-loglevel', 'error', '-f', 'lavfi',
                         '-i', 'color=c=black:s=320x240:d=0.1',
                         '-c:v', encoders[0], '-preset', 'p1', '-y', '-f', 'null', '-'],
                        capture_output=True, text=True, timeout=15
                    )
                    if test.returncode != 0:
                        result['available'] = False
                        result['encoders'] = []
                except Exception:
                    pass

            try:
                nvidia_smi = shutil.which('nvidia-smi')
                if nvidia_smi:
                    nm = subprocess.run(
                        [nvidia_smi, '--query-gpu=name', '--format=csv,noheader'],
                        capture_output=True, text=True, timeout=5
                    )
                    if nm.returncode == 0 and nm.stdout.strip():
                        result['name'] = nm.stdout.strip().split('\n')[0]
            except Exception:
                pass
        except Exception as e:
            _log.warning(f"GPU 检测失败: {e}")
        return result

    def _adjust_workers(self, old_count: int, new_count: int):
        """调整工作线程数"""
        if new_count > old_count:
            self._semaphore = threading.Semaphore(new_count)
            for i in range(old_count, new_count):
                t = threading.Thread(target=self._worker_loop, daemon=True, name=f'TranscodeWorker-{i}')
                t.start()
                self._workers.append(t)
        else:
            self._semaphore = threading.Semaphore(new_count)
        _log.info(f"转码并发数调整: {old_count} -> {new_count}")
