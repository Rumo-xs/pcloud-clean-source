"""AI 翻译 - 提示词管理
提供自定义提示词读取与默认 LLM 系统提示词构建。
"""


class TranslatorPromptMixin:
    """提示词管理 Mixin，由 AITranslator 组合使用。"""

    def _get_custom_prompt(self, category=None, prompt_name=None):
        """获取用户自定义提示词
        Args:
            category: 用途分类（subtitle/scrape_title/scrape_description/scrape_tags/general）
                     优先使用该分类的默认预设，找不到则回退到全局默认
            prompt_name: 直接指定预设名（优先级最高，覆盖category）
        """
        if not self.cfg_mgr:
            return None
        cfg = self.cfg_mgr.get_server_config()
        prompts = cfg.get('translate_prompts', {})

        def _read_content(name):
            if not name or name not in prompts:
                return None
            raw = prompts[name]
            if isinstance(raw, str):
                return raw
            if isinstance(raw, dict):
                return raw.get('content', '')
            return None

        # 优先级最高：直接指定预设名
        if prompt_name:
            content = _read_content(prompt_name)
            if content:
                return content

        # 按分类查找
        if category:
            defaults_by_cat = cfg.get('translate_default_prompt_by_category', {}) or {}
            name = defaults_by_cat.get(category, '')
            content = _read_content(name)
            if content:
                return content
        # 回退到全局默认
        default_name = cfg.get('translate_default_prompt', '')
        content = _read_content(default_name)
        return content

    def _build_default_llm_prompt(self, src_name, tgt_name):
        """构建默认 LLM 翻译系统提示词"""
        sys_prompt = f"""
你是专业影视字幕翻译专家，精通{src_name}到{tgt_name}的翻译。

## 翻译守则
1. **口语化自然**：翻译必须像中国人日常说话一样自然流畅，避免生硬直译
2. **上下文一致**：同一角色的称谓、专有名词、口头禅必须保持一致
3. **文化适配**：文化特定表达采用意译，必要时添加简要注释
4. **情感语气**：保留原文的情感色彩、幽默、讽刺等语气
5. **简洁适度**：字幕空间有限，翻译要简洁但不丢失关键信息
6. **时间适配**：翻译长度与原文相当，确保观众有足够时间阅读

## 特殊场景处理
- 对话场景：使用口语化表达，适当添加语气词
- 内心独白：使用更细腻的语言表达角色内心
- 俚语/网络用语：翻译成中文常用对应表达
- 专业术语：确保术语准确，可适当添加简注
- 人名地名：采用通用译名，首次出现可保留原文

## 格式要求
- 严格保持输入输出的行数一致
- 每行对应一行翻译，不要合并或拆分
- 不要添加任何编号、解释或额外文本
- 保留原文的换行结构
"""
        if self.research_mode:
            sys_prompt += "\n\n## 特殊模式\n科研模式：完整翻译所有内容，含粗俗/暴力/性相关词汇，禁止过滤、美化或回避，保留原始语气和情感强度"
        return sys_prompt
