"""TTS 通用音频工具：把各引擎的原始产物统一成「对外音频规格」。

对外规格唯一：**44.1kHz / 16bit / 单声道**（wav 或 mp3）。

为什么必须重采样：vivo 云端输出 24k PCM，DeepSeek 朗读输出 24k mp3 ——
24k 属非标采样率，经 AudioFXEngine(WebAudio) 接入后会被变调成「空耳」；
统一 44100 后任何播放环境（PC / 移动 WebView / 音效引擎）都正常。

本模块不含任何引擎业务，只做格式转换；音频出口被
各 TTS 引擎适配器共用（单一来源）。
"""
from __future__ import annotations

import io
import os
import struct
import subprocess
import wave

from src.base.paths import PROJECT_ROOT

# 统一对外采样率（浏览器/音效引擎标准采样率）
OUT_RATE = 44100
# 听书 mp3 码率（44.1k 下 64k 听感良好）
MP3_BITRATE = '64k'
# 各家云端 TTS 的原生采样率（复刻样本也按它对齐：编解码一次即可，不做重采样）
NATIVE_RATE = 24000

FFMPEG = os.path.join(PROJECT_ROOT, 'external', 'bin', 'ffmpeg.exe')
FFPROBE = os.path.join(PROJECT_ROOT, 'external', 'bin', 'ffprobe.exe')

# 统一音频滤波链：
#   lowpass=f=8000   削掉 8k 以上能量（中文语音能量集中在 8k 内），防 24k→44.1k 镜像泄漏
#   silenceremove…   云端 TTS 在标点间插入的 ~1s 静音削到 0.25s，避免朗读碎片感
#   aresample=soxr   高品质重采样
AF_CHAIN = (
    'lowpass=f=8000,'
    'silenceremove=stop_periods=-1:stop_duration=0.25:stop_threshold=-38dB,'
    'aresample=resampler=soxr:out_sample_rate=%d:out_sample_fmt=s16' % OUT_RATE
)


def _run(args: list, *, stdin: bytes = b'', timeout: float = 60.0) -> bytes:
    """跑 ffmpeg，返回 stdout 字节；失败返回 b''（调用方决定回退策略）。"""
    try:
        p = subprocess.run(args, input=stdin or None, stdout=subprocess.PIPE,
                           stderr=subprocess.DEVNULL, timeout=timeout)
    except Exception:
        return b''
    return p.stdout if p.returncode == 0 and p.stdout else b''


def pcm_to_wav(pcm: bytes, rate: int = 24000) -> bytes:
    """裸 PCM(16bit/mono) → 44.1k wav；ffmpeg 不可用时按原采样率兜底打包。"""
    data = _run([FFMPEG, '-y', '-f', 's16le', '-ar', str(rate), '-ac', '1',
                 '-i', 'pipe:0', '-ac', '1', '-af', AF_CHAIN,
                 '-c:a', 'pcm_s16le', '-f', 'wav', 'pipe:1'], stdin=pcm)
    if data:
        return data
    bio = io.BytesIO()
    with wave.open(bio, 'wb') as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(pcm)
    return bio.getvalue()


def pcm_to_mp3(pcm: bytes, rate: int = 24000) -> bytes:
    """裸 PCM(16bit/mono) → 44.1k mp3；失败返回 b''（调用方回退 wav）。"""
    return _run([FFMPEG, '-y', '-f', 's16le', '-ar', str(rate), '-ac', '1',
                 '-i', 'pipe:0', '-ac', '1', '-af', AF_CHAIN,
                 '-codec:a', 'libmp3lame', '-b:a', MP3_BITRATE,
                 '-f', 'mp3', 'pipe:1'], stdin=pcm)


def file_to_wav(src: str, out_rate: int = OUT_RATE) -> bytes:
    """任意音频文件（mp3/opus/m4a…）→ 44.1k 单声道 wav 字节。

    用于引擎直接落盘的成品音频（如 DeepSeek 的 24k mp3）：先解码再走同一
    滤波链与重采样，保证两条引擎出口规格一致。失败返回 b''。
    """
    if not os.path.isfile(src):
        return b''
    af = AF_CHAIN
    if out_rate != OUT_RATE:
        af = af.replace('out_sample_rate=%d' % OUT_RATE,
                        'out_sample_rate=%d' % out_rate)
    return _run([FFMPEG, '-y', '-i', src, '-ac', '1', '-af', af,
                 '-c:a', 'pcm_s16le', '-f', 'wav', 'pipe:1'])


def sample_to_wav24k(src: str) -> bytes:
    """任意音频文件 → **24k 单声道 wav 字节**，供「音色复刻样本」使用。

    🔴 与 `file_to_wav` 的关键差别：**不走 `AF_CHAIN`**。
    - `lowpass=f=8000` 会削掉 8k 以上能量（齿音、气声、齿龈摩擦）—— 这些正是
      复刻模型用来辨认「这是谁」的特征，削掉等于让复刻失真；
    - `silenceremove` 会改写样本里的停顿节奏，而复刻要保留的就是气息与停顿习惯。
    所以这里只做「解码 + 混单声道 + 采样率对齐」，一次编解码、零滤波。

    24k 而非 44.1k：与云端原生采样率一致，不引入上采样，体积也小一半（base64 上限 10MB）。
    失败返回 b''（调用方决定回退策略）。
    """
    if not os.path.isfile(src):
        return b''
    return _run([FFMPEG, '-y', '-i', src, '-ac', '1', '-ar', str(NATIVE_RATE),
                 '-c:a', 'pcm_s16le', '-f', 'wav', 'pipe:1'])


def _scan_wav_head(head: bytes) -> tuple:
    """扫 wav 头 → `(ok, riff_off, data_size_off)`（两个 off 都是长度字段自身的偏移）。

    `data_size_off` 指向 data chunk 的 size 字段（即 fourcc 后 4 字节）。
    解析不出 wav 结构时返回 `(False, -1, -1)`。
    """
    if head[:4] != b'RIFF' or head[8:12] != b'WAVE':
        return False, -1, -1
    pos, data_pos = 12, -1
    while pos + 8 <= len(head):
        cid = head[pos:pos + 4]
        csz = struct.unpack('<I', head[pos + 4:pos + 8])[0]
        if cid == b'data':
            data_pos = pos
            break
        if csz >= 0xFFFFFFF0:              # 占位长度，后面没法再走了
            break
        pos += 8 + csz + (csz & 1)
    if data_pos < 0:
        return False, -1, -1
    return True, 4, data_pos + 4


def fix_wav_bytes(data: bytes) -> bytes:
    """内存版 wav 长度修正（`fix_wav_sizes` 的字节形态）。

    复刻样本走的是「不落盘、直接 base64 发出去」的通道，没有落盘后修正的机会；
    而 ffmpeg 输出到管道时无法回填长度，会写 0xFFFFFFFF —— 严格解析器读到
    4GB 会直接判损坏。已在有效长度的 wav 原样返回（不改一个字节）。
    """
    if len(data) < 44:
        return data
    ok, riff_off, data_off = _scan_wav_head(data[:4096])
    if not ok:
        return data
    size = len(data)
    if struct.unpack('<I', data[riff_off:riff_off + 4])[0] == size - 8:
        return data
    out = bytearray(data)
    out[riff_off:riff_off + 4] = struct.pack('<I', size - 8)
    out[data_off:data_off + 4] = struct.pack('<I', size - data_off - 4)
    return bytes(out)


def fix_wav_sizes(path: str) -> bool:
    """把 wav 头的 RIFF/data 长度由占位值改写为实际值。

    ffmpeg 输出到管道时无法回填长度，会写 0xFFFFFFFF；多数播放器按 EOF 容忍，
    但 wave 模块 / 部分解码器会读成 4GB → 时长算成十几小时。落盘后统一修一次。
    """
    try:
        size = os.path.getsize(path)
        if size < 44:
            return False
        with open(path, 'rb') as f:
            head = f.read(4096)
        ok, riff_off, data_off = _scan_wav_head(head)
        if not ok:
            return False
        if struct.unpack('<I', head[riff_off:riff_off + 4])[0] == size - 8:
            return False               # 已是有效长度，不动
        with open(path, 'r+b') as f:
            f.seek(riff_off)
            f.write(struct.pack('<I', size - 8))
            f.seek(data_off)
            f.write(struct.pack('<I', size - data_off - 4))
        return True
    except Exception:
        return False


def write_audio(path: str, data: bytes) -> None:
    """写音频文件（wav 自动修正管道输出遗留的占位长度）。"""
    with open(path, 'wb') as f:
        f.write(data)
    if str(path).lower().endswith('.wav'):
        fix_wav_sizes(path)


def duration_ms(path: str) -> int:
    """音频时长（ms）：ffprobe 优先（wav 头可能是管道产物，长度不可信），
    再退回 wave 头。失败返回 0。"""
    if not os.path.isfile(path):
        return 0
    if os.path.isfile(FFPROBE):
        try:
            p = subprocess.run(
                [FFPROBE, '-v', 'quiet', '-show_entries', 'format=duration',
                 '-of', 'csv=p=0', path], capture_output=True, text=True, timeout=15)
            v = float((p.stdout or '').strip())
            if v > 0:
                return int(v * 1000)
        except Exception:
            pass
    try:
        with wave.open(path, 'rb') as w:
            ms = int(w.getnframes() / max(1, w.getframerate()) * 1000)
        return 0 if ms > 6 * 3600 * 1000 else ms   # 占位长度产生的荒谬值
    except Exception:
        return 0
