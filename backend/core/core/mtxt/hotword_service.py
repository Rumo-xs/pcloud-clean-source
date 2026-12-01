"""热词业务逻辑层。

单一职责：
1. 生成 FunASR hotword 参数字符串（识别前注入，提升语气词等权重）
2. 生成后处理替换规则（识别后修正日语误识别等）
3. 维护内置语气词反向映射表

调用时机：
- 识别前：get_hotword_param(username) → 注入 FunASR generate(hotword=...)
- 识别后：get_postprocess_rules(username) → text_postprocess.apply_replacements
"""
from __future__ import annotations

import logging

from backend.core.core.mtxt.hotword_store import HotwordStore
from backend.core.core.mtxt.text_postprocess import ReplacementRule

_log = logging.getLogger('mtxt_hotword_service')

# 内置语气词反向映射表：FunASR 常见误识别 → 中文正确形式
# 来源：实际测试中发现的语气词日语误判
# 这些作为识别后的替换规则应用（识别前已通过热词尽量纠正，此处兜底）
BUILTIN_PARTICLE_MAP: dict[str, str] = {
    # 日语误识别 → 中文语气词
    'はい、はい、はい': '哈哈',
    'はいはい': '哈哈',
    'はい、はい': '哈哈',
    'うふ': 'emm',
    'うふふ': 'emm',
    'ええと': 'em',
    'ああ': '啊',
    # 韩语/其他误识别兜底
    '네': '嗯',
    '네네': '嗯嗯',
}

# FunASR hotword 参数最大词数（避免参数过长导致性能下降）
MAX_HOTWORD_COUNT = 200


def get_hotword_param(username: str, max_words: int = MAX_HOTWORD_COUNT) -> str:
    """生成 FunASR hotword 参数字符串。

    FunASR hotword 格式：空格分隔的热词列表。
    优先级高的热词排前面（get_enabled_words 已按 priority DESC 排序）。

    参数：
        username: 用户名
        max_words: 最大热词数量

    返回：空格分隔的热词字符串，如 "哈哈 emm 人名 地名"；无热词返回 ''
    """
    try:
        store = HotwordStore.get_store(username)
        words = store.get_enabled_words()
        if not words:
            return ''
        words = words[:max_words]
        hotword_str = ' '.join(words)
        _log.debug('生成 hotword 参数: %d 个热词, 用户=%s', len(words), username)
        return hotword_str
    except Exception as e:
        _log.warning('生成 hotword 参数失败: %s', e)
        return ''


def get_postprocess_rules(username: str, include_builtin: bool = True,
                          include_knowledge: bool = True) -> list[ReplacementRule]:
    """生成后处理替换规则。

    来源（按优先级）：
    1. 内置语气词反向映射（BUILTIN_PARTICLE_MAP）
    2. 知识库低频校对历史替换对（高频的已转热词，低频的作为替换规则）

    参数：
        username: 用户名
        include_builtin: 是否包含内置语气词映射
        include_knowledge: 是否从知识库加载替换规则

    返回：ReplacementRule 列表
    """
    rules: list[ReplacementRule] = []

    if include_builtin:
        for original, replaced in BUILTIN_PARTICLE_MAP.items():
            rules.append(ReplacementRule(original=original, replaced=replaced))

    if include_knowledge:
        try:
            from backend.core.core.mtxt.knowledge_store import KnowledgeStore
            store = KnowledgeStore.get_store(username)
            # 低频校对历史作为替换规则（高频的应已转热词）
            for pair in store.get_replacement_pairs(max_count=2):
                rules.append(ReplacementRule(
                    original=pair['original'],
                    replaced=pair['replaced'],
                ))
        except ImportError:
            # 知识库模块尚未实现，跳过
            pass
        except Exception as e:
            _log.warning('加载知识库替换规则失败: %s', e)

    _log.debug('生成后处理规则: %d 条, 用户=%s', len(rules), username)
    return rules
