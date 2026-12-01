"""SubtitleEngine 语言检测逻辑"""
import re


class _LanguageMixin:
    """SubtitleEngine 语言检测混入类"""

    def _detect_language_fast(self, model, audio_path):
        """
        前3分钟语言检测方案

        思路：
        1. 用faster-whisper直接转录（不依赖ffmpeg提取）
        2. 限制处理时长到前3分钟
        3. 结合模型语言检测 + 文本字符特征综合判断
        """
        try:
            # Step 1: 用Whisper自动检测语言转录前3分钟
            self.log.info("正在转录前3分钟音频并检测语言...")

            # 使用faster-whisper的max_new_tokens间接限制处理量
            # 同时关闭VAD避免全部过滤
            segs, info = model.transcribe(
                audio_path,
                language=None,  # 自动检测
                vad_filter=False,  # 关闭VAD，避免全部被过滤
                no_speech_threshold=0.1,
                condition_on_previous_text=False,
                beam_size=3,
                max_new_tokens=500,  # 约3分钟的语音量
            )

            # 获取实际音频时长（从faster-whisper的info中获取，如果有的话）
            audio_duration = 0.0
            if hasattr(info, 'duration'):
                audio_duration = info.duration
                self.log.info(f"音频总时长: {audio_duration:.1f}s")

            # 收集转录文本
            full_text = ''
            seg_count = 0
            for seg in segs:
                text = getattr(seg, 'text', '').strip()
                if text:
                    full_text += text + ' '
                    seg_count += 1

            full_text = full_text.strip()

            # 获取模型检测的语言和置信度
            model_lang = info.language if hasattr(info, 'language') else 'ja'
            model_prob = info.language_probability if hasattr(info, 'language_probability') else 0.0

            self.log.info(f"模型检测: {model_lang} (置信度 {model_prob:.2f})")
            self.log.info(f"转录结果: {len(full_text)}字符, {seg_count}段")

            if not full_text:
                self.log.warning("未检测到语音内容，使用默认语言（日语）")
                return 'ja', 0.5

            # Step 2: 文本字符特征分析
            self.log.info("分析文本特征...")

            # 计算各语言的特征分数
            lang_scores = {}

            # 日语特征：假名（平假名+片假名）- 日语独有！
            hiragana = len(re.findall(r'[\u3040-\u309F]', full_text))
            katakana = len(re.findall(r'[\u30A0-\u30FF]', full_text))
            jp_chars = hiragana + katakana

            # 只要有假名，就是日语！
            if jp_chars > 0:
                self.log.info(f"  日语特征: 检测到假名={jp_chars}（平假名={hiragana}, 片假名={katakana}），一定是日语")
                lang_scores['ja'] = 0.95
            else:
                # 没有假名的情况
                cjk_chars = len(re.findall(r'[\u4E00-\u9FFF]', full_text))

                # 中文：纯汉字为主
                if cjk_chars > 0:
                    lang_scores['zh'] = 0.7 + (cjk_chars / len(full_text)) * 0.3
                    self.log.info(f"  中文特征: 仅汉字={cjk_chars}, 分数={lang_scores['zh']:.2f}")

                # 英语特征：拉丁字母
                latin = len(re.findall(r'[a-zA-Z]', full_text))
                if latin > 0:
                    words = len(re.findall(r'[a-zA-Z]+', full_text))
                    spaces = len(re.findall(r'\s', full_text))
                    latin_ratio = latin / len(full_text)
                    avg_word_len = latin / max(words, 1)
                    en_score = latin_ratio * 0.5
                    if 3 <= avg_word_len <= 12:
                        en_score += 0.3
                    if spaces > 0 and words / spaces > 0.4:
                        en_score += 0.2
                    lang_scores['en'] = min(en_score, 1.0)
                    self.log.info(f"  英语特征: 字母={latin}, 单词={words}, 平均长度={avg_word_len:.1f}, 分数={lang_scores['en']:.2f}")

            # 韩语
            hangul = len(re.findall(r'[\uAC00-\uD7AF]', full_text))
            if hangul > 0:
                ko_ratio = hangul / len(full_text)
                lang_scores['ko'] = ko_ratio
                self.log.info(f"  韩语特征: 谚文={hangul}, 分数={lang_scores['ko']:.2f}")

            # 俄语
            cyrillic = len(re.findall(r'[\u0400-\u04FF]', full_text))
            if cyrillic > 0:
                ru_ratio = cyrillic / len(full_text)
                lang_scores['ru'] = ru_ratio
                self.log.info(f"  俄语特征: 西里尔={cyrillic}, 分数={lang_scores['ru']:.2f}")

            # 越南语
            vietnamese_marks = len(re.findall(r'[ơưôêạảấầẩẫậắằẳẵặẹẻẽếềểễệỉịọỏốồổỗộớờởỡợụủứừửữựỳỵỷỹ]', full_text, re.IGNORECASE))
            if vietnamese_marks > 0:
                vi_score = (latin + vietnamese_marks * 3) / max(len(full_text), 1)
                lang_scores['vi'] = min(vi_score, 1.0)
                self.log.info(f"  越南语特征: 特殊符号={vietnamese_marks}, 分数={lang_scores['vi']:.2f}")

            # Step 3: 综合判断
            # 先处理模型检测到的罕见语言（如cy, la等）
            common_langs = ['ja', 'en', 'zh', 'ko', 'ru', 'vi', 'fr', 'de', 'es', 'it', 'pt', 'th', 'ar', 'hi', 'tr']

            if model_lang not in common_langs:
                self.log.warning(f"模型检测到罕见语言 '{model_lang}'，可能是误判")

                # 如果有文本特征支持的语言，优先用文本特征
                if lang_scores:
                    best_lang = max(lang_scores, key=lang_scores.get)
                    best_score = lang_scores[best_lang]
                    if best_score > 0.15:
                        self.log.info(f"✅ 语言检测结果: {best_lang} (文本特征分析修正, 分数={best_score:.2f})")
                        self.log.info(f"   修正: {model_lang}({model_prob:.2f}) -> {best_lang}({best_score:.2f})")
                        preview = full_text[:100] + '...' if len(full_text) > 100 else full_text
                        self.log.info(f"   转录预览: {preview}")
                        return best_lang, best_score

            # 正常判断逻辑
            if not lang_scores:
                self.log.warning("无法识别文本特征，使用模型检测结果")
                return model_lang, model_prob

            # 选择特征分数最高的语言
            best_lang = max(lang_scores, key=lang_scores.get)
            best_score = lang_scores[best_lang]

            # 如果模型检测结果和特征分析一致，直接使用
            if model_lang in lang_scores and lang_scores[model_lang] > 0.3:
                final_lang = model_lang
                final_prob = max(model_prob, lang_scores[model_lang])
                self.log.info(f"✅ 语言检测结果: {final_lang} (模型+特征验证一致, 置信度={final_prob:.2f})")
            elif best_score > 0.2:
                final_lang = best_lang
                final_prob = best_score
                self.log.info(f"✅ 语言检测结果: {final_lang} (文本特征分析, 分数={best_score:.2f})")
                if model_lang != final_lang:
                    self.log.warning(f"注意: 模型检测为 {model_lang}({model_prob:.2f})，但文本特征更符合 {final_lang}")
            else:
                final_lang = model_lang
                final_prob = model_prob
                self.log.info(f"✅ 语言检测结果: {final_lang} (模型检测, 置信度={final_prob:.2f})")

            # 显示转录预览
            preview = full_text[:100] + '...' if len(full_text) > 100 else full_text
            self.log.info(f"   转录预览: {preview}")

            return final_lang, final_prob

        except Exception as e:
            self.log.warning(f"语言检测失败: {e}")
            return 'ja', 0.5

    def _calc_text_score(self, text, lang_code):
        """
        计算文本的语言特征分数

        思路：
        - 如果用错误语言转录，模型会"强行"把声音转换成那种语言的文字
        - 但转换结果会"不自然"：字符分布异常、特殊字符多、乱码比例高
        - 用正确语言转录，结果会更"自然"

        返回：分数越高表示该语言越可能是正确的
        """
        if not text:
            return 0.0

        score = 0.0

        if lang_code == 'ja':
            # 日语特征：平假名、片假名、汉字混合
            hiragana = len(re.findall(r'[\u3040-\u309F]', text))
            katakana = len(re.findall(r'[\u30A0-\u30FF]', text))
            kanji = len(re.findall(r'[\u4E00-\u9FFF]', text))
            total_jp = hiragana + katakana + kanji

            if total_jp > 0:
                # 日语占比
                jp_ratio = total_jp / len(text)
                # 混合度（好的日语应该有平假名+其他）
                mix_score = min(1.0, (hiragana + katakana) / 20)
                score = jp_ratio * 0.7 + mix_score * 0.3

        elif lang_code == 'en':
            # 英语特征：主要是拉丁字母，单词间有空格
            latin = len(re.findall(r'[a-zA-Z]', text))
            spaces = len(re.findall(r'\s', text))
            words = len(re.findall(r'[a-zA-Z]+', text))

            if len(text) > 0:
                latin_ratio = latin / len(text)
                avg_word_len = latin / max(words, 1)

                # 好的英语：字母占比高，单词长度合理(3-10)
                score = latin_ratio * 0.5
                if 3 <= avg_word_len <= 10:
                    score += 0.3
                if spaces > 0 and words / spaces > 0.5:
                    score += 0.2

        elif lang_code == 'zh':
            # 中文特征：汉字为主，标点少
            chinese_chars = len(re.findall(r'[\u4E00-\u9FFF]', text))
            punctuation = len(re.findall(r'[，。！？；：""''（）]', text))

            if len(text) > 0:
                chinese_ratio = chinese_chars / len(text)
                score = chinese_ratio * 0.8 + (1 - min(punctuation / max(len(text), 1), 0.5)) * 0.2

        elif lang_code == 'ko':
            # 韩语特征：谚文（Hangul）
            hangul = len(re.findall(r'[\uAC00-\uD7AF\u1100-\u11FF]', text))

            if len(text) > 0:
                score = hangul / len(text)

        elif lang_code == 'ru':
            # 俄语特征：西里尔字母
            cyrillic = len(re.findall(r'[\u0400-\u04FF]', text))

            if len(text) > 0:
                score = cyrillic / len(text)

        elif lang_code == 'vi':
            # 越南语特征：拉丁字母+特殊符号(ơ, ư, ô, ê, ạ, ả...)
            latin = len(re.findall(r'[a-zA-Z]', text))
            vietnamese_marks = len(re.findall(r'[ơưôêạảấầẩẫậắằẳẵặẹẻẽếềểễệỉịọỏốồổỗộớờởỡợụủứừửữựỳỵỷỹ]', text, re.IGNORECASE))

            if len(text) > 0:
                score = (latin + vietnamese_marks * 2) / len(text)

        return min(score, 1.0)  # 最高1分

    def _analyze_text_language(self, text):
        """
        分析文本的语言特征，返回最可能的语言和置信度

        返回: (language_code, confidence_score)

        关键规则：假名（平假名+片假名）是日语独有的字符
        - 只要检测到假名，就一定是日语，不可能是中文
        - 中文和韩文都不会使用假名
        """
        if not text:
            return 'ja', 0.0

        # 日语特征：假名（平假名+片假名）- 日语独有！
        hiragana = len(re.findall(r'[\u3040-\u309F]', text))
        katakana = len(re.findall(r'[\u30A0-\u30FF]', text))
        jp_chars = hiragana + katakana

        # 只要有假名，就是日语！
        if jp_chars > 0:
            return 'ja', 0.95

        # 汉字（只有在没有假名的情况下才考虑中文）
        cjk_chars = len(re.findall(r'[\u4E00-\u9FFF]', text))

        lang_scores = {}

        # 没有假名的情况：
        # 可能是中文（纯汉字）或韩语（谚文）或俄语（西里尔）等

        # 中文：纯汉字为主
        if cjk_chars > 0:
            lang_scores['zh'] = 0.7 + (cjk_chars / len(text)) * 0.3

        # 韩语特征：谚文（Hangul）
        hangul = len(re.findall(r'[\uAC00-\uD7AF]', text))
        if hangul > 0:
            ko_ratio = hangul / len(text)
            lang_scores['ko'] = ko_ratio

        # 俄语特征：西里尔字母
        cyrillic = len(re.findall(r'[\u0400-\u04FF]', text))
        if cyrillic > 0:
            ru_ratio = cyrillic / len(text)
            lang_scores['ru'] = ru_ratio

        # 英语特征：拉丁字母
        latin = len(re.findall(r'[a-zA-Z]', text))
        if latin > 0:
            words = len(re.findall(r'[a-zA-Z]+', text))
            spaces = len(re.findall(r'\s', text))
            latin_ratio = latin / len(text)
            avg_word_len = latin / max(words, 1)

            en_score = latin_ratio * 0.5
            if 3 <= avg_word_len <= 12:
                en_score += 0.3
            if spaces > 0 and words / spaces > 0.4:
                en_score += 0.2
            lang_scores['en'] = min(en_score, 1.0)

        # 越南语特征：拉丁字母+特殊符号
        vietnamese_marks = len(re.findall(r'[ơưôêạảấầẩẫậắằẳẵặẹẻẽếềểễệỉịọỏốồổỗộớờởỡợụủứừửữựỳỵỷỹ]', text, re.IGNORECASE))
        if vietnamese_marks > 0:
            vi_score = (latin + vietnamese_marks * 3) / max(len(text), 1)
            lang_scores['vi'] = min(vi_score, 1.0)

        if not lang_scores:
            return 'ja', 0.0

        best_lang = max(lang_scores, key=lang_scores.get)
        best_score = lang_scores[best_lang]

        return best_lang, best_score
