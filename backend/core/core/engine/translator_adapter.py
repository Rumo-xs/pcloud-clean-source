import os
from pyvideotrans import translator

class VideoTransTranslator:
    def __init__(self, channel='google', appid='', secret='', proxy=''):
        self.channel = channel
        self.appid = appid
        self.secret = secret
        self.proxy = proxy

    def translate_text(self, text, target_lang='zh-cn', source_lang='auto'):
        """
        使用 pyvideotrans 翻译单条文本
        返回翻译后的文本，失败返回原文
        """
        try:
            # pyvideotrans 的翻译接口，返回结果 dict
            result = translator.run(
                text=text,
                target_language=target_lang,
                source_language=source_lang,
                translate_type=self.channel,
                appid=self.appid,
                secret=self.secret,
                proxy=self.proxy
            )
            if result and result.get('code') == 200:
                return result.get('text', text)
            else:
                return text
        except Exception:
            return text

    def translate_batch(self, texts, target_lang='zh-cn', source_lang='auto'):
        """批量翻译"""
        return [self.translate_text(t, target_lang, source_lang) for t in texts]