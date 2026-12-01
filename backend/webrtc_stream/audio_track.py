"""音频轨道：把音频源帧桥接为 aiortc AudioStreamTrack（Opus 编码）。

单一职责：从 AudioSource 队列取 48kHz s16 帧，PTS 以采样数全程单调递增
（与视频轨道的输出时间轴同源，保证音画同步）。

关键设计（修复"音频全速狂发饿死视频轨"根因）：
  - 实时节奏控制：每帧按实际采样数推进 wall-clock 网格（与视频轨 _pace 同思路）。
    此前音频轨无节奏，AAC 软解全速 → 音频以数百 fps 狂发、RTP 时间戳飞涨，
    客户端 A/V 时间轴失衡，视频帧被饿死/丢弃（实测：无音频时视频 54 帧正常，
    有音频时视频 0 帧、音频 420fps）。
  - 源播完不抛 EOS：改发 20ms 静音帧保持，RTP 时间戳连续，片尾 seek 可复活
    （aiortc 的 RTP 循环收到 MediaStreamError 即永久退出）
  - swap_source()：会话内 seek，直接换音频源，PTS 不重置
"""
from __future__ import annotations

import asyncio
import fractions
import logging
import queue

import av
from aiortc import AudioStreamTrack
from aiortc.mediastreams import MediaStreamError

from .audio_source import AudioSource, SAMPLE_RATE

log = logging.getLogger("webrtc_stream.audio_track")

_FRAME_SAMPLES = 960  # 20ms @ 48kHz


def _silence_frame() -> av.AudioFrame:
    """20ms 立体声静音帧（片尾保持用，Opus 编码后仅几十字节）。"""
    frame = av.AudioFrame(format="s16", layout="stereo", samples=_FRAME_SAMPLES)
    frame.sample_rate = SAMPLE_RATE
    for plane in frame.planes:
        plane.update(b"\x00" * plane.buffer_size)
    return frame


class FileAudioTrack(AudioStreamTrack):
    def __init__(self, source: AudioSource):
        super().__init__()
        self._source = source
        self._pts = 0  # 输出 PTS（48k 采样数），全程单调递增 → RTP 时间戳连续
        self._next_tick: float | None = None  # 实时节奏绝对网格（loop.time 域）
        self._hold = False  # 暂停保持：不发源内容，改发静音帧

    def swap_source(self, source: AudioSource) -> None:
        """会话内 seek：换音频源，PTS 不重置（与视频轨道同步换源）。"""
        self._source = source

    # ---------- 暂停保持 ----------
    def hold(self) -> None:
        """进入暂停保持：不消费音频源（源线程随之背压阻塞，CPU≈0），改发静音帧。

        静音帧仍按 20ms 节拍推进 _pts 与节奏网格 → 浏览器侧"RTP↔真实时间"映射
        不断，恢复时音视频都从暂停点续播，不会有音画错位。
        """
        self._hold = True

    def release(self) -> None:
        self._hold = False

    async def _pace(self, samples: int) -> None:
        """实时节奏：每帧按实际采样数推进 wall-clock 网格，音频以 1x 播放速率发出。

        落后超过 0.5s（暂停恢复/卡顿后）重置网格，避免追帧风暴。
        """
        loop = asyncio.get_event_loop()
        now = loop.time()
        if self._next_tick is None:
            self._next_tick = now
        self._next_tick += (samples or _FRAME_SAMPLES) / SAMPLE_RATE
        delay = self._next_tick - now
        if delay > 0:
            await asyncio.sleep(delay)
        elif delay < -0.5:
            self._next_tick = loop.time()

    async def _next_frame(self) -> av.AudioFrame:
        src = self._source
        while True:
            try:
                return src.out.get_nowait()
            except queue.Empty:
                if src is not self._source:
                    src = self._source  # 发生换源：改读新源
                    continue
                if src.done:
                    if self._pts == 0:
                        # 从未出帧且源已终结 = 音频解码失败：结束音频轨（不影响视频）
                        raise MediaStreamError()
                    return _silence_frame()  # 片尾静音保持
                await asyncio.sleep(0.005)

    async def recv(self) -> av.AudioFrame:
        frame = _silence_frame() if self._hold else await self._next_frame()
        frame.pts = self._pts
        frame.time_base = fractions.Fraction(1, SAMPLE_RATE)
        self._pts += frame.samples or _FRAME_SAMPLES
        await self._pace(frame.samples or _FRAME_SAMPLES)
        return frame
