import os
import subprocess
import json
import threading
import hashlib
import bisect
import logging
from src.core.media.duration_detector import DurationDetector

logger = logging.getLogger(__name__)
from src.base.paths import BIN_DIR


class FrameIndexer:
    """视频关键帧索引生成器"""

    def __init__(self, ffprobe_path=None, cache_dir=None, log_callback=None):
        self.log = log_callback or (lambda m: logger.info("[FrameIndex] %s", m))

        if ffprobe_path is None:
            ffprobe_path = os.path.join(BIN_DIR, 'ffprobe.exe')
        self.ffprobe = ffprobe_path
        self.available = os.path.isfile(self.ffprobe)

        self.cache_dir = cache_dir or 'huanchun/video_index'
        os.makedirs(self.cache_dir, exist_ok=True)

        self.duration_detector = DurationDetector(
            ffprobe_path=ffprobe_path,
            cache_dir=cache_dir,
            log_callback=log_callback
        )

        self._building = {}
        self._build_lock = threading.Lock()

    def _get_cache_key(self, video_path):
        stat = os.stat(video_path)
        key_str = f"{video_path}_{stat.st_size}_{stat.st_mtime}"
        return hashlib.md5(key_str.encode('utf-8')).hexdigest()

    def _get_index_path(self, video_path):
        key = self._get_cache_key(video_path)
        return os.path.join(self.cache_dir, f"{key}_keyframes.json")

    def get_index(self, video_path, force_rebuild=False):
        """获取关键帧索引，不存在则异步构建，返回简化版索引"""
        index_path = self._get_index_path(video_path)

        if not force_rebuild and os.path.exists(index_path):
            try:
                with open(index_path, 'r', encoding='utf-8') as f:
                    index_data = json.load(f)
                return index_data
            except (json.JSONDecodeError, OSError):
                logger.warning("读取关键帧索引缓存失败")

        meta = self.duration_detector.get_metadata(video_path)
        duration = meta.get('duration', 0) if meta else 0
        fps = meta.get('fps', 25) if meta else 25

        key = self._get_cache_key(video_path)
        with self._build_lock:
            if key not in self._building:
                self._building[key] = True
                threading.Thread(
                    target=self._build_index_async,
                    args=(video_path, index_path, meta),
                    daemon=True
                ).start()

        return self._build_fallback_index(duration, fps, video_path)

    def _build_fallback_index(self, duration, fps, video_path):
        """构建简化索引（等间隔假设关键帧）"""
        keyframe_interval = max(int(fps * 10), 1) if fps > 0 else 250
        keyframes = []
        t = 0.0
        while t < duration:
            keyframes.append(round(t, 3))
            t += keyframe_interval / fps if fps > 0 else 10

        segments = self._build_segments_from_keyframes(keyframes, duration)

        return {
            'video_path': video_path,
            'duration': duration,
            'fps': fps,
            'keyframes': keyframes,
            'segments': segments,
            'is_fallback': True
        }

    def _build_index_async(self, video_path, index_path, meta):
        """异步构建完整关键帧索引"""
        try:
            self.log(f"开始构建关键帧索引: {os.path.basename(video_path)}")

            keyframes = self._extract_keyframes(video_path)

            if not keyframes or len(keyframes) < 2:
                duration = meta.get('duration', 0) if meta else 0
                fps = meta.get('fps', 25) if meta else 25
                fallback = self._build_fallback_index(duration, fps, video_path)
                keyframes = fallback['keyframes']

            duration = meta.get('duration', 0) if meta else 0
            if not duration and keyframes:
                duration = keyframes[-1]

            segments = self._build_segments_from_keyframes(keyframes, duration)

            index_data = {
                'video_path': video_path,
                'duration': duration,
                'fps': meta.get('fps', 0) if meta else 0,
                'width': meta.get('width', 0) if meta else 0,
                'height': meta.get('height', 0) if meta else 0,
                'keyframes': keyframes,
                'segments': segments,
                'keyframe_count': len(keyframes),
                'segment_count': len(segments),
                'is_fallback': False
            }

            with open(index_path, 'w', encoding='utf-8') as f:
                json.dump(index_data, f, ensure_ascii=False)

            self.log(f"关键帧索引构建完成: {os.path.basename(video_path)}, "
                     f"关键帧: {len(keyframes)}, 片段: {len(segments)}")
        except Exception as e:
            self.log(f"索引构建失败: {e}")
            import traceback
            self.log(traceback.format_exc())
        finally:
            key = self._get_cache_key(video_path)
            with self._build_lock:
                self._building.pop(key, None)

    def _extract_keyframes(self, video_path):
        """使用ffprobe提取所有I帧时间戳"""
        if not self.available:
            return []

        try:
            cmd = [
                self.ffprobe, '-v', 'error',
                '-select_streams', 'v:0',
                '-show_entries', 'frame=pkt_pts_time,pict_type',
                '-of', 'csv=p=0',
                video_path
            ]
            result = subprocess.run(
                cmd, capture_output=True, text=True,
                timeout=300, encoding='utf-8', errors='replace'
            )

            keyframes = []
            for line in result.stdout.strip().split('\n'):
                if not line:
                    continue
                parts = line.split(',')
                if len(parts) >= 2 and parts[1].strip() == 'I':
                    try:
                        t = float(parts[0].strip())
                        if t >= 0:
                            keyframes.append(round(t, 3))
                    except (ValueError, TypeError):
                        pass

            return keyframes
        except subprocess.TimeoutExpired:
            self.log("关键帧提取超时")
            return []
        except Exception as e:
            self.log(f"关键帧提取失败: {e}")
            return []

    def _build_segments_from_keyframes(self, keyframes, duration):
        """基于关键帧构建片段列表，每个片段约10秒"""
        if not keyframes:
            return []

        target_duration = 10.0
        segments = []
        seg_num = 0
        i = 0

        while i < len(keyframes):
            start_time = keyframes[i]
            target_end = start_time + target_duration

            j = i
            while j < len(keyframes) and keyframes[j] < target_end:
                j += 1

            if j >= len(keyframes):
                end_time = duration if duration > 0 else start_time + target_duration
            else:
                end_time = keyframes[j]

            actual_duration = end_time - start_time
            if actual_duration < 1.0 and j < len(keyframes) - 1:
                j += 1
                end_time = keyframes[j] if j < len(keyframes) else duration
                actual_duration = end_time - start_time

            segments.append({
                'num': seg_num,
                'start': round(start_time, 3),
                'end': round(end_time, 3),
                'duration': round(actual_duration, 3)
            })

            seg_num += 1
            i = j if j > i else i + 1

            if duration > 0 and start_time >= duration:
                break

        return segments

    def find_nearest_keyframe(self, keyframes, timestamp, direction='backward'):
        """找到最近的关键帧时间戳

        direction: 'backward'=前一个, 'forward'=后一个, 'nearest'=最近
        """
        if not keyframes:
            return timestamp

        idx = bisect.bisect_left(keyframes, timestamp)

        if direction == 'backward':
            if idx > 0:
                return keyframes[idx - 1]
            return keyframes[0] if keyframes else timestamp
        elif direction == 'forward':
            if idx < len(keyframes):
                return keyframes[idx]
            return keyframes[-1] if keyframes else timestamp
        else:
            if idx == 0:
                return keyframes[0]
            if idx >= len(keyframes):
                return keyframes[-1]
            prev = keyframes[idx - 1]
            curr = keyframes[idx]
            return prev if (timestamp - prev) < (curr - timestamp) else curr

    def get_segment_for_time(self, index_data, timestamp):
        """获取指定时间所在的片段信息"""
        segments = index_data.get('segments', [])
        if not segments:
            return None

        for seg in segments:
            if seg['start'] <= timestamp < seg['end']:
                return seg

        if timestamp >= segments[-1]['start']:
            return segments[-1]

        return segments[0] if segments else None

    def get_segments_range(self, index_data, start_time, end_time):
        """获取时间范围内的所有片段"""
        segments = index_data.get('segments', [])
        if not segments:
            return []

        result = []
        for seg in segments:
            if seg['end'] > start_time and seg['start'] < end_time:
                result.append(seg)

        return result
