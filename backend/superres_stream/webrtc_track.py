"""把流水线帧队列桥接成 aiortc 视频轨道。

单一职责：从 LatestFrameQueue 取最新一帧 RGB，按 fps 节奏封装成
aiortc 的 VideoStreamTrack，由 aiortc 内部编码器编码后推流到手机。

关键点：
  - 非阻塞取最新帧；若上游暂时没新帧，复用上一帧，避免画面冻结/卡顿
  - 按 fps 节奏发送，防止 aiortc 编码过载
"""

from __future__ import annotations

import asyncio
import fractions
import queue

import av
import numpy as np
from aiortc import VideoStreamTrack

from .pipeline import LatestFrameQueue


class SuperResVideoTrack(VideoStreamTrack):
    def __init__(self, frame_queue: LatestFrameQueue, fps: int = 30):
        super().__init__()
        self._queue = frame_queue
        self._fps = fps
        self._idx = 0
        self._last = None
        self._last_sent = 0.0

    async def recv(self):
        loop = asyncio.get_event_loop()

        # 非阻塞取最新帧；取不到就沿用上一帧
        try:
            pts, img = self._queue.get_nowait()
            self._last = (pts, img)
        except queue.Empty:
            pass
        pts, img = self._last or (0, _blank())

        # 按 fps 节奏发送，避免编码过载
        now = loop.time()
        wait = (1.0 / self._fps) - (now - self._last_sent)
        if wait > 0:
            await asyncio.sleep(wait)
        self._last_sent = loop.time()

        frame = av.VideoFrame.from_ndarray(img, format="rgb24")
        frame.pts = self._idx
        frame.time_base = fractions.Fraction(1, self._fps)
        self._idx += 1
        return frame


def _blank(h: int = 240, w: int = 320) -> np.ndarray:
    return np.zeros((h, w, 3), dtype="uint8")
