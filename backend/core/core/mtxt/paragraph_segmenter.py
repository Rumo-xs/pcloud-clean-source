"""段落划分服务：基于静音 + 标点的双重判定算法。

单一职责：仅负责段落划分算法，不导入 Flask、不做 IO。

输入：识别后的句子列表 [(text, start_ms, end_ms), ...]
输出：段落分组 list[list[int]]，每个内层 list 是句子索引

算法：
1. 静音判定：相邻句子间的时间间隔 >= silence_threshold_ms 则断段
2. 标点判定：句子以句号/问号/感叹号结尾，且下一段不属于同一静音段
3. 数量判定：累积句子数 >= max_sentences 则强制断段
4. 综合判定：任一条件满足即断段
"""
from __future__ import annotations

import re
from typing import List, Tuple

# 句末标点（中英文句号、问号、感叹号）
_SENTENCE_END_PUNCT = re.compile(r'[。！？!?…\.]+$')


def segment_paragraphs(
    sentences: List[Tuple[str, int, int]],
    silence_threshold_ms: int = 1500,
    max_sentences: int = 5,
) -> List[List[int]]:
    """段落划分主入口。

    Args:
        sentences: [(text, start_ms, end_ms), ...] 按 start_ms 升序
        silence_threshold_ms: 段落分割静音阈值（毫秒），默认 1500
        max_sentences: 段落最大句数，默认 5

    Returns:
        段落分组，每个分组是句子索引列表，如 [[0,1,2],[3,4],[5,6,7,8]]
    """
    if not sentences:
        return []

    paragraphs: List[List[int]] = []
    current_group: List[int] = []

    for i, (text, start_ms, end_ms) in enumerate(sentences):
        if not current_group:
            current_group.append(i)
            continue

        prev_end = sentences[i - 1][2]
        gap_ms = start_ms - prev_end
        prev_text = sentences[i - 1][0].strip() if sentences[i - 1][0] else ''
        prev_ends_with_punct = bool(_SENTENCE_END_PUNCT.search(prev_text)) if prev_text else False

        # 断段条件（任一满足即断段）：
        # 1. 静音间隔 >= 阈值（播讲停顿）
        # 2. 前句以句末标点结尾 且 静音间隔 >= 500ms（标点+短停顿）
        # 3. 当前段已达最大句数
        should_break = False
        if gap_ms >= silence_threshold_ms:
            should_break = True
        elif prev_ends_with_punct and gap_ms >= 500:
            should_break = True
        elif len(current_group) >= max_sentences:
            should_break = True

        if should_break:
            paragraphs.append(current_group)
            current_group = [i]
        else:
            current_group.append(i)

    if current_group:
        paragraphs.append(current_group)

    return paragraphs


def resegment_existing(
    sentences: List[Tuple[str, int, int]],
    silence_threshold_ms: int = 1500,
    max_sentences: int = 5,
) -> List[List[int]]:
    """对已有句子重新划分段落（校对时调整参数用）。

    与 segment_paragraphs 相同，单独命名以区分语义。
    """
    return segment_paragraphs(sentences, silence_threshold_ms, max_sentences)
