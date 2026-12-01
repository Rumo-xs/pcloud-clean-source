"""音频处理器：转码与声道分离。

单一职责：仅做 ffmpeg/ffprobe 调用与音频流处理，不做识别、不做 mtxt 格式打包。
长音频转码由调用方放入任务队列，本模块同步阻塞执行单次转码。
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess

from src.base.paths import BIN_DIR


def _ffmpeg_path() -> str:
    """定位 ffmpeg：优先 BIN_DIR，回退 PATH。"""
    exe = 'ffmpeg.exe' if os.name == 'nt' else 'ffmpeg'
    p = os.path.join(BIN_DIR, exe)
    if os.path.isfile(p):
        return p
    return shutil.which('ffmpeg') or ''


def _ffprobe_path() -> str:
    """定位 ffprobe：优先 BIN_DIR，回退 PATH。"""
    exe = 'ffprobe.exe' if os.name == 'nt' else 'ffprobe'
    p = os.path.join(BIN_DIR, exe)
    if os.path.isfile(p):
        return p
    return shutil.which('ffprobe') or ''


def _run(cmd: list[str], timeout: int | None = None) -> subprocess.CompletedProcess:
    """执行外部命令，失败时抛出带 stderr 的错误。"""
    try:
        return subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding='utf-8',
            errors='replace',
            check=True,
            timeout=timeout,
        )
    except subprocess.CalledProcessError as e:
        raise RuntimeError(
            f'ffmpeg/ffprobe 执行失败 (code={e.returncode}): {(e.stderr or "").strip()[:500]}'
        ) from e


def probe_audio(audio_path: str) -> dict:
    """用 ffprobe 获取音频信息。

    返回 {duration_ms, channels, sample_rate, codec, bit_rate}。
    用 external/bin/ffprobe.exe。
    """
    audio_path = os.path.abspath(audio_path)
    if not os.path.isfile(audio_path):
        raise FileNotFoundError(f'音频文件不存在: {audio_path}')

    ffprobe = _ffprobe_path()
    if not ffprobe:
        raise RuntimeError('ffprobe 未找到')

    result = _run([
        ffprobe,
        '-v', 'error',
        '-show_format', '-show_streams',
        '-of', 'json',
        audio_path,
    ], timeout=30)

    data = json.loads(result.stdout or '{}')
    streams = data.get('streams', [])
    audio_stream = next((s for s in streams if s.get('codec_type') == 'audio'), None)
    if audio_stream is None:
        raise ValueError(f'未找到音频流: {audio_path}')

    fmt = data.get('format', {})
    # duration 优先取流级，回退 format 级
    duration_sec = float(audio_stream.get('duration') or fmt.get('duration') or 0)
    bit_rate = int(audio_stream.get('bit_rate') or fmt.get('bit_rate') or 0)

    return {
        'duration_ms': int(round(duration_sec * 1000)),
        'channels': int(audio_stream.get('channels') or 1),
        'sample_rate': int(audio_stream.get('sample_rate') or 0),
        'codec': audio_stream.get('codec_name') or '',
        'bit_rate': bit_rate,
    }


def transcode_to_m4a(
    input_path: str,
    output_path: str,
    channels: int | None = None,
    sample_rate: int = 16000,
    bitrate: str = '64k',
) -> str:
    """转码为 m4a（AAC）。channels=None 保留原声道数。

    返回 output_path。
    """
    input_path = os.path.abspath(input_path)
    output_path = os.path.abspath(output_path)
    if not os.path.isfile(input_path):
        raise FileNotFoundError(f'输入文件不存在: {input_path}')

    ffmpeg = _ffmpeg_path()
    if not ffmpeg:
        raise RuntimeError('ffmpeg 未找到')

    out_dir = os.path.dirname(output_path)
    if out_dir:
        os.makedirs(out_dir, exist_ok=True)

    # CPU AAC 编码器（NVENC 不适用于音频）
    cmd = [ffmpeg, '-y', '-hide_banner', '-i', input_path]
    if channels is not None:
        cmd.extend(['-ac', str(channels)])
    cmd.extend(['-ar', str(sample_rate), '-c:a', 'aac', '-b:a', bitrate])
    cmd.append(output_path)

    _run(cmd)
    return output_path


def split_channels(input_path: str, output_dir: str, prefix: str = 'ch') -> list[str]:
    """分离多声道音频为多个单声道文件。

    如 2 声道 → ch0.m4a, ch1.m4a。
    返回各声道文件路径列表。
    """
    input_path = os.path.abspath(input_path)
    if not os.path.isfile(input_path):
        raise FileNotFoundError(f'输入文件不存在: {input_path}')

    info = probe_audio(input_path)
    channels = info['channels']
    if channels < 1:
        raise ValueError(f'无效声道数: {channels}')

    ffmpeg = _ffmpeg_path()
    if not ffmpeg:
        raise RuntimeError('ffmpeg 未找到')

    os.makedirs(output_dir, exist_ok=True)

    # 单声道直接转码一份即可
    if channels == 1:
        out = os.path.join(output_dir, f'{prefix}0.m4a')
        _run([
            ffmpeg, '-y', '-hide_banner', '-i', input_path,
            '-ac', '1', '-c:a', 'aac', '-b:a', '64k',
            out,
        ])
        return [out]

    # 多声道：每个声道用 pan 滤镜提取为单声道
    # pan=mono|c0=cN 表示输出布局为 mono，c0 取源第 N 个声道
    results: list[str] = []
    for idx in range(channels):
        out = os.path.join(output_dir, f'{prefix}{idx}.m4a')
        _run([
            ffmpeg, '-y', '-hide_banner', '-i', input_path,
            '-filter:a', f'pan=mono|c0=c{idx}',
            '-c:a', 'aac', '-b:a', '64k',
            out,
        ])
        results.append(out)

    return results


def extract_segment(
    input_path: str,
    output_path: str,
    start_ms: int,
    end_ms: int,
) -> str:
    """裁剪音频片段（用于片段收藏导出）。返回 output_path。"""
    input_path = os.path.abspath(input_path)
    output_path = os.path.abspath(output_path)
    if not os.path.isfile(input_path):
        raise FileNotFoundError(f'输入文件不存在: {input_path}')
    if end_ms <= start_ms:
        raise ValueError(f'结束时间必须大于起始时间: start={start_ms} end={end_ms}')

    ffmpeg = _ffmpeg_path()
    if not ffmpeg:
        raise RuntimeError('ffmpeg 未找到')

    out_dir = os.path.dirname(output_path)
    if out_dir:
        os.makedirs(out_dir, exist_ok=True)

    # -ss 在 -i 前为快速 seek，-t 指定持续时长；重编码保证起止点精确
    start_sec = start_ms / 1000.0
    duration_sec = (end_ms - start_ms) / 1000.0

    _run([
        ffmpeg, '-y', '-hide_banner',
        '-ss', f'{start_sec:.3f}',
        '-i', input_path,
        '-t', f'{duration_sec:.3f}',
        '-c:a', 'aac', '-b:a', '64k',
        output_path,
    ])
    return output_path
