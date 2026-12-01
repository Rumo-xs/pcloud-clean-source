import os
import subprocess
import json
import threading
import time
import hashlib
import logging

logger = logging.getLogger(__name__)

from src.base.paths import BIN_DIR


class DurationDetector:
    """精确视频时长和元数据检测"""

    def __init__(self, ffprobe_path=None, cache_dir=None, log_callback=None):
        self.log = log_callback or (lambda m: logger.info("[Duration] %s", m))

        if ffprobe_path is None:
            ffprobe_path = os.path.join(BIN_DIR, 'ffprobe.exe')
        self.ffprobe = ffprobe_path
        self.available = os.path.isfile(self.ffprobe)

        self.cache_dir = cache_dir or 'huanchun/video_index'
        os.makedirs(self.cache_dir, exist_ok=True)

        self._cache = {}
        self._cache_lock = threading.Lock()

    def _get_cache_key(self, video_path):
        stat = os.stat(video_path)
        key_str = f"{video_path}_{stat.st_size}_{stat.st_mtime}"
        return hashlib.md5(key_str.encode('utf-8')).hexdigest()

    def _get_cache_path(self, video_path):
        key = self._get_cache_key(video_path)
        return os.path.join(self.cache_dir, f"{key}_meta.json")

    def get_metadata(self, video_path):
        """获取完整的视频元数据（带缓存）"""
        cache_path = self._get_cache_path(video_path)
        if os.path.exists(cache_path):
            try:
                with open(cache_path, 'r', encoding='utf-8') as f:
                    return json.load(f)
            except (OSError, json.JSONDecodeError) as e:
                logger.debug("缓存读取失败: %s", e)

        meta = self._probe_video(video_path)
        if meta:
            try:
                with open(cache_path, 'w', encoding='utf-8') as f:
                    json.dump(meta, f, ensure_ascii=False)
            except (OSError, TypeError) as e:
                logger.debug("缓存写入失败: %s", e)
        return meta

    def _probe_video(self, video_path):
        """使用ffprobe探测视频元数据"""
        if not self.available:
            return None

        try:
            cmd = [
                self.ffprobe, '-v', 'error',
                '-show_format',
                '-show_streams',
                '-of', 'json',
                video_path
            ]
            result = subprocess.run(
                cmd, capture_output=True, text=True,
                timeout=30, encoding='utf-8', errors='replace'
            )
            if result.returncode != 0:
                self.log(f"ffprobe失败: {result.stderr[:200]}")
                return None

            data = json.loads(result.stdout)
            return self._parse_probe_data(data, video_path)
        except subprocess.TimeoutExpired:
            self.log("ffprobe超时")
            return None
        except Exception as e:
            self.log(f"ffprobe异常: {e}")
            return None

    def _parse_probe_data(self, data, video_path):
        """解析ffprobe输出数据"""
        format_info = data.get('format', {})
        streams = data.get('streams', [])

        video_stream = None
        audio_stream = None
        for s in streams:
            if s.get('codec_type') == 'video' and video_stream is None:
                video_stream = s
            if s.get('codec_type') == 'audio' and audio_stream is None:
                audio_stream = s

        duration = self._extract_duration(format_info, video_stream, audio_stream)

        fps = 0.0
        if video_stream:
            fps_str = video_stream.get('r_frame_rate', '0/1')
            if '/' in fps_str:
                num, den = fps_str.split('/')
                try:
                    fps = int(num) / int(den) if int(den) != 0 else 0
                except (ValueError, ZeroDivisionError):
                    fps = 0.0
            else:
                try:
                    fps = float(fps_str)
                except ValueError:
                    fps = 0.0

        width = int(video_stream.get('width', 0)) if video_stream else 0
        height = int(video_stream.get('height', 0)) if video_stream else 0
        video_codec = video_stream.get('codec_name', '') if video_stream else ''
        bit_rate = int(format_info.get('bit_rate', 0)) if format_info else 0

        return {
            'duration': duration,
            'fps': round(fps, 2),
            'width': width,
            'height': height,
            'video_codec': video_codec,
            'audio_codec': audio_stream.get('codec_name', '') if audio_stream else '',
            'bit_rate': bit_rate,
            'format': format_info.get('format_name', ''),
            'file_size': int(format_info.get('size', 0)) if format_info else os.path.getsize(video_path),
            'video_path': video_path
        }

    def _extract_duration(self, format_info, video_stream, audio_stream):
        """从多个来源提取最可靠的时长"""
        candidates = []

        if format_info:
            try:
                d = float(format_info.get('duration', 0))
                if d > 0:
                    candidates.append(('format', d))
            except (ValueError, TypeError):
                pass

        if video_stream:
            try:
                d = float(video_stream.get('duration', 0))
                if d > 0:
                    candidates.append(('video_stream', d))
            except (ValueError, TypeError):
                pass

        if audio_stream:
            try:
                d = float(audio_stream.get('duration', 0))
                if d > 0:
                    candidates.append(('audio_stream', d))
            except (ValueError, TypeError):
                pass

        if not candidates:
            return 0.0

        candidates.sort(key=lambda x: x[1])

        if len(candidates) == 1:
            return candidates[0][1]

        durations = [d for _, d in candidates]
        max_d = max(durations)
        min_d = min(durations)

        if max_d > 0 and (max_d - min_d) / max_d < 0.1:
            return max(durations)

        for source, d in candidates:
            if source == 'video_stream':
                return d

        return max(durations)

    def get_duration(self, video_path):
        """获取视频时长（秒）"""
        meta = self.get_metadata(video_path)
        if meta and meta.get('duration', 0) > 0:
            return meta['duration']
        return 0.0

    def get_fps(self, video_path):
        """获取帧率"""
        meta = self.get_metadata(video_path)
        if meta:
            return meta.get('fps', 0)
        return 0.0

    def get_resolution(self, video_path):
        """获取分辨率"""
        meta = self.get_metadata(video_path)
        if meta:
            return meta.get('width', 0), meta.get('height', 0)
        return 0, 0
