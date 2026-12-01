"""HLS 流媒体管理器

原 hls_manager.py 已按职责拆分到以下模块：
- hls_cache.py：QUALITY_PROFILES / STREAMING_CONFIG 常量 + HLSManagerCacheMixin（缓存管理）
- hls_transcoder.py：StreamingTranscoderMixin（转码执行逻辑）
- streaming_session.py：StreamingSession 类（流式转码会话）

本文件保留 HLSManager 类定义（组合 HLSManagerCacheMixin）并 re-export 所有 public 符号，
保持旧引用兼容：
    from src.core.task.hls_manager import HLSManager, StreamingSession, QUALITY_PROFILES, STREAMING_CONFIG
"""
import os
import subprocess
import threading
import time
import queue
import logging

logger = logging.getLogger(__name__)

from src.core.media.duration_detector import DurationDetector
from src.core.media.frame_indexer import FrameIndexer
from src.control.monitor.resource_controller import resource_ctrl
from src.base.paths import BIN_DIR

from .hls_cache import QUALITY_PROFILES, STREAMING_CONFIG, HLSManagerCacheMixin, resolve_profile
from .streaming_session import StreamingSession


class HLSManager(HLSManagerCacheMixin):
    """HLS 流媒体管理器

    组合 Mixin：
    - HLSManagerCacheMixin：缓存清理、访问记录、缓存信息查询
    """

    def __init__(self, ffmpeg_path=None, log_callback=None):
        from src.base.config.config_manager import ConfigManager
        self.cfg = ConfigManager()
        self.log = log_callback or (lambda m: logger.info("[HLS] %s", m))

        if ffmpeg_path is None:
            ffmpeg_path = os.path.join(BIN_DIR, 'ffmpeg.exe')
            if not os.path.isfile(ffmpeg_path):
                import shutil
                system_ffmpeg = shutil.which('ffmpeg')
                if system_ffmpeg:
                    ffmpeg_path = system_ffmpeg
        self.ffmpeg = ffmpeg_path
        self.available = os.path.isfile(self.ffmpeg) if isinstance(self.ffmpeg, str) else False

        ffprobe_path = os.path.join(os.path.dirname(self.ffmpeg), 'ffprobe.exe')
        config = self.cfg.get_server_config()
        self.cache_dir = config.get('hls_cache_dir', 'huanchun/hls')
        self.max_cache_size_gb = config.get('hls_max_cache_size_gb', 30)
        self.gpu_memory_mb = config.get('hls_gpu_memory_mb', 2048)
        self.real_time_enabled = config.get('hls_real_time_enabled', True)
        cache_expire = config.get('hls_cache_expire_hours', 8)
        STREAMING_CONFIG['cache_expire_hours'] = cache_expire

        index_cache_dir = config.get('video_index_dir', 'huanchun/video_index')

        self.duration_detector = DurationDetector(
            ffprobe_path=ffprobe_path,
            cache_dir=index_cache_dir,
            log_callback=log_callback
        )

        self.frame_indexer = FrameIndexer(
            ffprobe_path=ffprobe_path,
            cache_dir=index_cache_dir,
            log_callback=log_callback
        )

        self.cache_access_file = os.path.join(self.cache_dir, '.cache_access.json')
        self.cache_access_lock = threading.Lock()
        self._load_cache_access()

        self.streaming_sessions = {}
        self.sessions_lock = threading.Lock()

        self.tasks = {}
        self.task_queue = queue.Queue()
        self.lock = threading.Lock()

        self.gpu_available = False
        self._gpu_pipeline_beta_override = None  # 设置页保存时的运行时覆盖值
        self._detect_gpu()

        if self.available:
            self._start_workers(1)
            self._start_cache_cleanup_thread()
        else:
            self.log("ffmpeg 未找到，HLS功能已禁用")

    @property
    def gpu_pipeline_beta(self):
        """GPU 管线 Beta 开关（NVDEC 硬解 + NVENC 硬编）。

        优先返回设置页保存时的运行时覆盖值（config.py 写入），
        否则实时读取服务配置，保证修改/重启后立即生效。
        """
        if self._gpu_pipeline_beta_override is not None:
            return self._gpu_pipeline_beta_override
        try:
            return bool(self.cfg.get_server_config().get('hls_gpu_pipeline_beta', False))
        except Exception:
            return False

    @gpu_pipeline_beta.setter
    def gpu_pipeline_beta(self, value):
        self._gpu_pipeline_beta_override = bool(value)

    def _start_workers(self, count):
        for i in range(count):
            t = threading.Thread(target=self._worker, daemon=True, name=f'HLS-Worker-{i}')
            t.start()

    def _detect_gpu(self):
        if not self.available:
            self.gpu_available = False
            return

        try:
            result = subprocess.run(
                [self.ffmpeg, '-hide_banner', '-loglevel', 'error', '-encoders'],
                capture_output=True, text=True, timeout=15
            )
            if 'h264_nvenc' in result.stdout or 'h264_nvenc' in result.stderr:
                test = subprocess.run(
                    [self.ffmpeg, '-hide_banner', '-loglevel', 'error', '-f', 'lavfi',
                     '-i', 'color=c=black:s=320x240:d=0.1', '-c:v', 'h264_nvenc',
                     '-preset', 'p1', '-y', '-f', 'null', '-'],
                    capture_output=True, text=True, timeout=15
                )
                if test.returncode == 0:
                    self.gpu_available = True
                    self.log("检测到NVIDIA GPU，已启用硬件加速")
                    return
        except Exception as e:
            pass
        self.gpu_available = False
        self.log("未检测到可用GPU，使用CPU编码")

    def start_streaming_session(self, video_path):
        if not self.available:
            return None, {}

        base_name = os.path.splitext(os.path.basename(video_path))[0]
        video_id = base_name + "_hls"

        with self.sessions_lock:
            if video_id in self.streaming_sessions:
                session = self.streaming_sessions[video_id]
                session.last_access_time = time.time()
                session.viewers += 1
                self.log(f"复用已有会话: {base_name}, 观看人数: {session.viewers}")
                return video_id, session.get_status()

            session = StreamingSession(video_path, video_id, self)
            self.streaming_sessions[video_id] = session

        duration = self.duration_detector.get_duration(video_path)
        if duration > 0:
            session.duration = duration
            session.total_segments = int(duration // STREAMING_CONFIG['segment_duration']) + 1
            self.log(f"精确时长: {duration:.1f}秒, 片段数: {session.total_segments}")
        else:
            try:
                file_size = os.path.getsize(video_path)
                estimated = file_size * 8 / 8000000
                session.duration = max(estimated, 60)
                session.total_segments = int(session.duration // STREAMING_CONFIG['segment_duration']) + 1
                self.log(f"时长获取失败，使用估算值: {session.duration:.1f}秒")
            except OSError as e:
                logger.warning("获取文件大小失败: %s", e)
                session.duration = 600
                session.total_segments = 60

        threading.Thread(
            target=session._ensure_index,
            daemon=True
        ).start()

        self._update_cache_access(video_id)
        self.log(f"流式转码会话启动: {base_name}, 时长: {session.duration:.1f}秒")

        # GPU 管线 Beta（NVDEC+NVENC 新路线）：跳过默认档位预转码，
        # 由 hls_stream / 变体切换按需触发对应档位转码，避免后台空转旧版 HLS
        if self.gpu_pipeline_beta:
            self.log(f"GPU 管线 Beta 启用，跳过默认档位预转码，转码按需触发: {base_name}")
            return video_id, session.get_status()

        session._scan_existing_segments('标清')
        existing_segs = session.transcoded_segments.get('标清', set())

        profile = QUALITY_PROFILES.get('标清')
        subfolder = profile['subfolder'] if profile else '480p'
        seg0 = os.path.join(self.cache_dir, video_id, subfolder, 'segment_000.ts')

        progress = resource_ctrl.load_progress(video_id)
        saved_continue = resource_ctrl.get_continue_seg(video_id, '标清', subfolder)
        disk_max = max(existing_segs) if existing_segs else -1
        continue_from = max(saved_continue, disk_max + 1)

        seg0_ready = os.path.exists(seg0) and os.path.getsize(seg0) > 0

        if seg0_ready:
            if continue_from > 0 and session.total_segments > 0 and continue_from >= session.total_segments:
                self.log(f"标清已全部转码完成（共{session.total_segments}段），无需重新转码")
            else:
                start = continue_from if continue_from > 0 else 0
                self.log(f"无缝衔接：检测到已转码{len(existing_segs)}段，从seg{start}继续（进度文件:{saved_continue} 磁盘:{disk_max + 1}）")
                session._start_transcoder('标清', start)
            ready = True
        else:
            self.log(f"未检测到缓存片段，启动极速首屏+后台持续转码")

            def _fast_start_worker():
                try:
                    fast_count = STREAMING_CONFIG.get('fast_start_segments', 2)
                    for i in range(fast_count):
                        session._transcode_single_segment('标清', i, ultra_fast=True)
                    self.log(f"极速首屏转码完成（前{fast_count}段）")
                except Exception as e:
                    self.log(f"极速首屏转码异常: {e}")

            threading.Thread(target=_fast_start_worker, daemon=True, name=f'FastStart-{video_id[:10]}').start()

            session._start_transcoder('标清', 0)

            ready = False
            for i in range(10):
                time.sleep(0.2)
                if os.path.exists(seg0) and os.path.getsize(seg0) > 0:
                    ready = True
                    self.log(f"初始片段就绪，用时: {(i+1)*0.2:.1f}秒")
                    break

            if not ready:
                self.log(f"初始片段未在2秒内就绪，将由 get_segment 按需等待")

        return video_id, session.get_status()

    def get_streaming_segment(self, video_id, quality, segment_num):
        with self.sessions_lock:
            session = self.streaming_sessions.get(video_id)
            if not session:
                return None

        session.last_access_time = time.time()

        # GPU 管线 Beta（新路线）：变体档位有独立缓存，不做默认标清兜底转码
        use_low_quality_first = STREAMING_CONFIG['seek_low_quality_first'] and not self.gpu_pipeline_beta
        if use_low_quality_first and quality != '标清':
            seg_path = session.get_segment(quality, segment_num)
            if not seg_path:
                sd_path = session.get_segment('标清', segment_num)
                if sd_path:
                    return sd_path, '标清'
            return seg_path, quality
        else:
            seg_path = session.get_segment(quality, segment_num)
            return seg_path, quality

    def update_playback_position(self, video_id, position):
        with self.sessions_lock:
            session = self.streaming_sessions.get(video_id)
            if session:
                session.update_position(position)

    def seek_to_position(self, video_id, position, preferred_quality='高清'):
        """跳转：异步启动批量转码，立即返回。
        HLS.js 随后请求片段时会通过 get_segment 的等待机制获取。
        返回 (None, quality) 表示已触发跳转但片段尚未就绪。
        """
        with self.sessions_lock:
            session = self.streaming_sessions.get(video_id)
            if not session:
                return None, None

        segment_num = int(position // STREAMING_CONFIG['segment_duration'])

        # 异步触发跳转（内部启动后台批量转码 + 持续转码）
        target_quality = preferred_quality if preferred_quality != '标清' else '标清'
        session.seek_to(segment_num, target_quality)

        # 立即返回，不等片段生成
        return None, target_quality

    def trigger_preload(self, video_id, quality, current_segment):
        with self.sessions_lock:
            session = self.streaming_sessions.get(video_id)
            if not session:
                return

        preload_count = 5
        start_seg = current_segment + 1
        end_seg = start_seg + preload_count

        with session.lock:
            if quality in session.active_transcoders:
                return

        def preload_worker():
            for seg in range(start_seg, end_seg):
                profile = resolve_profile(quality)
                if profile:
                    subfolder = profile.get('subfolder')
                    seg_path = os.path.join(self.cache_dir, video_id, subfolder, f'segment_{seg:03d}.ts')
                    if os.path.exists(seg_path) and os.path.getsize(seg_path) > 0:
                        continue
                session._transcode_single_segment(quality, seg)

        threading.Thread(target=preload_worker, daemon=True, name=f'Preload-{video_id[:10]}-{quality}').start()

    def end_streaming_session(self, video_id):
        session_to_stop = None
        with self.sessions_lock:
            session = self.streaming_sessions.get(video_id)
            if session:
                session.viewers -= 1
                if session.viewers <= 0:
                    session.is_playing = False
                    # 移出会话表，保留缓存文件供下次复用
                    session_to_stop = session
                    self.streaming_sessions.pop(video_id, None)

        # 在锁外执行停止（避免阻塞其他会话查询）
        if session_to_stop:
            try:
                session_to_stop.stop()
                self.log(f"会话已停止并清理转码进程: {video_id}")
            except Exception as e:
                self.log(f"停止会话异常 {video_id}: {e}")

    def start_video_cache(self, video_path, qualities=None):
        video_id, status = self.start_streaming_session(video_path)
        return video_id, {'标清': 'streaming', '高清': 'streaming', '原画': 'streaming'}

    def get_video_cache_status(self, video_id):
        with self.sessions_lock:
            session = self.streaming_sessions.get(video_id)
            if session:
                status = session.get_status()
                result = {}
                for quality in ['标清', '高清', '原画']:
                    segs = status['transcoded'].get(quality, [])
                    total = session.total_segments
                    progress = len(segs) / total * 100 if total > 0 else 0
                    result[quality] = {
                        'status': 'streaming' if progress < 100 else 'cached',
                        'progress': round(progress, 1),
                        'segments': len(segs),
                        'ready': len(segs) >= STREAMING_CONFIG['initial_segments']
                    }
                return result

        result = {}
        for quality in ['标清', '高清', '原画']:
            profile = resolve_profile(quality)
            if not profile:
                continue
            subdir = os.path.join(self.cache_dir, video_id, profile['subfolder'])
            m3u8_path = os.path.join(subdir, 'index.m3u8')
            if os.path.exists(m3u8_path):
                segs = [f for f in os.listdir(subdir) if f.endswith('.ts')]
                result[quality] = {'status': 'cached', 'progress': 100, 'ready': True}
            else:
                result[quality] = {'status': 'pending', 'progress': 0, 'ready': False}
        return result

    def _worker(self):
        while True:
            task = self.task_queue.get()
            with self.lock:
                task.status = 'running'
            try:
                self._run_quality_task(task)
                with self.lock:
                    task.status = 'done'
                    task.progress = 100.0
            except Exception as e:
                with self.lock:
                    task.status = 'error'
                    task.error = str(e)
                self.log(f"任务 {task.id} ({task.quality_key}) 错误: {e}")
            finally:
                self.task_queue.task_done()

    def _run_quality_task(self, task):
        video_path = task.video_path
        base_name = os.path.splitext(os.path.basename(video_path))[0]
        video_id = base_name + "_hls"

        profile = QUALITY_PROFILES.get(task.quality_key, {})
        scale = profile.get('scale')
        bitrate = profile.get('bitrate', '2000k')

        output_dir = os.path.join(self.cache_dir, video_id, task.output_subdir)
        os.makedirs(output_dir, exist_ok=True)

        m3u8_path = os.path.join(output_dir, 'index.m3u8')
        segment_pattern = os.path.join(output_dir, 'segment_%03d.ts')

        self.log(f"后台转码 {task.quality_key}: {base_name}")
        self._update_cache_access(video_id, task.quality_key)

        cmd = [self.ffmpeg, '-y', '-hide_banner', '-loglevel', 'info']
        cmd += ['-i', video_path]
        if task.gpu and self.gpu_available and self.real_time_enabled:
            cmd += ['-c:v', 'h264_nvenc', '-preset', 'p4', '-b:v', bitrate]
        else:
            cmd += ['-c:v', 'libx264', '-preset', 'veryfast', '-crf', '23', '-b:v', bitrate]

        if scale:
            cmd += ['-vf', f'scale={scale}']

        cmd += ['-c:a', 'aac', '-b:a', '128k']
        cmd += ['-hls_time', str(STREAMING_CONFIG['segment_duration']), '-hls_list_size', '0',
                '-hls_segment_filename', segment_pattern, m3u8_path]

        process = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                   universal_newlines=True, encoding='utf-8', errors='replace')

        duration = self.duration_detector.get_duration(video_path)
        while True:
            line = process.stdout.readline()
            if not line and process.poll() is not None:
                break
            if 'time=' in line and duration > 0:
                try:
                    time_str = line.split('time=')[1].split()[0]
                    hours, minutes, seconds = time_str.split(':')
                    current = int(hours) * 3600 + int(minutes) * 60 + float(seconds)
                    task.progress = min(current / duration * 100, 99.9)
                except Exception:
                    pass

        process.wait()
        if process.returncode != 0:
            raise RuntimeError(f"ffmpeg 退出码 {process.returncode}")
        if not os.path.exists(m3u8_path):
            raise RuntimeError("ffmpeg 未生成 m3u8 文件")
        self.log(f"{task.quality_key} 转码完成: {base_name}")

    def reload_cache_dir(self):
        config = self.cfg.get_server_config()
        self.cache_dir = config.get('hls_cache_dir', 'huanchun/hls')
        self.max_cache_size_gb = config.get('hls_max_cache_size_gb', 30)
        self.gpu_memory_mb = config.get('hls_gpu_memory_mb', 2048)
        self.real_time_enabled = config.get('hls_real_time_enabled', True)
        cache_expire = config.get('hls_cache_expire_hours', 8)
        STREAMING_CONFIG['cache_expire_hours'] = cache_expire
        self.cache_access_file = os.path.join(self.cache_dir, '.cache_access.json')
        self._load_cache_access()


__all__ = [
    'HLSManager',
    'StreamingSession',
    'QUALITY_PROFILES',
    'STREAMING_CONFIG',
]
