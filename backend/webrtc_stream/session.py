"""单连接 WebRTC 会话：管理视频/音频源与轨道、会话内 seek、元数据、清理。

单一职责：一个 RTCPeerConnection 的完整生命周期（信令服务按 token 持有）。

seek 采用"会话内换源"（借鉴 Sunshine 流中途 reset_display 不断流的思想）：
  启动新解码源 → 轨道 swap_source（PTS 不重置、RTP 时间戳连续、下一帧强制 IDR）
  → 再停旧源。全程不换 pc、不换 track、不重新协商 SDP，浏览器无感，
  seek 延迟 ≈ 解码器重定位耗时（百毫秒级），而非整会话重建的秒级。
画质/分辨率切换属低频操作且改变帧尺寸，仍走"token 带参 + 重建会话"（路由层）。
"""
from __future__ import annotations

import logging
import threading
import time

import av
from aiortc import RTCPeerConnection

from .audio_source import AudioSource
from .audio_track import FileAudioTrack
from .source import NvdecFrameSource
from .track import NvFrameTrack

log = logging.getLogger("webrtc_stream.session")


class Session:
    """一个 WebRTC 播放会话（单用户单连接）。"""

    def __init__(self, token: str, username: str, path: str, params: dict):
        self.token = token
        self.username = username
        self.path = path
        # 播放参数（token 携带）：fps / max_width / bitrate / position
        self.params = dict(params or {})
        self.metadata = self._probe_metadata(path)
        # 目标帧率：显式参数 > 源原生帧率 > 30 兜底
        self.target_fps = (float(self.params.get("fps") or 0)
                           or self.metadata["fps"] or 30.0)
        self.pc: RTCPeerConnection | None = None
        self.video_source: NvdecFrameSource | None = None
        self.audio_source: AudioSource | None = None
        self.video_track: NvFrameTrack | None = None
        self.audio_track: FileAudioTrack | None = None
        # 目标码率（bps）：显式参数 > 源视频码率（原画默认） > 分辨率估算
        src_bps = int(self.metadata.get("bitrate") or 0)
        explicit = int(self.params.get("bitrate") or 0)
        if explicit:
            self.target_bitrate = explicit
        else:
            est = self._estimate_bitrate(self.metadata)
            # 原画档必须"视觉透明"：同一码率重编码必然掉画质（解码→编码有代际损失，
            # 且 NVENC 用的是低延迟预设），故按源的 1.5 倍给；源本身码率很低
            # （如 1080p60 只有 3Mbps 的压制片）时也不能低于分辨率估算的一半。
            self.target_bitrate = (max(int(src_bps * 1.5), est // 2) if src_bps > 0 else est)
        self.created_at = time.time()
        self.last_active = time.time()
        self.closed = False
        self.paused = False                 # 暂停态：解码源已停，轨道发末帧/静音
        self._seek_lock = threading.Lock()  # 串行化并发 seek（拖进度条连发）
        log.info("session 创建 token=%s user=%s path=%s start=%.1fs fps=%.1f bitrate=%s max_width=%s",
                 token[:8], username, path, self._position(), self.target_fps,
                 self.target_bitrate, self.params.get("max_width", 0))

    # ---------- 元数据 ----------
    @staticmethod
    def _estimate_bitrate(meta: dict) -> int:
        """源码率不可用时的目标码率估算（bps）：分辨率 × 帧率 × 每像素比特。

        为什么必须有这一步：**大量文件的容器/流里没有 bit_rate**
        （实测 `www.98T.la@HEYZO-3718.mp4` 就是 None）→ 此前 target_bitrate=0 →
        不设 override → NVENC 退回 6Mbps 默认，再被浏览器 REMB 压到 2~4Mbps，
        1080p60 明显发糊（用户实测：WebRTC 侧只有 ~300KB/s，raw 直出源文件 ~2MB/s）。
        这里按 0.09 bit/像素/帧 估算（1080p30≈5.6Mbps、1080p60≈11.2Mbps），
        并钳制在 [2Mbps, 40Mbps]。用户仍可在画质菜单里手调码率覆盖。
        """
        w = int(meta.get("width") or 0)
        h = int(meta.get("height") or 0)
        fps = float(meta.get("fps") or 30.0)
        if w <= 0 or h <= 0:
            return 8_000_000
        bps = int(w * h * min(max(fps, 1.0), 60.0) * 0.09)
        return max(2_000_000, min(bps, 40_000_000))

    @staticmethod
    def _probe_metadata(path: str) -> dict:
        meta = {"duration": 0.0, "fps": 0.0, "width": 0, "height": 0,
                "bitrate": 0, "has_audio": False}
        try:
            container = av.open(path)
            try:
                vstream = container.streams.video[0]
                if vstream.duration:
                    meta["duration"] = round(float(vstream.duration * vstream.time_base), 1)
                rate = vstream.average_rate
                if rate and rate.numerator:
                    meta["fps"] = float(round(rate, 2))
                meta["width"] = vstream.codec_context.width
                meta["height"] = vstream.codec_context.height
                # 源视频码率（bps）：原画档默认用它，保证"原画=源码率"
                meta["bitrate"] = int(vstream.bit_rate or vstream.codec_context.bit_rate or 0)
                meta["has_audio"] = bool(container.streams.audio)
            finally:
                container.close()
        except Exception as e:  # pragma: no cover
            log.warning("探测元数据失败 %s: %s", path, e)
        return meta

    def _position(self) -> float:
        pos = max(float(self.params.get("start_position",
                                         self.params.get("position", 0.0)) or 0.0), 0.0)
        # 防御：起点必须是 EOF 前的合法位置。若等于/超过视频时长，解码器
        # seek 后产不出任何帧（_keep 把全部帧丢弃），WebRTC 首帧永不到来 → 黑屏
        duration = self.metadata.get("duration", 0.0)
        if duration > 0 and pos >= duration - 0.5:
            log.info("起点 %.1fs 已到末尾(总长 %.1fs)，归零从头播放", pos, duration)
            return 0.0
        return pos

    # ---------- 生命周期 ----------
    def attach(self, pc: RTCPeerConnection) -> None:
        """绑定 pc：启动源、创建并挂载轨道（连接状态回收由 manager 统一处理）。"""
        self.pc = pc
        self._start_sources()
        self.video_track = NvFrameTrack(self.video_source, fps=self.target_fps)
        self.video_track.token = self.token   # 日志归因用（吞吐摘要会带上 token）
        pc.addTrack(self.video_track)
        if self.audio_source is not None:
            self.audio_track = FileAudioTrack(self.audio_source)
            pc.addTrack(self.audio_track)
        # 按会话设置视频目标码率（bps）：aiortc 的 RTCRtpSender 在首次创建编码器时
        # 读取 sender.target_bitrate_override 注入 H264Encoder.target_bitrate
        # （本地/局域网场景拥塞反馈弱，码率设置真实生效）；
        # target_bitrate 默认=源视频码率（原画档），显式参数优先
        if self.target_bitrate > 0:
            for sender in pc.getSenders():
                if sender.track and getattr(sender.track, "kind", None) == "video":
                    sender.target_bitrate_override = self.target_bitrate

    def _start_sources(self) -> None:
        """按当前 start_position 创建解码源（不触碰轨道）。

        视频源**不在此启动**：由轨道首次取帧时懒启动（`ensure_started`），
        否则建连慢时源先跑几秒、轨道才第一次取帧，两侧内容时钟永久错位 → 3fps 卡死。
        音频无此问题（无内容时钟），照旧立即启动以保证音轨及时就绪。
        """
        position = self._position()
        self.video_source = NvdecFrameSource(
            self.path,
            target_fps=self.target_fps,
            max_width=int(self.params.get("max_width", 0) or 0),
            start_position=position,
        )
        if self.metadata["has_audio"]:
            self.audio_source = AudioSource(self.path, start_position=position)
            self.audio_source.start()
        else:
            self.audio_source = None

    def _stop_source(self, src) -> None:
        if src is not None:
            try:
                src.stop()
            except Exception:
                pass

    # ---------- 会话内 seek ----------
    def seek(self, position: float) -> None:
        """跳转到指定位置：新源换入轨道（强制 IDR），再停旧源；全程不换 pc/track。

        顺序必须是"先换后停"：若先停旧源，轨道读到 done 空窗会进入末帧保持，
        虽可恢复但多贴一帧旧内容；先换源则轨道无缝读到新内容。
        """
        with self._seek_lock:
            if self.closed or self.pc is None:
                return
            self.params["start_position"] = max(float(position), 0.0)
            old_video, old_audio = self.video_source, self.audio_source
            t0 = time.time()
            self._start_sources()
            if self.video_track is not None:
                self.video_track.swap_source(self.video_source)
            if self.audio_track is not None and self.audio_source is not None:
                self.audio_track.swap_source(self.audio_source)
            self._stop_source(old_video)
            self._stop_source(old_audio)
            # 暂停态拖动进度条：解除冻结，新源立即出画（内容位置已被本 seek 改写）
            if self.paused:
                self.paused = False
            if self.video_source is not None:
                self.video_source.release()
            if self.audio_source is not None:
                self.audio_source.release()
            if self.video_track is not None:
                self.video_track.release()
            if self.audio_track is not None:
                self.audio_track.release()
            self.last_active = time.time()
            log.info("session seek token=%s position=%.1fs 换源耗时=%.0fms",
                     self.token[:8], self.params["start_position"],
                     (time.time() - t0) * 1000)

    # ---------- 暂停 / 恢复 ----------
    def pause(self) -> None:
        """暂停推流：冻结内容时钟 + 停住解码（源线程填满队列后背压阻塞，CPU≈0）。

        轨道重发末帧（视频）/静音帧（音频）维持 RTP 时间轴与"RTP↔真实时间"映射，
        浏览器侧无感。**不换源、不重建**：早期实现是"停源 + 恢复时重建解码源"，
        恢复要等解码器重新开容器/定位/出首帧（实测 1s+，4K 更久），这段时间进度条
        在走而画面冻住，观感是"恢复后卡一下再跳到卡顿之后的画面"。现在队列里那几帧
        "暂停点之后"的内容原样保留，恢复即刻续播。

        为什么不停轨道：aiortc 的 RTP 发送循环一旦收到 MediaStreamError 就**永久退出**，
        replaceTrack 也救不回来（见 track.py 顶部注释），所以轨道必须"永不死"。
        """
        with self._seek_lock:
            if self.closed or self.paused:
                return
            self.paused = True
            # 只冻结时钟/停住消费，解码源线程因队列满自然阻塞（不置 None：轨道要靠引用判 done）
            if self.video_source is not None:
                self.video_source.hold()
            if self.audio_source is not None:
                self.audio_source.hold()
            if self.video_track is not None:
                self.video_track.hold()
            if self.audio_track is not None:
                self.audio_track.hold()
            self.last_active = time.time()
            log.info("session pause token=%s（内容时钟冻结，解码背压停住）", self.token[:8])

    def resume(self, position: float | None = None) -> str:
        """恢复推流：解除冻结，内容从暂停点无缝续播（不换源、不 seek）。

        position 仅作兜底：若服务端并不处于暂停态（pause 信令丢失/被 seek 覆盖），
        说明内容已在暂停期间继续往前走，此时用前端给出的 position 重建解码源对齐。
        """
        with self._seek_lock:
            if self.closed:
                return "closed"
            if self.paused:
                self.paused = False
                if self.video_source is not None:
                    self.video_source.release()
                if self.audio_source is not None:
                    self.audio_source.release()
                if self.video_track is not None:
                    self.video_track.release()
                if self.audio_track is not None:
                    self.audio_track.release()
                self.last_active = time.time()
                log.info("session resume token=%s（续播，不换源）", self.token[:8])
                return "held"
            if position is not None:
                self.seek(position)
                return "resync"
            return "noop"

    # ---------- 清理 ----------
    async def close(self) -> None:
        if self.closed:
            return
        self.closed = True
        self._stop_source(self.video_source)
        self._stop_source(self.audio_source)
        if self.pc is not None:
            try:
                await self.pc.close()
            except Exception:
                pass
            self.pc = None
        log.info("session close token=%s", self.token[:8])
