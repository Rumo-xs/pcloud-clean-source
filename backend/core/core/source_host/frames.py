"""NDJSON 线格式：编解码 + 在途请求的响应槽（无进程、无 IO 策略）。

单独成模块的理由：线格式（一行一 JSON、UTF-8、`\\n` 结尾、无 BOM/无 `\\r`）
是协议规范 §1.1 的硬约定，而进程生命周期是另一件事 —— 拆开后
`transport_stdio` 只回答"何时起停进程、帧怎么归位"，本模块只回答"字节长什么样"。
"""
from __future__ import annotations

import json
import queue


def decode_frame(raw) -> str:
    """帧解码：UTF-8 优先，失败回退本地编码（cp936）。

    与 `plugin/runner.decode_output` 同因同治 —— Windows 下 Python 的 stdout
    被重定向到管道时不走 UTF-8。宿主已给子进程注入 `PYTHONIOENCODING=utf-8`
    / `PYTHONUTF8=1`，此处只是兜底（否则一个中文字段就整帧变成替换字符）。
    """
    if not raw:
        return ''
    if isinstance(raw, str):
        return raw
    for enc in ('utf-8', 'gbk', 'cp936'):
        try:
            return raw.decode(enc)
        except (UnicodeDecodeError, LookupError):
            continue
    return raw.decode('utf-8', errors='replace')


def encode_frame(obj) -> bytes:
    """帧编码：紧凑 JSON + `\\n`，`ensure_ascii=False`（中文不转义，便于肉眼排错）。"""
    line = json.dumps(obj, ensure_ascii=False, separators=(',', ':')) + '\n'
    return line.encode('utf-8')


class Waiter:
    """一个在途请求的响应槽。

    用单元素队列而非 Event：**迟到的响应必须能安全丢弃**（请求已超时）
    而不是抛异常或永久占位；相反，同 id 重复响应也只保留第一条。
    """

    __slots__ = ('_q',)

    def __init__(self):
        self._q: queue.Queue = queue.Queue(maxsize=1)

    def put(self, item) -> None:
        try:
            self._q.put_nowait(item)
        except queue.Full:
            pass

    def get(self, timeout: float):
        try:
            return self._q.get(timeout=max(0.1, timeout))
        except queue.Empty:
            return None
