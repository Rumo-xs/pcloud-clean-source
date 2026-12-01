"""类型强制 —— 契约归一用的原语（纯函数，无业务语义）。

单独成模块的理由：`Item` / `Detail` / `Playable` / `Preview` 四份契约都要做
同一件事 —— 把第三方插件给的**任意类型**收敛成宿主能安全使用的形状。
这些原语与"某份契约有多少字段"无关，所以不该散落在各契约模块里重复实现。

统一口径：
  - 文本：`None` → `''`、去空白、按上限截断（插件可能下发几 MB 的简介）
  - 数字：bool 不算数字（`True` 混进 `year` 是真实发生过的脏数据）
  - URL：**只放行 http/https** —— `file:` / `data:` / `javascript:` 一律作废，
    否则插件能把宿主的图片代理或播放代理变成任意本地文件读取器
"""
from __future__ import annotations

import logging

_log = logging.getLogger('source_host.coerce')

MAX_URL_LEN = 2048


def text(value, limit: int = 0) -> str:
    if value is None:
        return ''
    out = str(value).strip()
    return out[:limit] if limit else out


def number(value):
    """转 float；bool 与不可解析值返回 None。"""
    if isinstance(value, bool) or value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def int_or(value, default: int = 0) -> int:
    num = number(value)
    return int(num) if num else default


def url(value, max_len: int = MAX_URL_LEN):
    """URL 归一：只认 http/https；其余返回 None（并记一条日志）。"""
    out = text(value, max_len)
    if not out:
        return None
    lower = out.lower()
    if not (lower.startswith('http://') or lower.startswith('https://')):
        _log.warning('丢弃非 http(s) 地址: %.80s', out)
        return None
    return out


def item_id_ok(value, max_len: int = 128) -> bool:
    """寻址用 id 的合法性：非空、不超长、不含 `/` 与空白。

    `Item.id` 会被拼进 `src://<plugin_id>/<item_id>`，一个含 `/` 或空格的 id
    会让寻址语义崩掉（规范 §4.1）。
    """
    if not isinstance(value, str):
        return False
    if not value or len(value) > max_len:
        return False
    return not any(ch.isspace() or ch == '/' for ch in value)
