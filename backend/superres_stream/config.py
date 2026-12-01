"""配置层：把 CLI / 默认值解析为类型化配置对象。

单一职责：
  - 用 argparse 定义命令行参数
  - 把参数组装成 dataclass 配置
  - 判断一个源 URI 是本地文件还是远程流（决定解码参数）

不做任何 IO、不加载模型、不启动服务。
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass


@dataclass
class SourceConfig:
    uri: str
    is_remote: bool


@dataclass
class ModelConfig:
    path: str
    scale: int = 2
    device: str = "cuda"
    backend: str = "auto"  # auto | torch | onnx


@dataclass
class StreamConfig:
    host: str = "0.0.0.0"
    port: int = 8080
    fps: int = 30
    max_width: int = 0  # 0 = 不限制输出宽度


@dataclass
class AppConfig:
    source: SourceConfig
    model: ModelConfig
    stream: StreamConfig


# 这些前缀视为远程流，需要加探测缓冲、用网络协议打开
_REMOTE_PREFIXES = (
    "http://",
    "https://",
    "rtsp://",
    "rtmp://",
    "udp://",
    "tcp://",
)


def is_remote_uri(uri: str) -> bool:
    return uri.lower().startswith(_REMOTE_PREFIXES)


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="superres_stream",
        description="PC 端 ESPCN 超分 + WebRTC 推流到手机",
    )
    p.add_argument("--source", required=True,
                   help="本地视频文件或远程流地址 (http/rtsp/rtmp)")
    p.add_argument("--model", required=True,
                   help="ESPCN 权重文件: .pth (PyTorch) 或 .onnx")
    p.add_argument("--scale", type=int, default=2, choices=(2, 3, 4),
                   help="放大倍数，需与模型训练时一致")
    p.add_argument("--device", default="cuda",
                   help="PyTorch 设备: cuda / cpu")
    p.add_argument("--backend", default="auto", choices=("auto", "torch", "onnx"),
                   help="强制模型后端，默认按扩展名自动判断")
    p.add_argument("--host", default="0.0.0.0", help="WebRTC 信令监听地址")
    p.add_argument("--port", type=int, default=8080, help="WebRTC 信令监听端口")
    p.add_argument("--fps", type=int, default=30, help="输出帧率(仅用于时间戳)")
    p.add_argument("--max-width", type=int, default=0,
                   help="限制输出宽度(像素)，0=不限制，用于防手机过载")
    return p


def config_from_args(args: argparse.Namespace) -> AppConfig:
    return AppConfig(
        source=SourceConfig(
            uri=args.source,
            is_remote=is_remote_uri(args.source),
        ),
        model=ModelConfig(
            path=args.model,
            scale=args.scale,
            device=args.device,
            backend=args.backend,
        ),
        stream=StreamConfig(
            host=args.host,
            port=args.port,
            fps=args.fps,
            max_width=args.max_width,
        ),
    )


def validate(cfg: AppConfig) -> list[str]:
    """返回问题列表（空=通过）。纯校验，不引入重依赖。"""
    issues: list[str] = []
    if cfg.model.scale not in (2, 3, 4):
        issues.append(f"scale 应为 2/3/4，当前为 {cfg.model.scale}")
    if not (1 <= cfg.stream.port <= 65535):
        issues.append(f"port 超出范围: {cfg.stream.port}")
    if cfg.stream.fps <= 0:
        issues.append("fps 必须为正数")
    if cfg.stream.max_width < 0:
        issues.append("max-width 不能为负")
    return issues


def summary(cfg: AppConfig) -> str:
    return (
        f"源={cfg.source.uri}({'远程' if cfg.source.is_remote else '本地'}) | "
        f"模型={cfg.model.path}(scale={cfg.model.scale}, {cfg.model.backend}) | "
        f"推流={cfg.stream.host}:{cfg.stream.port} fps={cfg.stream.fps}"
    )
