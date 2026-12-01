"""aiortc 编码器/传输补丁：WebRTC 视频走 NVENC 硬件编码、音频开 Opus inband FEC、
并对 UDP 发包做平滑处理。

aiortc 1.15 的 H264Encoder._encode_frame 硬编码使用 libx264（CPU 编码），
且目标码率被限制在 3Mbps。本模块 monkey-patch：
  1. 视频编码器改为 h264_nvenc（GPU 硬编），zerolatency/低延迟调优；
  2. 放开码率上限（NVENC 支持高码率），默认码率提升到可配置值；
  3. GOP 按帧率动态（2 秒一个关键帧），丢包后更快自恢复；
  4. Opus 编码器开启 inband FEC + DTX（音频抗丢包核心，配合 SDP
     useinbandfec=1 由浏览器解码器消费冗余数据）。
  5. 放大 ICE 的 UDP socket 发送缓冲（见 patch_udp_socket_buffer）。
  6. **RTP 发包平滑（PacedSender）**——见 patch_rtp_pacer，这是 WebRTC
     突发丢包的治本修复。
  7. 扩大 NACK 重传历史窗口（见 patch_nack_history）。

## 为什么必须做发包平滑（2026-09-15）
对照实验：同一台机器、同一网络、同一视频，**raw（HTTP/TCP）流畅，WebRTC（UDP/RTP）
却丢包 + 画面跳跃**。TCP 有拥塞控制与滑动窗口，UDP 没有——差异在协议层。

aiortc 的 `RTCRtpSender._run_rtp` 是这样发包的：
```
for payload in frame.payloads:            # 一帧切成几十~几百个 RTP 包
    await transport._send_rtp(packet)     # ← 紧密循环，无任何间隔
```
一个 300KB 的 IDR 关键帧切成 ~250 个 1300B 的包，**在几毫秒内全部 sendto**，
瞬时速率可达 `300KB / 5ms ≈ 650 Mbps`，远超 WLAN（802.11ac 实测几十 Mbps）
的吸收能力 → AP/网卡队列溢出丢包。

注意：**突发峰值与平均码率无关**，这就是为什么把码率降到 3000kbps 依然卡——
IDR 帧的瞬时突发仍然存在。SO_SNDBUF 只能避免本机内核丢包，管不了网卡与 AP 队列。

修复方式：在 `_send_rtp` 层加令牌桶限流，把瞬时速率压到链路可承受范围。
正常帧率下平均速率远低于上限，pacer 几乎不介入；**仅在 IDR 突发时限流**，
因此对实时性无影响。

## Windows 定时器精度约束（实测）
```
asyncio.sleep(1ms)  → 实际 15.33ms
asyncio.sleep(2ms)  → 实际 15.46ms
asyncio.sleep(5ms)  → 实际 15.39ms
```
系统 timer 粒度约 15.6ms，**不能逐包 sleep**（250 个包会拖到 3.9 秒）。
故采用"累积债务 + 阈值等待"：小额债务继续发，累积到值得等待的时间
（默认 ≥12ms）才真正 sleep。

同时收窄 aiortc 视频 codec 协商范围到 H264，避免协商到 VP8 后回退 CPU 编码。

仅在导入本模块时执行一次（幂等），不影响其它 aiortc 使用场景。
"""
from __future__ import annotations

import asyncio
import fractions
import logging
import time

import av
from aiortc.codecs import CODECS, h264
from aiortc.codecs import opus as opus_codec

log = logging.getLogger(__name__)

_PATCHED = False
_OPUS_PATCHED = False
_SOCKBUF_PATCHED = False
_PACER_PATCHED = False
_NACK_PATCHED = False
_REMB_PATCHED = False
_LIVENESS_PATCHED = False


class RtpPacer:
    """令牌桶限速器：平滑 UDP 发包，压低 IDR 关键帧的瞬时突发。

    - rate:        允许的**瞬时**发送速率（字节/秒）。应设得比平均码率高
                   （容纳正常抖动），但远低于链路峰值能力。
    - min_sleep:   低于此值不值得 sleep（Windows timer 粒度 ~15.6ms）
    - capacity:    突发余量，允许短时间内略超速
    """

    def __init__(self, rate_bytes_per_sec: float, min_sleep: float = 0.005,
                 burst_window: float = 0.02):
        self.rate = float(rate_bytes_per_sec)
        self.min_sleep = min_sleep
        self.burst_window = burst_window
        self.capacity = max(1.0, self.rate * burst_window)
        self.tokens = self.capacity
        self.last = time.monotonic()
        # 诊断统计：用于判断 pacer 是否反而成为吞吐瓶颈
        self.calls = 0       # consume 调用次数（≈ RTP 包数）
        self.sleeps = 0      # 触发限速等待的次数
        self.slept = 0.0     # 累计等待秒数
        self.bytes = 0       # 累计发送字节
        self.stat_t = time.monotonic()

    def stats(self) -> str:
        span = max(1e-6, time.monotonic() - self.stat_t)
        mbps = self.bytes * 8 / span / 1e6
        return ("pacer 包数=%d 限速=%d次 累计等待=%.0fms 实际速率=%.1fMbps(上限%.0f) "
                "限速占比=%.1f%%" % (
                    self.calls, self.sleeps, self.slept * 1000, mbps,
                    self.rate * 8 / 1e6, 100.0 * self.sleeps / max(1, self.calls)))

    def reset_stats(self) -> None:
        self.calls = self.sleeps = 0
        self.slept = self.bytes = 0.0
        self.stat_t = time.monotonic()

    def set_rate(self, rate_bytes_per_sec: float) -> None:
        """动态调整瞬时上限（跟随会话码率：4K/高码率需要更大的突发余量）。

        上限固定 30Mbps 的副作用：25Mbps 的 4K 源，IDR 突发约为平均码率的 3~5 倍，
        会被限速拉长到几百毫秒，表现为"每到关键帧就顿一下"。故按会话码率上调。
        """
        self.rate = float(rate_bytes_per_sec)
        self.capacity = max(1.0, self.rate * self.burst_window)
        if self.tokens > self.capacity:
            self.tokens = self.capacity

    async def consume(self, nbytes: int) -> None:
        self.calls += 1
        self.bytes += nbytes
        now = time.monotonic()
        elapsed = now - self.last
        if elapsed > 0:
            self.tokens = min(self.capacity, self.tokens + elapsed * self.rate)
            self.last = now

        self.tokens -= nbytes
        if self.tokens >= 0:
            return

        # 债务换算成等待时间；太短不值得睡（会退化成 ~15.6ms 而过度限速）
        wait = -self.tokens / self.rate
        if wait >= self.min_sleep:
            self.sleeps += 1
            await asyncio.sleep(wait)
            self.slept += wait
            now = time.monotonic()
            # sleep 期间流逝的时间补回令牌（含实际多睡的部分）
            self.tokens = min(self.capacity, self.tokens + wait * self.rate)
            self.last = now


def patch_rtp_pacer(max_bps: int = 30_000_000, min_sleep: float = 0.005) -> bool:
    """给 RTP 发送加令牌桶限速，消除 IDR 突发丢包。返回是否首次应用。

    - max_bps: 瞬时发送速率上限**下限**（默认 30Mbps）。实际上限由
      `set_pacer_ceiling()` 按当前会话码率上调（IDR 突发约 3~5 倍平均码率），
      避免高码率/4K 源被固定上限拉长关键帧发送时间（每到 IDR 顿一下）。
    - min_sleep: 等待阈值（秒）。服务端已 timeBeginPeriod(1) 提升定时器精度，
      实测 sleep(5ms) 实际 ~5.3ms，故 5ms 是安全粒度；不要设到 1~2ms
      （固定开销约 1.3ms，短 sleep 误差过大反而限速过度）。
    """
    global _PACER_PATCHED
    if _PACER_PATCHED:
        return False

    try:
        from aiortc.rtcdtlstransport import RTCDtlsTransport
    except Exception as e:  # pragma: no cover
        log.warning("RTP 平滑补丁跳过（aiortc 导入失败）: %s", e)
        return False

    _orig_send_rtp = RTCDtlsTransport._send_rtp

    async def _paced_send_rtp(self, data: bytes) -> None:
        want = _PACER_CEILING["bps"] / 8.0
        pacer = getattr(self, "_rtp_pacer", None)
        if pacer is None:
            pacer = self._rtp_pacer = RtpPacer(want, min_sleep=min_sleep)
        elif abs(pacer.rate - want) > 1.0:
            pacer.set_rate(want)
        await pacer.consume(len(data))
        await _orig_send_rtp(self, data)
        # 每 30 秒输出一次诊断：用于判断 pacer 是否反而拖慢了发送（进而拖慢
        # track.recv() → 源队列满 → 源丢帧 → 画面跳跃）。
        if time.monotonic() - pacer.stat_t >= 30:
            log.info("%s", pacer.stats())
            pacer.reset_stats()

    RTCDtlsTransport._send_rtp = _paced_send_rtp
    _PACER_PATCHED = True
    log.info("RTP 发包平滑已启用（瞬时上限下限 %.1f Mbps，等待阈值 %dms）",
             max_bps / 1e6, int(min_sleep * 1000))
    return True


# pacer 瞬时上限（全局，跟随所有活跃会话里的最高码率；0 表示用下限）
_PACER_CEILING = {"bps": 30_000_000}


def patch_peer_liveness() -> bool:
    """给 RTCRtpSender 打"对端存活时间戳"：每收到一个 RTCP 包就更新。

    为什么需要：aiortc **没有 ICE consent 检查**，浏览器刷新页面/关标签后服务端
    `pc.connectionState` 会长期停在 connected（reaper 的 state 判定因此失效）。
    僵尸会话会一直解码+编码，白占 GPU 与带宽、拖慢真正在播的会话
    （实测：用户新开的 1080p60 会话与一个 24 分钟前的废弃会话并存，画面发糊、帧率掉到 17~20fps）。

    浏览器每 ~1s 会发 RTCP RR，故"超过 N 秒收不到任何 RTCP"即判定对端已离开，
    交给 manager 的 reaper 回收（见 `_peer_idle`）。
    """
    global _LIVENESS_PATCHED
    if _LIVENESS_PATCHED:
        return False
    try:
        from aiortc.rtcrtpsender import RTCRtpSender
    except Exception as e:  # pragma: no cover
        log.warning("对端存活补丁跳过（aiortc 导入失败）: %s", e)
        return False

    _orig_handle = RTCRtpSender._handle_rtcp_packet

    async def _handle_rtcp_packet(self, packet):
        try:
            self._last_peer_rtcp = time.monotonic()
        except Exception:
            pass
        return await _orig_handle(self, packet)

    RTCRtpSender._handle_rtcp_packet = _handle_rtcp_packet
    _LIVENESS_PATCHED = True
    log.info("对端存活检测已启用（RTCP 静默超时即回收僵尸会话）")
    return True


def set_pacer_ceiling(bps: int) -> bool:
    """设置 pacer 瞬时上限（bps）。由 manager 在会话增减时按最高码率刷新。

    IDR 帧约为平均码率的 3~5 倍：25Mbps 的 4K 源需要 ~100Mbps 的瞬时余量，
    否则关键帧会被限速摊到几百毫秒（观感：每到关键帧顿一下）。下限 30Mbps
    保证 1080p 档位仍有足够的突发余量（原实测 650Mbps 突发压到 30Mbps 即不丢包）。
    """
    new = max(30_000_000, int(bps))
    changed = new != _PACER_CEILING["bps"]
    _PACER_CEILING["bps"] = new
    return changed


def patch_remb_adaptive(floor_ratio: float = 0.6, min_floor: int = 1_500_000,
                        arm_after: float = 15.0, min_gap: float = 5.0,
                        min_delta: float = 0.2) -> bool:
    """允许浏览器的 REMB 带宽估计把编码码率**适度调低**（弱网自适应，有下限与节奏保护）。

    aiortc 原生逻辑（rtcrtpsender.RTCRtpSender._handle_rtcp_packet）：
        if getattr(self, "target_bitrate_override", None) is None:
            self.__encoder.target_bitrate = bitrate
    而本项目 session.attach() 在 target_bitrate>0 时**恒设** target_bitrate_override
    （原画档=源码率）→ REMB 分支永不生效 → 弱网下只会持续丢包/卡顿，不会降码率。

    但浏览器**建连初期的 REMB 估值极低**（实测：目标 4.5Mbps 的档位，浏览器头几秒只报
    1.66Mbps，之后才爬升到 4.5Mbps），照单全收会把画质打到地板上，且触发编码器重建。
    故加四道保护：
      1) `arm_after`：建连后 N 秒内的估值一律忽略（等它爬升稳定）；
      2) 下限 = max(min_floor, override * floor_ratio)：最低只降到菜单值的 60%，
         保证画质与编码器工作在合理区间；
      3) `min_gap`：两次调整至少间隔 5s，避免估值抖动引起码率/关键帧抖动；
      4) `min_delta`：变化小于 20% 不动（避免无意义的编码器重建）。
    真实弱网下这仍能把码率降下来（配合前端"丢包→回退 raw/HLS"兜底）。
    """
    global _REMB_PATCHED
    if _REMB_PATCHED:
        return False
    try:
        # 注意：新版 aiortc 把 RTCP 包类与工具都放在 aiortc.rtp（没有独立 rtcp 模块）
        from aiortc.rtcrtpsender import RTCRtpSender
        from aiortc.rtp import RTCP_PSFB_APP, unpack_remb_fci
    except Exception as e:  # pragma: no cover
        log.warning("REMB 自适应补丁跳过（aiortc 导入失败）: %s", e)
        return False

    _orig_handle = RTCRtpSender._handle_rtcp_packet

    async def _handle_rtcp_packet(self, packet):
        override = getattr(self, "target_bitrate_override", None)
        relaxed = False
        if override and getattr(packet, "fmt", None) == RTCP_PSFB_APP:
            try:
                now = time.monotonic()
                armed = getattr(self, "_remb_first_at", None)
                if armed is None:
                    self._remb_first_at = armed = now
                bitrate, ssrcs = unpack_remb_fci(packet.fci)
                encoder = getattr(self, "_RTCRtpSender__encoder", None)
                cur = int(getattr(encoder, "target_bitrate", 0) or override)
                floor = max(min_floor, int(int(override) * floor_ratio))
                last = getattr(self, "_remb_last_at", 0.0)
                if (self._ssrc in ssrcs
                        and now - armed >= arm_after          # 1) 过了爬升期
                        and now - last >= min_gap             # 3) 调整不要太频繁
                        and floor <= bitrate < int(override)  # 2) 在下限与菜单上限之间
                        and abs(bitrate - cur) / max(1, cur) >= min_delta):  # 4) 变化足够大
                    # 临时解除锁定，让原生 REMB 分支把 encoder.target_bitrate 调小
                    self.target_bitrate_override = None
                    self._remb_last_at = now
                    relaxed = True
                    log.info("REMB 自适应降码率: %d -> %d bps（下限 %d / 菜单上限 %d）",
                             cur, bitrate, floor, override)
            except Exception:
                pass
        try:
            return await _orig_handle(self, packet)
        finally:
            if relaxed:
                self.target_bitrate_override = override

    RTCRtpSender._handle_rtcp_packet = _handle_rtcp_packet
    _REMB_PATCHED = True
    log.info("REMB 弱网自适应已启用（建连 %ds 内忽略，下限 %.0f%%/%.1fMbps，最小间隔 %.0fs）",
             int(arm_after), floor_ratio * 100, min_floor / 1e6, min_gap)
    return True


def patch_nack_history(size: int = 1024) -> bool:
    """扩大 NACK 重传历史窗口（aiortc 默认仅 128 包）。

    一个 IDR 帧可产生 250+ 个 RTP 包，突发丢失时 128 的历史窗口根本覆盖不到
    早期包 → 浏览器请求重传却查不到 → 只能丢弃整个 GOP **→ 画面跳跃**。
    扩到 1024（约 1.3MB 待重传数据）可覆盖整帧突发。
    """
    global _NACK_PATCHED
    if _NACK_PATCHED:
        return False
    try:
        # 注意：sender/receiver 是 `from .rtp import RTP_HISTORY_SIZE`，
        # 名字已绑定到各自模块命名空间，三处都要改，只改源头无效。
        import aiortc.rtcrtpreceiver as _recv
        import aiortc.rtcrtpsender as _send
        import aiortc.rtp as _rtp
    except Exception as e:  # pragma: no cover
        log.warning("NACK 历史窗口补丁跳过（aiortc 导入失败）: %s", e)
        return False

    old = getattr(_rtp, "RTP_HISTORY_SIZE", None)
    _rtp.RTP_HISTORY_SIZE = size
    _send.RTP_HISTORY_SIZE = size
    _recv.RTP_HISTORY_SIZE = size
    _NACK_PATCHED = True
    log.info("NACK 重传历史窗口已扩大: %s -> %d", old, size)
    return True


def patch_nvenc(default_bitrate: int = 4_000_000, max_bitrate: int = 500_000_000) -> bool:
    """应用 NVENC 补丁，返回是否首次应用。

    - default_bitrate: 每个 WebRTC 会话默认目标码率（bps）
    - max_bitrate:     码率钳制上限（bps）。默认 500Mbps 等效"无限制"（远超
      NVENC 单路实际能力），支持前端自定义任意大小码率（kbps 输入）
    """
    global _PATCHED
    if _PATCHED:
        return False

    # 1) 放开码率上限，并调整默认码率。
    #    MAX_BITRATE 是 aiortc H264Encoder.target_bitrate 的钳制上限（setter clamp）
    h264.DEFAULT_BITRATE = default_bitrate
    h264.MAX_BITRATE = max_bitrate
    h264.MIN_BITRATE = 200_000

    # 2) 只协商 H264，避免走 VP8（CPU 编码）
    CODECS["video"] = [c for c in CODECS["video"] if c.name == "H264"]

    # 3) 用 h264_nvenc 替换 libx264
    def _encode_frame(self, frame: av.VideoFrame, force_keyframe: bool):
        if self.codec and (
            frame.width != self.codec.width
            or frame.height != self.codec.height
            or abs(self.target_bitrate - self.codec.bit_rate) / self.codec.bit_rate
            > 0.1
        ):
            self.buffer_data = b""
            self.buffer_pts = None
            self.codec = None

        # force_keyframe 来自 aiortc（PLI/FIR）；轨道侧也可预设 pict_type=I
        # （会话内 seek 换源后首帧强制 IDR），两者都要尊重，不能无条件清成 NONE
        if force_keyframe or frame.pict_type == av.video.frame.PictureType.I:
            frame.pict_type = av.video.frame.PictureType.I
        else:
            frame.pict_type = av.video.frame.PictureType.NONE

        if self.codec is None:
            self.codec = av.CodecContext.create("h264_nvenc", "w")
            self.codec.width = frame.width
            self.codec.height = frame.height
            self.codec.bit_rate = self.target_bitrate
            # NVENC 原生输入为 nv12，避免 yuv420p 平面转换（显著提升吞吐）
            self.codec.pix_fmt = "nv12"
            # 帧率跟随源：由 track 设置的帧时间基(1/fps)推导，支持原生帧率
            tb = frame.time_base
            fps = int(round(1.0 / tb)) if tb and tb.numerator else 30
            fps = max(min(fps, 120), 1)
            self.codec.framerate = fractions.Fraction(fps, 1)
            self.codec.time_base = fractions.Fraction(1, fps)
            # 低延迟：全零延迟调优 + CBR；预置用 p4（而非最初的 p1）——
            # p1 是最快的档位、画质/码率效率最差（同码率下明显更糊）；
            # 实测 1080p：p1=268fps、p3=271、p4=227、p5=166，而单路实时只需 30~60fps，
            # 即便 3 路 60fps 并发（180fps）p4 也够，故用 p4 换取明显更好的画质。
            # GOP 动态 = 2 秒一个关键帧（丢包后浏览器 PLI + 下个 IDR 在 2s 内自恢复）
            self.codec.options = {
                "preset": "p4",
                "tune": "ull",
                "zerolatency": "1",
                "rc": "cbr",
                "g": str(max(30, int(round(fps * 2.0)))),
                "bf": "0",
            }
            self.codec.profile = "high"

        data_to_send = b""
        for package in self.codec.encode(frame):
            data_to_send += bytes(package)
        if data_to_send:
            yield from self._split_bitstream(data_to_send)

    h264.H264Encoder._encode_frame = _encode_frame
    _PATCHED = True
    log.info("aiortc 已切换到 h264_nvenc 硬件编码 (默认 %s bps)", default_bitrate)
    return True


def patch_opus_fec(packet_loss: int = 10, dtx: bool = True) -> bool:
    """Opus 编码器开启 inband FEC 与 DTX，返回是否首次应用。

    - packet_loss: 预估丢包率(%)，libopus 按此分配 FEC 冗余（10 表示按 10% 丢包设计）
    - dtx: 静音不发包，降低带宽与拥塞（间接减少丢包）

    必须与 SDP fmtp 的 useinbandfec=1 配合，浏览器解码器才会消费 FEC 冗余数据。
    """
    global _OPUS_PATCHED
    if _OPUS_PATCHED:
        return False

    _orig_init = opus_codec.OpusEncoder.__init__

    def _init(self):
        _orig_init(self)
        self.codec.options = {
            "application": "voip",
            "fec": "1",                     # inband FEC：丢包时携带冗余
            "packet_loss": str(max(0, int(packet_loss))),
            "dtx": "1" if dtx else "0",     # 静音不发包
        }

    opus_codec.OpusEncoder.__init__ = _init
    _OPUS_PATCHED = True
    log.info("Opus 已开启 inband FEC (packet_loss=%s%%) dtx=%s", packet_loss, dtx)
    return True


def patch_udp_socket_buffer(sndbuf: int = 4 * 1024 * 1024,
                            rcvbuf: int = 4 * 1024 * 1024) -> bool:
    """放大 ICE 的 UDP socket 发送/接收缓冲，消除突发发包被内核静默丢弃。

    根因：aioice 只在 gather_candidates 里设了 SO_RCVBUF（256KB），**从未设
    SO_SNDBUF**，Windows 下其默认值仅 ~64KB。而 aiortc 的发送是"突发推模式"：
    一个 12Mbps 的 IDR 关键帧会被切成 30~50 个 RTP 包在几毫秒内连续
    transport.sendto() 打出（瞬时 ~70KB 远超 64KB 默认缓冲）。sendto 是异步
    非阻塞调用，缓冲满时内核**直接丢弃且不通知**，aiortc 无从得知也不会重传
    ——表现就是前端 getStats 看到的"爆发式丢包"（实测 2 秒丢 674 包，集中在
    关键帧附近），继而 GOP 内后续帧全部无法解码 → 画面停顿后跳帧。

    对比参照：同机同链路跑 20Mbps/60fps 的远程桌面（原生 C++ 实现）丢包为 0，
    说明链路本身健康，丢包由本进程的 socket 缓冲瓶颈造成。

    补丁位置选在 aioice 的 connection_made：Python 的 DatagramTransport 由
    selector 事件循环实现，其 get_extra_info("socket") 返回真实 socket，可
    直接 setsockopt。放在这里而非 gather_candidates，是为了覆盖**所有**新增
    的 host 协议（含 ICE restart / 多网卡候选），不必逐个改收集逻辑。

    - sndbuf: 发送缓冲（字节）。4MB 可吸收约 2800 个 1400B 包的突发，
      足以扛住单个 IDI 帧 + 数帧 P 帧的集中输出；仅占内核内存，无额外拷贝。
    - rcvbuf: 接收缓冲同值（该链路主要发，但 RTCP/NACK 反馈也走同 socket）。
    """
    global _SOCKBUF_PATCHED
    if _SOCKBUF_PATCHED:
        return False

    try:
        from aioice.ice import StunProtocol
    except Exception as e:  # pragma: no cover
        log.warning("UDP 缓冲补丁跳过（aioice 导入失败）: %s", e)
        return False

    import socket as _socket

    _orig_connection_made = StunProtocol.connection_made

    def _connection_made(self, transport):
        _orig_connection_made(self, transport)
        try:
            sock = transport.get_extra_info("socket")
            if sock is None:
                return
            sock.setsockopt(_socket.SOL_SOCKET, _socket.SO_SNDBUF, sndbuf)
            sock.setsockopt(_socket.SOL_SOCKET, _socket.SO_RCVBUF, rcvbuf)
            real_snd = sock.getsockopt(_socket.SOL_SOCKET, _socket.SO_SNDBUF)
            real_rcv = sock.getsockopt(_socket.SOL_SOCKET, _socket.SO_RCVBUF)
            log.info("ICE UDP 缓冲已放大: SNDBUF=%d RCVBUF=%d (请求 %d/%d)",
                     real_snd, real_rcv, sndbuf, rcvbuf)
        except Exception as e:  # pragma: no cover
            log.warning("设置 UDP 缓冲失败: %s", e)

    StunProtocol.connection_made = _connection_made
    _SOCKBUF_PATCHED = True
    log.info("aioice ICE UDP 缓冲补丁已应用 (SNDBUF=%d RCVBUF=%d)", sndbuf, rcvbuf)
    return True
