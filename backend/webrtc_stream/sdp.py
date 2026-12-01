"""SDP 辅助：把 answer 里 opus 的 fmtp 参数强制 useinbandfec=1。

codec 名（opus）只在 a=rtpmap:PT opus/... 行出现，fmtp 行只有 PT 号，
需先按 rtpmap 找出 opus 的 payload type，再改对应 fmtp 行；
浏览器 offer 的 opus fmtp 通常自带 useinbandfec=0（改 1），
aiortc 客户端不带 fmtp 时补一行（保证任何对端都协商 FEC）。
"""
from __future__ import annotations

import re

_OPUS_RTPMAP = re.compile(r"a=rtpmap:(\d+) opus/")
_OPUS_FMTP = re.compile(r"a=fmtp:(\d+)")


def enable_opus_fec(sdp: str) -> str:
    """返回把 opus fmtp 置为 useinbandfec=1 的 SDP（无 fmtp 时补一行）。"""
    opus_pts = set()
    for line in sdp.split("\r\n"):
        m = _OPUS_RTPMAP.match(line)
        if m:
            opus_pts.add(m.group(1))
    if not opus_pts:
        return sdp

    lines = sdp.split("\r\n")
    missing = set(opus_pts)  # 尚未见到 fmtp 的 opus PT
    out = []
    for line in lines:
        m = _OPUS_FMTP.match(line)
        if m and m.group(1) in opus_pts:
            missing.discard(m.group(1))
            if "useinbandfec=" in line:
                line = re.sub(r"useinbandfec=\d+", "useinbandfec=1", line)
            else:
                line = line + ";useinbandfec=1"
        out.append(line)
    # opus 缺 fmtp 行：在 rtpmap 行后补一条（answer 侧保证 FEC 协商）
    if missing:
        result = []
        for line in out:
            result.append(line)
            m = _OPUS_RTPMAP.match(line)
            if m and m.group(1) in missing:
                result.append(f"a=fmtp:{m.group(1)} useinbandfec=1")
                missing.discard(m.group(1))
        out = result
    return "\r\n".join(out)