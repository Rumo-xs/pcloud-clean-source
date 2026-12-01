"""AI 校对服务。

单一职责：调用 AI API 对识别文本进行校对，解析返回的结构化 JSON。

复用项目现有的 translate_api_configs 配置（API key、endpoint、model），
通过 OpenAI 兼容协议调用 LLM，使用专用的校对提示词。

调用链：
proofread 路由 → AiProofreadService.proofread_chapter() → AI API → 解析 JSON
"""
from __future__ import annotations

import json
import logging
import re
import threading

try:
    import requests
except ImportError:
    requests = None

from backend.api.mtxt.services.ai_prompt_builder import ParagraphInput, build_messages

_log = logging.getLogger('mtxt_ai_proofread')

# 默认批次大小（可在 server_config.ai_proofread_options.batch_size 中覆盖）
DEFAULT_BATCH_SIZE = 30

# 校对进度跟踪：key = f"{username}:{filename}:{chapter_id}" -> {total, current, status}
# status: 'running' | 'done' | 'error'
_progress_map: dict = {}
_progress_lock = threading.Lock()


def set_progress(key: str, total: int, current: int, status: str):
    """更新校对进度（线程安全）。"""
    with _progress_lock:
        _progress_map[key] = {'total': total, 'current': current, 'status': status}


def get_progress(key: str) -> dict:
    """读取校对进度（线程安全）。无记录返回空 dict。"""
    with _progress_lock:
        return dict(_progress_map.get(key, {}))


def clear_progress(key: str):
    """清除校对进度记录。"""
    with _progress_lock:
        _progress_map.pop(key, None)


def make_progress_key(username: str, filename: str, chapter_id: int) -> str:
    """构造进度跟踪 key。"""
    return f"{username}:{filename}:{chapter_id}"


class _TruncatedError(Exception):
    """LLM 输出被 max_tokens 截断，需要减半批次重试。"""
    pass


class AiProofreadService:
    """AI 校对服务。

    从 server_config 读取 AI API 配置，调用 LLM 进行校对。
    """

    @staticmethod
    def _get_options() -> dict:
        """读取 AI 校对优化选项（带记忆机制，存储在 server_config）。

        返回：
            {
                'batch_size': int,          # 批次大小，默认 30
                'compact_prompt': bool,     # 压缩提示词，默认 False
                'errors_only': bool,        # 仅返回错误段落，默认 False
                'reasoning_mode': str,      # auto/disabled/low/medium/high
                'max_tokens': int,          # 单次响应输出上限（含思考 token）
            }
        """
        try:
            from src.base.config.config_manager import ConfigManager
            cfg = ConfigManager().get_server_config()
            opts = cfg.get('ai_proofread_options', {})
            if not isinstance(opts, dict):
                opts = {}
            rm = str(opts.get('reasoning_mode', 'low'))
            if rm not in ('auto', 'disabled', 'low', 'medium', 'high'):
                rm = 'low'
            try:
                mt = int(opts.get('max_tokens', 65536))
            except (ValueError, TypeError):
                mt = 65536
            return {
                'batch_size': int(opts.get('batch_size', DEFAULT_BATCH_SIZE)),
                'compact_prompt': bool(opts.get('compact_prompt', False)),
                'errors_only': bool(opts.get('errors_only', False)),
                'reasoning_mode': rm,
                'max_tokens': max(4096, min(262144, mt)),
            }
        except Exception:
            return {'batch_size': DEFAULT_BATCH_SIZE, 'compact_prompt': False,
                    'errors_only': False, 'reasoning_mode': 'low',
                    'max_tokens': 65536}

    @staticmethod
    def _get_api_config() -> tuple[str, str, str]:
        """从 server_config 读取 AI API 配置。

        与设置页「AI 管理」共用同一套配置（translate_api_* 字段）。
        返回：(api_key, endpoint, model)
        失败抛 RuntimeError。
        """
        from src.base.config.config_manager import ConfigManager
        cfg = ConfigManager().get_server_config()
        if not cfg.get('translate_api_enabled', False):
            raise RuntimeError('AI API 未启用，请在设置 → AI 管理中开启')

        provider = cfg.get('translate_api_provider', '')
        configs = cfg.get('translate_api_configs', {})

        # provider 为空时，自动遍历 configs 找到第一个有 api_key 的服务商
        if not provider or provider not in configs or not configs.get(provider):
            for p_key, p_configs in configs.items():
                if p_configs and isinstance(p_configs, list) and p_configs[0].get('api_key'):
                    provider = p_key
                    _log.info('AI 校对: provider 为空，自动选用 %s', provider)
                    break

        provider_configs = configs.get(provider, [])
        if not provider_configs:
            raise RuntimeError('未配置 AI 服务商，请在设置 → AI 管理中配置 API Key')
        # 取第一个有效配置
        api_config = provider_configs[0]
        api_key = api_config.get('api_key', '')
        if not api_key:
            raise RuntimeError('API Key 为空，请在设置 → AI 管理中填写')
        # endpoint：自定义优先，否则用 provider 默认
        from backend.core.core.engine.translator_provider import PROVIDERS
        endpoint = api_config.get('endpoint', '') or PROVIDERS.get(provider, {}).get('endpoint', '')
        model = api_config.get('model', '') or PROVIDERS.get(provider, {}).get('auth_fields', [{}])[-1].get('default', 'deepseek-chat')
        if not endpoint:
            raise RuntimeError('API endpoint 为空，请在设置 → AI 管理中配置')
        return api_key, endpoint, model

    @staticmethod
    def _get_custom_prompt() -> str:
        """获取校对分类的自定义提示词预设。

        优先级：proofread 分类默认预设 > 全局默认预设 > 空（用内置 SYSTEM_PROMPT）
        """
        from src.base.config.config_manager import ConfigManager
        cfg = ConfigManager().get_server_config()
        prompts = cfg.get('translate_prompts', {})
        # 1. 优先：proofread 分类的默认预设
        cat_defaults = cfg.get('translate_default_prompt_by_category', {})
        cat_default = cat_defaults.get('proofread', '')
        if cat_default and cat_default in prompts:
            p = prompts[cat_default]
            if isinstance(p, dict):
                return p.get('content', '')
            return str(p)
        # 2. 回退：全局默认预设（不限分类）
        global_default = cfg.get('translate_default_prompt', '')
        if global_default and global_default in prompts:
            p = prompts[global_default]
            if isinstance(p, dict):
                return p.get('content', '')
            return str(p)
        return ''

    @staticmethod
    def _call_llm(messages: list[dict], api_key: str, endpoint: str,
                  model: str, timeout: int = 180,
                  reasoning_mode: str = 'low',
                  max_tokens: int = 65536) -> tuple[str, str]:
        """调用 LLM API，返回 (原始文本响应, finish_reason)。

        finish_reason 取值：'stop'=正常结束、'length'=因 max_tokens 截断、其他。
        调用方应检测 finish_reason=='length' 以判断是否需要减半批次重试。

        reasoning_mode：控制推理模型的思考开关/强度，仅对支持该参数的
        模型（deepseek-v4-flash 等）生效，其它模型自动忽略：
          - 'disabled': 发送 thinking={"type":"disabled"} 完全关闭思考（最快最省）
          - 'low'/'medium'/'high': 发送 reasoning_effort 控制思考强度
          - 'auto': 不发送任何参数（交给模型默认）
        max_tokens：单次响应输出上限。推理模型的 reasoning 也计入该配额，
        配额过小会导致 content 为空 + finish_reason='length'（曾造成校对全部失败）。
        """
        if not requests:
            raise RuntimeError('requests 库未安装')
        payload = {
            'model': model,
            'messages': messages,
            'temperature': 0.1,
            'max_tokens': int(max_tokens),
        }
        # 思考开关/强度：deepseek-v4-flash 实测支持
        #   disabled → 2s 返回（reasoning≈0）；low → ~15s；默认 → 推理吃满配额且 content 为空
        rm = (reasoning_mode or 'auto').strip().lower()
        if rm == 'disabled':
            payload['thinking'] = {'type': 'disabled'}
        elif rm in ('low', 'medium', 'high'):
            payload['reasoning_effort'] = rm
        headers = {
            'Content-Type': 'application/json',
            'Authorization': f'Bearer {api_key}',
        }
        _log.info('AI 校对请求: model=%s, endpoint=%s, reasoning=%s, max_tokens=%d',
                  model, endpoint, rm, payload.get('max_tokens'))
        resp = requests.post(endpoint, headers=headers, json=payload, timeout=timeout)
        data = resp.json()
        if 'error' in data:
            raise RuntimeError(f"AI API 错误: {data['error']}")
        if 'code' in data and data.get('code') != 0:
            raise RuntimeError(f"AI API 错误: {data}")
        choice = data['choices'][0]
        raw_content = choice['message'].get('content') or ''
        # 空内容 + length = reasoning 吃满 max_tokens 配额（本类 bug 的典型形态）
        if not raw_content.strip() and choice.get('finish_reason') == 'length':
            usage = data.get('usage', {}) or {}
            _log.warning('AI 校对: 空内容且 finish=length（reasoning 占满配额）: usage=%s', usage)
        content = raw_content.strip()
        finish_reason = choice.get('finish_reason', '')
        return content, finish_reason

    @staticmethod
    def _parse_json_response(content: str, truncated: bool = False) -> dict:
        """解析 AI 返回的 JSON。

        处理 markdown 代码块包裹和前后多余文本。
        truncated=True 时表示 LLM 输出被 max_tokens 截断，会尝试修复不完整的 JSON。
        """
        # 去除 markdown 代码块
        content = content.strip()
        if content.startswith('```'):
            # 去掉 ```json 或 ``` 开头和结尾的 ```
            content = re.sub(r'^```(?:json)?\s*\n?', '', content)
            content = re.sub(r'\n?```\s*$', '', content)
        # 尝试提取第一个 { 到最后一个 } 之间的内容
        start = content.find('{')
        end = content.rfind('}')
        if start >= 0 and end > start:
            content = content[start:end + 1]
        try:
            return json.loads(content)
        except json.JSONDecodeError as e:
            if truncated:
                # 截断场景：尝试修复不完整的 JSON
                # 找到最后一个完整对象（以 } 结尾），截断后面的不完整内容
                # 然后补全 segments 数组和外层对象
                fixed = AiProofreadService._repair_truncated_json(content)
                if fixed:
                    _log.info('截断 JSON 修复成功')
                    return fixed
            _log.error('AI 返回 JSON 解析失败: %s\n原始内容: %s', e, content[:500])
            raise RuntimeError(f'AI 返回格式错误，无法解析为 JSON: {e}')

    @staticmethod
    def _repair_truncated_json(content: str) -> dict | None:
        """尝试修复被截断的 JSON。

        策略：找到最后一个完整的段落对象（以 '    }' 或 '    }\n' 结尾），
        截断后面的不完整内容，然后补全 segments 数组和外层对象。
        """
        try:
            # 找到最后一个完整对象的位置
            # JSON 中每个段落对象以 '    {' 开始，以 '    }' 结尾
            last_complete = content.rfind('    }')
            if last_complete < 0:
                return None
            # 截取到最后一个完整对象，然后补全数组和外层对象
            truncated = content[:last_complete + len('    }')]
            # 确保以逗号或闭合括号结尾
            # 补全 segments 数组和外层对象
            fixed = truncated + '\n  ]\n}'
            return json.loads(fixed)
        except (json.JSONDecodeError, Exception) as e:
            _log.warning('JSON 修复失败: %s', e)
            return None

    @staticmethod
    def proofread_chapter(paragraphs: list[ParagraphInput],
                          progress_key: str = '') -> dict:
        """校对一章的段落。

        参数：
            paragraphs: 待校对段落列表
            progress_key: 进度跟踪 key（username:filename:chapter_id），空则不跟踪

        返回：
            {
                "segments": [...],
                "summary": {"total", "narration_count", "dialogue_count", "error_count"}
            }
        """
        if not paragraphs:
            return {'segments': [], 'summary': {'total': 0, 'narration_count': 0,
                                                'dialogue_count': 0, 'error_count': 0}}

        opts = AiProofreadService._get_options()
        batch_size = opts['batch_size']

        # 计算总批次数并初始化进度
        total_batches = (len(paragraphs) + batch_size - 1) // batch_size
        if progress_key:
            set_progress(progress_key, total_batches, 0, 'running')

        # 分批处理，避免 token 超限
        all_segments = []
        try:
            for i in range(0, len(paragraphs), batch_size):
                batch = paragraphs[i:i + batch_size]
                segments = AiProofreadService._proofread_batch_with_retry(batch)
                all_segments.extend(segments)
                # 更新进度
                if progress_key:
                    current_batch = i // batch_size + 1
                    set_progress(progress_key, total_batches, current_batch, 'running')
        except Exception as e:
            if progress_key:
                set_progress(progress_key, total_batches, 0, 'error')
            raise
        else:
            if progress_key:
                set_progress(progress_key, total_batches, total_batches, 'done')

        # errors_only 模式：AI 只返回有错误的段落，需为缺失段落补原样返回
        if opts['errors_only']:
            returned_ids = {s.get('paragraph_id') for s in all_segments}
            for p in paragraphs:
                if p.paragraph_id not in returned_ids:
                    all_segments.append({
                        'paragraph_id': p.paragraph_id,
                        'type': 'narration',
                        'original': p.text,
                        'corrected': p.text,
                        'has_error': False,
                        'errors': [],
                    })

        # 汇总统计
        narration_count = sum(1 for s in all_segments if s.get('type') == 'narration')
        dialogue_count = sum(1 for s in all_segments if s.get('type') == 'dialogue')
        error_count = sum(1 for s in all_segments if s.get('has_error'))

        return {
            'segments': all_segments,
            'summary': {
                'total': len(all_segments),
                'narration_count': narration_count,
                'dialogue_count': dialogue_count,
                'error_count': error_count,
            },
        }

    @staticmethod
    def _proofread_batch_with_retry(paragraphs: list[ParagraphInput],
                                    min_batch: int = 10,
                                    reasoning_mode: str = '',
                                    max_tokens: int = 0,
                                    _disabled_retried: bool = False) -> list[dict]:
        """校对一批段落，若 LLM 因 max_tokens 截断则重试。

        重试策略（按顺序）：
        1. 若当前 thinking 已启用（reasoning_mode != disabled），先用「关闭思考」
           以相同批次重试一次——空内容+length 的根因是 reasoning 吃满配额，
           关思考后输出体积骤减，通常一次即成功且更快；
        2. 仍失败则减半批次递归重试；
        3. 到最小批次仍失败，返回原样（不校对）。

        参数：
            paragraphs: 待校对段落列表
            min_batch: 最小批次大小，低于此值不再减半（避免无限递归）
            reasoning_mode/max_tokens: 覆盖本次调用的思考模式/输出上限（空值=读配置）
        """
        opts = AiProofreadService._get_options()
        rm = reasoning_mode or opts['reasoning_mode']
        mt = max_tokens or opts['max_tokens']

        current_batch = paragraphs
        while True:
            try:
                return AiProofreadService._proofread_batch(
                    current_batch, reasoning_mode=rm, max_tokens=mt)
            except _TruncatedError:
                # 1) 思考开启导致配额被吃满 → 先尝试关思考（同批次，比减半更有效）
                if rm != 'disabled' and not _disabled_retried:
                    _log.info('LLM 截断且思考开启，先以关闭思考重试（batch=%d）', len(current_batch))
                    try:
                        return AiProofreadService._proofread_batch(
                            current_batch, reasoning_mode='disabled', max_tokens=mt)
                    except _TruncatedError:
                        _log.info('关闭思考仍截断，转减半批次')
                # 2) 减半批次
                half = max(len(current_batch) // 2, min_batch)
                if half >= len(current_batch):
                    # 已达到最小批次仍截断，放弃重试
                    _log.warning('批次已减半至 %d 段仍被截断，放弃重试', len(current_batch))
                    # 最后一次尝试：返回原样（不校对）
                    return [{
                        'paragraph_id': p.paragraph_id,
                        'type': 'narration',
                        'original': p.text,
                        'corrected': p.text,
                        'has_error': False,
                        'errors': [],
                    } for p in paragraphs]
                _log.info('LLM 输出被截断，批次 %d -> %d 重试', len(current_batch), half)
                # 把当前批次分成两半，分别处理
                result = []
                for i in range(0, len(current_batch), half):
                    sub_batch = current_batch[i:i + half]
                    result.extend(AiProofreadService._proofread_batch_with_retry(
                        sub_batch, min_batch, reasoning_mode=rm, max_tokens=mt,
                        _disabled_retried=True))
                return result

    @staticmethod
    def _proofread_batch(paragraphs: list[ParagraphInput],
                         reasoning_mode: str = '',
                         max_tokens: int = 0) -> list[dict]:
        """校对一批段落（单次 API 调用）。

        若 LLM 输出被 max_tokens 截断（finish_reason=='length'），抛出 _TruncatedError
        供上层 _proofread_batch_with_retry 捕获并处理。
        """
        opts = AiProofreadService._get_options()
        rm = reasoning_mode or opts['reasoning_mode']
        mt = max_tokens or opts['max_tokens']
        api_key, endpoint, model = AiProofreadService._get_api_config()
        custom_prompt = AiProofreadService._get_custom_prompt()
        messages = build_messages(
            paragraphs,
            custom_prompt=custom_prompt,
            compact_prompt=opts['compact_prompt'],
            errors_only=opts['errors_only'],
        )

        content, finish_reason = AiProofreadService._call_llm(
            messages, api_key, endpoint, model,
            reasoning_mode=rm, max_tokens=mt)
        truncated = (finish_reason == 'length')
        # 空内容 + length：reasoning 吃满配额，减半无效，交上层走「关思考」路径
        if truncated and not content.strip():
            raise _TruncatedError('空内容且输出被截断（reasoning 占满配额）')
        # 截断场景下 JSON 解析失败应触发上层重试，而非直接报错
        try:
            result = AiProofreadService._parse_json_response(content, truncated=truncated)
        except RuntimeError:
            if truncated:
                raise _TruncatedError('JSON 解析失败且输出被截断')
            raise
        segments = result.get('segments', [])
        if not isinstance(segments, list):
            segments = []

        # 若被截断且修复后仍无法获取完整结果，抛出异常触发减半重试
        if truncated:
            input_ids = {p.paragraph_id for p in paragraphs}
            returned_ids = {s.get('paragraph_id') for s in segments}
            missing = input_ids - returned_ids
            # errors_only 模式下缺失是正常的（无错误段落不返回），不触发重试
            if missing and len(missing) / len(input_ids) > 0.3 and not opts['errors_only']:
                raise _TruncatedError(f'截断严重：缺失 {len(missing)}/{len(input_ids)} 段')

        # errors_only 模式下不补全缺失段落（由 proofread_chapter 统一补全）
        if not opts['errors_only']:
            input_ids = {p.paragraph_id for p in paragraphs}
            returned_ids = {s.get('paragraph_id') for s in segments}
            for p in paragraphs:
                if p.paragraph_id not in returned_ids:
                    segments.append({
                        'paragraph_id': p.paragraph_id,
                        'type': 'narration',
                        'original': p.text,
                        'corrected': p.text,
                        'has_error': False,
                        'errors': [],
                    })
        return segments
