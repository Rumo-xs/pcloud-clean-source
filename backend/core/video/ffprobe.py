"""ffprobe 纯函数包装：调用 external/bin/ffprobe.exe 获取视频元信息

零 Flask 依赖，仅使用标准库 + lru_cache 避免重复 probe。
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
from functools import lru_cache

from src.base.paths import BIN_DIR


def _get_ffprobe_path() -> str:
    """定位 ffprobe：优先 BIN_DIR/ffprobe.exe，最后 PATH"""
    is_win = os.name == 'nt'
    exe_name = 'ffprobe.exe' if is_win else 'ffprobe'

    p = os.path.join(BIN_DIR, exe_name)
    if os.path.isfile(p):
        return p

    found = shutil.which('ffprobe')
    return found or ''


@lru_cache(maxsize=256)
def probe_video(video_path: str) -> dict:
    """调用 ffprobe 获取视频完整元信息（streams + format），返回 dict。

    Args:
        video_path: 视频文件绝对路径或相对路径（必须是存在的文件）

    Returns:
        dict 含 streams/format；失败返回 {"error": "..."}
    """
    video_path = os.path.abspath(video_path)
    if not os.path.isfile(video_path):
        raise ValueError(f"视频文件不存在: {video_path}")

    ffprobe = _get_ffprobe_path()
    if not ffprobe:
        return {"error": "ffprobe 可执行文件未找到"}

    try:
        result = subprocess.run(
            [
                ffprobe,
                '-v', 'error',
                '-show_entries', 'stream:format',
                '-of', 'json',
                video_path
            ],
            capture_output=True,
            text=True,
            timeout=30,
            encoding='utf-8',
            errors='replace'
        )
        if result.returncode != 0:
            return {"error": f"ffprobe 返回非零退出码: {result.returncode}, {result.stderr.strip()[:200]}"}
        data = json.loads(result.stdout or '{}')
        return data
    except subprocess.TimeoutExpired:
        return {"error": "ffprobe 执行超时 (30s)"}
    except json.JSONDecodeError as e:
        return {"error": f"ffprobe 输出解析失败: {e}"}
    except Exception as e:
        return {"error": f"ffprobe 执行异常: {e}"}


def get_video_streams(video_path: str) -> list[dict]:
    """从 probe_video 结果中提取视频流列表（空列表代表无视频流）"""
    data = probe_video(video_path)
    if isinstance(data, dict) and "error" in data:
        return []
    streams = data.get('streams', []) if isinstance(data, dict) else []
    return [s for s in streams if s.get('codec_type') == 'video']
