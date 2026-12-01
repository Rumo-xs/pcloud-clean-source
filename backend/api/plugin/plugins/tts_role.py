"""听书分角色：把整章段落发给已配置的云 LLM，做角色结构化标注。

复用 AiProofreadService 的 LLM  plumbing（_get_api_config / _call_llm / _parse_json_response），
云模型配置与「设置 → AI管理」的 translate_api_* 完全一致 —— 不新增任何模型配置项。

职责：
1. 收集整章段落（带 idx），分批发给 LLM，要求返回严格 JSON，标注每段角色
   （narration / dialogue / os / thought）与说话人 speaker；
2. 汇总后按当前引擎音色池自动分配 voice（narration→默认音、各说话人轮询各异、
   os/thought 区分），逻辑与前端手动覆盖解耦；
3. 按「引擎+章节文本」哈希做进程内缓存，重进本章秒回。

LLM 只负责「分类」，绝不负责选音色 —— 音色分配在本文件，保证可复现、可手动覆盖。
"""
from __future__ import annotations

import hashlib
import logging
import threading
import time

from backend.api.plugin.plugins import tts_engines as TE

_log = logging.getLogger('tts_role')

# 进程内缓存：md5(engine|texts) -> {segments, roles, ts}
_CACHE: dict = {}
_CACHE_LOCK = threading.Lock()
_CACHE_TTL = 24 * 3600

# 单次 LLM 调用处理的段落数（防 token 超限；超大章节分批）
_BATCH_SIZE = 40

# 角色四种取值
ROLE_NARRATION = 'narration'
ROLE_DIALOGUE = 'dialogue'
ROLE_OS = 'os'
ROLE_THOUGHT = 'thought'
_VALID_ROLES = (ROLE_NARRATION, ROLE_DIALOGUE, ROLE_OS, ROLE_THOUGHT)


SYSTEM_PROMPT = """你是有声小说「分角色朗读」的结构化标注专家。

任务：把一章小说按段落拆分成不同的「朗读角色」，供 TTS 用不同音色朗读。

角色定义（role 只能取以下四种之一）：
- narration：旁白。场景、动作、心理、环境等叙述性文字（不带引号，不是任何人说的话）。
- dialogue：人物对话。某角色说出来的话，通常带引号（「」""''）或以对话语气呈现。必须给出 speaker（说话人姓名/称谓）。
- os：画外音 / 系统提示 / 作者插话。如「叮！」「系统提示：」「【作者有话说】」等，不是故事内人物的话。speaker 留空。
- thought：内心独白。角色心里想的（常含「他想」「心中暗道」「默念」等），须给出 speaker（该角色名）。

输出要求（严格 JSON，不要 markdown 代码块，不要任何解释文字）：
{
  "segments": [
    {"idx": 段落序号, "role": "narration|dialogue|os|thought", "speaker": "说话人姓名，无则空字符串"}
  ]
}

规则：
- idx 必须与你收到的段落序号完全一致，每个输入段落都要在 segments 中出现且仅出现一次。
- speaker：dialogue/thought 必须填该句的实际说话人（从正文提取，如「林雷」「萧炎」；无法确定用最接近的称谓）；narration/os 填空字符串 ""。
- role 判定不确定时，优先判为 narration。
- 不要修改、合并或省略任何段落。"""


def _role_key(role: str, speaker: str) -> str:
    """角色稳定 key：旁白/画外各一个，说话人按姓名区分。"""
    role = role or ROLE_NARRATION
    sp = (speaker or '').strip()
    if role == ROLE_DIALOGUE:
        return 'spk:' + (sp or '?')
    if role == ROLE_THOUGHT:
        return 'thought:' + (sp or '?')
    if role == ROLE_OS:
        return ROLE_OS
    return ROLE_NARRATION


def _role_label(role: str, speaker: str) -> str:
    role = role or ROLE_NARRATION
    sp = (speaker or '').strip()
    if role == ROLE_DIALOGUE:
        return sp or '说话人'
    if role == ROLE_THOUGHT:
        return (sp or '角色') + '(内心)'
    if role == ROLE_OS:
        return '系统/画外'
    return '旁白'


def _cache_key(engine: str, paragraphs: list) -> str:
    h = hashlib.md5()
    h.update((engine or '').encode('utf-8'))
    h.update(b'|')
    for p in paragraphs:
        h.update((p.get('text') or '').encode('utf-8'))
        h.update(b'\n')
    return h.hexdigest()


def _call_llm_for_batch(batch: list, api_key: str, endpoint: str, model: str) -> list:
    """单批标注。返回该批 segments（含 idx/role/speaker），缺段自动补 narration。"""
    from backend.api.mtxt.services.ai_proofread_service import AiProofreadService

    # 用户消息：带绝对 idx 的段落列表
    lines = ['请对以下小说段落做角色标注（共 %d 段，序号已在【段落 idx】给出）：\n' % len(batch)]
    for p in batch:
        lines.append('【段落 %d】%s' % (p.get('idx', 0), p.get('text') or ''))
    lines.append('\n请严格按 JSON 格式返回 segments 数组，idx 与上面一致，不要 markdown。')
    messages = [
        {'role': 'system', 'content': SYSTEM_PROMPT},
        {'role': 'user', 'content': '\n'.join(lines)},
    ]
    # 角色分类不需要深度推理，关思考最省最快；max_tokens 按段数估算（每段约 50 字节 JSON）
    max_tokens = max(4096, min(65536, len(batch) * 80 + 512))
    content, _finish = AiProofreadService._call_llm(
        messages, api_key, endpoint, model, timeout=180,
        reasoning_mode='disabled', max_tokens=max_tokens)
    result = AiProofreadService._parse_json_response(content)
    segs = result.get('segments') if isinstance(result, dict) else None
    if not isinstance(segs, list):
        segs = []
    # 以输入段落为基准补齐全（LLM 漏标的段 → narration）
    got = {}
    for s in segs:
        if not isinstance(s, dict):
            continue
        idx = s.get('idx')
        role = s.get('role') or ROLE_NARRATION
        if role not in _VALID_ROLES:
            role = ROLE_NARRATION
        got[idx] = {'idx': idx, 'role': role,
                    'speaker': (s.get('speaker') or '').strip()}
    out = []
    for p in batch:
        idx = p.get('idx')
        out.append(got.get(idx) or {'idx': idx, 'role': ROLE_NARRATION, 'speaker': ''})
    return out


def _assign_voices(engine: str, segments: list) -> tuple:
    """按角色分配音色。返回 (roles, segments_with_voice)。

    规则：narration→默认音；dialogue 各说话人按名字哈希稳定轮询非默认音池；
    os→偏好柔和/中性音（否则轮询）；thought→优先复用同说话人 dialogue 的音色，
    否则按默认。手动覆盖由前端在拿到结果后施加，这里只做确定性自动分配。
    """
    vs = TE.voices(engine) or []
    default = TE.default_voice(engine) or (vs[0]['id'] if vs else '')
    pool = [v['id'] for v in vs if v.get('id') != default]
    if not pool:
        pool = [default] if default else []

    # 收集去重角色（按首次出现顺序，保证稳定）
    role_order = []
    role_meta = {}   # key -> {label, first_idx, speaker}
    for s in segments:
        key = _role_key(s.get('role'), s.get('speaker'))
        if key not in role_meta:
            role_meta[key] = {'label': _role_label(s.get('role'), s.get('speaker')),
                              'first_idx': s.get('idx', 0),
                              'speaker': (s.get('speaker') or '').strip()}
            role_order.append(key)

    assignment = {}
    pi = 0
    for key in role_order:
        if key == ROLE_NARRATION:
            assignment[key] = default
        elif key == ROLE_OS:
            # 优先挑「柔/轻/中性」描述的音色作画外音
            calm = None
            for v in vs:
                d = ((v.get('desc') or '') + (v.get('name') or '')).lower()
                if any(k in d for k in ('柔', '轻', '中性', 'calm', 'soft', 'narrat')):
                    calm = v['id']
                    break
            assignment[key] = calm or (pool[pi % len(pool)] if pool else default)
            pi += 1
        else:
            # dialogue / thought：按说话人名字哈希稳定选音
            sp = role_meta[key]['speaker'] or key
            h = int(hashlib.md5(sp.encode('utf-8')).hexdigest(), 16)
            assignment[key] = pool[h % len(pool)] if pool else default

    # thought 优先复用同说话人 dialogue 的音色
    dialogue_voice = {}
    for key in role_order:
        if key.startswith('spk:'):
            dialogue_voice[key[4:]] = assignment[key]
    for key in role_order:
        if key.startswith('thought:'):
            sp = key[len('thought:'):]
            if sp and sp in dialogue_voice:
                assignment[key] = dialogue_voice[sp]

    roles = [{'key': k, 'label': role_meta[k]['label'], 'voice': assignment[k]}
             for k in role_order]
    out = []
    for s in segments:
        key = _role_key(s.get('role'), s.get('speaker'))
        out.append({'idx': s.get('idx'), 'role': s.get('role') or ROLE_NARRATION,
                    'speaker': (s.get('speaker') or '').strip(),
                    'voice': assignment.get(key, default)})
    return roles, out


def analyze(engine: str, paragraphs: list) -> dict:
    """整章角色分析与音色分配。

    参数：
        engine: TTS 引擎 id（决定音色池）
        paragraphs: [{idx:int, text:str}]，idx 与前端 collectParagraphs 顺序一致
    返回：
        {segments:[{idx,role,speaker,voice}], roles:[{key,label,voice}]}
    未配置云 LLM 时抛 RuntimeError（由路由层转友好报错）。
    """
    if not paragraphs:
        return {'segments': [], 'roles': []}

    ck = _cache_key(engine, paragraphs)
    with _CACHE_LOCK:
        hit = _CACHE.get(ck)
        if hit and time.time() - hit.get('ts', 0) < _CACHE_TTL:
            return {'segments': hit['segments'], 'roles': hit['roles']}

    # 复用 AI管理 的云模型配置（translate_api_*）
    from backend.api.mtxt.services.ai_proofread_service import AiProofreadService
    api_key, endpoint, model = AiProofreadService._get_api_config()

    all_segs = []
    for i in range(0, len(paragraphs), _BATCH_SIZE):
        batch = paragraphs[i:i + _BATCH_SIZE]
        all_segs.extend(_call_llm_for_batch(batch, api_key, endpoint, model))

    roles, segs = _assign_voices(engine, all_segs)
    with _CACHE_LOCK:
        _CACHE[ck] = {'segments': segs, 'roles': roles, 'ts': time.time()}
    return {'segments': segs, 'roles': roles}
