"""流式转码会话管理

从 hls_manager.py 拆分而来，提供：
- StreamingSessionCoreMixin：会话状态、片段索引、位置更新、跳转、片段获取等核心方法
- StreamingSession：流式转码会话类（组合 Core + Transcoder Mixin）
"""
import os
import threading
import time
import logging

from .hls_cache import QUALITY_PROFILES, STREAMING_CONFIG, resolve_profile

logger = logging.getLogger(__name__)
from .hls_transcoder import StreamingTranscoderMixin


class StreamingSessionCoreMixin:
    """StreamingSession 核心会话管理方法（混入 StreamingSession）"""

    def __init__(self, video_path, video_id, hls_manager):
        self.video_path = video_path
        self.video_id = video_id
        self.manager = hls_manager
        self.lock = threading.RLock()

        self.current_position = 0.0
        self.last_access_time = time.time()
        self.is_playing = False
        self.viewers = 0

        self.transcoded_segments = {}
        self.active_transcoders = {}
        self.transcoder_processes = {}
        self.transcode_current_seg = {}
        # 转码占位范围：quality -> [(start_seg, end_seg, task_type), ...]
        # task_type: 'batch' / 'stream' / 'single'
        # get_segment 据此判断是否等待正在进行的转码
        self.transcoding_ranges = {}

        self.duration = 0.0
        self.total_segments = 0
        self.frame_index = None
        self.index_ready = False

        self.seek_restart_threshold = 5
        self.stopping = False

    def _ensure_index(self):
        """确保帧索引可用"""
        if self.frame_index and self.index_ready:
            return True

        index = self.manager.frame_indexer.get_index(self.video_path)
        if index:
            self.frame_index = index
            if not index.get('is_fallback', False):
                self.index_ready = True
            if index.get('duration', 0) > 0:
                self.duration = index['duration']
                self.total_segments = len(index.get('segments', []))
            return True
        return False

    def _get_segment_path(self, quality, segment_num):
        profile = resolve_profile(quality)
        subdir = profile['subfolder']
        return os.path.join(
            self.manager.cache_dir,
            self.video_id,
            subdir,
            f'segment_{segment_num:03d}.ts'
        )

    def _scan_existing_segments(self, quality):
        profile = resolve_profile(quality)
        if not profile:
            return
        subdir = profile['subfolder']
        seg_dir = os.path.join(self.manager.cache_dir, self.video_id, subdir)
        if not os.path.isdir(seg_dir):
            return
        if quality not in self.transcoded_segments:
            self.transcoded_segments[quality] = set()
        for f in os.listdir(seg_dir):
            if f.startswith('segment_') and f.endswith('.ts'):
                try:
                    seg_num = int(f[8:11])
                    fpath = os.path.join(seg_dir, f)
                    if os.path.getsize(fpath) > 0:
                        self.transcoded_segments[quality].add(seg_num)
                except (ValueError, TypeError):
                    logger.warning("扫描已存在片段时解析错误")

    def _add_range(self, quality, start_seg, end_seg, task_type):
        with self.lock:
            self.transcoding_ranges.setdefault(quality, []).append(
                (start_seg, end_seg, task_type)
            )

    def _remove_range(self, quality, start_seg, end_seg, task_type):
        with self.lock:
            ranges = self.transcoding_ranges.get(quality, [])
            self.transcoding_ranges[quality] = [
                (s, e, t) for s, e, t in ranges
                if not (s == start_seg and e == end_seg and t == task_type)
            ]

    def _find_range(self, quality, segment_num):
        with self.lock:
            ranges = self.transcoding_ranges.get(quality, [])
            for (s, e, t) in ranges:
                if s <= segment_num <= e:
                    return t
        return None

    def _wait_for_segment(self, quality, segment_num, timeout=10):
        """轮询等待某个片段被其他转码任务生成"""
        seg_path = self._get_segment_path(quality, segment_num)
        deadline = time.time() + timeout
        while time.time() < deadline:
            if self.stopping:
                return False
            if os.path.exists(seg_path) and os.path.getsize(seg_path) > 0:
                if quality not in self.transcoded_segments:
                    self.transcoded_segments[quality] = set()
                self.transcoded_segments[quality].add(segment_num)
                return True
            # 检查占位是否还在（任务可能已结束）
            task_type = self._find_range(quality, segment_num)
            if task_type is None:
                # 占位已清除，再检查一次文件
                if os.path.exists(seg_path) and os.path.getsize(seg_path) > 0:
                    if quality not in self.transcoded_segments:
                        self.transcoded_segments[quality] = set()
                    self.transcoded_segments[quality].add(segment_num)
                    return True
                return False
            time.sleep(0.3)
        return False

    def _get_segment_info(self, segment_num):
        """获取片段的时间信息"""
        if not self.frame_index:
            self._ensure_index()

        segments = self.frame_index.get('segments', []) if self.frame_index else []
        if 0 <= segment_num < len(segments):
            return segments[segment_num]

        start_time = segment_num * STREAMING_CONFIG['segment_duration']
        duration = STREAMING_CONFIG['segment_duration']
        return {
            'num': segment_num,
            'start': start_time,
            'end': start_time + duration,
            'duration': duration
        }

    def update_position(self, position):
        with self.lock:
            self.current_position = position
            self.last_access_time = time.time()

            seg_info = self._time_to_segment(position)
            current_seg = seg_info['num']
            preload_count = STREAMING_CONFIG['preload_ahead'] // STREAMING_CONFIG['segment_duration']
            preload_until = min(current_seg + preload_count, self.total_segments - 1 if self.total_segments > 0 else current_seg + preload_count)

            for quality in list(self.active_transcoders.keys()):
                self._ensure_segments(quality, current_seg, preload_until)

    def _time_to_segment(self, timestamp):
        """时间转片段号"""
        if not self.frame_index:
            self._ensure_index()

        if self.frame_index and self.frame_index.get('segments'):
            segments = self.frame_index['segments']
            for seg in segments:
                if seg['start'] <= timestamp < seg['end']:
                    return seg
            if timestamp >= segments[-1]['start']:
                return segments[-1]

        seg_num = int(timestamp // STREAMING_CONFIG['segment_duration'])
        return {
            'num': seg_num,
            'start': seg_num * STREAMING_CONFIG['segment_duration'],
            'end': (seg_num + 1) * STREAMING_CONFIG['segment_duration'],
            'duration': STREAMING_CONFIG['segment_duration']
        }

    def _ensure_segments(self, quality, from_seg, to_seg):
        if quality not in self.transcoded_segments:
            self.transcoded_segments[quality] = set()
            self._scan_existing_segments(quality)

        profile = resolve_profile(quality)
        if not profile:
            return

        seg_path = self._get_segment_path(quality, from_seg)
        has_from = from_seg in self.transcoded_segments[quality] or os.path.exists(seg_path)

        if not has_from:
            current_seg = self.transcode_current_seg.get(quality, 0)
            if quality not in self.active_transcoders or \
               abs(from_seg - current_seg) > self.seek_restart_threshold:
                self._restart_transcoder(quality, from_seg)

        if quality not in self.active_transcoders:
            self._start_transcoder(quality, from_seg)

    def get_segment(self, quality, segment_num):
        if quality not in self.transcoded_segments:
            self.transcoded_segments[quality] = set()
            self._scan_existing_segments(quality)

        seg_path = self._get_segment_path(quality, segment_num)

        # 1. 文件已就绪
        if os.path.exists(seg_path) and os.path.getsize(seg_path) > 0:
            self.transcoded_segments[quality].add(segment_num)
            return seg_path

        if self.stopping:
            return None

        # 2. 检查是否有正在进行的转码覆盖该片段
        task_type = self._find_range(quality, segment_num)
        if task_type is not None:
            wait_timeout = 15 if task_type in ('batch', 'stream') else 8
            if self._wait_for_segment(quality, segment_num, wait_timeout):
                return seg_path

        # 3. 加锁占位，避免并发单片段转码
        with self.lock:
            # 再次检查文件（等待期间可能已被生成）
            if os.path.exists(seg_path) and os.path.getsize(seg_path) > 0:
                self.transcoded_segments[quality].add(segment_num)
                return seg_path
            # 再次检查占位
            existing = self._find_range(quality, segment_num)
            if existing is not None:
                wait_timeout = 15 if existing in ('batch', 'stream') else 8
            else:
                self.transcoding_ranges.setdefault(quality, []).append(
                    (segment_num, segment_num, 'single')
                )

        if existing is not None:
            if self._wait_for_segment(quality, segment_num, wait_timeout):
                return seg_path
            return None

        # 4. 自己起单片段转码
        try:
            success = self._transcode_single_segment(quality, segment_num)
        finally:
            self._remove_range(quality, segment_num, segment_num, 'single')

        if success and os.path.exists(seg_path) and os.path.getsize(seg_path) > 0:
            return seg_path
        return None

    def seek_to(self, segment_num, quality=None):
        """
        两阶段跳转——核心优化：
        阶段1（极速）: 在目标位置启动 go2rtc + FFmpeg 极速单片段转码
        阶段2（后台）: 正常持续转码
        确保跳转后 2-5 秒内就能出画面。
        """
        target_quality = quality or '标清'

        current_seg = self.transcode_current_seg.get(target_quality, 0)
        if abs(segment_num - current_seg) <= self.seek_restart_threshold and \
           target_quality in self.transcoder_processes:
            # 跳转距离短，无需重启
            return True

        # 立即杀死旧转码
        self._restart_transcoder(target_quality, segment_num)

        start_seg = max(0, segment_num - 1)
        end_seg = segment_num + 15

        # 阶段1：极速单片段转码（在单独线程中尽快产出目标片段）
        def burst_worker():
            try:
                # 先批量转目标附近片段（极速参数）
                from src.control.monitor.resource_controller import resource_ctrl
                profile = resolve_profile(target_quality)
                if profile:
                    output_dir = os.path.normpath(os.path.join(
                        self.manager.cache_dir, self.video_id, profile['subfolder']))
                    os.makedirs(output_dir, exist_ok=True)

                    seg_path = os.path.normpath(self._get_segment_path(target_quality, segment_num))
                    if not (os.path.exists(seg_path) and os.path.getsize(seg_path) > 0):
                        self.manager.log(f"跳转: 极速转码目标片段 seg={segment_num}")
                        self._transcode_single_segment(target_quality, segment_num, ultra_fast=True)

                    # 再转前后各2个片段（快速覆盖）
                    for offset in [1, -1, 2, -2]:
                        ns = segment_num + offset
                        if ns >= 0:
                            p = os.path.normpath(self._get_segment_path(target_quality, ns))
                            if not (os.path.exists(p) and os.path.getsize(p) > 0):
                                self._transcode_single_segment(target_quality, ns, ultra_fast=True)
            except Exception as e:
                self.manager.log(f"跳转极速转码异常: {e}")

            # 阶段2：后台批量转码（正常参数）
            try:
                self._batch_transcode(target_quality, start_seg, end_seg)
            except Exception as e:
                self.manager.log(f"跳转批量转码异常 [{target_quality}]: {e}")

            # 批量完成后启动持续转码
            if target_quality not in self.active_transcoders and not self.stopping:
                self._start_transcoder(target_quality, end_seg + 1)

        threading.Thread(target=burst_worker, daemon=True,
                         name=f'SeekBurst-{target_quality}-{segment_num}').start()

        return True

    def get_status(self):
        with self.lock:
            return {
                'video_id': self.video_id,
                'current_position': self.current_position,
                'duration': self.duration,
                'is_playing': self.is_playing,
                'viewers': self.viewers,
                'last_access': self.last_access_time,
                'transcoded': {q: list(segs) for q, segs in self.transcoded_segments.items()},
                'total_segments': self.total_segments,
                'index_ready': self.index_ready
            }

    def stop(self):
        self.stopping = True
        with self.lock:
            for quality, process in self.transcoder_processes.items():
                try:
                    process.terminate()
                except Exception:
                    logger.warning("终止转码进程失败")
            # 清除所有占位，让等待中的轮询立即退出
            self.transcoding_ranges.clear()


class StreamingSession(StreamingSessionCoreMixin, StreamingTranscoderMixin):
    """流式转码会话 - 按需转码，单画质优先

    组合 Mixin：
    - StreamingSessionCoreMixin：会话状态、片段索引、位置更新、跳转、片段获取
    - StreamingTranscoderMixin：转码执行（持续转码、单片段、批量、重启）
    """
    pass
