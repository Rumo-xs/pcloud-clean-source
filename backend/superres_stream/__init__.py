"""PC 端 ESPCN 超分 + WebRTC 推流到手机。

运行方式（从仓库根目录）：
    python -m backend.superres_stream.main \
        --source video.mp4 --model espcn_x2.pth --scale 2

手机端浏览器打开 http://<电脑IP>:8080 即可观看超分后的实时画面。
"""

__all__ = ["config", "video_source", "superres", "pipeline", "webrtc_track", "webrtc_server", "main"]
