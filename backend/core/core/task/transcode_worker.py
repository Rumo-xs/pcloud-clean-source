"""转码任务管理与工作线程

从 transcode_manager.py 拆分而来，提供：
- TranscodeWorkerMixin：任务创建/取消/删除/清理、工作线程主循环、进度持久化（混入 TranscodeManager）
- TranscodeManager：转码管理器单例类（组合所有 Mixin）
"""
import os
import re
import json
import time
import uuid
import logging
import threading
from typing import List, Optional

from .transcode_settings import APP_DIR, TranscodeSettings, TranscodeSettingsMixin
from .transcode_job import TranscodeJob
from .transcode_gpu import TranscodeGPUMixin
from .transcode_gpu_guard import gpu_job_admit
from .transcode_ffmpeg import TranscodeFfmpegMixin
from .transcode_bitrate import TranscodeBitrateMixin
from .transcode_metadata import TranscodeMetadataMixin
from src.base.paths import TRANSCODE_JOBS_FILE

_log = logging.getLogger('transcode')


class TranscodeWorkerMixin:
    """工作线程与任务管理方法（混入 TranscodeManager）"""

    # ===== 任务管理 =====

    def create_job(self, video_path: str, params: dict = None) -> TranscodeJob:
        """创建一个转码任务"""
        params = params or {}

        if not os.path.isfile(video_path):
            raise FileNotFoundError(f"视频文件不存在: {video_path}")

        s = self.settings
        output_format = params.get('output_format', s.default_output_format)
        video_codec = params.get('video_codec', s.default_codec)
        audio_codec = params.get('audio_codec', 'aac')
        bitrate_mode = params.get('bitrate_mode', s.default_bitrate_mode)
        bitrate_value = str(params.get('bitrate_value', s.default_bitrate_value))
        slim_level = params.get('slim_level', s.default_slim_level)
        delete_source = params.get('delete_source', s.default_delete_source)
        output_dir = params.get('output_dir', s.default_output_dir) or ''
        temp_dir = params.get('temp_dir', s.default_temp_dir) or ''
        inherit_metadata = bool(params.get('inherit_metadata', False))

        # 继承元数据模式：强制保存到原目录 + 删除源文件
        if inherit_metadata:
            delete_source = True
            output_dir = ''

        # 计算输出路径
        job_id_short = str(uuid.uuid4())[:12]
        base_name = os.path.splitext(os.path.basename(video_path))[0]

        # 清理文件名中的危险字符，避免 ffmpeg 在 Windows 下因特殊符号（^、括号等）
        # 无法正确打开输出文件
        safe_name = re.sub(r'[\^()\[\]{}&*<>|"\\]', '_', base_name)
        safe_name = re.sub(r'_+', '_', safe_name).strip('_')
        if not safe_name:
            safe_name = f'video_{job_id_short}'
        # Windows 文件名长度限制
        if len(safe_name) > 100:
            safe_name = safe_name[:100]
        if safe_name != base_name:
            _log.info(f"文件名已清理: {base_name} -> {safe_name}")
            base_name = safe_name
        if output_dir and os.path.isdir(output_dir):
            out_dir = output_dir
        else:
            out_dir = os.path.dirname(video_path)
        output_path = os.path.join(out_dir, f'{base_name}.{output_format}')

        # 继承元数据模式下，总是使用临时文件避免 ffmpeg 在源文件目录直接写入的权限问题
        use_temp_output = False
        if inherit_metadata:
            tmp_name = f'{base_name}_pcloud_tmp_{job_id_short}.{output_format}'
            # 优先使用用户指定的 temp_dir，其次使用默认 temp_dir，最后回退到源文件目录
            tmp_dir = temp_dir or out_dir
            if tmp_dir and os.path.isdir(tmp_dir):
                output_path = os.path.join(tmp_dir, tmp_name)
            else:
                output_path = os.path.join(out_dir, tmp_name)
            use_temp_output = True
            _log.info(f"继承元数据模式: 使用临时文件 {output_path}")
        # 输出路径与源文件相同 → 自动生成新文件名（同盘同目录同格式重编码时触发）
        if os.path.abspath(output_path) == os.path.abspath(video_path):
            counter = 1
            while True:
                alt = os.path.join(out_dir, f'{base_name}_transcoded.{output_format}')
                if not os.path.exists(alt):
                    output_path = alt
                    break
                counter += 1
                alt = os.path.join(out_dir, f'{base_name}_transcoded_{counter}.{output_format}')
        # 防止覆盖已存在的其他文件
        elif os.path.exists(output_path):
            counter = 1
            while True:
                alt = os.path.join(out_dir, f'{base_name}_{counter}.{output_format}')
                if not os.path.exists(alt):
                    output_path = alt
                    break
                counter += 1

        # 检查输出目录写权限
        out_dir_for_check = os.path.dirname(output_path)
        if not os.path.exists(out_dir_for_check):
            try:
                os.makedirs(out_dir_for_check, exist_ok=True)
                _log.info(f"创建输出目录: {out_dir_for_check}")
            except Exception as e:
                _log.error(f"创建输出目录失败: {out_dir_for_check}, 错误: {e}")
                raise PermissionError(f"无法创建输出目录: {out_dir_for_check}")
        if not os.access(out_dir_for_check, os.W_OK):
            _log.error(f"输出目录无写入权限: {out_dir_for_check}")
            raise PermissionError(f"无法写入输出目录: {out_dir_for_check}")

        # GPU 编码替换
        if s.gpu_enabled:
            gpu_info = self._detect_gpu()
            if gpu_info['available']:
                if video_codec == 'libx264' and 'h264_nvenc' in gpu_info['encoders']:
                    video_codec = 'h264_nvenc'
                elif video_codec == 'libx265' and 'hevc_nvenc' in gpu_info['encoders']:
                    video_codec = 'hevc_nvenc'
                elif video_codec == 'libx264' and 'h264_qsv' in gpu_info['encoders']:
                    video_codec = 'h264_qsv'

        job = TranscodeJob(
            job_id=job_id_short,
            video_path=video_path,
            video_name=os.path.basename(video_path),
            output_path=output_path,
            output_format=output_format,
            video_codec=video_codec,
            audio_codec=audio_codec,
            bitrate_mode=bitrate_mode,
            bitrate_value=bitrate_value,
            slim_level=slim_level,
            delete_source=delete_source,
            output_dir=out_dir,
            temp_dir=temp_dir,
            inherit_metadata=inherit_metadata,
            use_temp_output=use_temp_output,
            size_before=os.path.getsize(video_path) if os.path.exists(video_path) else 0,
        )

        # 获取视频时长
        try:
            job.total_duration = self._get_duration(video_path)
        except Exception:
            pass

        with self.lock:
            self.jobs[job.job_id] = job
            self.queue.append(job.job_id)

        self._save_jobs_to_disk()
        _log.info(f"创建转码任务: {job.job_id} -> {job.video_name}")
        return job

    def create_batch_jobs(self, video_paths: List[str], params: dict = None) -> List[TranscodeJob]:
        """批量创建转码任务"""
        jobs = []
        for p in video_paths:
            try:
                job = self.create_job(p, params)
                jobs.append(job)
            except Exception as e:
                _log.error(f"批量创建任务失败 {p}: {e}")
        return jobs

    def get_job_list(self, status_filter: str = '', limit: int = 100) -> List[dict]:
        """获取任务列表"""
        with self.lock:
            jobs = list(self.jobs.values())

        if status_filter:
            jobs = [j for j in jobs if j.status == status_filter]

        # 按创建时间倒序
        jobs.sort(key=lambda j: j.started_at or j.finished_at or 0, reverse=True)

        return [j.to_dict() for j in jobs[:limit]]

    def get_job_status(self, job_id: str) -> Optional[dict]:
        """获取任务状态"""
        with self.lock:
            job = self.jobs.get(job_id)
        return job.to_dict() if job else None

    def cancel_job(self, job_id: str) -> bool:
        """取消任务"""
        with self.lock:
            job = self.jobs.get(job_id)
            if not job:
                return False

            if job.status == 'queued':
                if job_id in self.queue:
                    self.queue.remove(job_id)
                job.status = 'cancelled'
                self._cleanup_output_file(job)
                self._save_jobs_to_disk()
                return True

            if job.status == 'running':
                job.status = 'cancelled'
                # 终止进程
                if job.process_pid:
                    try:
                        import psutil
                        proc = psutil.Process(job.process_pid)
                        proc.terminate()
                    except Exception:
                        pass
                self._cleanup_output_file(job)
                return True

        return False

    def remove_job(self, job_id: str) -> bool:
        """删除任务记录（运行中的不能删）"""
        with self.lock:
            job = self.jobs.get(job_id)
            if not job:
                return False
            if job.status == 'running':
                return False
            if job.status == 'queued' and job_id in self.queue:
                self.queue.remove(job_id)
            # 删除任务前清理输出文件（失败/取消的残留文件）
            self._cleanup_output_file(job)
            del self.jobs[job_id]
        self._save_jobs_to_disk()
        return True

    def clear_finished(self) -> int:
        """清除已完成/失败/取消的任务"""
        count = 0
        with self.lock:
            for jid in list(self.jobs.keys()):
                job = self.jobs[jid]
                if job.status in ('completed', 'error', 'cancelled'):
                    # 清理失败/取消任务的残留输出文件（completed 保留输出）
                    if job.status in ('error', 'cancelled'):
                        self._cleanup_output_file(job)
                    del self.jobs[jid]
                    count += 1
        self._save_jobs_to_disk()
        return count

    def _cleanup_output_file(self, job: TranscodeJob):
        """清理任务的输出文件（失败/取消/删除时调用）

        - 继承元数据模式（临时文件）：删除临时输出文件
        - 普通模式：删除输出文件（仅当任务未完成时）
        """
        if not job.output_path:
            return
        # 已完成的任务不清理（输出是有效产物）
        if job.status == 'completed':
            return
        try:
            if os.path.exists(job.output_path):
                os.remove(job.output_path)
                _log.info(f"已清理输出文件: {job.output_path}")
        except Exception as e:
            _log.warning(f"清理输出文件失败: {e}")

    # ===== 工作线程 =====

    def _worker_loop(self):
        """工作线程主循环"""
        _log.info(f"转码工作线程 {threading.current_thread().name} 启动")
        while not self._stop_event.is_set():
            job_id = None
            with self.lock:
                if self.queue:
                    job_id = self.queue.pop(0)
                    _log.debug(f"工作线程 {threading.current_thread().name} 从队列取出任务: {job_id}")

            if not job_id:
                time.sleep(0.5)
                continue

            if not self._check_system_load_ok():
                with self.lock:
                    self.queue.insert(0, job_id)
                time.sleep(2)
                continue

            # GPU 准入：并发路数与显存余量（软编码任务不受限）
            with self.lock:
                _job = self.jobs.get(job_id)
            if _job and not gpu_job_admit(self.settings, self.jobs, _job):
                with self.lock:
                    self.queue.insert(0, job_id)
                time.sleep(2)
                continue

            with self._semaphore:
                with self.lock:
                    job = self.jobs.get(job_id)
                    if not job:
                        _log.warning(f"工作线程 {threading.current_thread().name} 任务不存在: {job_id}")
                        continue
                    if job.status != 'queued':
                        _log.warning(f"工作线程 {threading.current_thread().name} 任务状态异常({job.status}): {job_id}")
                        continue
                    job.status = 'running'
                    job.started_at = time.time()
                    _log.info(f"工作线程 {threading.current_thread().name} 开始执行任务: {job_id} -> {job.video_name}")

                try:
                    self._run_transcode(job)
                except Exception as e:
                    job.status = 'error'
                    job.error_msg = str(e)
                    _log.error(f"转码任务失败 {job.job_id}: {e}")
                    # 清理失败的输出文件（临时文件或残留输出）
                    self._cleanup_output_file(job)
                finally:
                    job.finished_at = time.time()
                    job.process_pid = 0
                    self._save_jobs_to_disk()

    # ===== 持久化 =====

    def _save_jobs_to_disk(self):
        try:
            with self.lock:
                data = {jid: job.to_dict() for jid, job in self.jobs.items()}
            os.makedirs(os.path.dirname(self.progress_file), exist_ok=True)
            with open(self.progress_file, 'w', encoding='utf-8') as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
        except Exception as e:
            _log.warning(f"保存转码任务列表失败: {e}")

    def _load_jobs_from_disk(self):
        try:
            if os.path.exists(self.progress_file):
                with open(self.progress_file, 'r', encoding='utf-8') as f:
                    data = json.load(f)
                with self.lock:
                    for jid, jdata in data.items():
                        job = TranscodeJob()
                        for k, v in jdata.items():
                            if hasattr(job, k):
                                setattr(job, k, v)
                        # 运行中的任务标记为异常中断
                        if job.status == 'running':
                            job.status = 'error'
                            job.error_msg = '服务重启，任务中断'
                        self.jobs[jid] = job
                        # 将 queued 状态的任务重新加入队列
                        if job.status == 'queued':
                            self.queue.append(jid)
                _log.info(f"加载了 {len(data)} 个转码任务记录，其中 {len(self.queue)} 个待执行")
        except Exception as e:
            _log.warning(f"加载转码任务列表失败: {e}")


class TranscodeManager(TranscodeSettingsMixin, TranscodeGPUMixin, TranscodeFfmpegMixin,
                        TranscodeBitrateMixin, TranscodeMetadataMixin, TranscodeWorkerMixin):
    """转码管理器（单例模式）

    组合所有 Mixin：
    - TranscodeSettingsMixin：设置加载/保存
    - TranscodeGPUMixin：GPU 检测、并发调整
    - TranscodeFfmpegMixin：ffmpeg 执行、路径工具
    - TranscodeBitrateMixin：码率/CRF 计算
    - TranscodeMetadataMixin：元数据探测与更新
    - TranscodeWorkerMixin：任务管理、工作线程、持久化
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

        from src.base.config.config_manager import ConfigManager
        self.cfg = ConfigManager()

        self.jobs: dict[str, TranscodeJob] = {}
        self.queue: List[str] = []
        self.lock = threading.RLock()  # RLock：cancel_job 在锁内调 _save_jobs_to_disk 会二次加锁
        self.settings = self._load_settings()

        self.progress_file = TRANSCODE_JOBS_FILE
        self._load_jobs_from_disk()

        # 工作线程
        self._stop_event = threading.Event()
        self._workers = []
        self._semaphore = threading.Semaphore(self.settings.max_concurrent)

        for i in range(self.settings.max_concurrent):
            t = threading.Thread(target=self._worker_loop, daemon=True, name=f'TranscodeWorker-{i}')
            t.start()
            self._workers.append(t)

        _log.info(f"转码管理器初始化完成，并发数: {self.settings.max_concurrent}, GPU: {self.settings.gpu_enabled}")
