import os
import subprocess
import json
import hashlib
import threading
import time

from src.base.paths import BIN_DIR


class VideoInfoExtractor:
    """视频信息提取器 - 属于文件管理系统
    提供视频元数据获取和海报生成功能
    """

    def __init__(self, ffmpeg_path=None, ffprobe_path=None, cache_dir=None):
        exe = 'ffmpeg.exe' if os.name == 'nt' else 'ffmpeg'
        probe = 'ffprobe.exe' if os.name == 'nt' else 'ffprobe'

        if ffmpeg_path is None:
            ffmpeg_path = os.path.join(BIN_DIR, exe)
        self.ffmpeg = ffmpeg_path
        self.ffmpeg_available = os.path.isfile(self.ffmpeg)

        if ffprobe_path is None:
            ffprobe_path = os.path.join(BIN_DIR, probe)
        self.ffprobe = ffprobe_path
        self.ffprobe_available = os.path.isfile(self.ffprobe)

        self.cache_dir = os.path.abspath(cache_dir or 'huanchun/video_info_cache')
        os.makedirs(self.cache_dir, exist_ok=True)

        self.poster_dir = os.path.join(self.cache_dir, 'posters')
        os.makedirs(self.poster_dir, exist_ok=True)

        self.dynamic_dir = os.path.join(self.cache_dir, 'dynamics')
        os.makedirs(self.dynamic_dir, exist_ok=True)

        self._meta_cache = {}
        self._cache_lock = threading.Lock()

    def _get_cache_key(self, video_path):
        try:
            stat = os.stat(video_path)
            key_str = f"{video_path}_{stat.st_size}_{stat.st_mtime}"
            return hashlib.md5(key_str.encode('utf-8')).hexdigest()
        except Exception:
            return hashlib.md5(video_path.encode('utf-8')).hexdigest()

    def _get_meta_cache_path(self, video_path):
        key = self._get_cache_key(video_path)
        return os.path.join(self.cache_dir, f"{key}_meta.json")

    def _get_poster_path(self, video_path):
        key = self._get_cache_key(video_path)
        return os.path.join(self.poster_dir, f"{key}.jpg")

    def _get_dynamic_path(self, video_path, fmt='webp'):
        key = self._get_cache_key(video_path)
        ext = 'gif' if fmt == 'gif' else 'webp'
        return os.path.join(self.dynamic_dir, f"{key}.{ext}")

    def get_video_info(self, video_path):
        """获取视频完整信息（带缓存）

        Returns:
            dict: {
                'duration': float,  # 时长（秒）
                'duration_str': str,  # 时长字符串 xx:xx:xx
                'fps': float,  # 帧率
                'width': int,  # 宽度
                'height': int,  # 高度
                'resolution': str,  # 分辨率 1920x1080
                'bit_rate': int,  # 码率（bps）
                'bit_rate_str': str,  # 码率字符串
                'format': str,  # 格式
                'file_size': int,  # 文件大小（字节）
                'file_size_str': str,  # 文件大小字符串
                'video_codec': str,  # 视频编码
                'audio_codec': str,  # 音频编码
            }
        """
        if not os.path.isfile(video_path):
            return None

        cache_path = self._get_meta_cache_path(video_path)
        if os.path.exists(cache_path):
            try:
                with open(cache_path, 'r', encoding='utf-8') as f:
                    return json.load(f)
            except Exception:
                pass

        info = self._probe_video(video_path)
        if info:
            try:
                with open(cache_path, 'w', encoding='utf-8') as f:
                    json.dump(info, f, ensure_ascii=False, indent=2)
            except Exception:
                pass
        return info

    def _probe_video(self, video_path):
        """使用ffprobe探测视频元数据"""
        if not self.ffprobe_available:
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
                return None

            data = json.loads(result.stdout)
            return self._parse_probe_data(data, video_path)
        except Exception:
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
                except Exception:
                    fps = 0.0
            else:
                try:
                    fps = float(fps_str)
                except Exception:
                    fps = 0.0

        width = int(video_stream.get('width', 0)) if video_stream else 0
        height = int(video_stream.get('height', 0)) if video_stream else 0
        video_codec = video_stream.get('codec_name', '') if video_stream else ''
        bit_rate = int(format_info.get('bit_rate', 0)) if format_info else 0
        file_size = int(format_info.get('size', 0)) if format_info else 0

        ext = os.path.splitext(video_path)[1].lower().lstrip('.')
        format_name = ext.upper() if ext else ''

        return {
            'duration': round(duration, 2),
            'duration_str': self._format_duration(duration),
            'fps': round(fps, 2),
            'width': width,
            'height': height,
            'resolution': f'{width}x{height}' if width and height else '',
            'bit_rate': bit_rate,
            'bit_rate_str': self._format_bitrate(bit_rate),
            'format': format_name,
            'file_size': file_size or os.path.getsize(video_path),
            'file_size_str': self._format_size(file_size or os.path.getsize(video_path)),
            'video_codec': video_codec,
            'audio_codec': audio_stream.get('codec_name', '') if audio_stream else '',
        }

    def _extract_duration(self, format_info, video_stream, audio_stream):
        """从多个来源提取最可靠的时长"""
        candidates = []

        if format_info:
            try:
                d = float(format_info.get('duration', 0))
                if d > 0:
                    candidates.append(('format', d))
            except Exception:
                pass

        if video_stream:
            try:
                d = float(video_stream.get('duration', 0))
                if d > 0:
                    candidates.append(('video_stream', d))
            except Exception:
                pass

        if audio_stream:
            try:
                d = float(audio_stream.get('duration', 0))
                if d > 0:
                    candidates.append(('audio_stream', d))
            except Exception:
                pass

        if not candidates:
            return 0.0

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

    def _format_duration(self, seconds):
        """格式化时长为 xx:xx:xx"""
        if not seconds or seconds <= 0:
            return '00:00:00'
        seconds = int(seconds)
        h = seconds // 3600
        m = (seconds % 3600) // 60
        s = seconds % 60
        return f'{h:02d}:{m:02d}:{s:02d}'

    def _format_bitrate(self, bit_rate):
        """格式化码率"""
        if not bit_rate or bit_rate <= 0:
            return '0 kbps'
        if bit_rate >= 1000000:
            return f'{round(bit_rate / 1000000, 2)} Mbps'
        return f'{round(bit_rate / 1000, 1)} kbps'

    def _format_size(self, size_bytes):
        """格式化文件大小"""
        if not size_bytes or size_bytes <= 0:
            return '0 B'
        units = ['B', 'KB', 'MB', 'GB', 'TB']
        idx = 0
        size = float(size_bytes)
        while size >= 1024 and idx < len(units) - 1:
            size /= 1024
            idx += 1
        return f'{round(size, 2)} {units[idx]}'

    def generate_poster(self, video_path, output_path=None, frame_time='00:00:01'):
        """生成视频海报（截取指定时间点的帧，尺寸与原视频一致）

        Args:
            video_path: 视频文件路径
            output_path: 输出路径，为空则使用缓存路径
            frame_time: 截取帧的时间点，格式如 '00:00:01' 或秒数，默认第1秒

        Returns:
            str: 海报图片路径，失败返回None
        """
        if not os.path.isfile(video_path):
            return None

        if output_path is None:
            output_path = self._get_poster_path(video_path)

        if not self.ffmpeg_available:
            return None

        try:
            os.makedirs(os.path.dirname(output_path), exist_ok=True)
            cmd = [
                self.ffmpeg,
                '-ss', frame_time,
                '-i', video_path,
                '-vframes', '1',
                '-q:v', '2',
                '-y',
                output_path
            ]
            result = subprocess.run(
                cmd, capture_output=True, text=True,
                timeout=15, encoding='utf-8', errors='replace'
            )
            if result.returncode == 0 and os.path.exists(output_path):
                return output_path
        except Exception:
            pass

        return None

    def generate_dynamic_image(self, video_path, output_path=None, frame_count=10, fps=8, position_percent=50, fmt='webp'):
        """生成动态图（WebP/GIF）
        :param video_path: 视频文件路径
        :param output_path: 输出路径，为空则使用缓存路径
        :param frame_count: 总帧数（默认 10）
        :param fps: 帧率（默认 8）
        :param position_percent: 截取位置百分比 0-100（默认 50，即视频中间）
        :param fmt: 格式 webp 或 gif
        :return: 输出文件路径，失败返回 None
        """
        if not os.path.isfile(video_path):
            return None

        if not self.ffmpeg_available:
            return None

        # 参数范围限制
        frame_count = max(3, min(30, int(frame_count)))
        fps = max(1, min(20, int(fps)))
        position_percent = max(0, min(90, float(position_percent)))
        fmt = 'gif' if fmt == 'gif' else 'webp'

        # 获取视频时长
        info = self.get_video_info(video_path)
        if not info:
            return None
        duration = info.get('duration', 0)
        if not duration or duration <= 0:
            return None

        # 计算起始时间和持续时长
        start_time = duration * position_percent / 100
        duration_sec = frame_count / fps

        if output_path is None:
            output_path = self._get_dynamic_path(video_path, fmt)

        try:
            os.makedirs(os.path.dirname(output_path), exist_ok=True)

            # GIF 需要调色板处理，WebP 直接输出
            if fmt == 'gif':
                vf = f'fps={fps},scale=320:-1,split[s0][s1];[s0]palettegen[p];[s1][p]paletteuse'
            else:
                vf = f'fps={fps},scale=320:-1'

            cmd = [
                self.ffmpeg,
                '-ss', f'{start_time:.2f}',
                '-t', f'{duration_sec:.2f}',
                '-i', video_path,
                '-vf', vf,
            ]
            if fmt == 'webp':
                cmd.extend(['-loop', '0'])
            cmd.extend(['-y', output_path])

            result = subprocess.run(
                cmd, capture_output=True, text=True,
                timeout=30, encoding='utf-8', errors='replace'
            )
            if result.returncode == 0 and os.path.exists(output_path):
                return output_path
        except Exception:
            pass

        return None

    def get_poster_path(self, video_path):
        """获取海报路径（不生成，只返回路径）"""
        return self._get_poster_path(video_path)

    def poster_exists(self, video_path):
        """检查海报是否已存在"""
        return os.path.exists(self._get_poster_path(video_path))
