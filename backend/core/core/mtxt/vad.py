"""VAD（静音检测）音频切分。

单一职责：仅做基于能量的静音检测与切分，不做识别、不做 IO。
算法：分帧 -> 每帧 RMS 能量 -> dB 阈值判定 -> 连续静音段作为切分点。
长音频分帧与能量计算全部用 tensor 向量化运算，避免 Python 逐帧循环。

依赖：torchaudio、torch（项目已安装）。torchaudio.load 失败时回退用
external/bin/ffmpeg.exe 解码到临时 wav 再加载（services 层允许 subprocess）。
"""
from __future__ import annotations

import os
import subprocess
import tempfile
from dataclasses import dataclass

import torch
import torchaudio

from src.base.paths import BIN_DIR

# 统一工作采样率：16kHz 单声道，足以覆盖语音频带且控制内存
TARGET_SAMPLE_RATE = 16000
# 分帧长度 30ms：兼顾静音定位精度与计算量
FRAME_MS = 30


@dataclass
class Segment:
    """音频片段：起始毫秒、结束毫秒、时长毫秒。"""
    start_ms: int
    end_ms: int

    @property
    def duration_ms(self) -> int:
        return self.end_ms - self.start_ms


def get_audio_duration_ms(audio_path: str) -> int:
    """获取音频总时长（毫秒）。

    优先 torchaudio.info（纯 Python，无外部进程）；失败回退 ffprobe。
    两路均失败返回 0，调用方据此判断不可处理。
    """
    try:
        info = torchaudio.info(audio_path)
        if info.sample_rate > 0 and info.num_frames > 0:
            return int(round(info.num_frames / info.sample_rate * 1000))
    except Exception:
        pass

    ffprobe = os.path.join(BIN_DIR, 'ffprobe.exe')
    if not os.path.isfile(ffprobe):
        return 0
    try:
        result = subprocess.run(
            [ffprobe, '-v', 'quiet',
             '-show_entries', 'format=duration',
             '-of', 'default=noprint_wrappers=1:nokey=1', audio_path],
            capture_output=True, text=True, timeout=30,
            encoding='utf-8', errors='replace',
        )
        if result.returncode == 0:
            seconds = float(result.stdout.strip())
            if seconds > 0:
                return int(round(seconds * 1000))
    except Exception:
        pass
    return 0


def _decode_to_wav(audio_path: str) -> str:
    """用 ffmpeg 将任意音频解码为 16kHz 单声道 wav 临时文件，返回路径。

    torchaudio.load 无法直接处理某些容器/编码时回退到此路径。
    """
    ffmpeg = os.path.join(BIN_DIR, 'ffmpeg.exe')
    fd, wav_path = tempfile.mkstemp(suffix='.wav', prefix='vad_')
    os.close(fd)
    subprocess.run(
        [ffmpeg, '-y', '-i', audio_path,
         '-ac', '1', '-ar', str(TARGET_SAMPLE_RATE),
         '-f', 'wav', wav_path],
        capture_output=True, timeout=600,
    )
    return wav_path


def _load_mono(audio_path: str):
    """加载音频，返回 (waveform[1, T], sample_rate)。

    取第一声道；若采样率非 16kHz 则重采样。
    torchaudio.load 失败时回退 ffmpeg 解码到临时 wav。
    """
    waveform = None
    sample_rate = 0
    try:
        waveform, sample_rate = torchaudio.load(audio_path)
    except Exception:
        wav_path = _decode_to_wav(audio_path)
        try:
            waveform, sample_rate = torchaudio.load(wav_path)
        finally:
            try:
                os.unlink(wav_path)
            except OSError:
                pass

    if waveform is None:
        raise RuntimeError(f"无法加载音频: {audio_path}")

    # 取第一声道（多声道时第一路通常即主朗读轨）
    if waveform.shape[0] > 1:
        waveform = waveform[:1, :]

    if sample_rate != TARGET_SAMPLE_RATE:
        resampler = torchaudio.transforms.Resample(
            orig_freq=sample_rate, new_freq=TARGET_SAMPLE_RATE
        )
        waveform = resampler(waveform)
        sample_rate = TARGET_SAMPLE_RATE

    return waveform, sample_rate


def _compute_silence_db(waveform: torch.Tensor, sample_rate: int) -> torch.Tensor:
    """分帧计算每帧 RMS 能量的 dBFS，返回 (N,) tensor。

    全程向量化：reshape 成 (N, frame_len) 后按行求 RMS，再转 dB。
    """
    samples = waveform[0]
    frame_len = int(sample_rate * FRAME_MS / 1000)
    if frame_len <= 0:
        frame_len = 1

    # 末尾不足一帧补零，使总长能被 frame_len 整除
    remainder = samples.shape[0] % frame_len
    if remainder != 0:
        samples = torch.nn.functional.pad(samples, (0, frame_len - remainder))

    frames = samples.view(-1, frame_len).to(torch.float32)
    rms = frames.pow(2).mean(dim=1).sqrt()
    # dBFS：满刻度（幅度 1.0）= 0 dB，eps 防 log(0)
    db = 20.0 * torch.log10(rms + 1e-10)
    return db


def _find_silence_regions(
    db: torch.Tensor,
    silence_thresh_db: float, min_silence_ms: int,
) -> list[tuple[int, int]]:
    """从 dB 序列中找出连续静音区段，返回 [(start_ms, end_ms), ...]。

    用 diff 检测上升沿/下降沿定位静音起止帧，避免逐帧 Python 循环。
    仅保留时长 >= min_silence_ms 的静音段（作为有效切分点）。
    每帧恒为 FRAME_MS(30ms)，故帧索引到毫秒的换算与采样率无关。
    """
    silent = db < silence_thresh_db  # (N,) bool
    # 两端补 False 以捕获首尾的静音段
    padded = torch.cat([
        torch.tensor([False], device=silent.device),
        silent,
        torch.tensor([False], device=silent.device),
    ])
    diff = padded[1:].int() - padded[:-1].int()
    rise = (diff == 1).nonzero(as_tuple=True)[0]    # 静音起始帧
    fall = (diff == -1).nonzero(as_tuple=True)[0]   # 静音结束帧（不含）

    ms_per_frame = FRAME_MS  # 每帧 30ms，与采样率无关
    regions: list[tuple[int, int]] = []
    for start_frame, end_frame in zip(rise.tolist(), fall.tolist()):
        dur_ms = (end_frame - start_frame) * ms_per_frame
        if dur_ms >= min_silence_ms:
            start_ms = int(round(start_frame * ms_per_frame))
            end_ms = int(round(end_frame * ms_per_frame))
            regions.append((start_ms, end_ms))
    return regions


def _build_speech_segments(
    silence_regions: list[tuple[int, int]], duration_ms: int,
) -> list[Segment]:
    """静音段的补集即为语音段：相邻片段间保留完整静音间隔。"""
    segments: list[Segment] = []
    prev_end = 0
    for sil_start, sil_end in silence_regions:
        if sil_start > prev_end:
            segments.append(Segment(prev_end, sil_start))
        prev_end = sil_end
    if prev_end < duration_ms:
        segments.append(Segment(prev_end, duration_ms))
    return segments


def _merge_short_segments(segments: list[Segment], min_segment_ms: int) -> list[Segment]:
    """把 < min_segment_ms 的过短片段合并到相邻片段（吸收其间的静音间隔）。

    策略：当前或上一段过短时，将当前并入上一段；首段过短会自动并入后续。
    """
    if not segments:
        return segments
    merged = [segments[0]]
    for seg in segments[1:]:
        prev = merged[-1]
        if prev.duration_ms < min_segment_ms or seg.duration_ms < min_segment_ms:
            # 任一边过短：合并，跨过两者间的静音间隔
            merged[-1] = Segment(prev.start_ms, seg.end_ms)
        else:
            merged.append(seg)
    # 末段仍过短则并回倒数第二段
    if len(merged) >= 2 and merged[-1].duration_ms < min_segment_ms:
        merged[-2] = Segment(merged[-2].start_ms, merged[-1].end_ms)
        merged.pop()
    return merged


def _split_long_segments(segments: list[Segment], max_segment_ms: int) -> list[Segment]:
    """对超过 max_segment_ms 的片段在内部均匀切分，避免单段过长。

    切分点是等距的（长连续语音内部无可用静音点时的兜底）。
    """
    result: list[Segment] = []
    for seg in segments:
        if seg.duration_ms <= max_segment_ms:
            result.append(seg)
            continue
        n = (seg.duration_ms + max_segment_ms - 1) // max_segment_ms  # ceil
        chunk_ms = seg.duration_ms / n
        for i in range(n):
            start = seg.start_ms + round(i * chunk_ms)
            end = seg.start_ms + round((i + 1) * chunk_ms) if i < n - 1 else seg.end_ms
            result.append(Segment(start, end))
    return result


def detect_silence_segments(
    audio_path: str,
    min_silence_ms: int = 700,
    silence_thresh_db: float = -40.0,
    min_segment_ms: int = 500,
    max_segment_ms: int = 30000,
) -> list[Segment]:
    """检测静音点，返回切分后的语音片段列表。

    算法（基于能量）：
    1. 用 torchaudio 加载音频，转单声道，采样率 16kHz
    2. 分帧（帧长 30ms），计算每帧 RMS 能量
    3. 能量低于 silence_thresh_db 的帧为静音
    4. 连续静音时长 >= min_silence_ms 处作为切分点
    5. 过滤掉 < min_segment_ms 的片段（合并到相邻片段）
    6. 超过 max_segment_ms 的片段在内部强制切分（避免单段过长内存爆炸）

    max_segment_ms 默认 30 秒：
    - Fun-ASR-Nano / SenseVoice 在 CPU 模式下，自注意力显存随序列长度的平方增长
    - 60 秒以上片段会触发 DefaultCPUAllocator OOM（约 14GB 分配失败）
    - 30 秒是 CPU 模式下兼顾内存安全与识别精度的经验阈值
    - GPU 模式可适当放宽（但本项目识别器默认 CPU）

    返回的 Segment 列表按 start_ms 升序，相邻片段间存在静音间隔。
    """
    waveform, sample_rate = _load_mono(audio_path)
    duration_ms = int(round(waveform.shape[1] / sample_rate * 1000))
    if duration_ms <= 0:
        return []

    db = _compute_silence_db(waveform, sample_rate)
    silence_regions = _find_silence_regions(
        db, silence_thresh_db, min_silence_ms
    )
    segments = _build_speech_segments(silence_regions, duration_ms)
    segments = _merge_short_segments(segments, min_segment_ms)
    segments = _split_long_segments(segments, max_segment_ms)

    # 兜底：若因阈值/参数导致没有产出任何片段，返回整段音频
    if not segments:
        segments = [Segment(0, duration_ms)]
    segments.sort(key=lambda s: s.start_ms)
    return segments
