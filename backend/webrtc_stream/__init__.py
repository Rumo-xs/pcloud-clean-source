"""WebRTC 帧级直推测试模块。

独立于现有 HLS 播放链路：NVDEC 硬解 → NVENC 硬编 → WebRTC(UDP) 帧级推送，
用于验证低延迟播放效果，不影响现有 /hls_play 等功能。

对外入口：WebRTCStreamManager（由 web_main 启动后台信令服务）。
"""
from .manager import WebRTCStreamManager

__all__ = ['WebRTCStreamManager']
