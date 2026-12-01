"""下载流式播放服务：FFmpeg 管道喂入 + HLS 转码 + Seek 协同。

FR-8 合规：services 层 0 Flask 导入。subprocess（FFmpeg/ffprobe）和文件 I/O
集中在 DownloadStreamingSession 类中，routes/stream.py 仅调用本模块方法。

修复记录：
- 修复 seek 后 total_duration=0 导致 feed_thread 从头喂入的 BUG
- 修复 FFmpeg stderr 无读取线程可能死锁
- 修复 segment 文件名缓存命中（每次 seek 用新的子目录）
- 修复 seek_offset 无锁同步问题
"""
import os
import time
import uuid
import shutil
import logging
import subprocess
import threading
import requests

from backend.api.download.services.gopeed_service import _get_base_url

logger = logging.getLogger('download_stream')

from src.base.paths import BIN_DIR, HUANCHUN_DL_STREAM_DIR

# FFmpeg/ffprobe 路径（统一从 bin/ 加载）
_FFMPEG = os.path.join(BIN_DIR, 'ffmpeg.exe')
_FFPROBE = os.path.join(BIN_DIR, 'ffprobe.exe')

# 临时 HLS 输出目录
_STREAM_DIR = HUANCHUN_DL_STREAM_DIR

# 视频格式分类
_REMUX_FORMATS = {'mkv', 'ts', 'm2ts', 'avi', 'wmv', 'flv', 'mov'}
_TRANSCODE_FORMATS = {'avi', 'wmv', 'flv', 'rmvb', 'rm'}


def _get_gopeed_base_url():
    """获取 Gopeed 服务地址"""
    try:
        return _get_base_url()
    except Exception:
        return 'http://127.0.0.1:9999'


def _query_gopeed_task(task_id):
    """查询 Gopeed 任务信息"""
    try:
        url = f'{_get_gopeed_base_url()}/api/v1/tasks/{task_id}'
        resp = requests.get(url, timeout=5)
        if resp.status_code == 200:
            data = resp.json()
            if isinstance(data, dict) and 'data' in data:
                return data['data']
            return data
    except Exception as e:
        logger.debug(f'查询 Gopeed 任务失败: {e}')
    return None


def _get_task_video_file(task_id):
    """从 Gopeed 任务获取视频文件路径"""
    task = _query_gopeed_task(task_id)
    if not task:
        return None, None, None

    meta = task.get('meta', {}) or {}
    opts = meta.get('opts', {}) or {}
    res = meta.get('res', {}) or {}
    download_dir = opts.get('path', '')

    files = res.get('files', []) or []
    video_exts = {'.mkv', '.mp4', '.ts', '.m2ts', '.avi', '.wmv', '.flv', '.mov', '.webm'}

    for f in files:
        name = f.get('name', '') or f.get('path', '')
        if any(name.lower().endswith(ext) for ext in video_exts):
            file_path = os.path.join(download_dir, name) if download_dir else name
            return file_path, task, _detect_format(name)

    name = res.get('name', '')
    if name:
        file_path = os.path.join(download_dir, name) if download_dir else name
        return file_path, task, _detect_format(name)

    return None, task, None


def _detect_format(filename):
    """检测视频格式"""
    ext = os.path.splitext(filename)[1].lower().lstrip('.')
    return ext or 'mkv'


def _ffprobe_duration(file_path):
    """使用 ffprobe 获取视频时长（秒）"""
    try:
        cmd = [_FFPROBE, '-v', 'error', '-show_entries', 'format=duration',
               '-of', 'default=noprint_wrappers=1:nokey=1', file_path]
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=10,
                                creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        if result.returncode == 0:
            val = float(result.stdout.strip())
            if val > 0:
                return val
    except Exception as e:
        logger.debug(f'ffprobe 获取时长失败: {e}')
    return 0.0


class DownloadStreamingSession:
    """下载流式播放会话"""

    def __init__(self, task_id, file_path, video_format, username):
        self.task_id = task_id
        self.file_path = file_path
        self.format = video_format
        self.username = username
        self.ffmpeg_process = None
        self.feed_thread = None
        self.stderr_thread = None
        self.segment_dir = None
        self.m3u8_path = None
        self.session_id = str(uuid.uuid4())[:8]
        self.created_at = time.time()
        self.last_access = time.time()
        self.stopped = False
        self.download_done = False
        self.seek_offset = 0.0
        self.total_duration = 0.0
        self.total_bytes = 0
        self._lock = threading.Lock()
        self._transcode = video_format in _TRANSCODE_FORMATS
        self._duration_probed = False

    def start(self, seek_time=0.0):
        """启动转码会话"""
        with self._lock:
            self.seek_offset = seek_time
            self.last_access = time.time()

            seek_tag = f's{int(seek_time)}' if seek_time > 0 else 's0'
            self.segment_dir = os.path.join(_STREAM_DIR, f'{self.session_id}_{seek_tag}')
            os.makedirs(self.segment_dir, exist_ok=True)
            self.m3u8_path = os.path.join(self.segment_dir, 'index.m3u8')

            try:
                if os.path.exists(self.file_path):
                    self.total_bytes = os.path.getsize(self.file_path)
                    if not self._duration_probed:
                        dur = _ffprobe_duration(self.file_path)
                        if dur > 0:
                            self.total_duration = dur
                            self._duration_probed = True
                            logger.info(f'session={self.session_id} 探测时长: {dur:.1f}s, 大小: {self.total_bytes}B')
            except Exception as e:
                logger.debug(f'获取视频信息失败: {e}')

            cmd = self._build_ffmpeg_cmd(seek_time)
            logger.info(f'启动 FFmpeg (seek={seek_time}s): {" ".join(cmd[:10])}...')

            try:
                self.ffmpeg_process = subprocess.Popen(
                    cmd,
                    stdin=subprocess.PIPE,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.PIPE,
                    creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
                    bufsize=0
                )
            except Exception as e:
                logger.error(f'启动 FFmpeg 失败: {e}')
                return False

            self.stderr_thread = threading.Thread(
                target=self._stderr_thread, daemon=True, name=f'FFerr-{self.session_id}'
            )
            self.stderr_thread.start()

        self.feed_thread = threading.Thread(
            target=self._feed_thread, daemon=True, name=f'Feed-{self.session_id}'
        )
        self.feed_thread.start()

        self.download_done = self._check_download_complete()
        return True

    def _build_ffmpeg_cmd(self, seek_time=0.0):
        """构建 FFmpeg 命令"""
        cmd = [_FFMPEG]
        if seek_time > 0:
            cmd.extend(['-ss', str(seek_time)])
        cmd.extend(['-re', '-i', 'pipe:0'])

        if self._transcode:
            codec_args = ['-c:v', 'libx264', '-preset', 'ultrafast', '-crf', '23',
                          '-c:a', 'aac', '-b:a', '128k']
        else:
            codec_args = ['-c:v', 'copy', '-c:a', 'copy']

        cmd.extend([
            *codec_args,
            '-f', 'hls',
            '-hls_time', '6',
            '-hls_list_size', '0',
            '-hls_flags', 'append_list+omit_endlist',
            '-hls_segment_filename', os.path.join(self.segment_dir, 'seg%d.ts'),
            self.m3u8_path
        ])
        return cmd

    def _stderr_thread(self):
        """读取 FFmpeg stderr 输出，防止管道缓冲区满导致死锁"""
        try:
            proc = self.ffmpeg_process
            if not proc or not proc.stderr:
                return
            while not self.stopped:
                line = proc.stderr.readline()
                if not line:
                    break
                line_str = line.decode('utf-8', errors='ignore').strip()
                if line_str and ('error' in line_str.lower() or 'warning' in line_str.lower()):
                    logger.debug(f'FFmpeg[{self.session_id}]: {line_str}')
        except Exception as e:
            logger.debug(f'stderr 线程异常: {e}')

    def _feed_thread(self):
        """文件喂入线程：监控文件增长，通过管道喂给 FFmpeg"""
        last_pos = 0
        seek_offset = self.seek_offset
        total_duration = self.total_duration
        total_bytes = self.total_bytes

        if seek_offset > 0 and total_duration > 0 and total_bytes > 0:
            last_pos = int((seek_offset / total_duration) * total_bytes)
            last_pos = (last_pos // 1024) * 1024
            logger.info(f'seek 喂入起始位置: {last_pos} bytes (offset={seek_offset}s, '
                        f'duration={total_duration:.1f}s, total={total_bytes}B)')

        while not self.stopped:
            try:
                proc = self.ffmpeg_process
                if not proc or proc.poll() is not None:
                    break

                current_size = 0
                try:
                    current_size = os.path.getsize(self.file_path)
                except Exception:
                    pass

                if current_size > last_pos:
                    try:
                        with open(self.file_path, 'rb') as f:
                            f.seek(last_pos)
                            while last_pos < current_size:
                                chunk_size = min(1024 * 1024, current_size - last_pos)
                                chunk = f.read(chunk_size)
                                if not chunk:
                                    break
                                if proc and proc.stdin:
                                    try:
                                        proc.stdin.write(chunk)
                                    except BrokenPipeError:
                                        break
                                    except ValueError:
                                        break
                                    last_pos += len(chunk)
                                else:
                                    break
                    except Exception as e:
                        logger.debug(f'读取文件失败: {e}')
                        time.sleep(1)
                else:
                    if self._check_download_complete():
                        self.download_done = True
                        try:
                            if proc and proc.stdin:
                                proc.stdin.close()
                        except Exception:
                            pass
                        break
                    time.sleep(1)
            except Exception as e:
                logger.error(f'喂入线程异常: {e}')
                time.sleep(2)

        logger.info(f'喂入线程结束: session={self.session_id}, pos={last_pos}')

    def _check_download_complete(self):
        """检查 Gopeed 任务是否已完成"""
        task = _query_gopeed_task(self.task_id)
        if not task:
            return False
        status = (task.get('status') or '').lower()
        return status == 'done'

    def get_m3u8(self):
        """返回 m3u8 内容，下载完成后追加 ENDLIST"""
        self.last_access = time.time()
        if not self.m3u8_path or not os.path.exists(self.m3u8_path):
            return '#EXTM3U\n#EXT-X-VERSION:3\n#EXT-X-TARGETDURATION:6\n'

        try:
            with open(self.m3u8_path, 'r', encoding='utf-8') as f:
                content = f.read()
        except Exception:
            return '#EXTM3U\n'

        if self.download_done and 'EXT-X-ENDLIST' not in content:
            content = content.rstrip() + '\n#EXT-X-ENDLIST\n'
            try:
                with open(self.m3u8_path, 'w', encoding='utf-8') as f:
                    f.write(content)
            except Exception:
                pass

        return content

    def get_progress(self):
        """返回下载进度信息"""
        self.last_access = time.time()
        task = _query_gopeed_task(self.task_id)
        downloaded_bytes = 0
        total_bytes = 0
        speed = 0
        progress_percent = 0

        if task:
            progress = task.get('progress', {}) or {}
            downloaded_bytes = progress.get('downloaded', 0)
            meta = task.get('meta', {}) or {}
            res = meta.get('res', {}) or {}
            total_bytes = res.get('size', 0)
            speed = progress.get('speed', 0)
            progress_percent = task.get('progress_percent', 0)
            if progress_percent > 1:
                progress_percent = progress_percent / 100.0

        if total_bytes > 0:
            with self._lock:
                self.total_bytes = total_bytes

        playable_duration = 0
        if self.total_duration > 0 and total_bytes > 0:
            playable_duration = self.total_duration * (downloaded_bytes / total_bytes)

        return {
            'downloaded_bytes': downloaded_bytes,
            'total_bytes': total_bytes,
            'progress_percent': progress_percent,
            'download_speed': speed,
            'is_complete': self.download_done,
            'total_duration': self.total_duration,
            'playable_duration': playable_duration,
            'seek_offset': self.seek_offset,
        }

    def check_seek(self, seek_time):
        """检查指定时间点是否已下载"""
        progress = self.get_progress()
        total_duration = progress.get('total_duration', 0)
        downloaded_bytes = progress.get('downloaded_bytes', 0)
        total_bytes = progress.get('total_bytes', 0)

        if total_duration <= 0 or total_bytes <= 0:
            return {
                'can_seek': False,
                'message': '无法获取视频时长信息',
                'current_progress': 0,
                'estimated_wait': 0
            }

        target_bytes = int((seek_time / total_duration) * total_bytes)

        if target_bytes <= downloaded_bytes:
            return {
                'can_seek': True,
                'message': '已下载，可以跳转',
                'current_progress': downloaded_bytes / total_bytes,
                'estimated_wait': 0
            }
        else:
            speed = progress.get('download_speed', 0)
            remaining_bytes = target_bytes - downloaded_bytes
            estimated_wait = int(remaining_bytes / speed) if speed > 0 else 0

            return {
                'can_seek': False,
                'message': f'该区域尚未下载，当前进度 {int(downloaded_bytes/total_bytes*100)}%',
                'current_progress': downloaded_bytes / total_bytes,
                'estimated_wait': estimated_wait,
                'remaining_bytes': remaining_bytes
            }

    def seek(self, seek_time):
        """执行 seek 操作：停止旧 FFmpeg，清理 segment，重启"""
        self.last_access = time.time()
        logger.info(f'执行 seek: session={self.session_id}, time={seek_time}')

        self._stop_ffmpeg()
        if self.feed_thread and self.feed_thread.is_alive():
            self.feed_thread.join(timeout=2)

        with self._lock:
            old_dir = self.segment_dir
        if old_dir and os.path.exists(old_dir):
            try:
                shutil.rmtree(old_dir, ignore_errors=True)
            except Exception:
                pass

        return self.start(seek_time=seek_time)

    def _stop_ffmpeg(self):
        """停止 FFmpeg 进程"""
        try:
            proc = self.ffmpeg_process
            if proc:
                try:
                    if proc.stdin:
                        proc.stdin.close()
                except Exception:
                    pass
                proc.terminate()
                try:
                    proc.wait(timeout=3)
                except Exception:
                    proc.kill()
        except Exception as e:
            logger.debug(f'停止 FFmpeg 异常: {e}')
        finally:
            self.ffmpeg_process = None

    def stop(self):
        """停止会话，清理资源"""
        self.stopped = True
        self._stop_ffmpeg()

        if self.feed_thread and self.feed_thread.is_alive():
            self.feed_thread.join(timeout=2)

        cleanup_dir = self.segment_dir
        if cleanup_dir and os.path.exists(cleanup_dir):
            def _delayed_cleanup():
                time.sleep(300)
                try:
                    shutil.rmtree(cleanup_dir, ignore_errors=True)
                    logger.info(f'已清理会话临时目录: {cleanup_dir}')
                except Exception:
                    pass
            threading.Thread(target=_delayed_cleanup, daemon=True).start()


class DownloadStreamManager:
    """全局会话管理器"""

    _sessions = {}
    _lock = threading.Lock()

    @classmethod
    def create_session(cls, task_id, file_path, video_format, username):
        with cls._lock:
            for sid, s in list(cls._sessions.items()):
                if s.task_id == task_id:
                    s.stop()
                    del cls._sessions[sid]
            session = DownloadStreamingSession(task_id, file_path, video_format, username)
            if session.start():
                cls._sessions[session.session_id] = session
                return session
            return None

    @classmethod
    def get_session(cls, session_id):
        with cls._lock:
            return cls._sessions.get(session_id)

    @classmethod
    def get_by_task(cls, task_id):
        with cls._lock:
            for s in cls._sessions.values():
                if s.task_id == task_id:
                    return s
        return None

    @classmethod
    def cleanup_expired(cls, max_idle_seconds=1800):
        """清理 30 分钟无访问的会话"""
        now = time.time()
        with cls._lock:
            for sid, s in list(cls._sessions.items()):
                if now - s.last_access > max_idle_seconds:
                    s.stop()
                    del cls._sessions[sid]
                    logger.info(f'已清理过期会话: {sid}')


# 后台清理线程
_cleanup_thread = None
_cleanup_stop = threading.Event()


def start_cleanup_thread():
    """启动后台会话清理线程"""
    global _cleanup_thread
    if _cleanup_thread and _cleanup_thread.is_alive():
        return
    _cleanup_stop.clear()
    _cleanup_thread = threading.Thread(target=_cleanup_loop, daemon=True, name='DlStreamCleanup')
    _cleanup_thread.start()


def _cleanup_loop():
    """定期清理过期会话"""
    while not _cleanup_stop.is_set():
        try:
            DownloadStreamManager.cleanup_expired()
        except Exception as e:
            logger.debug(f'清理会话异常: {e}')
        _cleanup_stop.wait(600)
