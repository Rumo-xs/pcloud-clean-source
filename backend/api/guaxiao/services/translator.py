"""翻译工具服务：语言检测。

FR-8 合规：services 层 0 Flask 导入。
注意：_get_translator 使用 current_app.config，按约束#3 保留在 routes 层
（routes/save.py，因 save_video_info 是主要使用者）。
"""


def _detect_lang(text):
    """检测文本的主要语言，支持中文、英文、日文、韩文、俄文等。"""
    if not text:
        return 'zh'

    text = str(text)
    total = len(text)
    if total == 0:
        return 'zh'

    # 日文：检测平假名、片假名
    kana_count = sum(1 for c in text if '\u3040' <= c <= '\u309F' or '\u30A0' <= c <= '\u30FF')
    if kana_count > max(2, total * 0.05):
        return 'ja'

    # 韩文：检测Hangul字符
    hangul_count = sum(1 for c in text if '\uAC00' <= c <= '\uD7AF')
    if hangul_count > max(2, total * 0.05):
        return 'ko'

    # 俄文：检测西里尔字母
    cyrillic_count = sum(1 for c in text if '\u0410' <= c <= '\u044F' or '\u0400' <= c <= '\u04FF')
    if cyrillic_count > max(2, total * 0.05):
        return 'ru'

    # 英文：检测是否主要由英文字母组成（不含中文、日文、韩文）
    latin_count = sum(1 for c in text if 'A' <= c <= 'Z' or 'a' <= c <= 'z')
    non_asian_count = sum(1 for c in text if not ('\u4E00' <= c <= '\u9FFF'
                                                   or '\u3040' <= c <= '\u30FF'
                                                   or '\uAC00' <= c <= '\uD7AF'))

    if non_asian_count > 0 and latin_count / non_asian_count > 0.5:
        has_cjk = any('\u4E00' <= c <= '\u9FFF' for c in text)
        if not has_cjk or latin_count > has_cjk:
            return 'en'

    # 默认中文
    return 'zh'
