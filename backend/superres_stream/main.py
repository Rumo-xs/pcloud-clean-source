"""入口：装配 config -> pipeline -> WebRTC server 并运行。

单一职责：解析命令行、构建流水线、启动信令服务，并在退出时干净关闭。
"""

from __future__ import annotations

import logging

from aiohttp import web

from .config import build_parser, config_from_args, validate, summary
from .pipeline import SuperResPipeline
from .webrtc_server import create_app


def main(argv=None):
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    args = build_parser().parse_args(argv)
    cfg = config_from_args(args)

    issues = validate(cfg)
    if issues:
        for it in issues:
            logging.warning("配置告警: %s", it)
    logging.info(summary(cfg))

    pipeline = SuperResPipeline.from_config(cfg)
    pipeline.start()

    app = create_app(pipeline, fps=cfg.stream.fps)
    web.run_app(
        app,
        host=cfg.stream.host,
        port=cfg.stream.port,
        access_log=None,
    )


if __name__ == "__main__":
    main()
