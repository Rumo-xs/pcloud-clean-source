"""AI 翻译 - AITranslator 核心类
组合 TranslatorPromptMixin / TranslatorProviderMixin / TranslatorLLMMixin，
对外提供统一的文本/列表/VTT/SRT 翻译入口。
"""
import os
import time
import threading
import logging

try:
    import requests
except ImportError:
    requests = None

from .translator_provider import PROVIDERS, LLM_PROVIDERS, TranslatorProviderMixin
from .translator_prompt import TranslatorPromptMixin
from .translator_llm import TranslatorLLMMixin


class AITranslator(TranslatorPromptMixin, TranslatorProviderMixin, TranslatorLLMMixin):
    """统一管理多种翻译 API 服务，支持多 Key 轮询、失败重试。

    通过 Mixin 组合获得：
    - 提示词管理（TranslatorPromptMixin）
    - 多 Provider 适配与百度/火山/有道传统 API（TranslatorProviderMixin）
    - LLM 类 Provider 通用翻译（TranslatorLLMMixin）
    """

    def __init__(self, config_manager=None, research_mode=False, log_callback=None):
        self.cfg_mgr = config_manager
        self.research_mode = research_mode
        self.log = log_callback or logging.getLogger('AITranslator').info
        self._key_indices = {}
        self._lock = threading.Lock()
        self._cache = {}

    def _get_config(self):
        if self.cfg_mgr:
            cfg = self.cfg_mgr.get_server_config()
            return {
                'enabled': cfg.get('translate_api_enabled', False),
                'provider': cfg.get('translate_api_provider', 'baidu'),
                'configs': cfg.get('translate_api_configs', {}),
            }
        return {'enabled': False, 'provider': 'baidu', 'configs': {}}

    def is_available(self):
        cfg = self._get_config()
        if not cfg['enabled']:
            return False
        provider = cfg['provider']
        configs = cfg['configs'].get(provider, [])
        valid = [c for c in configs if self._is_config_valid(provider, c)]
        return len(valid) > 0

    def translate_batch(self, texts, source_lang, target_lang='zh', max_retries=2,
                        context_before=None, context_after=None,
                        category=None, prompt_name=None):
        cfg = self._get_config()
        if not cfg['enabled']:
            return texts
        provider = cfg['provider']
        configs = self._get_valid_configs(provider)
        if not configs:
            return texts

        results = list(texts)
        pending = list(range(len(texts)))
        provider_obj = PROVIDERS.get(provider)

        is_llm = provider in LLM_PROVIDERS
        batch_size = 10 if is_llm else 50

        for attempt in range(max_retries):
            if not pending:
                break
            config = self._next_config(provider)
            if not config:
                break

            batch_success = True
            for batch_start in range(0, len(pending), batch_size):
                batch_indices = pending[batch_start:batch_start + batch_size]
                batch_texts = [texts[i] for i in batch_indices]
                try:
                    if is_llm:
                        translations = self._translate_llm(provider, config, batch_texts, source_lang, target_lang,
                                                          context_before=context_before, context_after=context_after,
                                                          category=category, prompt_name=prompt_name)
                    elif provider == 'baidu':
                        translations = self._translate_baidu(config, batch_texts, source_lang, target_lang)
                    elif provider == 'volcengine':
                        translations = self._translate_volcengine(config, batch_texts, source_lang, target_lang)
                    elif provider == 'youdao':
                        translations = self._translate_youdao(config, batch_texts, source_lang, target_lang)
                    else:
                        return texts

                    if translations and len(translations) == len(batch_texts):
                        for i, t in enumerate(translations):
                            if t and t.strip():
                                results[batch_indices[i]] = t
                    else:
                        batch_success = False
                except Exception as e:
                    self.log(f"AI 翻译失败 (provider={provider}, attempt={attempt+1}, batch {batch_start//batch_size+1}): {e}")
                    batch_success = False
                    time.sleep(1 * (attempt + 1))

            if batch_success:
                break
            time.sleep(0.5 * (attempt + 1))

        return results

    def is_llm_available(self):
        """JSON Output 能力是否可用（需启用 + LLM 型 Provider + 有效配置）。"""
        cfg = self._get_config()
        if not cfg['enabled'] or cfg['provider'] not in LLM_PROVIDERS:
            return False
        return len(self._get_valid_configs(cfg['provider'])) > 0

    def chat_json(self, system_prompt, user_msg, max_retries=2, max_tokens=16384):
        """JSON Output 模式对话，返回解析后的 dict。多 Key 轮询 + 重试。

        system_prompt 由调用方保证逐字稳定，以命中厂商前缀缓存。
        """
        cfg = self._get_config()
        if not cfg['enabled']:
            raise RuntimeError('AI 翻译服务未启用，请先在「AI 设置」中开启翻译 API')
        provider = cfg['provider']
        if provider not in LLM_PROVIDERS:
            raise RuntimeError(f'当前 Provider「{provider}」不支持 JSON 输出，请切换为 LLM 型（DeepSeek/通义/智谱/方舟/OpenAI兼容）')

        last_err = None
        for attempt in range(max_retries):
            config = self._next_config(provider)
            if not config:
                break
            try:
                return self._chat_json_llm(provider, config, system_prompt, user_msg,
                                           max_tokens=max_tokens)
            except Exception as e:
                last_err = e
                self.log(f"AI JSON 请求失败 (provider={provider}, attempt={attempt+1}): {e}")
                time.sleep(1 * (attempt + 1))

        raise RuntimeError(f'AI 请求失败: {last_err}')

    def translate_text(self, text, source_lang, target_lang='zh', category=None, prompt_name=None):
        if not text or not text.strip():
            return text
        result = self.translate_batch([text], source_lang, target_lang, category=category, prompt_name=prompt_name)
        return result[0] if result else text

    def translate_list(self, items, source_lang, target_lang='zh', category=None, prompt_name=None):
        if not items or not isinstance(items, list):
            return items
        result = self.translate_batch(items, source_lang, target_lang, category=category, prompt_name=prompt_name)
        return result if result else items

    def translate_vtt(self, input_path, output_path, source_lang, target_lang='zh', prompt_name=None):
        """翻译VTT字幕文件，支持上下文传递
        Args:
            prompt_name: 可选，指定提示词预设名（覆盖默认subtitle分类预设）
        """
        if not os.path.exists(input_path):
            raise FileNotFoundError(f"字幕文件不存在: {input_path}")

        with open(input_path, 'r', encoding='utf-8') as f:
            content = f.read()

        lines = content.split('\n')
        text_lines = []
        text_indices = []

        for i, line in enumerate(lines):
            stripped = line.strip()
            if not stripped or stripped == 'WEBVTT' or '-->' in stripped or stripped.isdigit():
                continue
            text_lines.append(stripped)
            text_indices.append(i)

        if not text_lines:
            import shutil
            shutil.copy2(input_path, output_path)
            return

        batch_size = 10
        translated = []
        context_lines = 5

        for i in range(0, len(text_lines), batch_size):
            batch = text_lines[i:i+batch_size]
            try:
                context_before = '\n'.join(translated[-context_lines:]) if translated else None
                context_after = '\n'.join(text_lines[min(i + batch_size, len(text_lines)):min(i + batch_size + context_lines, len(text_lines))]) if i + batch_size < len(text_lines) else None

                results = self.translate_batch(batch, source_lang, target_lang,
                                              context_before=context_before,
                                              context_after=context_after,
                                              category='subtitle',
                                              prompt_name=prompt_name)
                translated.extend(results)
            except Exception as e:
                self.log(f"API翻译批次 {i//batch_size + 1} 失败: {e}")
                translated.extend(batch)

        for idx, text_idx in enumerate(text_indices):
            lines[text_idx] = translated[idx]

        with open(output_path, 'w', encoding='utf-8') as f:
            f.write('\n'.join(lines))

    def translate_srt(self, input_path, output_path, source_lang, target_lang='zh'):
        """翻译SRT字幕文件，支持上下文传递"""
        if not os.path.exists(input_path):
            raise FileNotFoundError(f"字幕文件不存在: {input_path}")

        with open(input_path, 'r', encoding='utf-8') as f:
            content = f.read()

        blocks = content.strip().split('\n\n')
        text_blocks = []
        text_indices = []

        for i, block in enumerate(blocks):
            lines = block.split('\n')
            if len(lines) >= 3:
                text = ' '.join(lines[2:])
                text_blocks.append(text)
                text_indices.append(i)

        if not text_blocks:
            import shutil
            shutil.copy2(input_path, output_path)
            return

        batch_size = 10
        translated = []
        context_lines = 5

        for i in range(0, len(text_blocks), batch_size):
            batch = text_blocks[i:i+batch_size]
            try:
                context_before = '\n'.join(translated[-context_lines:]) if translated else None
                context_after = '\n'.join(text_blocks[min(i + batch_size, len(text_blocks)):min(i + batch_size + context_lines, len(text_blocks))]) if i + batch_size < len(text_blocks) else None

                results = self.translate_batch(batch, source_lang, target_lang,
                                              context_before=context_before,
                                              context_after=context_after)
                translated.extend(results)
            except Exception as e:
                self.log(f"API翻译批次 {i//batch_size + 1} 失败: {e}")
                translated.extend(batch)

        for idx, block_idx in enumerate(text_indices):
            lines = blocks[block_idx].split('\n')
            if len(lines) >= 3:
                blocks[block_idx] = f"{lines[0]}\n{lines[1]}\n{translated[idx]}"

        with open(output_path, 'w', encoding='utf-8') as f:
            f.write('\n\n'.join(blocks) + '\n')
