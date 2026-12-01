"""AI 校对提示词构建器。

单一职责：构建发给 AI 的系统提示词和用户消息，不含 API 调用逻辑。

校对任务：
1. 区分旁白（narration）和对话（dialogue）
2. 纠正语音识别错误（同音字、语气词误判、标点缺失等）
3. 保持原文语义，不做创造性改写
4. 返回结构化 JSON 供前端逐段审核
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass
class ParagraphInput:
    """待校对的段落输入。"""
    paragraph_id: int
    text: str


# 完整版系统提示词（默认）
SYSTEM_PROMPT = """你是有声小说语音识别文本的校对专家。

你的任务是对语音识别（ASR）产生的文本进行校对，具体要求：

1. **区分段落类型**：
   - narration（旁白）：叙述性文字，描述场景、心理、动作
   - dialogue（对话）：人物说的话，通常带引号或语气更口语化

2. **纠正识别错误**：
   - 同音字/近音字错误（如"因为"误识为"音为"）
   - 语气词误判（如"哈哈"误识为日语"はいはい"）
   - 标点缺失或错误
   - 专有名词错误（人名、地名）

3. **校对原则**：
   - 保持原文语义，不做创造性改写
   - 仅纠正明确的识别错误，不确定的保持原样
   - 语气词过长时适当截断（如"啊啊啊啊啊"→"啊"）
   - 不要添加原文没有的内容

4. **返回格式**（严格 JSON，不要 markdown 代码块）：
{
  "segments": [
    {
      "paragraph_id": 段落ID,
      "type": "narration 或 dialogue",
      "original": "原文",
      "corrected": "校对后文本",
      "has_error": true或false,
      "errors": [
        {"original": "错误片段", "corrected": "正确片段", "reason": "错误原因"}
      ]
    }
  ]
}

注意：
- errors 数组仅在该段有错误时填写，无错误则为空数组
- has_error 为 false 时 corrected 与 original 相同
- 每个输入段落都要在 segments 中有对应输出"""


# 压缩版系统提示词（约 500 tokens，保留核心规则删除示例和说明）
SYSTEM_PROMPT_COMPACT = """你是有声小说 ASR 文本校对专家。区分旁白(narration)和对话(dialogue)，纠正识别错误。

校对规则：
- 同音字/近音字纠错(如"音为"→"因为")
- 外语语气词还原(如"はいはい"→"好好"，"うふ"→"嗯哼")
- 超长重复语气词截断(≥3次→1-2次)
- 标点修复(对话补引号，长句补逗号句号)
- 专有名词(人名/地名/武功)还原
- 保持汉字数字写法，不转阿拉伯数字
- 仅纠正明确错误，不做创造性改写，不确定保持原样

返回格式(严格JSON，无markdown)：
{"segments":[{"paragraph_id":ID,"type":"narration|dialogue","original":"原文","corrected":"校对后","has_error":bool,"errors":[{"original":"错","corrected":"对","reason":"原因"}]}]}

无错误段落has_error=false，errors=[]。每段都要输出。"""


def build_user_message(paragraphs: list[ParagraphInput]) -> str:
    """构建用户消息。

    把待校对的段落列表格式化为 AI 可读的输入。
    """
    lines = ['请校对以下语音识别文本（共 %d 段）：\n' % len(paragraphs)]
    for p in paragraphs:
        lines.append('【段落 %d】%s' % (p.paragraph_id, p.text))
    lines.append('\n请按指定 JSON 格式返回校对结果，每个段落都要有对应输出。')
    return '\n'.join(lines)


def build_messages(paragraphs: list[ParagraphInput],
                   custom_prompt: str = '',
                   compact_prompt: bool = False,
                   errors_only: bool = False) -> list[dict]:
    """构建完整的 messages 数组。

    参数：
        paragraphs: 待校对段落列表
        custom_prompt: 自定义系统提示词（非空时覆盖默认）
        compact_prompt: True 使用压缩版提示词（约 500 tokens）
        errors_only: True 时仅要求 AI 返回有错误的段落（减少输出 token）
    """
    # 系统提示词优先级：custom_prompt > compact_prompt > SYSTEM_PROMPT
    if custom_prompt.strip():
        sys_prompt = custom_prompt.strip()
    elif compact_prompt:
        sys_prompt = SYSTEM_PROMPT_COMPACT
    else:
        sys_prompt = SYSTEM_PROMPT

    # errors_only 模式：在系统提示词末尾追加指令
    if errors_only:
        sys_prompt += '\n\n优化指令：仅返回 has_error=true 的段落，无错误的段落不要输出以节省 token。'

    user_msg = build_user_message(paragraphs)
    if errors_only:
        user_msg += '\n（仅返回有错误的段落即可，无错误段落无需输出）'

    return [
        {'role': 'system', 'content': sys_prompt},
        {'role': 'user', 'content': user_msg},
    ]
