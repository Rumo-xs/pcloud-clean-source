"""SubtitleEngine 的 InfoWrapper 辅助类"""


class _InfoWrapper:
    """包装 faster-whisper 的 TranscriptionInfo，兼容 .language / .duration 属性访问"""
    def __init__(self, language, duration, language_probability=0):
        self.language = language
        self.duration = duration
        self.language_probability = language_probability
