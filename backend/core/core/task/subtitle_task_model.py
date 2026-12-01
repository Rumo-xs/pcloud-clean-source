"""SubtitleTask 数据类"""
import time


class SubtitleTask:
    def __init__(self, video_path, output_dir, auto_translate=True, target_lang='zh', source_lang=None, prompt_name=None, task_modes=None, engine_provider='local'):
        self.video_path = video_path
        self.output_dir = output_dir
        self.auto_translate = auto_translate
        self.target_lang = target_lang
        self.source_lang = source_lang  # 用户指定的源语言
        self.prompt_name = prompt_name  # 用户指定的翻译提示词预设名
        # 语音识别提供方：'local'=本地/云端ASR引擎（默认）；'vivo'=vivo 语音转写插件(外部应用)
        # 插件缺失时任务会以清晰错误失败，不影响其它本地任务。
        self.engine_provider = engine_provider or 'local'
        # 任务模式列表：支持组合，可选 asr / translate / t2s
        # - asr: 仅语音识别（不翻译）
        # - translate: 仅翻译（要求已有原语言字幕）
        # - t2s: 繁简转换（要求已有中文字幕）
        # - transcribe: 识别+翻译（向后兼容，等价于 [asr, translate]）
        # 默认 None 时回退到旧的 transcribe 行为
        self.task_modes = task_modes
        self.id = str(time.time())
        self.status = 'queued'
        self.progress = 0.0
        self.current_time = 0.0
        self.total_duration = 0.0
        self.speed = 0.0
        self.error = None
        self.vtt_original = None
        self.vtt_translated = None
        self.vtt_bilingual = None
        self.device_used = 'unknown'
        self.cancelled = False  # 取消标志
        self.logs = []  # 任务处理日志，供前端进度弹窗显示

    def get_effective_modes(self):
        """获取归一化后的任务模式列表
        返回：list of str, 元素 ∈ {asr, translate, t2s}
        """
        modes = self.task_modes
        if not modes or not isinstance(modes, (list, tuple)):
            # 旧行为：识别+翻译
            return ['asr', 'translate']
        normalized = []
        for m in modes:
            m = (m or '').strip()
            if m == 'transcribe':
                # 旧 transcribe 模式展开为 asr+translate
                if 'asr' not in normalized:
                    normalized.append('asr')
                if 'translate' not in normalized:
                    normalized.append('translate')
            elif m in ('asr', 'translate', 't2s') and m not in normalized:
                normalized.append(m)
        # 至少保证一个
        return normalized or ['asr', 'translate']

    def add_log(self, msg):
        """添加一条任务日志"""
        timestamp = time.strftime('%H:%M:%S')
        self.logs.append(f"[{timestamp}] {msg}")
        # 限制日志数量，保留最近 80 条
        if len(self.logs) > 80:
            self.logs = self.logs[-80:]
