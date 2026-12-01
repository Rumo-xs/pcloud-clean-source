"""把解码帧源桥接成 aiortc 视频轨道：墙钟时间轴 + 内容时钟取帧 + 会话内 seek。

为什么时间轴必须由墙钟导出（本文件的核心，勿回退成帧计数）：
  aiortc 的 RTP 时间戳由 frame.pts 换算（codecs/h264.py: convert_timebase），
  且 RTCP SR 会把「RTP 时间戳 ↔ 真实时间」成对上报给浏览器，浏览器据此做音画
  同步。pts=帧计数时，一旦出帧速率低于目标帧率（实测 60fps 源在 NVENC 与 NVDEC
  抢 GIL 后只能出 45~56fps，1080p60 更差），pts 就持续落后真实时间，落后满 1s
  才被节拍器一次性补跳——浏览器同步引擎随即把画面猛拉到新位置，观感就是"画面
  卡住一下，然后跳到一段时间后的画面，而音频始终正常"。
  改为 pts 由墙钟导出后，同样的吞吐缺口只表现为帧率下降（每帧多显示几毫秒），
  时间轴不再累积偏差，也就没有周期性抽跳。

取帧规则（内容时钟 = 锚点内容位置 + 距锚点的墙钟秒）：
  - 只发"内容已到应播位置"的帧；队列里更新但仍到点的帧被取走，被越过的旧帧
    丢弃（有界：队列深度 8 帧）。这样画面内容始终跟着音频走，不会因为慢于实时
    而越拖越久（音画漂移）。
  - 内容超前于应播位置的帧暂存不发（实时节奏；解码端由队列背压自然受限）。
  - 无新内容时按 1/fps 重发末帧：源播完不抛 EOS，RTP 时间戳按墙钟继续推进，
    播放结束后仍可 seek 复活——aiortc 的 RTP 发送循环一旦收到 MediaStreamError
    就永久退出，replaceTrack 也救不回来，所以轨道必须"永不死"。
  - swap_source()：换源后重新锚定内容时钟（seek 后内容位置大跳，不重锚会让所有
    新帧都被判为"未到播放时间"而卡死）。RTP 时间轴不重置，浏览器无感。
  - hold()/release()：暂停保持。hold 后不再消费源（解码线程在队列上背压阻塞，
    CPU 掉到 ~1/3），只按 5fps 重发末帧；release 时把内容时钟锚点后移一个暂停
    时长，队列里那几帧"暂停点之后"的内容仍对得上时间轴 → 恢复即刻续播，没有
    "重建解码源等首帧"的空窗（那是"进度在走画面冻住"的根因）。
"""
from __future__ import annotations

import asyncio
import fractions
import logging
import queue
import time

import av
from aiortc import VideoStreamTrack
from aiortc.mediastreams import MediaStreamError

from .source import NvdecFrameSource

log = logging.getLogger("webrtc_stream.track")

_PICTURE_NONE = av.video.frame.PictureType.NONE
_PICTURE_I = av.video.frame.PictureType.I

_POLL = 0.002        # 等帧轮询粒度（秒）
_DUE_EPS = 0.003     # "已到应播位置"容差：与轮询粒度同量级，避免边界反复暂存
_RESYNC_SKIP = 0.5   # 内容超前内容时钟超过此值 → 判定时钟错位，重锚（见 _due_frame）
_STAT_EVERY = 30.0   # 吞吐摘要日志间隔（秒）
_HOLD_DT = 0.2       # 暂停保持时的末帧重发间隔（5fps）：画面本来就定格，没必要按
                     # 目标帧率重编码 30 次/秒；200ms 帧间隔仍在浏览器正常抖动缓冲
                     # 范围内（内容与时间戳都连续，只是"低帧率"），实测恢复无额外延迟。
_HOLD_POLL = 0.02    # 保持期间的分片睡眠粒度：让 release() 能在 ~20ms 内打断等待，
                     # 否则恢复要等满一个重发间隔才出画。


def _content_pos(frame: av.VideoFrame) -> float | None:
    """解码帧自带的真实内容位置（秒）。轨道未改写其 pts 前有效。"""
    if frame.pts is None or frame.time_base is None:
        return None
    return float(frame.pts * frame.time_base)


class NvFrameTrack(VideoStreamTrack):
    """NVDEC 帧源 → aiortc 视频轨道（墙钟时间轴，供 NVENC 编码推送）。"""

    def __init__(self, source: NvdecFrameSource, fps: float = 30.0):
        super().__init__()
        self._source = source
        self._fps = max(float(fps), 1.0)
        self._tb = max(1, int(round(self._fps)))  # 输出时间基 = 1/_tb 秒
        self._frame_dt = 1.0 / self._tb
        self._idx = -1                            # 已发出的最大 pts（严格递增）
        self._rtp_t0: float | None = None         # RTP 时间轴原点（首帧墙钟，永不重置）
        self._anchor_wall: float | None = None    # 内容时钟锚点（loop.time 域）
        self._anchor_pos: float | None = None     # 锚点对应的内容位置（秒）
        self._pending: av.VideoFrame | None = None  # 内容超前、暂存待播的帧
        self._last: av.VideoFrame | None = None
        self._last_pos: float | None = None      # 最近送达帧的内容位置（秒）
        self._force_idr = False                   # 换源后首帧强制 IDR
        self._hold = False                        # 暂停保持：不消费源、重发末帧
        self._hold_start: float | None = None     # 进入保持的 loop 时刻（解除时后移锚点）
        self.created_at = time.time()
        self.first_frame_at = 0.0
        self.sent = 0
        self.dropped = 0                          # 因落后墙钟被丢弃的帧数
        self._stat_wall = 0.0
        self._stat_sent = 0

    # ---------- 会话内 seek ----------
    def swap_source(self, source: NvdecFrameSource) -> None:
        """换解码源，下一帧强制 IDR；RTP 时间轴不重置，内容时钟重新锚定。"""
        self._source = source
        self._force_idr = True
        self._pending = None
        self._anchor_wall = None
        self._anchor_pos = None

    # ---------- 暂停保持（不换源、不断流）----------
    def hold(self) -> None:
        """进入暂停保持：不再消费解码源，重发末帧。

        不消费 = 源队列填满 → 解码线程在 _emit 上背压阻塞（队列 maxsize=8），
        NVDEC/缩放/解封装整条链路都停住，CPU≈0。内容时钟在 release() 时按暂停
        时长后移，所以队列里那几帧"暂停点之后"的内容仍然对得上时间轴，恢复时
        直接续播——不需要重建解码源，也就没有"解码器重定位"那段空窗。
        """
        self._hold = True
        if self._hold_start is None:
            # 在 hold 时就取时刻（而不是等第一次 recv）：中间这段（信令往返 + 线程切换）
            # 同样是"暂停时长"，漏算会让恢复时内容整体往前跳掉这一段。
            # 用 time.monotonic()：与 loop.time() 同一时钟域（asyncio 即以此为基准）。
            self._hold_start = time.monotonic()

    def release(self) -> None:
        """解除暂停保持。时钟修正推迟到下一次 recv（保持 loop.time 单一时间域）。"""
        self._hold = False

    def _release_shift(self, loop) -> None:
        """解除暂停后，把内容时钟锚点后移一个暂停时长 → want 从暂停点继续推进。

        不后移的话，暂停期间墙钟仍在走，恢复瞬间 want 会突然超前一个暂停时长，
        队列里积压的帧会被全部判为"已落后"而丢弃 → 内容整体跳过一个暂停时长。
        """
        start = self._hold_start
        self._hold_start = None
        if start is not None and self._anchor_wall is not None:
            self._anchor_wall += loop.time() - start
        # 保持期间的重发不算吞吐，重新起算统计窗口
        self._stat_wall = 0.0
        self._stat_sent = self.sent

    # ---------- 取帧 ----------
    @staticmethod
    def _nowait(src: NvdecFrameSource) -> av.VideoFrame | None:
        try:
            return src.out.get_nowait()
        except queue.Empty:
            return None

    async def _due_frame(self, loop) -> tuple[NvdecFrameSource, av.VideoFrame | None]:
        """取内容已到应播位置的最新帧；越过的旧帧丢弃，更远的帧暂存。

        帧为 None 表示本轮无新内容（源结束 / 瞬时 stall），由调用方重发末帧。
        首帧前无限等待（源打开失败会以 done 退出 → 上层判解码失败并结束轨道）。
        """
        src = self._source
        start = loop.time()
        while True:
            if src is not self._source:
                # seek 换源：改读新源，旧源队列里的残留帧直接弃用
                src = self._source
                self._pending = None
                start = loop.time()
            # 懒启动：消费端开始拉取时才让源开跑，避免"源先跑、轨道晚几秒"造成
            # 内容时钟永久错位（见 NvdecFrameSource.ensure_started 注释）
            try:
                src.ensure_started()
            except AttributeError:
                pass
            cand = self._pending
            if cand is None:
                cand = self._nowait(src)
            if cand is not None:
                pos = _content_pos(cand)
                if self._anchor_pos is None or self._anchor_wall is None:
                    self._anchor_pos = pos if pos is not None else 0.0
                    self._anchor_wall = loop.time()
                    self._pending = None
                    self._last_pos = pos
                    return src, cand
                want = self._anchor_pos + (loop.time() - self._anchor_wall)
                if pos is None or pos <= want + _DUE_EPS:
                    self._pending = None
                    # 已落后：继续吸收队列中"仍到点"的更新帧，越过的旧帧直接丢
                    while True:
                        nxt = self._nowait(src)
                        if nxt is None:
                            break
                        npos = _content_pos(nxt)
                        if npos is None or npos <= want + _DUE_EPS:
                            self.dropped += 1
                            cand, pos = nxt, npos
                        else:
                            self._pending = nxt
                            break
                    self._last_pos = pos
                    return src, cand
                if pos - want > _RESYNC_SKIP:
                    # 内容与内容时钟**严重错位**（正常缓冲最多超前一个队列深度 ~0.27s）：
                    # 直接把时钟锚到当前帧（等价于丢掉这段过期内容），而不是干等——
                    # 「每帧都等 pos-want 秒」会把整条链路永久压到 1/(pos-want) fps。
                    #
                    # 典型成因：建连慢（ICE/DTLS 数秒）时源先跑、轨道第一次 recv 晚了几秒，
                    # 队列里是"旧内容"而源侧墙钟已跑远，两侧时钟各按 1x 走、错位永不收敛。
                    # 实测：延迟 5s 才消费 → 3.1fps、源丢帧暴涨（延迟 0s → 27.5fps）。
                    log.info("内容时钟重锚：内容 %.2fs 超前时钟 %.2fs（丢弃过期内容）",
                             pos, pos - want)
                    self._anchor_pos = pos
                    self._anchor_wall = loop.time()
                    self._pending = None
                    self._last_pos = pos
                    return src, cand
                # 内容略微超前于墙钟：暂存，睡到它该播的时刻再发
                self._pending = cand
                await asyncio.sleep(min(max(pos - want, _POLL), self._frame_dt))
                continue
            # 队列空。已有可重发的帧时必须等满一个帧间隔再交回，否则片尾定格会
            # 绕过节拍空转：帧间隔是唯一的节拍来源，源结束也不例外。
            if self._last is not None:
                if loop.time() - start >= self._frame_dt:
                    return src, None
            elif src.done:
                # 从未出帧且源已终结 = 解码失败，交给上层结束轨道
                return src, None
            await asyncio.sleep(_POLL)

    # ---------- 吞吐摘要（卡顿排查用，30s 一行）----------
    def _stat(self, loop) -> None:
        now = loop.time()
        if self._stat_wall == 0.0:
            self._stat_wall = now
            return
        span = now - self._stat_wall
        if span < _STAT_EVERY:
            return
        # 内容落后 = 墙钟走过的时间 − 已送达内容跨过的时间（持续为正即画面在丢帧追时间）
        # 源已结束（片尾定格重发末帧）时该值必然线性增长，无诊断意义，不报
        behind = None
        if (not getattr(self._source, "done", False)
                and self._anchor_pos is not None and self._anchor_wall is not None
                and self._last_pos is not None):
            behind = (now - self._anchor_wall) - (self._last_pos - self._anchor_pos)
        log.info("吞吐 token=%s 实测=%.1ffps 目标=%.1f 送出=%d 轨道丢帧=%d 源丢帧=%d 内容落后=%s",
                 getattr(self, "token", "-"),
                 (self.sent - self._stat_sent) / span, self._fps,
                 self.sent, self.dropped, getattr(self._source, "dropped", 0),
                 "-" if behind is None else "%.0fms" % (behind * 1000))
        self._stat_wall = now
        self._stat_sent = self.sent

    # ---------- aiortc 接口 ----------
    def _stamp(self, loop, frame: av.VideoFrame, fresh: bool, src) -> av.VideoFrame:
        """写输出时间轴（pts 由墙钟导出，帧率下降时仍与真实时间一致）与关键帧标记。"""
        now = loop.time()
        if self._rtp_t0 is None:
            self._rtp_t0 = now
        idx = int((now - self._rtp_t0) * self._tb)
        if idx <= self._idx:
            idx = self._idx + 1
        self._idx = idx
        frame.pts = idx
        frame.time_base = fractions.Fraction(1, self._tb)

        # 清掉解码帧自带的 pict_type（否则源关键帧会被误强制成输出 IDR）；
        # 仅当帧确实取自换源后的新源时才消费 IDR 标记（防 swap 竞态把 IDR 贴到旧帧上）
        if fresh and self._force_idr and src is self._source:
            frame.pict_type = _PICTURE_I
            self._force_idr = False
        else:
            frame.pict_type = _PICTURE_NONE
        return frame

    async def _recv_held(self, loop) -> av.VideoFrame | None:
        """暂停保持期间的出帧：只重发末帧，绝不碰解码源。

        RTP 时间戳仍按墙钟推进（浏览器侧的"RTP↔真实时间"映射因此不断），内容
        保持不变；重发间隔取 _HOLD_DT（5fps）——画面定格时按 30fps 重编码纯属浪费。
        睡眠分片（_HOLD_POLL）以便 release() 能立刻打断，返回 None 表示"已解除，
        本轮直接走正常取帧"，让恢复的第一帧尽快出画。
        """
        if self._hold_start is None:
            self._hold_start = time.monotonic()
        deadline = loop.time() + _HOLD_DT
        while self._hold:
            remain = deadline - loop.time()
            if remain <= 0:
                break
            await asyncio.sleep(min(remain, _HOLD_POLL))
        if not self._hold:
            return None
        if self._last is None:
            # 从未出帧就进入保持：交给上层结束轨道（不会发生在正常暂停路径上）
            raise MediaStreamError()
        self.sent += 1
        return self._stamp(loop, self._last, False, None)

    async def recv(self) -> av.VideoFrame:
        loop = asyncio.get_event_loop()
        if self._hold:
            held = await self._recv_held(loop)
            if held is not None:
                return held
        if self._hold_start is not None:
            self._release_shift(loop)

        src, frame = await self._due_frame(loop)
        fresh = frame is not None
        if fresh:
            self._last = frame
            if not self.first_frame_at:
                self.first_frame_at = time.time()
                log.info("首帧上轨 距创建=%.0fms", (time.time() - self.created_at) * 1000)
        elif self._last is None:
            # 从未出帧且源已终结 = 解码失败：结束轨道，交给前端无帧守卫/回退
            raise MediaStreamError()
        else:
            frame = self._last  # 末帧保持（片尾）/ 瞬时 stall：重发上一帧

        frame = self._stamp(loop, frame, fresh, src)
        self.sent += 1
        self._stat(loop)
        return frame
