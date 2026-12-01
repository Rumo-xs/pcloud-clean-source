"""WebRTC 信令服务（aiohttp）+ 手机播放页。

单一职责：
  - GET  /           提供手机端 phone.html
  - POST /offer      收到手机发来的 SDP offer，建立 PeerConnection，
                     挂上超分轨道，完成 SDP 交换并等待 ICE 收集后返回 answer

局域网下只需 host candidate 即可连通，足够家用场景。
"""

from __future__ import annotations

import asyncio
import logging
import os

from aiohttp import web
from aiortc import RTCPeerConnection, RTCSessionDescription

from .pipeline import SuperResPipeline
from .webrtc_track import SuperResVideoTrack

log = logging.getLogger("superres.server")

_PCS = set()
_HTML = os.path.join(os.path.dirname(__file__), "phone.html")


async def _index(request: web.Request) -> web.Response:
    return web.FileResponse(_HTML)


async def _stats(request: web.Request) -> web.Response:
    pipeline: SuperResPipeline = request.app["pipeline"]
    return web.json_response({"pipeline": pipeline.stats(), "pcs": len(_PCS)})


async def _offer(request: web.Request) -> web.Response:
    params = await request.json()
    offer = RTCSessionDescription(sdp=params["sdp"], type=params["type"])

    pc = RTCPeerConnection()
    _PCS.add(pc)

    pipeline: SuperResPipeline = request.app["pipeline"]
    track = SuperResVideoTrack(pipeline.out, fps=request.app["fps"])
    pc.addTrack(track)

    await pc.setRemoteDescription(offer)
    answer = await pc.createAnswer()
    await pc.setLocalDescription(answer)
    await _wait_ice_gather(pc)

    return web.json_response(
        {"sdp": pc.localDescription.sdp, "type": pc.localDescription.type}
    )


async def _wait_ice_gather(pc: RTCPeerConnection, timeout: float = 10.0):
    """阻塞到 ICE 收集完成（局域网 host candidate 足够）。"""
    if pc.iceGatheringState == "complete":
        return
    future = asyncio.get_event_loop().create_future()

    @pc.on("icegatheringstatechange")
    def _on_state():
        if pc.iceGatheringState == "complete" and not future.done():
            future.set_result(None)

    try:
        await asyncio.wait_for(future, timeout=timeout)
    except asyncio.TimeoutError:
        log.warning("ICE 收集超时(%ss)，仍返回当前 SDP", timeout)


async def _on_shutdown(app: web.Application):
    pipeline: SuperResPipeline = app["pipeline"]
    pipeline.stop()
    for pc in list(_PCS):
        await pc.close()
    _PCS.clear()


def create_app(pipeline: SuperResPipeline, fps: int) -> web.Application:
    app = web.Application()
    app["pipeline"] = pipeline
    app["fps"] = fps
    app.router.add_get("/", _index)
    app.router.add_get("/stats", _stats)
    app.router.add_post("/offer", _offer)
    app.on_shutdown.append(_on_shutdown)
    return app
