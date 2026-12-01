"""识别文本后处理。

单一职责：对识别后的文本做规则化后处理，不涉及模型调用。
功能：
1. 连续重复字符截断（如"啊啊啊啊啊啊"→"啊…啊"）
2. 知识库替换规则应用（低频校对历史的原词→新词替换）

调用时机：识别完成后、写入 mtxt 前。
"""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field

_log = logging.getLogger('mtxt_text_postprocess')

# 连续重复字符的截断阈值：超过此数量才截断
REPEAT_THRESHOLD = 4
# 截断后保留的字符数
REPEAT_KEEP = 2
# 截断后追加的省略标记
REPEAT_ELLIPSIS = '…'

# 匹配连续重复字符的正则：
# \p{Han} 中文汉字、\p{Hiragana} 平假名、\p{Katakana} 片假名、a-zA-Z 英文字母
# Python re 不支持 \p{} 语法，用字符范围替代
# 中文：\u4e00-\u9fff，平假名：\u3040-\u309f，片假名：\u30a0-\u30ff
_REPEAT_PATTERN = re.compile(
    r'([\u4e00-\u9fff\u3040-\u309f\u30a0-\u30ffa-zA-Z])\1{' + str(REPEAT_THRESHOLD - 1) + ',}'
)


def truncate_repeated_chars(text: str) -> tuple[str, int]:
    """截断连续重复字符。

    规则：同一字符连续出现 ≥ REPEAT_THRESHOLD 次时，
    保留前 REPEAT_KEEP 个 + 省略号。

    示例：
        "啊啊啊啊啊啊啊" → "啊啊…"
        "哈哈哈哈哈" → "哈哈哈"（5次，截断为2+省略号）
        "哈哈哈" → "哈哈哈"（3次，不截断）

    返回：(处理后的文本, 截断次数)
    """
    if not text:
        return text, 0

    trunc_count = 0

    def _replace(match: re.Match) -> str:
        nonlocal trunc_count
        trunc_count += 1
        char = match.group(1)
        return char * REPEAT_KEEP + REPEAT_ELLIPSIS

    result = _REPEAT_PATTERN.sub(_replace, text)
    if trunc_count > 0:
        _log.debug('重复字符截断: %d 处, 原文长度=%d, 处理后=%d',
                   trunc_count, len(text), len(result))
    return result, trunc_count


@dataclass
class ReplacementRule:
    """替换规则。"""
    original: str       # 原词
    replaced: str       # 新词
    count: int = 0      # 命中次数（运行时统计）


@dataclass
class PostprocessResult:
    """后处理结果。"""
    text: str                                   # 处理后的文本
    truncation_count: int = 0                   # 重复字符截断次数
    replacement_hits: list[dict] = field(default_factory=list)  # 替换命中详情


def apply_replacements(text: str, rules: list[ReplacementRule]) -> tuple[str, list[dict]]:
    """应用替换规则。

    对文本中出现的 original 子串替换为 replaced。
    按规则顺序应用，已替换部分不会被二次匹配。

    返回：(处理后的文本, 命中详情列表)
    命中详情: [{original, replaced, position, count}]
    """
    if not text or not rules:
        return text, []

    hits = []
    for rule in rules:
        if not rule.original or rule.original == rule.replaced:
            continue
        count = text.count(rule.original)
        if count > 0:
            text = text.replace(rule.original, rule.replaced)
            hits.append({
                'original': rule.original,
                'replaced': rule.replaced,
                'count': count,
            })
            rule.count += count

    return text, hits


def postprocess(text: str,
                replacements: list[ReplacementRule] = None,
                enable_truncation: bool = True) -> PostprocessResult:
    """文本后处理总入口。

    流程：
    1. 连续重复字符截断（可选）
    2. 替换规则应用（可选）

    参数：
        text: 待处理文本
        replacements: 替换规则列表（来自知识库低频校对历史）
        enable_truncation: 是否启用重复字符截断

    返回：PostprocessResult
    """
    if not text:
        return PostprocessResult(text='')

    result_text = text
    trunc_count = 0
    rep_hits = []

    # 1. 重复字符截断
    if enable_truncation:
        result_text, trunc_count = truncate_repeated_chars(result_text)

    # 2. 替换规则应用
    if replacements:
        result_text, rep_hits = apply_replacements(result_text, replacements)

    if trunc_count > 0 or rep_hits:
        _log.info('文本后处理: 截断=%d处, 替换=%d规则, 原长=%d, 处理后=%d',
                  trunc_count, len(rep_hits), len(text), len(result_text))

    return PostprocessResult(
        text=result_text,
        truncation_count=trunc_count,
        replacement_hits=rep_hits,
    )


def batch_postprocess(texts: list[str],
                      replacements: list[ReplacementRule] = None,
                      enable_truncation: bool = True) -> list[PostprocessResult]:
    """批量后处理。"""
    return [
        postprocess(t, replacements, enable_truncation)
        for t in texts
    ]
