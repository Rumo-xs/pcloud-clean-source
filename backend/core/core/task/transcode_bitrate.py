"""码率与 CRF 计算

从 transcode_manager.py 拆分而来，提供：
- TranscodeBitrateMixin：目标码率计算、源编码探测、动态 CRF 自适应计算（混入 TranscodeManager）
"""
import subprocess
import logging

from .transcode_job import TranscodeJob

_log = logging.getLogger('transcode')


class TranscodeBitrateMixin:
    """码率/CRF 计算方法（混入 TranscodeManager）"""

    def _calculate_bitrate(self, job: TranscodeJob) -> int:
        """计算目标码率（kbps）"""
        if job.bitrate_mode == 'value':
            try:
                return int(float(job.bitrate_value))
            except Exception:
                return 0

        # 百分比模式
        if job.bitrate_mode == 'percent':
            try:
                percent = float(job.bitrate_value) / 100.0
            except Exception:
                return 0

            # 获取视频流码率（仅视频，不含音频）
            ffprobe = self._get_ffprobe_path()
            if not ffprobe:
                return 0
            try:
                result = subprocess.run(
                    [ffprobe, '-v', 'error', '-select_streams', 'v:0',
                     '-show_entries', 'stream=bit_rate',
                     '-of', 'default=noprint_wrappers=1:nokey=1', job.video_path],
                    capture_output=True, text=True, timeout=10,
                    encoding='utf-8', errors='replace'
                )
                br = int(result.stdout.strip() or '0')
                if br > 0:
                    target_br = int((br / 1000) * percent)
                    _log.info(f"源视频码率: {br/1000:.0f}kbps, 目标码率({percent*100:.0f}%): {target_br}kbps")
                    return target_br
                else:
                    # 某些容器格式 stream.bit_rate 可能为空，回退获取 format 码率
                    _log.warning(f"视频流码率为空，尝试获取容器总码率")
                    result2 = subprocess.run(
                        [ffprobe, '-v', 'error', '-show_entries', 'format=bit_rate',
                         '-of', 'default=noprint_wrappers=1:nokey=1', job.video_path],
                        capture_output=True, text=True, timeout=10,
                        encoding='utf-8', errors='replace'
                    )
                    br2 = int(result2.stdout.strip() or '0')
                    if br2 > 0:
                        target_br2 = int((br2 / 1000) * percent)
                        _log.info(f"容器总码率: {br2/1000:.0f}kbps, 目标码率({percent*100:.0f}%): {target_br2}kbps")
                        return target_br2
            except Exception:
                pass

        return 0

    def _get_source_codec(self, video_path: str) -> str:
        """获取源视频的编码格式名称（小写）"""
        ffprobe = self._get_ffprobe_path()
        if not ffprobe:
            return ''
        try:
            result = subprocess.run(
                [ffprobe, '-v', 'error', '-select_streams', 'v:0',
                 '-show_entries', 'stream=codec_name',
                 '-of', 'default=noprint_wrappers=1:nokey=1', video_path],
                capture_output=True, text=True, timeout=10,
                encoding='utf-8', errors='replace'
            )
            return (result.stdout or '').strip().lower()
        except Exception:
            return ''

    def _calculate_auto_crf(self, job: TranscodeJob) -> float:
        """动态CRF：根据源视频码率、分辨率和瘦身档位自动计算CRF值。

        核心思路：源码率越高、压缩空间越大，CRF可以设得越高（压得更狠）；
        源码率低时，CRF设得保守一些，避免画质进一步下降。

        档位影响整体偏移：
          - light:    画质优先，CRF 低 2
          - standard: 平衡
          - extreme:  体积优先，CRF 高 2
        """
        ffprobe = self._get_ffprobe_path()
        if not ffprobe:
            return 28.0

        original_bitrate = 0
        width = 0
        height = 0
        source_codec = ''
        try:
            result = subprocess.run(
                [ffprobe, '-v', 'error', '-select_streams', 'v:0',
                 '-show_entries', 'stream=width,height,bit_rate,codec_name',
                 '-show_entries', 'format=bit_rate',
                 '-of', 'json', job.video_path],
                capture_output=True, text=True, timeout=10,
                encoding='utf-8', errors='replace'
            )
            import json as _json
            data = _json.loads(result.stdout or '{}')
            streams = data.get('streams', [])
            fmt = data.get('format', {})
            if streams:
                s = streams[0]
                width = int(s.get('width') or 0)
                height = int(s.get('height') or 0)
                br = int(s.get('bit_rate') or 0)
                if br > 0:
                    original_bitrate = br
                source_codec = (s.get('codec_name') or '').lower()
            if original_bitrate == 0:
                original_bitrate = int(fmt.get('bit_rate') or 0)
        except Exception:
            pass

        is_target_h264 = ('264' in job.video_codec or 'x264' in job.video_codec)
        is_source_hevc = ('hevc' in source_codec or 'h265' in source_codec or '265' in source_codec)
        is_source_h264 = ('h264' in source_codec or 'avc' in source_codec)

        # 1. 根据每像素码率（bits per pixel per frame）判断视频的"富裕程度"
        #    数值越高，说明原视频码率越充足，可压缩空间越大
        bpp = 0.0
        if width > 0 and height > 0 and original_bitrate > 0:
            fps = 30.0
            try:
                fps_result = subprocess.run(
                    [ffprobe, '-v', 'error', '-select_streams', 'v:0',
                     '-show_entries', 'stream=r_frame_rate',
                     '-of', 'default=noprint_wrappers=1:nokey=1', job.video_path],
                    capture_output=True, text=True, timeout=10,
                    encoding='utf-8', errors='replace'
                )
                fps_str = fps_result.stdout.strip()
                if '/' in fps_str:
                    num, den = fps_str.split('/')
                    if int(den) != 0:
                        fps = float(int(num)) / float(int(den))
            except Exception:
                pass
            bpp = original_bitrate / (width * height * fps)

        # 2. 基础 CRF：根据 BPP 自适应（基准为 H.265/HEVC）
        #    BPP 越高，源码率越充足，可压得越狠（CRF 越高）
        if bpp > 0.15:
            base_crf = 30.0
        elif bpp > 0.10:
            base_crf = 28.0
        elif bpp > 0.07:
            base_crf = 26.5
        elif bpp > 0.04:
            base_crf = 25.0
        elif bpp > 0.02:
            base_crf = 23.0
        elif bpp > 0:
            base_crf = 21.0
        else:
            base_crf = 26.0

        # 3. 编码格式转换调整
        #    H.264 压缩效率比 H.265 低约 30-50%
        #    若目标是 H.264，为了达到瘦身目标，CRF 需要大幅提高（压得更狠）
        #    H.265 CRF 28 ≈ H.264 CRF 22 的画质，但体积 H.264 大很多
        #    要让 H.264 达到类似瘦身效果，CRF 需要 +6~+8
        if is_target_h264:
            base_crf += 6.0
            # 如果源是 HEVC 转 H.264，效率差距更大，需要更激进的压缩
            if is_source_hevc:
                base_crf += 2.0
                _log.warning(f"警告：源视频为HEVC编码，转H.264可能导致体积增大，已自动调整CRF")

        # 4. NVENC CQ 模式校准
        #    NVENC 的 CQ 值与 x264/x265 的 CRF 含义不同
        #    NVENC CQ 范围 0-51，但常用区间偏上（30+ 才开始明显压缩）
        if 'nvenc' in job.video_codec:
            if is_target_h264:
                # H.264 NVENC CQ 值需要比 x264 CRF 更高
                base_crf += 3.0
            else:
                # HEVC NVENC CQ 也需要微调
                base_crf += 1.0

        # 5. 档位偏移
        level = getattr(job, 'slim_level', 'standard')
        if level == 'light':
            base_crf -= 2.0
        elif level == 'extreme':
            base_crf += 3.0

        # 6. 安全范围限制（NVENC CQ 有效范围略宽）
        if 'nvenc' in job.video_codec:
            base_crf = max(20.0, min(45.0, base_crf))
        else:
            base_crf = max(18.0, min(34.0, base_crf))

        _log.info(f"动态CRF计算: 源编码={source_codec or '未知'}, 源码率={original_bitrate/1000000:.2f}Mbps, "
                  f"分辨率={width}x{height}, BPP={bpp:.4f}, "
                  f"目标编码={job.video_codec}, 档位={level}, 最终CRF={base_crf:.1f}")
        return round(base_crf, 1)
