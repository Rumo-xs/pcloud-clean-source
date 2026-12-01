"""流水线编排：源 -> 超分引擎 -> 帧队列。

单一职责：在独立工作线程里跑「逐帧超分」循环，把最新一帧放进
LatestFrameQueue 供消费方（WebRTC track）拉取。

队列是单槽、最新优先（丢旧）：播放端永远看最新画面，天然适配实时推流。
"""

from __future__ import annotations

import logging
import queue
import threading
import time

from .superres import SuperResEngine
from .video_source import SourceReader

log = logging.getLogger("superres.pipeline")


class LatestFrameQueue:
    """线程安全的单槽队列：满时丢最旧，始终保留最新帧。"""

    def __init__(self, maxsize: int = 1):
        self._q = queue.Queue(maxsize=maxsize)

    def put(self, item):
        while self._q.full():
            try:
                self._q.get_nowait()
            except queue.Empty:
                break
        self._q.put(item)

    def get(self):
        return self._q.get()

    def empty(self):
        return self._q.empty()


class SuperResPipeline:
    def __init__(self, source: SourceReader, engine: SuperResEngine,
                 out_queue: LatestFrameQueue | None = None):
        self.source = source
        self.engine = engine
        self.out = out_queue or LatestFrameQueue(maxsize=1)
        self._stop = threading.Event()
        self._thread = None
        self.processed = 0
        self._start = None

    @classmethod
    def from_config(cls, cfg):
        src = SourceReader(cfg.source.uri, cfg.source.is_remote, cfg.stream.max_width)
        eng = SuperResEngine(
            cfg.model.path, cfg.model.scale, cfg.model.device, cfg.model.backend
        )
        return cls(src, eng)

    def start(self):
        self.engine.warmup()
        self._start = time.time()
        self._thread = threading.Thread(
            target=self._run, name="sr-pipeline", daemon=True
        )
        self._thread.start()
        log.info("流水线已启动")

    def stats(self) -> dict:
        elapsed = time.time() - self._start if self._start else 0
        fps = round(self.processed / elapsed, 1) if elapsed > 0 else 0.0
        return {"processed": self.processed, "fps": fps}

    def _run(self):
        try:
            for pts, frame in self.source.frames():
                if self._stop.is_set():
                    break
                try:
                    up = self.engine.run_frame(frame)
                except Exception as e:
                    log.warning("超分失败跳过帧 pts=%s: %s", pts, e)
                    continue
                self.out.put((pts, up))
                self.processed += 1
                if self.processed % 100 == 0:
                    log.info("已处理 %d 帧", self.processed)
        finally:
            self.source.close()
            log.info("流水线结束 (共 %d 帧)", self.processed)

    def stop(self):
        self._stop.set()
