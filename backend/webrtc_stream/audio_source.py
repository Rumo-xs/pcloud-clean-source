"""音频解码源：从视频容器软解音频 → 重采样 48kHz 立体声 s16 → 帧队列。

单一职责：后台线程用 PyAV 解码音频流（CPU 软解，AAC 等单路 <1 核），
经 AudioResampler 输出 48kHz 立体声 s16 帧（aiortc Opus 编码器要求的格式），
放入 FIFO 队列供 FileAudioTrack 消费。

关键点：
  - 与视频源使用同一 start_position（seek）起点，保证音视频对齐
  - FIFO 队列（不丢帧）保证音频连续；停止时 put 用超时防阻塞卡死
"""
from __future__ import annotations

import logging
import queue
import threading
import time

import av

log = logging.getLogger("webrtc_stream.audio_source")

SAMPLE_RATE = 48000
LAYOUT = "stereo"


class AudioSource:
    """从视频文件解出音频流，输出 48kHz 立体声 s16 的 av.AudioFrame。"""

    def __init__(self, path: str, start_position: float = 0.0):
        self.path = path
        self.start_position = max(start_position, 0.0)
        self.out: queue.Queue = queue.Queue(maxsize=4)
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.done = False
        self.error: str | None = None
        self.tag = ""  # 临时日志关联标签
        self._hold = False  # 暂停保持：put 改为阻塞等待消费（背压）

    def start(self) -> None:
        if self._thread is not None:
            return
        self._thread = threading.Thread(target=self._run, name="webrtc-audio", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    # ---------- 暂停保持 ----------
    def hold(self) -> None:
        """暂停保持：仅作状态记录。

        队列写入现在**恒为阻塞背压**（见 _run 内 _emit 注释），暂停时不消费自然
        就会把解码线程停住，不需要额外分支；保留该接口与视频侧形态一致、便于
        后续按保持态做差异化处理。
        """
        self._hold = True

    def release(self) -> None:
        self._hold = False

    def _run(self) -> None:
        container = None
        try:
            container = av.open(self.path)
            astream = container.streams.audio[0] if container.streams.audio else None
            if astream is None:
                log.info("视频无音频流，音频源直接结束")
                return
            actx = astream.codec_context
            dec = av.CodecContext.create(actx.name, "r")
            dec.sample_rate = actx.sample_rate
            # layout 与 channels 二选一：PyAV 设置 layout 后 channels 变为只读派生
            # 属性，再赋值会抛 "attribute 'channels' ... is not writable"（含 layout
            # 的 AAC 等流必现，导致音频源异常、轨道无数据）。
            if getattr(actx, "layout", None):
                dec.layout = actx.layout.name
            else:
                dec.channels = actx.channels or 2

            # 固定 20ms（960 samples@48k）整帧输出：与 aiortc OpusEncoder 内部
            # resampler(frame_size=960) 对齐，保证 轨道节奏(20ms) == 内容时长(20ms)
            # == opus 帧(20ms) 三者 1:1。若不加 frame_size，44.1k AAC 重采样输出
            # 1114/1115 samples（23.2ms）非整帧，轨道按 23.2ms 推进而 opus 只输出
            # 20ms 内容 → 音频时间轴比真实慢 ~14% + 输出帧率抖动 → 听感卡顿。
            resampler = av.AudioResampler(
                format="s16", layout=LAYOUT, rate=SAMPLE_RATE,
                frame_size=SAMPLE_RATE * 20 // 1000,
            )
            log.info("打开并解码 tag=%s codec=%s 采样率=%s",
                     getattr(self, "tag", ""), actx.name, actx.sample_rate)

            if self.start_position > 0:
                container.seek(int(self.start_position / astream.time_base),
                               stream=astream, backward=True)

            def _emit(frame: av.AudioFrame | None) -> None:
                for out in resampler.resample(frame):
                    # 永不丢帧：队列满就等（背压），只认停止标志。
                    # 原实现"队满即丢"看着无害，实际会让音频内容比视频越走越前
                    # （丢的是队列里更旧的帧 → 听感上跳过一段音频、与画面错位），
                    # 暂停保持期间还会把队列内容整批换成"越界的未来音频"。
                    # 解码线程是 daemon，会话关闭时会置停止位，不会永久卡住。
                    while not self._stop.is_set():
                        try:
                            self.out.put(out, timeout=0.2)
                            break
                        except queue.Full:
                            continue

            for packet in container.demux(astream):
                if self._stop.is_set():
                    break
                for frame in dec.decode(packet):
                    if self._stop.is_set():
                        break
                    if self.start_position > 0 and frame.pts is not None and frame.time_base:
                        if float(frame.pts * frame.time_base) < self.start_position:
                            continue
                    _emit(frame)
            _emit(None)  # flush 尾部帧
            log.info("音频源解码结束")
        except Exception as e:  # pragma: no cover
            self.error = str(e)
            log.error("音频源异常: %s", e)
        finally:
            self.done = True
            if container is not None:
                try:
                    container.close()
                except Exception:
                    pass
