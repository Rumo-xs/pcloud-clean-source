"""source_host —— 外部影视源协议 v1 的通用适配层（**无 flask 依赖**）。

协议规范：`docs/外部影视源插件协议规范_v1_2026-09-18.md`

分层（自下而上，逐层只依赖下一层）：
    coerce.py           类型强制原语（text/number/url/item_id_ok）      ← 纯函数
    protocol.py         方法表 / 错误码 / 超时 / 三路能力交集 / 虚拟 URI  ← 纯数据
    frames.py           NDJSON 编解码 + 在途请求响应槽                   ← 纯字节
    ssrf_guard.py       scheme 白名单 + DNS 逐地址校验 + 重定向重校验     ← 纯判定
    signing.py          HMAC 播放/图片令牌（入口令牌 + 子引用）           ← 纯密码学
    hls.py              HLS 播放列表逐条 URI 改写（无 IO，可单测）
    manifest.py         v1 插件发现与 plugin.json 解析                    ← 纯文件系统
    validator.py        列表/表单契约归一（Item / 分页 / filters）
    contracts.py        详情/播放/预览契约归一（Detail / Playable / Preview）
    transport_stdio.py  NDJSON 帧读写 + 进程生命周期 + 按 id 归位
    session.py          单插件会话：握手 / 调用 / 熔断 / 预热
    pool.py             会话池 + 空闲回收（进程退出兜底关闭）
    fetch.py            带安全校验的上游取回（封面代理与播放代理共用）

为什么不复用 `backend/api/plugin/runner.py`：runner 是"一次性 argv 调用 +
整体解析单个 JSON 信封"的 legacy 契约；v1 插件是长驻进程，且响应前会先吐
`$/log` 通知帧 —— 用 `run_json()` 读必然帧错位（详见 transport_stdio）。

使用：路由层只碰 `manifest.discover()` / `manifest.get()` / `pool.get_session()`
/ `validator.*` / `contracts.*` / `fetch.*` / `signing.*`，
不要直接起进程、裸发请求，或自己解析远端地址。
"""
from __future__ import annotations

from src.core.source_host import (coerce, contracts, fetch, frames, hls, manifest,
                                  pool, protocol, signing, ssrf_guard, validator)
from src.core.source_host.manifest import SourceManifest
from src.core.source_host.session import SourceError, SourceSession

__all__ = [
    'coerce', 'contracts', 'fetch', 'frames', 'hls', 'manifest', 'pool',
    'protocol', 'signing', 'ssrf_guard', 'validator',
    'SourceManifest', 'SourceError', 'SourceSession',
    'discover', 'get',
]

# 常用便捷入口（避免路由层到处写两级属性）
discover = manifest.discover
get = manifest.get
