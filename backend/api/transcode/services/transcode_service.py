"""转码工具服务：视频探测 + 路径解析 + 刮削数据查询。

FR-8 合规：services 层 0 Flask 导入，不使用 current_app/request/session。
subprocess 调用（ffprobe）下沉到此层；routes 层通过本模块获取探测结果。
"""
import os
import json
import subprocess

from src.core.file.file_manager import FileManager

# ===== 常量 =====
VIDEO_EXTS = tuple(ext.lower() for ext in [
    '.mp4', '.mkv', '.avi', '.mov', '.flv', '.wmv', '.webm', '.m4v',
    '.ts', '.mpeg', '.mpg', '.3gp', '.f4v', '.m2ts', '.mts',
])


def parse_bitrate_kbps(bitrate_str):
    """将码率字符串解析为 kbps 数值，用于排序。"""
    if not bitrate_str or not isinstance(bitrate_str, str):
        return 0
    bitrate_str = bitrate_str.strip().lower()
    try:
        if 'mbps' in bitrate_str:
            return float(bitrate_str.replace('mbps', '').strip()) * 1000
        elif 'kbps' in bitrate_str:
            return float(bitrate_str.replace('kbps', '').strip())
        elif 'bps' in bitrate_str:
            return float(bitrate_str.replace('bps', '').strip()) / 1000
        else:
            return float(bitrate_str)
    except Exception:
        return 0


def resolve_paths(user_info, paths):
    """将相对路径列表解析为绝对路径列表（仅保留存在的文件）。"""
    result = []
    for p in paths:
        try:
            real = FileManager.resolve_path(user_info, p)
            if real and os.path.isfile(real):
                result.append(real)
        except Exception:
            pass
    return result


def strip_path_prefix(vid_id):
    """去掉视频ID的 @<idx>/ 前缀，返回纯相对路径。"""
    if vid_id and vid_id.startswith('@'):
        parts = vid_id.split('/', 1)
        if len(parts) == 2:
            return parts[1]
    return vid_id


def get_scraped_by_id(scraped_videos, vid_id):
    """根据视频ID查找刮削数据，兼容带@<idx>/前缀和不带前缀的ID。"""
    if vid_id in scraped_videos:
        return scraped_videos[vid_id]
    clean = strip_path_prefix(vid_id)
    if clean != vid_id and clean in scraped_videos:
        return scraped_videos[clean]
    return None


def gpu_status():
    """实时 GPU 快照（利用率 / 显存），subprocess 采样下沉在 services 层。"""
    try:
        from backend.core.core.task.transcode_gpu_guard import gpu_status_snapshot
        return gpu_status_snapshot()
    except Exception:
        return {'available': False, 'util': 0, 'mem_used': 0, 'mem_total': 0, 'mem_limit': 0}


def probe_video_media_info(real_path, ffprobe_path):
    """调用 ffprobe 探测视频真实容器格式与视频编码（subprocess 已下沉 services 层）。

    返回 dict: {'format': str, 'codec': str}，探测失败返回 None。
    """
    try:
        result = subprocess.run(
            [ffprobe_path, '-v', 'error',
             '-select_streams', 'v:0',
             '-show_entries', 'stream=codec_name',
             '-show_entries', 'format=format_name',
             '-of', 'json', real_path],
            capture_output=True, text=True, timeout=15,
            encoding='utf-8', errors='replace'
        )
        probe = json.loads(result.stdout or '{}')
    except Exception:
        return None

    fmt = (probe.get('format') or {}).get('format_name', '')
    streams = probe.get('streams') or []
    codec = streams[0].get('codec_name', '') if streams else ''
    return {'format': fmt, 'codec': codec}


def probe_video_bitrate(real_path, ffprobe_path):
    """调用 ffprobe 探测视频码率和时长（subprocess 已下沉 services 层）。

    返回 dict: {
        'duration_seconds': float,
        'video_bitrate_bps': int,
        'format_bitrate_bps': int,
        'source_size_bytes': int,
    } 或 None（探测失败）。
    """
    try:
        result = subprocess.run(
            [ffprobe_path, '-v', 'error',
             '-select_streams', 'v:0',
             '-show_entries', 'stream=bit_rate',
             '-show_entries', 'format=duration,bit_rate',
             '-of', 'json', real_path],
            capture_output=True, text=True, timeout=15,
            encoding='utf-8', errors='replace'
        )
        probe = json.loads(result.stdout or '{}')
    except Exception:
        return None

    streams = probe.get('streams', [])
    fmt = probe.get('format', {})

    duration_seconds = 0.0
    try:
        duration_seconds = float(fmt.get('duration', 0))
    except Exception:
        pass

    video_bitrate_bps = 0
    if streams:
        br = streams[0].get('bit_rate') or fmt.get('bit_rate')
        if br:
            video_bitrate_bps = int(br)
    else:
        br = fmt.get('bit_rate')
        if br:
            video_bitrate_bps = int(br)

    format_bitrate_bps = 0
    try:
        format_bitrate_bps = int(fmt.get('bit_rate', 0))
    except Exception:
        pass

    source_size_bytes = 0
    try:
        source_size_bytes = os.path.getsize(real_path)
    except Exception:
        pass

    return {
        'duration_seconds': duration_seconds,
        'video_bitrate_bps': video_bitrate_bps,
        'format_bitrate_bps': format_bitrate_bps,
        'source_size_bytes': source_size_bytes,
    }


__all__ = [
    'VIDEO_EXTS',
    'parse_bitrate_kbps', 'resolve_paths',
    'strip_path_prefix', 'get_scraped_by_id', 'probe_video_bitrate',
    'probe_video_media_info', 'gpu_status',
]
