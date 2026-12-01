"""HLS 播放路由决策服务：视频编码检测（ffprobe）。

FR-8 合规：services 层禁 from flask import request/jsonify/session。
本模块可使用 subprocess（services 层允许）。
"""
import os
import json
import subprocess
from src.base.paths import BIN_DIR


def _detect_video_codec(file_path):
    """使用 ffprobe 探测视频编码格式"""
    info = _detect_video_info(file_path)
    return info.get('codec') if info else None


def _detect_video_info(file_path):
    """ffprobe 探测视频流关键信息：{codec, pix_fmt, width, height}；失败返回 None

    播放决策用：pix_fmt 判 10-bit（hevc 10bit 需要 Main10 硬解能力），
    width/height 供分辨率档位决策。
    """
    try:
        ffprobe = os.path.join(BIN_DIR, 'ffprobe.exe' if os.name == 'nt' else 'ffprobe')
        if not os.path.isfile(ffprobe):
            ffprobe = 'ffprobe'
        cmd = [ffprobe, '-v', 'quiet', '-print_format', 'json', '-show_streams', '-select_streams', 'v:0', file_path]
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=10)
        if result.returncode != 0:
            return None
        info = json.loads(result.stdout)
        for stream in info.get('streams', []):
            if stream.get('codec_type') == 'video':
                return {
                    'codec': stream.get('codec_name'),
                    'pix_fmt': stream.get('pix_fmt') or '',
                    'width': int(stream.get('width') or 0),
                    'height': int(stream.get('height') or 0),
                }
    except Exception:
        pass
    return None
