"""视频元数据服务：ffprobe 读取 + 缓存 + 演员分割 + 标题清理 + 元数据文件管理。

FR-8 合规：services 层禁 from flask import request/jsonify/session。
本模块仅使用 os/json/subprocess/hashlib（无 Flask 请求对象）。
"""
import os
import re
import json
import time
import hashlib
import subprocess
import threading
from src.base.paths import BIN_DIR, JOIN_DIR


# ===== 演员分割 =====
def _split_actors(actors_value):
    """将 actors 字段拆分为演员列表，支持字符串（逗号/顿号分隔）和数组"""
    if not actors_value:
        return []
    if isinstance(actors_value, list):
        return [str(a).strip() for a in actors_value if str(a).strip()]
    raw = str(actors_value).replace('、', ',')
    return [a.strip() for a in raw.split(',') if a.strip()]


# ===== 视频元数据缓存 =====
_metadata_cache = {}
_metadata_lock = threading.Lock()
METADATA_CACHE_TTL = 3600


def get_video_metadata(video_path):
    """读取视频元数据（帧率/分辨率/编码/码率/时长），带缓存。"""
    try:
        file_mtime = os.path.getmtime(video_path)
        file_size = os.path.getsize(video_path)
        cache_key = (video_path, file_mtime, file_size)

        with _metadata_lock:
            cached = _metadata_cache.get(cache_key)
            if cached and (time.time() - cached['timestamp']) < METADATA_CACHE_TTL:
                return cached['data']
    except OSError:
        pass

    ffprobe = os.path.join(BIN_DIR, 'ffprobe.exe' if os.name == 'nt' else 'ffprobe')
    if not os.path.isfile(ffprobe):
        ffprobe = 'ffprobe'
    try:
        cmd = [ffprobe, '-v', 'error',
               '-show_format',
               '-show_streams',
               '-of', 'json', video_path]
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=30, encoding='utf-8', errors='replace')
        data = json.loads(result.stdout)
        if 'streams' in data and len(data['streams']) > 0:
            video_stream = None
            audio_stream = None
            for s in data['streams']:
                if s.get('codec_type') == 'video' and video_stream is None:
                    video_stream = s
                if s.get('codec_type') == 'audio' and audio_stream is None:
                    audio_stream = s

            if video_stream:
                fps_str = video_stream.get('r_frame_rate', '0/1')
                if '/' in fps_str:
                    num, den = fps_str.split('/')
                    fps = int(num) / int(den) if int(den) != 0 else 0
                else:
                    fps = float(fps_str)

                duration = 0.0
                format_info = data.get('format', {})
                try:
                    d = float(format_info.get('duration', 0))
                    if d > 0:
                        duration = d
                except Exception:
                    pass
                if duration <= 0:
                    try:
                        d = float(video_stream.get('duration', 0))
                        if d > 0:
                            duration = d
                    except Exception:
                        pass

                result_meta = {
                    'fps': round(fps, 2),
                    'width': video_stream.get('width', 0),
                    'height': video_stream.get('height', 0),
                    'codec': video_stream.get('codec_name', 'unknown'),
                    'bitrate': int(format_info.get('bit_rate', 0)) if format_info else int(video_stream.get('bit_rate', 0)),
                    'duration': duration,
                    'format': format_info.get('format_name', '') if format_info else ''
                }

                try:
                    with _metadata_lock:
                        if len(_metadata_cache) > 2000:
                            oldest_key = min(_metadata_cache, key=lambda k: _metadata_cache[k]['timestamp'])
                            del _metadata_cache[oldest_key]
                        _metadata_cache[cache_key] = {
                            'data': result_meta,
                            'timestamp': time.time()
                        }
                except Exception:
                    pass

                return result_meta
    except Exception:
        pass
    return None


# ===== 视频元数据编辑器文件管理 =====
def _get_video_metadata_dir():
    return os.path.join(JOIN_DIR, 'metadata')


def _generate_video_id(path):
    return hashlib.md5(path.encode('utf-8')).hexdigest()


def _get_video_metadata_path(video_path):
    video_id = _generate_video_id(video_path)
    return os.path.join(_get_video_metadata_dir(), f'{video_id}.json')


def _normalize_metadata(data):
    now = int(time.time())
    return {
        'path': data.get('path', ''),
        'title': data.get('title', ''),
        'description': data.get('description', ''),
        'year': data.get('year') or 0,
        'director': data.get('director', ''),
        'actors': data.get('actors', []),
        'tags': data.get('tags', []),
        'rating': data.get('rating') or 0,
        'created_at': data.get('created_at', now),
        'updated_at': data.get('updated_at', now)
    }


def _load_video_metadata(video_path):
    path = _get_video_metadata_path(video_path)
    if os.path.exists(path):
        try:
            with open(path, 'r', encoding='utf-8') as f:
                data = json.load(f)
            return _normalize_metadata(data)
        except Exception:
            pass
    return None


def _save_video_metadata(video_path, data):
    try:
        os.makedirs(_get_video_metadata_dir(), exist_ok=True)
        path = _get_video_metadata_path(video_path)
        now = int(time.time())
        if data.get('created_at') is None:
            data['created_at'] = now
        data['updated_at'] = now
        data = _normalize_metadata(data)
        with open(path, 'w', encoding='utf-8') as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        return True
    except Exception:
        return False


def _delete_video_metadata(video_path):
    try:
        path = _get_video_metadata_path(video_path)
        if os.path.exists(path):
            os.remove(path)
        return True
    except Exception:
        return False


# ===== 标题清理（用于字幕搜索） =====
def _clean_video_title(filename):
    name = os.path.splitext(filename)[0]
    name = re.sub(r'\.(mp4|mkv|avi|mov|flv|wmv|webm|m4v|ts)$', '', name, flags=re.IGNORECASE)
    name = re.sub(r'\b(1080p|720p|4k|2160p|hd|fullhd|bluray|bdrip|webrip|webdl|x264|x265|h264|h265|hevc|avc|dvdrip)\b', '', name, flags=re.IGNORECASE)
    name = re.sub(r'\b(\d{4})\b', '', name)
    name = re.sub(r'\.(264|265|ac3|dts|hd|sd|hq|bd|web|dl|rip)', '', name, flags=re.IGNORECASE)
    name = re.sub(r'[\._-]+', ' ', name)
    name = re.sub(r'\s+', ' ', name).strip()
    return name
