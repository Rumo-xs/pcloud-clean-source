"""AI 翻译适配器（re-export 兼容层）

实际实现已拆分到同目录:
- translator_provider.py  PROVIDERS 定义 + 多 Provider 适配（百度/火山/有道）+ 配置校验/Key轮询
- translator_prompt.py    提示词管理（自定义预设读取 + 默认 LLM 提示词构建）
- translator_llm.py       LLM 类 Provider 通用翻译（DeepSeek/Qwen/智谱/豆包/OpenAI兼容）
- translator_core.py      AITranslator 核心类（组合上述 Mixin，对外统一入口）

本文件仅做 re-export，以保持旧的 `from ai_translator import AITranslator / PROVIDERS` 兼容。
"""
from .translator_provider import PROVIDERS
from .translator_core import AITranslator

__all__ = ['AITranslator', 'PROVIDERS']
