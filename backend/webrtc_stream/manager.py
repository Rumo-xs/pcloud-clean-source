"""WebRTC 帧级直推管理：后台 asyncio 线程 + aiohttp 信令服务。

单一职责：
  - 在独立后台线程运行 asyncio 事件循环与 aiohttp 信令服务
  - 提供线程安全 create_token() 供 Flask 路由申请播放 token（绑定真实视频路径与播放参数）
  - /offer：校验 token → 创建 Session（视频 NVDEC + 音频软解 + NVENC 硬编）→ SDP 交换
  - /seek：会话内换源（轨道 swap_source + 强制 IDR，RTP 时间戳连续，浏览器无感）
  - /stats：实时统计（连接数、会话、帧率）
  - 会话池并发上限 + 空闲超时回收，防 GPU 会话堆积

与现有 HLS 播放链路完全独立，HLS 仍作回退通道。
"""
from __future__ import annotations

import asyncio
import logging
import os
import threading
import time

from aiohttp import web
from aiortc import RTCPeerConnection, RTCSessionDescription
from aiortc.rtcconfiguration import RTCConfiguration

from .patches import (patch_nvenc, patch_opus_fec, patch_udp_socket_buffer,
                      patch_rtp_pacer, patch_nack_history, patch_remb_adaptive,
                      patch_peer_liveness, set_pacer_ceiling)
from .sdp import enable_opus_fec
from .session import Session

log = logging.getLogger("webrtc_stream.manager")

_DEFAULT_PORT = 8090
_TOKEN_TTL = 3600
# 对端 RTCP 静默多久判定"浏览器已离开"：浏览器约 1s 发一次 RR，
# 20s 静默（留给网络抖动 20 倍余量）即可安全回收僵尸会话。
_PEER_SILENCE_TIMEOUT = 20.0

# 信令服务跨域：播放页(5000) 与信令服务(8090) 不同源，需 CORS。
# allowed_origins: 来源前缀白名单，["*"] 表示全部放行（token 鉴权兜底）。
# X-CSRF-Token 一并放行：播放页 csrf_guard 曾对全局 fetch 注入该头，预检只认
# Content-Type 会导致浏览器拦截实际 POST（WebRTC 建连失败回退 raw 的根因）；
# guard 已改为同源才注入，这里保留放行作双保险。
_DEFAULT_CORS_HEADERS = {
    "Access-Control-Allow-Methods": "POST, GET, OPTIONS",
    "Access-Control-Allow-Headers": "Content-Type, X-CSRF-Token",
    "Access-Control-Max-Age": "86400",
}


@web.middleware
async def _cors_middleware(request: web.Request, handler):
    if request.method == "OPTIONS":
        return web.Response(status=204, headers=request.app["cors_headers"])
    response = await handler(request)
    for key, value in request.app["cors_headers"].items():
        response.headers[key] = value
    return response


class WebRTCStreamManager:
    def __init__(self, port: int = _DEFAULT_PORT, fps: float = 30.0,
                 default_bitrate: int = 4_000_000, max_sessions: int = 3,
                 idle_timeout: int = 30, host: str = "127.0.0.1",
                 allowed_origins: list | None = None):
        self.port = port
        self.default_fps = fps
        self.default_bitrate = default_bitrate
        self.max_sessions = max(1, int(max_sessions))
        self.idle_timeout = max(5, int(idle_timeout))
        # 暂停会话的独立超时：暂停会主动停源 → video_source.done 变 True，
        # 若沿用 idle_timeout(30s) 会被 reaper 当成"播放结束"回收，用户恢复时
        # 只能降级重建会话（多一次黑屏/重新协商）。暂停是正常操作而非异常，
        # 故给更宽裕的保留窗口；超时后仍回收以释放资源（前端会自动降级重建）。
        self.paused_timeout = max(180, self.idle_timeout * 6)
        self.host = host
        self.started = False
        self._lock = threading.Lock()
        self._tokens: dict[str, dict] = {}   # token -> {username, path, params, time}
        self._sessions: dict[str, Session] = {}  # token -> Session
        self._pcs: set = set()
        self._loop: asyncio.AbstractEventLoop | None = None
        self._thread: threading.Thread | None = None
        self._runner = None
        self._site = None
        self._cors_headers = dict(_DEFAULT_CORS_HEADERS)
        self._cors_headers["Access-Control-Allow-Origin"] = "*" if not allowed_origins else ", ".join(allowed_origins)
        self.total_connections = 0
        self._boot = time.time()

    # ---------- 生命周期 ----------
    def start(self) -> bool:
        """启动后台信令线程（幂等）。首次启动时应用 NVENC 与 Opus FEC 补丁。"""
        if self.started:
            return True
        patch_nvenc(default_bitrate=self.default_bitrate)
        patch_opus_fec()
        # UDP socket 缓冲必须在建连前放大：aioice 默认不设 SO_SNDBUF，
        # Windows 下 ~64KB 扛不住 IDR 帧的突发发送，会被内核静默丢包。
        patch_udp_socket_buffer()
        # RTP 发包平滑 + NACK 历史扩容：WebRTC(UDP) 丢包跳跃的治本修复。
        # 必须在 _raise_timer_resolution() 之后调用——pacer 依赖 1ms 级定时器
        # 精度，未提升时 asyncio.sleep 会退化成 ~15.6ms 导致过度限速。
        self._raise_timer_resolution()
        patch_rtp_pacer()
        patch_nack_history()
        # 弱网自适应：允许 REMB 把码率降下来（画质菜单值作为上限）。
        # 没有它时下面 session.attach 设定的 target_bitrate_override 会让
        # aiortc 完全忽略浏览器的带宽估计 → 弱网只能持续丢包，不会降码率。
        patch_remb_adaptive()
        # 对端存活检测：aiortc 无 ICE consent，浏览器刷新/关页后服务端仍以为"连接中"，
        # 僵尸会话会一直解码+编码（占 GPU、抢带宽、拖慢真正在播的会话）
        patch_peer_liveness()
        self._loop = asyncio.new_event_loop()
        self._thread = threading.Thread(
            target=self._run_loop, name="webrtc-signaling", daemon=True
        )
        self._thread.start()
        self.started = True
        log.info("WebRTC 信令服务启动 (%s:%s, 并发上限 %d)",
                 self.host, self.port, self.max_sessions)
        return True

    @staticmethod
    def _raise_timer_resolution() -> None:
        """Windows 定时器粒度默认 ~15.6ms，会把 asyncio.sleep 放大，限制高帧率推流。
        timeBeginPeriod(1) 提升到 1ms 精度。"""
        if os.name != "nt":
            return
        try:
            import ctypes
            ctypes.windll.winmm.timeBeginPeriod(1)
        except Exception:
            pass

    def stop(self) -> None:
        if not self.started:
            return
        self.started = False
        if self._loop is not None:
            try:
                self._loop.call_soon_threadsafe(self._loop.stop)
            except Exception:
                pass
        log.info("WebRTC 信令服务已停止")

    def _run_loop(self) -> None:
        asyncio.set_event_loop(self._loop)
        app = web.Application(middlewares=[_cors_middleware])
        app["mgr"] = self
        app["cors_headers"] = self._cors_headers
        app.router.add_post("/offer", self._offer)
        app.router.add_post("/seek", self._seek)
        app.router.add_post("/pause", self._pause)
        app.router.add_get("/stats", self._stats)
        app.router.add_post("/clear", self._clear)
        self._runner = web.AppRunner(app)
        self._loop.run_until_complete(self._runner.setup())
        self._site = web.TCPSite(self._runner, self.host, self.port)
        self._loop.run_until_complete(self._site.start())
        self._loop.create_task(self._reaper_loop())
        self._loop.run_forever()

    # ---------- Flask 侧接口（线程安全） ----------
    def create_token(self, username: str, path: str, params: dict | None = None) -> str:
        import uuid
        token = uuid.uuid4().hex
        with self._lock:
            self._tokens[token] = {
                "username": username,
                "path": path,
                "params": dict(params or {}),
                "time": time.time(),
            }
        return token

    def get_status(self) -> dict:
        with self._lock:
            sessions = len(self._sessions)
        return {
            "started": self.started,
            "host": self.host,
            "port": self.port,
            "max_sessions": self.max_sessions,
            "total_connections": self.total_connections,
            "active_sessions": sessions,
            "uptime": round(time.time() - self._boot, 1),
        }

    # ---------- 信令 ----------
    def _valid_token(self, token: str) -> dict | None:
        with self._lock:
            entry = self._tokens.get(token)
            if not entry:
                return None
            if time.time() - entry["time"] > _TOKEN_TTL:
                self._tokens.pop(token, None)
                return None
            return dict(entry)

    async def _offer(self, request: web.Request) -> web.Response:
        params = await request.json()
        token = (params or {}).get("token")
        entry = self._valid_token(token or "")
        if not entry:
            return web.json_response({"error": "token 无效或已过期"}, status=403)
        if token in self._sessions:
            return web.json_response({"error": "该 token 已建立会话"}, status=409)

        # 画质切换采用"整会话重建"（新 token + 新 pc；seek 已改为会话内换源，不走这里）：
        # 同用户+同视频源的旧会话必然已废弃，先释放其并发槽，避免泄漏会话
        # 占满 max_sessions 导致后续重建 /offer 503（旧会话的 connectionstatechange
        # 不总是触发，reaper 兜底又依赖空闲判定，重建频繁时会累积）。
        replaced = [
            tok for tok, s in list(self._sessions.items())
            if tok != token and s.username == entry["username"] and s.path == entry["path"]
        ]
        for tok in replaced:
            await self._cleanup(tok)
        if replaced:
            log.info("重建会话：释放同源旧会话 %d 个 (%s)",
                     len(replaced), entry["path"])

        # 并发会话上限：达到上限拒绝新会话，前端回退 HLS
        if len(self._sessions) >= self.max_sessions:
            return web.json_response(
                {"error": "WebRTC 并发会话已达上限，请使用 HLS", "code": "SESSION_LIMIT"},
                status=503,
            )

        offer = RTCSessionDescription(sdp=params["sdp"], type=params["type"])
        # 关键：禁用 STUN！aiortc 的 RTCIceGatherer 默认用 Google STUN
        # (stun.l.google.com:19302) 做 srflx 候选，本机/局域网无 NAT 穿越需求，
        # 外网 STUN 超时会卡住 setLocalDescription 约 5 秒（秒开 5s 瓶颈根因）。
        # iceServers=[] 只收集 host 候选，实测 SDP 交换 5031ms → 10ms。
        pc = RTCPeerConnection(configuration=RTCConfiguration(iceServers=[]))
        self._pcs.add(pc)

        # 帧率/分辨率/起点等参数由 Session 内部解析（元数据探测也在 Session 内，
        # 不再重复开容器）；码率由 NVENC 补丁统一控制
        session = Session(token, entry["username"], entry["path"], dict(entry["params"]))
        session.attach(pc)
        self._sessions[token] = session
        self.total_connections += 1
        self._refresh_pacer_ceiling()

        @pc.on("connectionstatechange")
        async def _on_state():
            st = pc.connectionState
            # disconnected 是**可自愈**的中间态（ICE 抖动/短暂丢包/切网），
            # 立即清理会让前端误降级到 raw/转码（画质变差 + 重新缓冲）。
            # 给 5 秒宽限，期间恢复 connected 则自动撤销；failed/closed 不可自愈。
            if st in ("failed", "closed"):
                await self._cleanup(token)
            elif st == "disconnected":
                async def _grace_check():
                    await asyncio.sleep(5)
                    if token in self._sessions and pc.connectionState == "disconnected":
                        log.info("ICE 断开 5s 未恢复，回收会话 %s", token[:8])
                        await self._cleanup(token)
                asyncio.ensure_future(_grace_check())

        t_offer = time.time()
        try:
            await pc.setRemoteDescription(offer)
            answer = await pc.createAnswer()
            await pc.setLocalDescription(answer)
            t_ice0 = time.time()
            await self._wait_ice_gather(pc)
            t_ice = time.time() - t_ice0
        except Exception as e:
            # SDP 协商失败必须回收：否则 session/pc 残留在 _sessions/_pcs 里，
            # 白占并发槽（max_sessions 很小，几次失败后所有新会话都 503）
            log.error("SDP 协商失败 token=%s: %s", token[:8], e)
            await self._cleanup(token)
            return web.json_response({"error": "SDP 协商失败: %s" % e}, status=500)

        # 抗丢包：answer 的 opus fmtp 强制 useinbandfec=1（配合编码器 inband FEC，
        # 浏览器解码器才会消费冗余数据）；NACK 由浏览器 offer 的 rtcp-fb 自然协商
        sdp = enable_opus_fec(pc.localDescription.sdp)
        if sdp != pc.localDescription.sdp:
            pc.localDescription.sdp = sdp

        log.info("WebRTC 会话建立 user=%s 源=%s fps=%.1f SDP耗时=%.0fms ICE收集=%.0fms",
                 entry["username"], entry["path"], session.target_fps,
                 (time.time() - t_offer) * 1000, t_ice * 1000)
        return web.json_response({
            "sdp": sdp,
            "type": pc.localDescription.type,
            "metadata": session.metadata,
            "fps": session.target_fps,
        })

    async def _seek(self, request: web.Request) -> web.Response:
        params = await request.json()
        token = (params or {}).get("token")
        position = float((params or {}).get("position", 0) or 0)
        session = self._sessions.get(token or "")
        if not session:
            return web.json_response({"error": "会话不存在或已关闭"}, status=404)
        # seek 要开容器/启停解码线程（百毫秒级阻塞），放执行器避免卡住事件循环
        loop = asyncio.get_event_loop()
        await loop.run_in_executor(None, session.seek, position)
        return web.json_response({"success": True, "position": position})

    async def _pause(self, request: web.Request) -> web.Response:
        """暂停/恢复推流信令。

        body: {token, paused: true|false, position?: float}
          - paused=true  冻结内容时钟 + 解码背压停住（省 GPU/CPU/带宽），轨道发末帧/静音
          - paused=false 解除冻结，内容从暂停点无缝续播（不换源）；仅当服务端并不处于
                         暂停态（信令丢失）时才用 position 重建解码源对齐
        浏览器 `<video>` 暂停**不会**通知服务端（MediaStream 语义），必须由前端显式调用，
        否则暂停期间服务端会一直白跑解码+编码+推流。
        """
        params = await request.json()
        params = params or {}
        token = params.get("token")
        paused = bool(params.get("paused"))
        position = float(params.get("position", 0) or 0)
        session = self._sessions.get(token or "")
        if not session:
            return web.json_response({"error": "会话不存在或已关闭"}, status=404)
        # resume 可能退回 seek（开容器/启停解码线程，百毫秒级阻塞），放执行器避免卡事件循环
        loop = asyncio.get_event_loop()
        result = "paused"
        if paused:
            await loop.run_in_executor(None, session.pause)
        else:
            result = await loop.run_in_executor(None, session.resume, position)
        return web.json_response({"success": True, "paused": paused,
                                  "result": result, "position": position})

    async def _stats(self, request: web.Request) -> web.Response:
        stats = {"total_connections": self.total_connections, "sessions": []}
        now = time.time()
        for token, s in list(self._sessions.items()):
            src = s.video_source
            trk = s.video_track
            stats["sessions"].append({
                "token": token[:8],
                "user": s.username,
                "processed": src.processed if src else 0,
                "dec_fps": src.fps if src else 0,
                "sent": trk.sent if trk else 0,
                "elapsed": round(now - s.created_at, 1),
                "idle": round(now - s.last_active, 1),
                "size": f"{src.video_width}x{src.video_height}" if src else "0x0",
                "has_audio": s.audio_source is not None,
                "error": src.error if src else None,
            })
        return web.json_response(stats)

    async def _clear(self, request: web.Request) -> web.Response:
        """强制清理所有会话（运维/测试用），释放被泄漏会话占满的并发槽。"""
        tokens = list(self._sessions.keys())
        for token in tokens:
            await self._cleanup(token)
        return web.json_response({"success": True, "cleared": len(tokens)})

    # ---------- 清理与回收 ----------
    async def _cleanup(self, token: str) -> None:
        session = self._sessions.pop(token, None)
        with self._lock:
            self._tokens.pop(token, None)
        if session:
            await session.close()
        if session and session.pc in self._pcs:
            self._pcs.discard(session.pc)
        if session:
            self._refresh_pacer_ceiling()
        log.info("cleanup token=%s 已清理", token[:8] if token else "-")

    def _refresh_pacer_ceiling(self) -> None:
        """按当前活跃会话的最高码率刷新 pacer 瞬时上限。

        IDR 帧约为平均码率的 3~5 倍：固定 30Mbps 上限会把 4K/高码率源的关键帧
        摊到几百毫秒（每到关键帧顿一下）。取 4 倍余量，下限 30Mbps。
        """
        peak = max([s.target_bitrate for s in self._sessions.values()] or [0])
        if set_pacer_ceiling(peak * 4):
            log.info("pacer 瞬时上限已刷新: %d Mbps（会话最高码率 %d bps）",
                     max(30_000_000, peak * 4) // 1_000_000, peak)

    async def _reaper_loop(self) -> None:
        """定期回收：已结束/异常的会话 + 从未推流的死会话 + 过期 token。

        正常推流时源未结束(done=False)且已发送帧(sent>0)，绝不回收，避免误杀正在播放的会话。
        死会话判据：浏览器从未真正建连/已断开（sent 一直为 0），aiortc 的
        connectionState 在从未 connected 时不会变 disconnected（无 consent 检查），
        无法靠 connectionstatechange 清理，必须由 reaper 兜底。
        """
        while True:
            await asyncio.sleep(15)
            now = time.time()
            for token, session in list(self._sessions.items()):
                src_done = bool(session.video_source and session.video_source.done)
                trk = session.video_track
                sent = trk.sent if trk else 0
                pc = session.pc
                pc_state = ""
                try:
                    pc_state = pc.connectionState if pc else ""
                except Exception:
                    pass
                elapsed = now - session.created_at
                idle = now - session.last_active
                # 0) 暂停会话单独判定：暂停期间解码源仍在（只是被背压停住），
                #    不能用 done 判断，用 paused_timeout（更宽裕）保留，恢复无需重建会话。
                if session.paused:
                    if idle > self.paused_timeout or (
                            pc_state in ("disconnected", "failed", "closed") and idle > 5):
                        log.info("回收暂停/断连会话 %s idle=%.0fs state=%s",
                                 token[:8], idle, pc_state)
                        await self._cleanup(token)
                    continue
                # 1) 已显式关闭 / 源播放完(或异常)且空闲超时
                if session.closed or (src_done and idle > self.idle_timeout):
                    await self._cleanup(token)
                    continue
                # 2) 从未推流且超过建连宽限期（浏览器未成功建连/连接已断的死会话）
                if sent == 0 and elapsed > 45 and pc_state != "connected":
                    log.info("回收死会话(从未推流) %s sent=0 elapsed=%.0fs",
                             token[:8], elapsed)
                    await self._cleanup(token)
                    continue
                # 3) 连接已断开/失败/关闭的兜底（正常 connected 会话不受影响）
                if pc_state in ("disconnected", "failed", "closed") and idle > 5:
                    log.info("回收断连会话 %s state=%s", token[:8], pc_state)
                    await self._cleanup(token)
                    continue
                # 4) 对端存活兜底：浏览器刷新/关页后 aiortc 的 connectionState 常停在
                #    connected（无 ICE consent），只能靠"RTCP 静默"判定对端已离开。
                #    不回收的话僵尸会话会一直解码+编码，抢 GPU 与带宽、拖糊真正在播的会话。
                peer_idle = self._peer_idle(session)
                if peer_idle is not None and elapsed > 30 and peer_idle > _PEER_SILENCE_TIMEOUT:
                    log.info("对端已静默 %.0fs（无任何 RTCP），回收僵尸会话 %s",
                             peer_idle, token[:8])
                    await self._cleanup(token)
            with self._lock:
                for token in [k for k, e in self._tokens.items()
                              if now - e["time"] > _TOKEN_TTL]:
                    self._tokens.pop(token, None)

    @staticmethod
    def _peer_idle(session) -> float | None:
        """对端最近一次 RTCP 距今秒数；None = 尚无记录（不能判定）。

        取所有 sender 里**最新**的时间戳（= 最小 idle）：只要有一个 sender 还在收
        RTCP 就说明对端活着，避免误杀。
        """
        pc = getattr(session, "pc", None)
        if pc is None:
            return None
        idle = []
        try:
            for sender in pc.getSenders():
                ts = getattr(sender, "_last_peer_rtcp", None)
                if ts:
                    idle.append(time.monotonic() - ts)
        except Exception:
            return None
        return min(idle) if idle else None

    @staticmethod
    async def _wait_ice_gather(pc: RTCPeerConnection, timeout: float = 0.3) -> None:
        """等首个本地 host 候选即可返回，不必等 complete。

        iceServers=[] 时只收集 host 候选，首个候选毫秒级立即可用；等 complete
        反而要多等 srflx/relay 探测的失败超时，白增首帧延迟（旧版曾因
        等 complete 出现 ICE 收集 10s）。
        """
        if pc.iceGatheringState == "complete":
            return
        loop = asyncio.get_event_loop()
        future = loop.create_future()

        @pc.on("icecandidate")
        def _on_candidate(candidate):
            if candidate is not None and not future.done():
                future.set_result(None)

        @pc.on("icegatheringstatechange")
        def _on_state():
            if pc.iceGatheringState == "complete" and not future.done():
                future.set_result(None)

        try:
            await asyncio.wait_for(future, timeout=timeout)
        except asyncio.TimeoutError:
            log.warning("ICE 候选收集超时(%ss)，仍返回当前 SDP", timeout)
