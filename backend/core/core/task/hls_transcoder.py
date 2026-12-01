"""HLS 流式转码执行逻辑

从 hls_manager.py 拆分而来，提供：
- StreamingTranscoderMixin：StreamingSession 的转码执行方法（混入 StreamingSession）
  - _start_transcoder：启动持续转码线程
  - _run_streaming_transcode：持续转码主流程（与资源控制器协作）
  - _transcode_single_segment：单片段转码（支持极速模式）
  - _batch_transcode：批量转码连续片段
  - _restart_transcoder：停止并重启转码器（跳转时调用）
"""
import logging
import os
import subprocess
import threading
import time

from src.control.monitor.resource_controller import resource_ctrl
from .hls_cache import QUALITY_PROFILES, STREAMING_CONFIG, resolve_profile

logger = logging.getLogger(__name__)


class StreamingTranscoderMixin:
    """StreamingSession 的转码执行方法（混入 StreamingSession）"""

    def _restart_transcoder(self, quality, start_seg):
        if quality in self.transcoder_processes:
            try:
                proc = self.transcoder_processes[quality]
                proc.terminate()
                self.manager.log(f"停止转码 [{quality}], 将从 seg={start_seg} 重启")
                try:
                    proc.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    logger.debug(f"终止转码进程超时 [{quality}], 强制杀死")
                    try:
                        proc.kill()
                        proc.wait(timeout=1)
                    except subprocess.TimeoutExpired:
                        logger.debug(f"强制杀死转码进程超时 [{quality}]")
                        pass
            except Exception:
                logger.debug(f"停止转码进程异常 [{quality}]")
                pass

        if quality in self.active_transcoders:
            for _ in range(30):
                if quality not in self.active_transcoders:
                    break
                time.sleep(0.1)
            if quality in self.active_transcoders:
                with self.lock:
                    self.active_transcoders.pop(quality, None)

        with self.lock:
            self.transcoder_processes.pop(quality, None)

    def _start_transcoder(self, quality, start_seg=0):
        if quality in self.active_transcoders:
            return

        def transcode_worker():
            try:
                self.manager.log(f"启动持续转码 [{quality}] 从 seg={start_seg}: {os.path.basename(self.video_path)}")
                self._run_streaming_transcode(quality, start_seg)
                self.manager.log(f"持续转码完成 [{quality}]: {os.path.basename(self.video_path)}")
            except Exception as e:
                self.manager.log(f"流式转码错误 [{quality}]: {e}")
                import traceback
                self.manager.log(traceback.format_exc())
            finally:
                with self.lock:
                    self.active_transcoders.pop(quality, None)

        thread = threading.Thread(target=transcode_worker, daemon=True)
        self.active_transcoders[quality] = thread
        thread.start()

    def _run_streaming_transcode(self, quality, start_seg=0):
        """持续转码主流程（与资源控制器协作）"""
        profile = resolve_profile(quality)
        if not profile:
            return

        output_dir = self._prepare_output_dir(quality, profile)
        seg_info = self._get_segment_info(start_seg)
        start_time = seg_info['start']

        task = self._acquire_transcode_task(quality, profile, start_seg)
        cmd = self._build_streaming_cmd(profile, output_dir, start_seg, start_time)
        self.manager.log(f"ffmpeg命令 [{quality}]: {' '.join(cmd)}")

        process = self._start_ffmpeg_process(quality, cmd, task)
        if process is None:
            self.manager.log(f"尝试使用批量转码模式...")
            self._batch_transcode(quality, start_seg, start_seg + 20)
            return

        end_seg = self.total_segments - 1 if self.total_segments > 0 else start_seg + 1000
        self._add_range(quality, start_seg, end_seg, 'stream')

        with self.lock:
            self.transcoder_processes[quality] = process
            self.transcode_current_seg[quality] = start_seg

        stop_monitor = threading.Event()
        self._start_file_monitor(quality, output_dir, start_seg, stop_monitor)

        error_lines = []
        try:
            error_lines = self._read_ffmpeg_output(quality, process, task)
        finally:
            self._cleanup_streaming(quality, process, task, error_lines, start_seg, end_seg, stop_monitor)

    def _prepare_output_dir(self, quality, profile):
        """创建转码输出目录"""
        output_dir = os.path.normpath(os.path.join(self.manager.cache_dir, self.video_id, profile['subfolder']))
        os.makedirs(output_dir, exist_ok=True)
        return output_dir

    def _acquire_transcode_task(self, quality, profile, start_seg):
        """通过资源控制器获取转码任务执行权"""
        return resource_ctrl.acquire_task(
            video_path=self.video_path,
            video_id=self.video_id,
            quality=quality,
            subfolder=profile['subfolder'],
            start_seg=start_seg,
        )

    def _build_streaming_cmd(self, profile, output_dir, start_seg, start_time):
        """构建持续转码的 ffmpeg 命令，含 -ss 跳转参数"""
        cmd = resource_ctrl.build_ffmpeg_command(
            video_path=self.video_path,
            output_dir=output_dir,
            profile=profile,
            start_seg=start_seg,
            gpu_available=self.manager.gpu_available and self.manager.real_time_enabled,
            gpu_pipeline_beta=self.manager.gpu_pipeline_beta,
        )
        # 添加 -ss 参数（放在 -i 前以实现快速跳转）
        if start_time > 0:
            cmd.insert(cmd.index('-i'), '-ss')
            cmd.insert(cmd.index('-i'), str(start_time))
        return cmd

    def _start_ffmpeg_process(self, quality, cmd, task):
        """启动 ffmpeg 进程，失败时释放任务并返回 None"""
        try:
            process = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                       universal_newlines=True, encoding='utf-8', errors='replace')
            resource_ctrl.register_ffmpeg_process(process)
            return process
        except Exception as e:
            self.manager.log(f"ffmpeg启动失败 [{quality}]: {e}")
            resource_ctrl.release_task(task, success=False, error_msg=str(e))
            return None

    def _start_file_monitor(self, quality, output_dir, start_seg, stop_monitor):
        """启动后台线程监控输出目录中的转码片段文件"""
        def monitor_files():
            last_seg = start_seg - 1
            while not stop_monitor.is_set():
                try:
                    files = [f for f in os.listdir(output_dir) if f.startswith('segment_') and f.endswith('.ts')]
                    for f in files:
                        try:
                            seg_num = int(f[8:11])
                            fpath = os.path.join(output_dir, f)
                            if os.path.getsize(fpath) > 0:
                                if quality not in self.transcoded_segments:
                                    self.transcoded_segments[quality] = set()
                                if seg_num not in self.transcoded_segments[quality]:
                                    self.transcoded_segments[quality].add(seg_num)
                                    if seg_num > last_seg:
                                        self.manager.log(f"片段转码完成 [{quality}] seg={seg_num}")
                                        last_seg = seg_num
                                        with self.lock:
                                            self.transcode_current_seg[quality] = seg_num
                        except (ValueError, OSError):
                            logger.debug(f"解析片段文件异常 [{quality}] f={f}")
                            pass
                except OSError:
                    logger.debug(f"读取输出目录失败 [{quality}] dir={output_dir}")
                    pass
                time.sleep(1)

        thread = threading.Thread(target=monitor_files, daemon=True)
        thread.start()

    def _read_ffmpeg_output(self, quality, process, task):
        """读取 ffmpeg 进程输出，检查取消信号，收集错误行"""
        error_lines = []
        while True:
            if resource_ctrl.is_cancelled(task):
                self.manager.log(f"转码任务被取消 [{quality}], 终止进程")
                process.terminate()
                break

            line = process.stdout.readline()
            if not line and process.poll() is not None:
                break
            if line:
                line = line.strip()
                if 'error' in line.lower() or 'invalid' in line.lower() or 'no such' in line.lower():
                    error_lines.append(line)
                    if len(error_lines) <= 5:
                        self.manager.log(f"ffmpeg [{quality}]: {line}")
        return error_lines

    def _cleanup_streaming(self, quality, process, task, error_lines, start_seg, end_seg, stop_monitor):
        """清理转码进程、状态和任务资源，记录最终结果"""
        stop_monitor.set()
        try:
            retcode = process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            logger.warning(f"等待转码进程结束超时 [{quality}], 强制杀死")
            process.kill()
            retcode = -1
        with self.lock:
            self.transcoder_processes.pop(quality, None)
        self._remove_range(quality, start_seg, end_seg, 'stream')

        with self.lock:
            done_count = len(self.transcoded_segments.get(quality, set()))
        task.segments_done = done_count
        resource_ctrl.release_task(task, success=(retcode == 0),
                                   error_msg='; '.join(error_lines[:3]) if error_lines else '')

        if retcode != 0 and not resource_ctrl.is_cancelled(task):
            self.manager.log(f"ffmpeg转码异常退出 [{quality}], 退出码: {retcode}")
            if error_lines:
                self.manager.log(f"错误信息: {'; '.join(error_lines[:5])}")
        else:
            self.manager.log(f"ffmpeg完成 [{quality}]")

    def _transcode_single_segment(self, quality, segment_num, ultra_fast=False):
        profile = resolve_profile(quality)
        if not profile:
            return False

        output_dir = os.path.normpath(os.path.join(self.manager.cache_dir, self.video_id, profile['subfolder']))
        os.makedirs(output_dir, exist_ok=True)

        seg_info = self._get_segment_info(segment_num)
        start_time = seg_info['start']
        duration = seg_info['duration']
        seg_path = os.path.normpath(self._get_segment_path(quality, segment_num))

        if os.path.exists(seg_path) and os.path.getsize(seg_path) > 0:
            if quality not in self.transcoded_segments:
                self.transcoded_segments[quality] = set()
            self.transcoded_segments[quality].add(segment_num)
            return True

        cmd = [
            self.manager.ffmpeg, '-y', '-hide_banner', '-loglevel', 'error',
        ]

        # GPU 管线 Beta：NVDEC 硬件解码
        use_gpu_pipeline = self.manager.gpu_available and self.manager.gpu_pipeline_beta
        if use_gpu_pipeline:
            cmd.extend(['-hwaccel', 'cuda', '-hwaccel_output_format', 'cuda'])

        cmd.extend([
            '-ss', str(start_time),
            '-i', self.video_path,
            '-t', str(duration),
        ])

        if ultra_fast:
            if self.manager.gpu_available and self.manager.real_time_enabled:
                cmd.extend(['-c:v', 'h264_nvenc', '-preset', 'p1', '-b:v', '800k'])
            else:
                cmd.extend(['-c:v', 'libx264', '-preset', 'ultrafast', '-crf', '28', '-b:v', '800k'])
            vf_parts = []
            if profile.get('scale'):
                vf_parts.append(f'scale=-2:{max(int(profile["scale"].split(":")[1]), 360) if ":" in profile["scale"] else 360}')
            if vf_parts:
                cmd.extend(['-vf', ','.join(vf_parts)])
        else:
            if self.manager.gpu_available and self.manager.real_time_enabled:
                cmd.extend(['-c:v', 'h264_nvenc', '-preset', 'p4', '-b:v', profile['bitrate']])
            else:
                cmd.extend(['-c:v', 'libx264', '-preset', 'veryfast', '-crf', '23', '-b:v', profile['bitrate']])
            vf_parts = []
            if profile.get('scale'):
                vf_parts.append(f'scale={profile["scale"]}')
            if vf_parts:
                cmd.extend(['-vf', ','.join(vf_parts)])

        # 输出帧率控制（变体档位可带 fps）
        if profile.get('fps'):
            cmd.extend(['-r', str(profile['fps'])])

        cmd.extend([
            '-c:a', 'aac', '-b:a', '96k' if ultra_fast else '128k',
            '-f', 'mpegts',
            seg_path
        ])

        try:
            timeout = 15 if ultra_fast else 30
            result = subprocess.run(cmd, timeout=timeout, capture_output=True, text=True, encoding='utf-8', errors='replace')
            if result.returncode != 0:
                err = result.stderr.strip()[:200] if result.stderr else ''
                self.manager.log(f"单片段转码失败 [{quality}] seg={segment_num}: {err}")
                return False
            if os.path.exists(seg_path) and os.path.getsize(seg_path) > 0:
                if quality not in self.transcoded_segments:
                    self.transcoded_segments[quality] = set()
                self.transcoded_segments[quality].add(segment_num)
                self.manager.log(f"单片段转码完成 [{quality}] seg={segment_num}")
                return True
            self.manager.log(f"单片段转码无输出 [{quality}] seg={segment_num}")
            return False
        except Exception as e:
            self.manager.log(f"单片段转码异常 [{quality}] seg={segment_num}: {e}")
            return False

    def _batch_transcode(self, quality, start_seg, end_seg):
        """批量转码多个连续片段，比单片段转码效率高"""
        profile = resolve_profile(quality)
        if not profile:
            return False

        output_dir = os.path.normpath(os.path.join(self.manager.cache_dir, self.video_id, profile['subfolder']))
        os.makedirs(output_dir, exist_ok=True)

        start_info = self._get_segment_info(start_seg)
        end_info = self._get_segment_info(end_seg)
        total_duration = end_info['end'] - start_info['start']
        start_time = start_info['start']

        cmd = [
            self.manager.ffmpeg, '-y', '-hide_banner', '-loglevel', 'error',
        ]

        use_gpu_pipeline = self.manager.gpu_available and self.manager.gpu_pipeline_beta
        if use_gpu_pipeline:
            cmd.extend(['-hwaccel', 'cuda', '-hwaccel_output_format', 'cuda'])

        cmd.extend([
            '-ss', str(start_time),
            '-i', self.video_path,
            '-t', str(total_duration),
        ])

        if self.manager.gpu_available and self.manager.real_time_enabled:
            cmd.extend(['-c:v', 'h264_nvenc', '-preset', 'p4', '-b:v', profile['bitrate']])
        else:
            cmd.extend(['-c:v', 'libx264', '-preset', 'veryfast', '-crf', '23', '-b:v', profile['bitrate']])

        if profile.get('scale'):
            cmd.extend(['-vf', f'scale={profile["scale"]}'])

        # 输出帧率控制（变体档位可带 fps）
        if profile.get('fps'):
            cmd.extend(['-r', str(profile['fps'])])

        seg_filename = os.path.normpath(os.path.join(output_dir, 'segment_%03d.ts'))
        m3u8_filename = os.path.normpath(os.path.join(output_dir, f'batch_{start_seg}_{end_seg}.m3u8'))

        cmd.extend([
            '-c:a', 'aac', '-b:a', '128k',
            '-hls_time', str(STREAMING_CONFIG['segment_duration']),
            '-hls_list_size', '0',
            '-start_number', str(start_seg),
            '-hls_segment_filename', seg_filename,
            m3u8_filename
        ])

        self.manager.log(f"批量转码 [{quality}] seg={start_seg}-{end_seg}, 时长={total_duration:.1f}秒")

        # 占位，让 get_segment 等待而不是另起单片段转码
        self._add_range(quality, start_seg, end_seg, 'batch')

        try:
            result = subprocess.run(cmd, timeout=120, capture_output=True, text=True, encoding='utf-8', errors='replace')
            if result.returncode != 0:
                self.manager.log(f"批量转码失败 [{quality}]: {result.stderr[:200]}")
                return False

            for seg_num in range(start_seg, end_seg + 1):
                seg_path = self._get_segment_path(quality, seg_num)
                if os.path.exists(seg_path) and os.path.getsize(seg_path) > 0:
                    if quality not in self.transcoded_segments:
                        self.transcoded_segments[quality] = set()
                    self.transcoded_segments[quality].add(seg_num)

            self.manager.log(f"批量转码完成 [{quality}] seg={start_seg}-{end_seg}")
            return True
        except Exception as e:
            self.manager.log(f"批量转码异常 [{quality}]: {e}")
            return False
        finally:
            self._remove_range(quality, start_seg, end_seg, 'batch')
