"""
资源智能分配控制器
基于硬件信息、系统负载、当前任务状态，智能分配转码资源
"""
import os
import json
import time
import uuid
import logging
import threading
from dataclasses import dataclass, asdict
from src.control.hardware.hardware_info import hw_detector

_log = logging.getLogger('resource_controller')

from src.base.paths import HUANCHUN_TRANSCODE_PROGRESS_DIR as PROGRESS_DIR, HUANCHUN_HLS_DIR, BIN_DIR


@dataclass
class TranscodeTask:
    """转码任务描述"""
    task_id: str = ''
    video_path: str = ''
    video_id: str = ''
    quality: str = ''
    subfolder: str = '480p'
    start_seg: int = 0
    end_seg: int = -1  # -1 表示持续到完成
    segments_done: int = 0
    segments_total: int = 0
    status: str = 'pending'  # pending | running | cancelled | completed | error
    error_msg: str = ''
    started_at: float = 0.0
    cpu_usage_before: float = 0.0
    mem_usage_before: float = 0.0
    cancelled: bool = False


@dataclass
class FFmpegPreset:
    """FFmpeg 编码参数预设"""
    video_codec: str = 'libx264'
    preset: str = 'veryfast'
    crf: str = '23'
    thread_count: int = 2
    cpu_usage_limit: float = 50.0  # 目标 CPU 占用上限 %
    extra_params: list = None


class ResourceController:
    """
    资源控制器（单例）
    职责：
    1. 根据硬件信息生成 FFmpeg 参数
    2. 保证同时只有一个转码任务运行
    3. 持久化转码进度到磁盘
    4. 检测系统负载动态调整参数
    """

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
        self.current_task: TranscodeTask = None
        self.current_ffmpeg_process = None
        self._task_lock = threading.Lock()
        self._current_ffprobe = None  # 当前正在运行的 ffprobe 进程
        os.makedirs(PROGRESS_DIR, exist_ok=True)

    # ===== FFmpeg 参数生成 =====

    def get_ffmpeg_preset(self, quality: str, gpu_available: bool = False) -> FFmpegPreset:
        """根据硬件和系统负载生成 FFmpeg 参数"""
        static = hw_detector.get_static_info()
        dynamic = hw_detector.get_dynamic_load()

        cpu = static.cpu
        gpu = static.gpu
        mem = dynamic.memory

        preset = FFmpegPreset()

        # 1. 编码器选择
        if gpu_available and gpu.encoder_nvenc:
            preset.video_codec = 'h264_nvenc'
            preset.preset = 'p4'
            preset.crf = ''
        elif gpu_available and gpu.encoder_qsv:
            preset.video_codec = 'h264_qsv'
            preset.preset = 'medium'
            preset.crf = ''
        elif gpu_available and gpu.encoder_vaapi:
            preset.video_codec = 'h264_vaapi'
            preset.preset = 'medium'
            preset.crf = ''
        else:
            preset.video_codec = 'libx264'
            preset.preset = 'veryfast'
            preset.crf = '23'

        # 2. 线程数 - 基于物理核心数和系统负载
        cpu_load = dynamic.cpu.usage_percent
        if cpu_load > 80:
            # 系统已经很忙，只给 1 个线程
            preset.thread_count = 1
            preset.cpu_usage_limit = 30.0
            if preset.video_codec == 'libx264':
                preset.preset = 'ultrafast'
        elif cpu_load > 50:
            preset.thread_count = max(1, cpu.cores_physical // 2)
            preset.cpu_usage_limit = 50.0
        elif cpu_load > 30:
            preset.thread_count = max(1, cpu.cores_physical - 1)
            preset.cpu_usage_limit = 70.0
        else:
            preset.thread_count = max(1, cpu.recommended_threads)
            preset.cpu_usage_limit = 80.0

        # 3. 内存感知 - 如果内存不足，降低质量
        if mem.usage_percent > 85 and not gpu_available:
            preset.thread_count = max(1, preset.thread_count // 2)
            if preset.video_codec == 'libx264':
                preset.preset = 'ultrafast'

        # 4. 标清/高清用更低线程(更快启动)
        if quality == '标清':
            preset.thread_count = max(1, preset.thread_count - 1)

        return preset

    def build_ffmpeg_command(self, video_path: str, output_dir: str,
                              profile: dict, start_seg: int,
                              gpu_available: bool = False,
                              gpu_pipeline_beta: bool = False) -> list:
        """构建 FFmpeg 命令，包含资源节流参数

        gpu_pipeline_beta: 启用 NVDEC 硬解 + NVENC 硬编纯 GPU 管线（实验性）
        """
        preset = self.get_ffmpeg_preset(profile.get('label', '标清'), gpu_available)
        quality = profile.get('label', '标清')

        cmd = [
            os.path.join(BIN_DIR, 'ffmpeg.exe'),
            '-y', '-hide_banner', '-loglevel', 'error',
        ]

        # GPU 管线 Beta：NVDEC 硬件解码（全程 GPU 零拷贝）
        use_gpu_pipeline = gpu_available and gpu_pipeline_beta
        if use_gpu_pipeline:
            cmd.extend(['-hwaccel', 'cuda', '-hwaccel_output_format', 'cuda'])
            if preset.video_codec == 'h264_nvenc':
                # h264_nvenc 不支持 10-bit 输入，GPU 管线内自动降位
                cmd.extend(['-pix_fmt', 'yuv420p'])

        # CPU 节流：限制线程数
        if preset.video_codec == 'libx264' and not use_gpu_pipeline:
            cmd.extend(['-threads', str(preset.thread_count)])

        cmd.extend(['-i', video_path])

        # 视频编码
        if preset.video_codec == 'h264_nvenc':
            cmd.extend([
                '-c:v', 'h264_nvenc',
                '-preset', preset.preset,
                '-b:v', profile['bitrate'],
                '-maxrate', profile.get('maxrate', profile['bitrate']),
                '-bufsize', profile.get('bufsize', str(int(profile['bitrate'].replace('k','')) * 2) + 'k'),
            ])
        elif preset.video_codec == 'libx264':
            cmd.extend([
                '-c:v', 'libx264',
                '-preset', preset.preset,
                '-crf', preset.crf,
                '-b:v', profile['bitrate'],
                '-threads', str(preset.thread_count),
            ])
        else:
            cmd.extend(['-c:v', preset.video_codec, '-preset', preset.preset, '-b:v', profile['bitrate']])

        # 滤镜链：缩放
        vf_parts = []
        scale = profile.get('scale')
        if scale:
            vf_parts.append(f'scale={scale}')
        if vf_parts:
            cmd.extend(['-vf', ','.join(vf_parts)])

        # 输出帧率控制（sunshine/moonlight 式，profile 可带 fps）
        if profile.get('fps'):
            cmd.extend(['-r', str(profile['fps'])])

        # 音频
        cmd.extend(['-c:a', 'aac', '-b:a', '128k'])

        # HLS 参数
        seg_filename = os.path.normpath(os.path.join(output_dir, 'segment_%03d.ts'))
        m3u8_filename = os.path.normpath(os.path.join(output_dir, 'index.m3u8'))
        cmd.extend([
            '-hls_time', '10',
            '-hls_list_size', '0',
            '-start_number', str(start_seg),
            '-hls_segment_filename', seg_filename,
            m3u8_filename
        ])

        _log.info("FFmpeg 命令 [%s] preset=%s threads=%d cpu_limit=%d%%",
                  quality, preset.preset, preset.thread_count, int(preset.cpu_usage_limit))

        return cmd

    # ===== 单任务队列 =====

    def acquire_task(self, video_path: str, video_id: str, quality: str,
                     subfolder: str, start_seg: int = 0) -> TranscodeTask:
        """
        申请任务执行权。
        如果已有任务在运行，标记为 cancelled 并等待其释放。
        返回新创建的任务对象。
        """
        task = TranscodeTask(
            task_id=f'{video_id}_{quality}_{int(time.time())}',
            video_path=video_path,
            video_id=video_id,
            quality=quality,
            subfolder=subfolder,
            start_seg=start_seg,
            started_at=time.time(),
        )

        with self._task_lock:
            if self.current_task and self.current_task.status == 'running':
                old_task = self.current_task
                old_task.cancelled = True
                old_task.status = 'cancelled'
                self._save_progress(old_task)
                _log.info("任务抢占: 取消旧任务 %s (video=%s, quality=%s)",
                          old_task.task_id[:12], old_task.video_id, old_task.quality)

            # 取消当前 ffmpeg 进程
            if self.current_ffmpeg_process:
                try:
                    proc = self.current_ffmpeg_process
                    proc.terminate()
                    proc.wait(timeout=3)
                except Exception:
                    try:
                        self.current_ffmpeg_process.kill()
                    except Exception:
                        pass
                self.current_ffmpeg_process = None

            task.status = 'running'
            self.current_task = task

        _log.info("任务已获取: %s (video=%s, quality=%s, start_seg=%d)",
                  task.task_id[:12], video_id, quality, start_seg)
        return task

    def release_task(self, task: TranscodeTask, success: bool = True, error_msg: str = ''):
        """释放任务执行权"""
        with self._task_lock:
            if self.current_task and self.current_task.task_id == task.task_id:
                task.status = 'completed' if success else 'error'
                task.error_msg = error_msg
                self._save_progress(task)
                self.current_task = None
                self.current_ffmpeg_process = None

    def register_ffmpeg_process(self, process):
        """注册当前任务的 FFmpeg 进程"""
        self.current_ffmpeg_process = process

    def is_cancelled(self, task: TranscodeTask) -> bool:
        """检查任务是否被取消"""
        with self._task_lock:
            if self.current_task and self.current_task.task_id != task.task_id:
                return True
            return task.cancelled

    # ===== 进度持久化 =====

    def _get_progress_path(self, video_id: str) -> str:
        return os.path.join(PROGRESS_DIR, f'{video_id}.json')

    def _save_progress(self, task: TranscodeTask):
        """保存转码进度到磁盘"""
        data = {
            'video_path': task.video_path,
            'video_id': task.video_id,
            'qualities': {},
        }

        # 读取已有进度
        path = self._get_progress_path(task.video_id)
        if os.path.exists(path):
            try:
                with open(path, 'r', encoding='utf-8') as f:
                    data = json.load(f)
            except Exception:
                pass

        # 更新当前质量的进度
        data['qualities'][task.quality] = {
            'task_id': task.task_id,
            'start_seg': task.start_seg,
            'segments_done': task.segments_done,
            'status': task.status,
            'error_msg': task.error_msg,
            'updated_at': time.time(),
        }

        with open(path, 'w', encoding='utf-8') as f:
            json.dump(data, f, ensure_ascii=False, indent=2)

    def load_progress(self, video_id: str) -> dict:
        """从磁盘加载转码进度"""
        path = self._get_progress_path(video_id)
        if os.path.exists(path):
            try:
                with open(path, 'r', encoding='utf-8') as f:
                    return json.load(f)
            except Exception:
                pass
        return {'video_id': video_id, 'qualities': {}}

    def get_continue_seg(self, video_id: str, quality: str, subfolder: str) -> int:
        """
        获取应接续的片段号。
        逻辑：先扫磁盘，再查进度文件，
        取两者的最大值 + 1 作为起始。
        """
        import glob

        # 1. 扫描磁盘已有片段
        cache_dir = HUANCHUN_HLS_DIR  # 默认, 实际会被覆盖
        seg_dir = os.path.join(cache_dir, video_id, subfolder)
        max_seg = -1
        if os.path.exists(seg_dir):
            for f in os.listdir(seg_dir):
                if f.startswith('segment_') and f.endswith('.ts'):
                    try:
                        n = int(f.replace('segment_', '').replace('.ts', ''))
                        if n > max_seg:
                            max_seg = n
                    except ValueError:
                        pass

        # 2. 检查进度文件的 segments_done
        progress = self.load_progress(video_id)
        if progress and progress.get('qualities', {}).get(quality, {}).get('segments_done', 0) > 0:
            done = progress['qualities'][quality]['segments_done']
            if done > max_seg + 1:
                return done

        return max_seg + 1


# 全局单例
resource_ctrl = ResourceController()
