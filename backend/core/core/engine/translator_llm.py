"""AI 翻译 - LLM 通用翻译逻辑
适用于 DeepSeek / 通义千问 / 智谱 / 火山方舟(豆包) / OpenAI 兼容等 LLM 类 Provider。
"""
import json
import re

try:
    import requests
except ImportError:
    requests = None

from .translator_provider import PROVIDERS

# 记录「不支持 thinking 开关」的 (provider, model)，避免每次请求都白试一次（进程内有效）
_THINKING_OFF_UNSUPPORTED = set()


class TranslatorLLMMixin:
    """LLM 通用翻译 Mixin，由 AITranslator 组合使用。

    依赖 TranslatorProviderMixin 提供 _map_lang，依赖 TranslatorPromptMixin
    提供 _get_custom_prompt / _build_default_llm_prompt。
    """

    def _translate_llm(self, provider, config, texts, source_lang, target_lang,
                       context_before=None, context_after=None,
                       category=None, prompt_name=None):
        if not requests:
            raise RuntimeError("requests 库未安装")

        api_key = config.get('api_key', '')
        model = config.get('model', '')
        if not model:
            model = PROVIDERS[provider].get('auth_fields', [{}])[-1].get('default', 'deepseek-chat')
        endpoint = config.get('endpoint', PROVIDERS[provider]['endpoint'])
        if not endpoint:
            endpoint = PROVIDERS.get(provider, {}).get('endpoint', '')

        src_name = self._map_lang(provider, source_lang)
        tgt_name = self._map_lang(provider, target_lang)

        custom_prompt = self._get_custom_prompt(category=category, prompt_name=prompt_name)
        if custom_prompt and custom_prompt.strip():
            sys_prompt = custom_prompt
        else:
            sys_prompt = self._build_default_llm_prompt(src_name, tgt_name)

        joined = '\n'.join(texts)
        user_msg = f"翻译以下{len(texts)}行文本：\n\n{joined}"

        if context_before and context_before:
            user_msg = f"""
以下是待翻译的字幕内容，前后有上下文供参考：

【上文（已翻译）】
{context_before}

【待翻译】
{joined}

【下文（原文）】
{context_after}

请基于上下文理解，翻译"待翻译"部分，保持术语和语气一致。
"""

        payload = {
            'model': model,
            'messages': [
                {'role': 'system', 'content': sys_prompt},
                {'role': 'user', 'content': user_msg},
            ],
            'temperature': 0.1,
            'max_tokens': 4096,
        }

        headers = {
            'Content-Type': 'application/json',
            'Authorization': f'Bearer {api_key}',
        }

        resp = requests.post(endpoint, headers=headers, json=payload, timeout=120)
        data = resp.json()

        if 'error' in data:
            raise RuntimeError(f"LLM 翻译错误: {data['error']}")
        if 'code' in data and data.get('code') != 0:
            raise RuntimeError(f"LLM 翻译错误: {data}")

        content = data['choices'][0]['message']['content'].strip()
        lines = content.split('\n')

        if len(lines) == len(texts):
            return lines

        cleaned = [l.strip() for l in lines if l.strip()]
        if len(cleaned) == len(texts):
            return cleaned

        return self._parse_llm_fallback(content, texts)

    def _chat_json_llm(self, provider, config, system_prompt, user_msg, max_tokens=16384):
        """调用 LLM 并开启 JSON Output（response_format=json_object），返回解析后的 dict。

        system_prompt 应保持逐字稳定，以便命中厂商侧前缀缓存。
        默认关闭思考（thinking=disabled）：解析类任务无需长思考，思考型模型
        （deepseek-flash/reasoner 等）会把 max_tokens 全部消耗在 reasoning_content
        上导致 content 为空或中途截断；端点不支持该参数时自动降级重试。
        """
        if not requests:
            raise RuntimeError("requests 库未安装")

        api_key = config.get('api_key', '')
        model = config.get('model', '')
        if not model:
            model = PROVIDERS[provider].get('auth_fields', [{}])[-1].get('default', 'deepseek-chat')
        endpoint = config.get('endpoint', PROVIDERS[provider]['endpoint'])
        if not endpoint:
            endpoint = PROVIDERS.get(provider, {}).get('endpoint', '')

        payload = {
            'model': model,
            'messages': [
                {'role': 'system', 'content': system_prompt},
                {'role': 'user', 'content': user_msg},
            ],
            'temperature': 0.1,
            'max_tokens': max_tokens,
            'response_format': {'type': 'json_object'},
        }
        memo_key = (provider, model)
        if memo_key not in _THINKING_OFF_UNSUPPORTED:
            payload['thinking'] = {'type': 'disabled'}

        headers = {
            'Content-Type': 'application/json',
            'Authorization': f'Bearer {api_key}',
        }

        def _post():
            return requests.post(endpoint, headers=headers, json=payload, timeout=180)

        resp = _post()
        # 可选参数逐级降级：thinking → response_format → max_tokens 过大逐次减半
        if resp.status_code >= 400 and 'thinking' in payload:
            _THINKING_OFF_UNSUPPORTED.add(memo_key)
            self.log(f"{provider}/{model} 端点不支持 thinking 开关，已降级（后续请求跳过）")
            payload.pop('thinking', None)
            resp = _post()
        if resp.status_code >= 400 and 'response_format' in (resp.text or ''):
            # 兼容不支持 JSON Output 的 OpenAI 兼容端点：去掉该字段重试一次
            payload.pop('response_format', None)
            resp = _post()
        while resp.status_code >= 400 and 'max_tokens' in (resp.text or '') and payload.get('max_tokens', 0) > 4096:
            payload['max_tokens'] = max(4096, payload['max_tokens'] // 2)
            self.log(f"{provider}/{model} max_tokens 被拒，降为 {payload['max_tokens']}")
            resp = _post()

        try:
            data = resp.json()
        except ValueError:
            raise RuntimeError(f"LLM 返回非 JSON 响应(HTTP {resp.status_code}): {(resp.text or '')[:200]}")
        if 'error' in data:
            raise RuntimeError(f"LLM 请求错误: {data['error']}")
        if 'code' in data and data.get('code') != 0:
            raise RuntimeError(f"LLM 请求错误: {data}")

        choices = data.get('choices') or []
        if not choices:
            raise RuntimeError(f"LLM 返回缺少 choices: {str(data)[:200]}")
        choice = choices[0]
        content = ((choice.get('message') or {}).get('content') or '').strip()
        if not content:
            usage = data.get('usage') or {}
            r_tokens = (usage.get('completion_tokens_details') or {}).get('reasoning_tokens')
            raise RuntimeError(
                f"LLM 未返回内容(finish_reason={choice.get('finish_reason')}, "
                f"reasoning_tokens={r_tokens}, max_tokens={payload.get('max_tokens')})"
            )
        return self._parse_json_content(content)

    def _parse_json_content(self, content):
        """解析 LLM 返回的 JSON 内容，容忍 ```json 围栏、前后缀文本与截断（抢救完整条目）。"""
        text = (content or '').strip()
        if text.startswith('```'):
            text = re.sub(r'^```[a-zA-Z]*\s*', '', text)
            text = re.sub(r'\s*```$', '', text)
        try:
            return json.loads(text)
        except (json.JSONDecodeError, ValueError):
            pass
        match = re.search(r'\{.*\}', text, re.DOTALL)
        if match:
            try:
                return json.loads(match.group())
            except (json.JSONDecodeError, ValueError):
                pass
        salvaged = self._salvage_items(text)
        if salvaged:
            return {'items': salvaged}
        raise RuntimeError(f"LLM 返回内容不是合法 JSON: {text[:200]} …… {text[-200:]}")

    @staticmethod
    def _salvage_items(text):
        """从被截断的 {"items":[{...},{... 中抢救出完整的 item 对象；无法抢救返回 None。"""
        m = re.search(r'"items"\s*:\s*\[', text)
        if not m:
            return None
        items, depth, start = [], 0, None
        in_str = esc = False
        for i in range(m.end(), len(text)):
            ch = text[i]
            if in_str:
                if esc:
                    esc = False
                elif ch == '\\':
                    esc = True
                elif ch == '"':
                    in_str = False
                continue
            if ch == '"':
                in_str = True
            elif ch == '{':
                if depth == 0:
                    start = i
                depth += 1
            elif ch == '}':
                if depth > 0:
                    depth -= 1
                    if depth == 0 and start is not None:
                        try:
                            obj = json.loads(text[start:i + 1])
                            if isinstance(obj, dict):
                                items.append(obj)
                        except (json.JSONDecodeError, ValueError):
                            pass
                        start = None
            elif ch == ']' and depth == 0:
                break
        return items or None

    def _parse_llm_fallback(self, content, texts):
        patterns = [
            r'^\d+[.、]\s*',
            r'^["""\']\s*',
            r'\s*["""\']$',
        ]
        lines = content.split('\n')
        cleaned = []
        for line in lines:
            line = line.strip()
            if not line:
                continue
            for p in patterns:
                line = re.sub(p, '', line)
            if line:
                cleaned.append(line)

        if len(cleaned) == len(texts):
            return cleaned
        if len(cleaned) > len(texts):
            return cleaned[:len(texts)]
        result = list(texts)
        for i in range(min(len(cleaned), len(result))):
            result[i] = cleaned[i]
        return result
