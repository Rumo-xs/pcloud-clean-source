"""NVDEC 硬件解码帧源：把视频文件解码成 nv12 帧，经有界队列供给推流轨道。

设计要点（借鉴 Sunshine stream/video 分层）：
  - 解码线程不定速，只受有界队列背压：帧节奏由消费端（NvFrameTrack）单点控制。
    双定速（解码端 sleep + 轨道端 sleep）的相位差会造成周期性丢帧/重帧，是卡顿根因
  - 唯一例外是"落后墙钟的帧在缩放前丢弃"（_is_late）：产出速率低于目标帧率时
    （缩放档 CPU reformat 是瓶颈），不丢就会让整个时间轴越拖越久（音画错位）
  - 队列 maxsize=_QUEUE_SIZE 提供抖动缓冲：消费多快解码多快，启动时瞬间填满
  - put 带超时轮询停止位：换源/关闭后旧解码线程必定退出，不留孤儿线程
  - seek：container.seek 用 stream.time_base 定位关键帧（不是 AV_TIME_BASE，
    用 pos*1e6 会对 HEVC/MKV 错位约 18s），再逐帧丢弃到目标位置
  - cuvid 解码帧直接是 nv12 软件帧，透传给 NVENC，不做 rgb 中转
    （实测 rgb24 中转 ~55fps，nv12 直通 ~343fps）
  - 缩放必须走 _reformat()（显式 format='nv12' + 复用 VideoReformatter）：
    PyAV 的 frame.reformat() 每帧新建 reformatter 且自动协商格式，1080->720
    实测 13.5ms/帧（~74fps），显式 nv12 只要 1.34ms/帧（~734fps），差 10 倍。
    慢路径会占满一整核导致"播放时整机卡顿"（详细实测见 _reformat 注释）。
"""
from __future__ import annotations

import logging
import queue
import threading
import time

import av

log = logging.getLogger("webrtc_stream.source")

# 编码名 → cuvid 硬解编码器
_HW_DECODERS = {
    "hevc": "hevc_cuvid",
    "h264": "h264_cuvid",
    "mpeg4": "mpeg4_cuvid",
    "mpeg2video": "mpeg2_cuvid",
    "vp9": "vp9_cuvid",
    "av1": "av1_cuvid",
    "vc1": "vc1_cuvid",
}

_QUEUE_SIZE = 8  # 背压深度：约 8 帧抖动缓冲（30fps 约 267ms，吸收网络/解码波动）


class NvdecFrameSource:
    """NVDEC 硬解帧源。start() 后从 .out 队列取 nv12 av.VideoFrame。

    支持从任意位置（seek）开始解码、按目标宽度等比缩放；解码速率完全由
    消费端背压决定，自身不做任何定速。
    """

    def __init__(self, path: str, target_fps: float = 30.0, max_width: int = 0,
                 start_position: float = 0.0):
        self.path = path
        self.target_fps = max(float(target_fps), 1.0)
        self.max_width = int(max_width or 0)
        self.start_position = max(float(start_position), 0.0)  # 秒，seek 起点
        self.out: queue.Queue = queue.Queue(maxsize=_QUEUE_SIZE)
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.video_width = 0
        self.video_height = 0
        self.processed = 0
        self.fps = 0.0
        self.error: str | None = None
        self.done = False  # 解码结束（含被 stop），供轨道进入"末帧保持"
        self.dropped = 0   # 因落后墙钟而丢弃的帧数（缩放档吞吐不足时的追时）
        self._sws = None   # 复用缩放器实例（避免每帧新建，10 倍性能差；见 _reformat）
        self._anchor_pos: float | None = None   # 内容时间轴锚点（首帧内容位置）
        self._anchor_wall: float | None = None  # 锚点对应的墙钟
        self._hold_wall: float | None = None    # 暂停保持起点（内容时钟冻结时刻）
        # 容差 = 队列深度 + 2 帧：队列本身就是抖动缓冲，只有超出它仍追不上才算落后
        self._late_margin = (_QUEUE_SIZE + 2) / self.target_fps

    # ---------- 暂停保持 ----------
    def hold(self) -> None:
        """暂停内容时钟：暂停期间不判"落后"。

        暂停时消费端停手，本线程会填满队列（≤8 帧）后阻塞在 _emit 上。但阻塞前
        处理的那几帧若按"墙钟继续走"来判，就会被当成落后帧丢掉；更糟的是解除暂停
        的瞬间，墙钟已比内容多走了整个暂停时长，_is_late 会把队列里的帧全部判为
        落后 → 内容直接跳过一个暂停时长。故暂停期间把"当前时刻"冻结在暂停起点。
        """
        self._hold_wall = time.time()

    def release(self) -> None:
        """解除暂停：把内容时钟锚点后移一个暂停时长，内容从暂停点继续。"""
        if self._hold_wall is not None and self._anchor_wall is not None:
            self._anchor_wall += time.time() - self._hold_wall
        self._hold_wall = None

    # ---------- 生命周期 ----------
    def start(self) -> None:
        if self._thread is not None:
            return
        self._thread = threading.Thread(target=self._run, name="webrtc-nvdec", daemon=True)
        self._thread.start()

    def ensure_started(self) -> None:
        """懒启动（消费端首次取帧时调用）。

        为什么要懒启动：解码源的"内容时钟"以首帧解码时刻为锚点（见 _is_late）。
        若源在会话创建时就开跑、而轨道要等 ICE/DTLS 建连完（实测可达 5~6s）才第一次
        取帧，两个时钟就永久错开：源每帧都被判"落后"丢弃、轨道每帧都要等几秒才到点，
        整条链路被压到 1/错位秒 ≈ 3fps（实测：延迟 5s 才消费 → 3.1fps，延迟 0s → 27.5fps）。
        改为消费端开始拉取时才启动，两侧时钟天然对齐，且不浪费建连期间的空转解码。
        """
        if self._thread is None:
            self.start()

    def stop(self) -> None:
        self._stop.set()

    # ---------- 内部子函数 ----------
    def _open_decoder(self, vstream) -> av.CodecContext:
        """按源编码创建对应 cuvid 硬解器，并继承参数/extradata。"""
        vctx = vstream.codec_context
        hw_codec = _HW_DECODERS.get(vctx.name)
        if not hw_codec:
            raise RuntimeError(f"无对应 NVDEC 解码器: {vctx.name}")
        dec = av.CodecContext.create(hw_codec, "r")
        dec.width = vctx.width
        dec.height = vctx.height
        dec.pix_fmt = vctx.pix_fmt
        dec.extradata = vctx.extradata
        return dec

    def _scale_target(self) -> tuple[int, int]:
        """目标缩放尺寸：仅当设置 max_width 且源更宽时等比缩小（偶数对齐）。"""
        if self.max_width and self.video_width > self.max_width:
            h = max(2, int(self.video_height * self.max_width / self.video_width / 2) * 2)
            return self.max_width, h
        return self.video_width, self.video_height

    def _reformat(self, frame: av.VideoFrame, width: int, height: int) -> av.VideoFrame:
        """缩放帧——必须显式指定 format 并复用 reformatter 实例。

        性能陷阱（实测数据，勿回退成 frame.reformat(width=, height=)）：
        PyAV 的 `frame.reformat()` 每次调用都会**新建一个 VideoReformatter**，
        且不显式传 format 时走"自动格式协商"路径——对 NVDEC 解出的 nv12 帧
        实测 13.5~19.3ms/帧（约 52fps），而显式 format='nv12' 仅 1.34ms/帧
        （约 734fps），**相差 10 倍**；复用同一个 VideoReformatter 实例
        （复用 sws 上下文，避免每帧重建）同样能拿到 1.4ms/帧。

        1080p60 源按 13.5ms/帧 计算仅能跑到 ~74fps，扣除编码与音频后
        实际更低，解码线程被拖满一整核 → 播放时整机卡顿。改为 1.34ms/帧 后
        开销可忽略（0.4 个核 → 0.04 个核）。

        为什么 nv12 直通是对的：NVDEC(cuvid) 解出的帧本就是 nv12，NVENC
        的输入也是 nv12（见 patches.py 里 codec.pix_fmt="nv12"），指定
        format='nv12' 后缩放可在 nv12 平面内完成，无需 yuv420p 中转与再转换。
        """
        if self._sws is None:
            self._sws = av.video.reformatter.VideoReformatter()
            log.info("初始化缩放器 %dx%d -> %dx%d (nv12 直通)",
                     self.video_width, self.video_height, width, height)
        return self._sws.reformat(frame, width=width, height=height, format="nv12")

    def _seek_to(self, container, vstream) -> None:
        """定位到 start_position 前的最近关键帧（解码循环再逐帧丢到精确位置）。"""
        if self.start_position <= 0:
            return
        t0 = time.time()
        container.seek(int(self.start_position / vstream.time_base),
                       stream=vstream, backward=True)
        log.info("seek 定位 目标=%.1fs 耗时=%.0fms",
                 self.start_position, (time.time() - t0) * 1000)

    def _emit(self, frame: av.VideoFrame) -> bool:
        """背压产出：队满则等待（超时轮询停止位）。返回 False 表示被要求停止。"""
        while not self._stop.is_set():
            try:
                self.out.put(frame, timeout=0.2)
                return True
            except queue.Full:
                continue
        return False

    def _keep(self, frame: av.VideoFrame) -> bool:
        """过滤：seek 目标位置之前的帧丢弃。"""
        if self.start_position > 0 and frame.pts is not None and frame.time_base:
            return float(frame.pts * frame.time_base) >= self.start_position
        return True

    def _pos(self, frame: av.VideoFrame) -> float | None:
        """帧的内容位置（秒）；无 pts 时为 None（不参与时间轴判定）。"""
        if frame.pts is None or not frame.time_base:
            return None
        return float(frame.pts * frame.time_base)

    def _is_late(self, pos: float | None) -> bool:
        """内容是否已落后墙钟（>2 帧间隔）——落后就丢，且必须在 reformat 之前判。

        缩放档的 CPU reformat 是吞吐瓶颈（1080p60：不缩放 ~350fps，缩放后
        ~60fps）。若对每一帧都缩放，产出速率低于目标帧率时内容位置会持续落后
        墙钟（实测 854 宽档 60fps 源只能跟到 40fps，一分钟后画面比音频慢 25s）。
        先丢帧再缩放，则缩放开销只花在"会播出的帧"上，内容位置由墙钟锁定。

        与已删除的"队满丢帧"启发式的区别：这里只丢"晚于播出时间"的落后帧，永不
        提前产出内容 → 不可能造成内容跑在时间轴前面（快进）。
        """
        if pos is None:
            return False
        now = self._hold_wall if self._hold_wall is not None else time.time()
        if self._anchor_pos is None:
            self._anchor_pos, self._anchor_wall = pos, now
            return False
        if pos >= self._anchor_pos + (now - self._anchor_wall) - self._late_margin:
            return False
        self.dropped += 1
        return True

    # ---------- 主循环 ----------
    def _run(self) -> None:
        container = None
        try:
            container = av.open(self.path)
            vstream = container.streams.video[0]
            self.video_width = vstream.codec_context.width
            self.video_height = vstream.codec_context.height
            dec = self._open_decoder(vstream)
            scale_w, scale_h = self._scale_target()
            self._seek_to(container, vstream)

            log.info("解码开始 codec=%s %dx%d -> %dx%d 起点=%.1fs",
                     vstream.codec_context.name, self.video_width, self.video_height,
                     scale_w, scale_h, self.start_position)

            # seek 定位后进入"关键帧跳过"阶段：skip_frame=NONKEY 让解码只输出
            # 关键帧（参考帧内部仍维护），直到首个 >= 目标位置的关键帧再恢复
            # 全帧解码。大跨距 seek 的丢弃阶段从"逐帧解"降为"只解关键帧"，显著提速。
            skipping = self.start_position > 0
            if skipping:
                dec.skip_frame = "NONKEY"

            start = time.time()
            for packet in container.demux(vstream):
                if self._stop.is_set():
                    break
                for frame in dec.decode(packet):
                    if frame.width == 0 or frame.height == 0:
                        continue
                    if skipping:
                        # 跳过阶段：只认 >= 目标的帧；首个满足即恢复全帧
                        if not self._keep(frame):
                            continue
                        skipping = False
                        dec.skip_frame = "DEFAULT"
                    pos = self._pos(frame)
                    if self._is_late(pos):
                        # 已落后墙钟：不缩放、不入队，由后续帧把时间轴追回来
                        continue
                    if scale_w != self.video_width:
                        frame = self._reformat(frame, scale_w, scale_h)

                    # 产出节拍 = 有界队列背压。禁止在这里加"队满就丢帧继续解"的
                    # 启发式：那种丢弃不看内容位置，会让内容跑在时间轴前面
                    # （实测启动 1s 内容跳到 10s，观感=默认多倍速 + 音画错位）。
                    # 落后墙钟的帧由上面的 _is_late 处理，方向相反、不会超前。
                    if not self._emit(frame):
                        break
                    self.processed += 1
                    if self.processed == 1:
                        log.info("首帧解码 pts=%.3fs 距开始=%.0fms",
                                 pos if pos is not None else -1.0,
                                 (time.time() - start) * 1000)
                if self._stop.is_set():
                    break

            elapsed = time.time() - start
            if elapsed > 0:
                self.fps = round(self.processed / elapsed, 1)
            log.info("解码结束 共=%d帧 fps=%.1f 落后丢弃=%d",
                     self.processed, self.fps, self.dropped)
        except Exception as e:  # pragma: no cover
            self.error = str(e)
            log.error("NVDEC 源异常: %s", e)
        finally:
            self.done = True
            if container is not None:
                try:
                    container.close()
                except Exception:
                    pass
