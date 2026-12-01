"""视频源读取：用 PyAV 把本地文件或远程流解码成 RGB 帧。

单一职责：打开一个源，逐帧产出 (pts, rgb_ndarray)。
本地文件与远程流（http/rtsp/rtmp）用同一套 API，对上层透明。
"""

from __future__ import annotations

import logging

import av
import numpy as np

log = logging.getLogger("superres.source")


class SourceReader:
    def __init__(self, uri: str, is_remote: bool = False, max_width: int = 0):
        self.uri = uri
        self.is_remote = is_remote
        self.max_width = max_width
        self._container = None
        self._stream = None

    def open(self) -> "SourceReader":
        # 远程流增加探测缓冲，避免首帧迟迟拉不到导致解码卡住
        options = {"rtbufsize": "16M"} if self.is_remote else {}
        self._container = av.open(self.uri, options=options)
        self._stream = self._container.streams.video[0]
        ctx = self._stream.codec_context
        log.info("打开源 %s (remote=%s, %dx%d, %s)",
                 self.uri, self.is_remote, ctx.width, ctx.height, ctx.name)
        return self

    def frame_size(self):
        ctx = self._stream.codec_context
        return ctx.width, ctx.height

    def frames(self):
        """生成器：逐包解封装 -> 逐帧解码 -> 转 RGB ndarray。

        远程流在网络抖动/断开时尝试有限次重连，避免整条链直接挂掉。
        """
        if self._container is None:
            self.open()
        retries = 3 if self.is_remote else 0
        attempt = 0
        while True:
            try:
                for packet in self._container.demux(self._stream):
                    for frame in packet.decode():
                        if frame.width == 0 or frame.height == 0:
                            continue
                        rgb = frame.to_rgb().to_ndarray()
                        yield frame.pts, rgb
                return
            except Exception as e:  # 解码异常（常见于远程流中断）
                if attempt >= retries:
                    log.error("源读取失败且重连次数耗尽: %s", e)
                    return
                attempt += 1
                log.warning("源读取出错，重连 (%d/%d): %s", attempt, retries, e)
                self.close()
                self.open()

    def close(self):
        if self._container is not None:
            try:
                self._container.close()
            except Exception as e:  # pragma: no cover
                log.warning("关闭源出错: %s", e)
            self._container = None
