"""听书链路的文本分段策略（单一来源）。

前端 `frontend/web/js/reader_tts.js` 用**逐字一致**的同一套规则
（collectUnits 聚合 + splitSubs 切分）—— 两侧段边界哪怕差一个字，
算出来的缓存键就不同，前端预取与服务端整章预读会互相落空。

三条规则：
1. **剔除不可朗读段**：纯标点 / 纯符号 / 纯空白的段落（如 `……`、`————`、`***`）
   送去合成会被云端直接拒（DeepSeek 实测 `no-audio: service_error`）→ 提前丢弃，
   否则该单元必然失败，用户还会卡在那一句上。
2. **聚合**（agg > 0）：相邻段落累加到 ≥agg 字才收束成一个「播放单元」。
   TTS 每次调用都有固定开销（DeepSeek 实测 ≈7.5s：exe 冷启 + 反爬 PoW + 建连 + 音色还原），
   短段落单独成单元时「合成耗时 > 音频时长」（28 字 → 合成 9.1s / 音频 5.8s），
   预取队列每轮净亏、永远被追平 —— 表现为「每段之间都要等」。
   实测 194 字单元为 14.1s / 36.4s，预取才真正形成缓冲。
3. **切分**：单元超过 maxc 字时切成若干段，每段 ≤maxc 且**尽量均匀**、优先在句末断开。
   贪心装满会切出小碎片（300 字 → 290 + 10），碎片又要单独合成一次（固定开销 ~7.5s），
   等于白聚合；同时断点必须限制在 ≤maxc 的窗口内找，否则会切出超过上限的段被引擎拒收。
"""
from __future__ import annotations

import re

# 断句字符集与阈值（前端 splitSubs 用同一份，顺序不影响结果）
_SENT_END = '。！？…；\n'
_WORD_END = '，、；： '
_BREAKS = _SENT_END + _WORD_END
_BREAK_MIN = 20

# 「实义字符」：数字 / 拉丁 / 西里尔 / 假名 / 汉字
_MEANINGFUL_RE = re.compile(
    r'[0-9A-Za-z\u00c0-\u02ff\u0370-\u04ff\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff]')


def has_meaningful(text: str) -> bool:
    """文本是否含可朗读的实义字符（纯标点/符号/空白 → False）。"""
    return bool(_MEANINGFUL_RE.search(text or ''))


def cut_one(pa: str, limit: int) -> str:
    """在 ≤limit 的窗口内按最后一个断点截一段（断点太靠前就硬切 limit 字）。"""
    window = pa[:limit]
    cut = max([window.rfind(c) for c in _BREAKS])
    if cut <= _BREAK_MIN:
        cut = limit - 1
    return pa[:cut + 1]


def cut_unit(pa: str, maxc: int) -> list:
    """把一个单元切成若干段（每段 ≤maxc，**尽量均匀**）。"""
    if not pa:
        return []
    if len(pa) <= maxc:
        return [pa] if pa.strip() else []
    n = (len(pa) + maxc - 1) // maxc
    target = (len(pa) + n - 1) // n          # 向上取整，保证 n 段装得下
    out: list = []
    while pa:
        if len(pa) <= maxc:
            if pa.strip():
                out.append(pa)
            break
        piece = cut_one(pa, min(maxc, target))
        if not piece:                        # 兜底：绝不返回空串让游标停住
            piece = pa[:maxc]
        out.append(piece)
        pa = pa[len(piece):]
    return out


def split_segments(text: str, maxc: int, agg: int = 0) -> list:
    """自然段 → 播放单元列表（每段 ≤maxc 字）。

    agg=0 时逐段落成单元（快引擎用：合成 ~1s，段落级高亮更精细）。
    """
    if maxc <= 0:
        return []
    segs: list = []
    buf: list = []
    n = 0

    def flush():
        nonlocal n
        pa = ''.join(buf)
        buf.clear()
        n = 0
        segs.extend(cut_unit(pa, maxc))

    for para in re.split(r'\n\s*\n', text or ''):
        pa = re.sub(r'\s*\n\s*', '', para.strip())
        if not pa or not has_meaningful(pa):
            continue
        buf.append(pa)
        n += len(pa)
        if not agg or n >= agg:
            flush()
    flush()
    return segs
