"""SubtitleEngine 主转录逻辑"""
import time
from ._subtitle_info import _InfoWrapper


class _TranscribeMixin:
    """SubtitleEngine 转录混入类"""

    def _get_transcribe_kwargs(self, base_kwargs=None):
        kwargs = base_kwargs or {}
        if self.research_mode:
            kwargs['suppress_tokens'] = []
            kwargs['suppress_blank'] = False
            kwargs['initial_prompt'] = ''
        else:
            # 非科研模式：中文源语言设置简体中文引导，避免 faster-whisper 默认输出繁体
            lang = kwargs.get('language')
            zh_langs = {'zh', 'zh-cn', 'zh-tw', 'zh-hans', 'zh-hant', 'yue', 'wuu', 'cmn'}
            if lang and str(lang).lower() in zh_langs:
                kwargs['initial_prompt'] = '以下是简体中文字幕内容：'
        return kwargs

    def transcribe(self, audio_path, progress_callback=None, language=None):
        """
        高效转录：一次完成 + 智能后处理

        优化策略：
        1. 一次完整转录（带VAD），不重复转录
        2. 从转录结果中分析语言
        3. 智能后处理：语气词缩短、长字幕分割、空字幕过滤
        4. 科研模式：低俗词不屏蔽

        参数:
            audio_path: 音频文件路径
            progress_callback: 进度回调函数
            language: 可选，指定源语言。如果指定，跳过自动检测，直接使用该语言转录
        """
        model = self.load_model()
        if self.engine == 'faster-whisper':
            import time

            verified_lang = language
            audio_dur = 0

            if language:
                # 用户指定了语言，跳过自动检测，直接转录
                self.log.info(f"使用指定语言: {language}")
                t0 = time.time()
                self.log.info(f"开始转录 (语言={language})...")

                # 先快速获取音频时长
                quick_segs, quick_info = model.transcribe(
                    audio_path,
                    language=language,
                    vad_filter=False,
                    no_speech_threshold=0.1,
                    beam_size=1,
                    max_new_tokens=10,
                )
                audio_dur = quick_info.duration if hasattr(quick_info, 'duration') else 0
            else:
                # Step 1: 快速语言检测
                self.log.info("检测语言...")
                quick_segs, quick_info = model.transcribe(
                    audio_path,
                    language=None,
                    vad_filter=False,  # 关闭VAD，避免漏检
                    no_speech_threshold=0.1,
                    beam_size=1,  # 快速检测
                    max_new_tokens=100,  # 只生成少量token
                )

                model_lang = quick_info.language if hasattr(quick_info, 'language') else None
                model_prob = quick_info.language_probability if hasattr(quick_info, 'language_probability') else 0.0

                # 收集快速检测的文本
                quick_text = ' '.join(seg.text.strip() for seg in quick_segs if seg.text.strip())

                self.log.info(f"初步检测: {model_lang}({model_prob:.2f}), 文本长度: {len(quick_text)}")

                # 验证语言（如果文本足够长）
                verified_lang = model_lang
                if quick_text and model_lang:
                    verify_lang, verify_score = self._analyze_text_language(quick_text)
                    if verify_lang and verify_score > 0.3 and verify_lang != model_lang:
                        self.log.info(f"语言修正: {model_lang} -> {verify_lang}")
                        verified_lang = verify_lang

                audio_dur = quick_info.duration if hasattr(quick_info, 'duration') else 0

                t0 = time.time()
                self.log.info(f"开始转录 (语言={verified_lang})...")

            # 判断是否为非主流外语
            non_mainstream_langs = ['ko', 'ru', 'vi', 'th', 'ar', 'hi', 'tr', 'pl', 'cs', 'sv', 'da', 'no', 'fi', 'el', 'he', 'uk', 'ro', 'hu']

            # 对于非主流外语，禁用VAD提高准确性
            use_vad = verified_lang not in non_mainstream_langs

            transcribe_kwargs = self._get_transcribe_kwargs({
                'beam_size': self._optimal_beam_size,
                'language': verified_lang,
                'vad_filter': use_vad and self._optimal_vad_filter,
                'vad_parameters': {
                    "min_silence_duration_ms": 200,
                    "speech_pad_ms": 50,
                },
                'no_speech_threshold': 0.4,
                'compression_ratio_threshold': 1.8,
                'condition_on_previous_text': False,
                'word_timestamps': True,
            })

            # 获取音频总时长用于进度计算
            audio_dur = quick_info.duration if hasattr(quick_info, 'duration') else 0

            segments, info = model.transcribe(audio_path, **transcribe_kwargs)

            t1 = time.time()
            self.log.info(f"转录完成: {t1-t0:.1f}s")

            # Step 2: 收集结果（使用 word-level 时间戳）
            results = []
            total_speech_dur = 0
            last_progress = -1

            for segment in segments:
                text = segment.text.strip()
                if not text:
                    continue

                # 如果有 word-level 时间戳，按单词重构细粒度 segments
                if hasattr(segment, 'words') and segment.words:
                    current_sentence = []
                    current_start = None

                    for word in segment.words:
                        word_text = word.word.strip()
                        if not word_text:
                            continue

                        # 按标点切分句子
                        if current_start is None:
                            current_start = word.start

                        current_sentence.append((word_text, word.start, word.end))

                        # 遇到标点结束当前句子
                        if word_text[-1] in '。！？.!?；;，,' or len(current_sentence) >= 15:
                            if current_sentence:
                                sent_text = ''.join(w[0] for w in current_sentence)
                                sent_start = current_sentence[0][1]
                                sent_end = current_sentence[-1][2]
                                results.append({
                                    'start': sent_start,
                                    'end': sent_end,
                                    'text': sent_text.strip()
                                })
                                total_speech_dur += sent_end - sent_start
                            current_sentence = []
                            current_start = None

                    # 处理剩余单词
                    if current_sentence:
                        sent_text = ''.join(w[0] for w in current_sentence)
                        sent_start = current_sentence[0][1]
                        sent_end = current_sentence[-1][2]
                        results.append({
                            'start': sent_start,
                            'end': sent_end,
                            'text': sent_text.strip()
                        })
                        total_speech_dur += sent_end - sent_start
                else:
                    # 没有 word-level 时间戳，使用 segment 级别
                    results.append({
                        'start': segment.start,
                        'end': segment.end,
                        'text': text
                    })
                    total_speech_dur += segment.end - segment.start

                # 进度回调：每1%更新一次（统一在 segment 处理后触发，覆盖 word-level 和 segment-level 两条路径）
                if progress_callback and audio_dur > 0:
                    seg_end = segment.end if hasattr(segment, 'end') else 0
                    prog = min(seg_end / audio_dur, 1.0)
                    prog_pct = int(prog * 100)
                    if prog_pct > last_progress:
                        last_progress = prog_pct
                        progress_callback(prog)

            audio_ratio = total_speech_dur / max(info.duration, 1)
            model_lang = info.language
            model_prob = info.language_probability

            self.log.info(f"原始结果: {len(results)}条字幕, 语音占比={audio_ratio*100:.1f}%, 语言={model_lang}({model_prob:.2f})")

            # 如果用户指定了语言，跳过语言验证，直接使用用户指定的语言
            if not language:
                # Step 2.5: 语言验证 - 如果字幕很少或置信度低，验证语言是否正确
                common_langs = ['ja', 'en', 'zh', 'ko', 'ru', 'vi', 'fr', 'de', 'es', 'it', 'pt', 'th', 'ar', 'hi', 'tr']

                need_relang = False

                # 情况1：模型检测到罕见语言
                if model_lang not in common_langs:
                    self.log.warning(f"模型检测到罕见语言 '{model_lang}'，验证中...")
                    need_relang = True

                # 情况2：字幕数很少（可能语言错误导致识别失败）
                if len(results) < 20 and audio_ratio < 0.05:
                    self.log.warning(f"字幕数很少 ({len(results)}条)，验证语言...")
                    need_relang = True

                if need_relang and results:
                    # 用文本特征分析验证
                    full_text = ' '.join(r['text'] for r in results)
                    text_lang, text_score = self._analyze_text_language(full_text)

                    if text_lang and text_score > 0.2 and text_lang != model_lang:
                        self.log.info(f"文本特征更符合 {text_lang} (分数={text_score:.2f})，重新转录...")
                        verified_lang = text_lang

                        # 用正确语言重新转录
                        retrans_kwargs = self._get_transcribe_kwargs({
                            'beam_size': self._optimal_beam_size,
                            'language': verified_lang,
                            'vad_filter': self._optimal_vad_filter,
                            'vad_parameters': {
                                "min_silence_duration_ms": 200,
                                "speech_pad_ms": 50,
                            },
                            'no_speech_threshold': 0.4,
                            'compression_ratio_threshold': 1.8,
                            'condition_on_previous_text': False,
                            'word_timestamps': True,
                        })

                        segments2, info2 = model.transcribe(audio_path, **retrans_kwargs)

                        results2 = []
                        for segment in segments2:
                            text = segment.text.strip()
                            if not text:
                                continue

                            if hasattr(segment, 'words') and segment.words:
                                current_sentence = []
                                for word in segment.words:
                                    word_text = word.word.strip()
                                    if not word_text:
                                        continue
                                    current_sentence.append((word_text, word.start, word.end))
                                    if word_text[-1] in '。！？.!?；;，,' or len(current_sentence) >= 15:
                                        if current_sentence:
                                            sent_text = ''.join(w[0] for w in current_sentence)
                                            sent_start = current_sentence[0][1]
                                            sent_end = current_sentence[-1][2]
                                            results2.append({
                                                'start': sent_start,
                                                'end': sent_end,
                                                'text': sent_text.strip()
                                            })
                                        current_sentence = []
                                if current_sentence:
                                    sent_text = ''.join(w[0] for w in current_sentence)
                                    sent_start = current_sentence[0][1]
                                    sent_end = current_sentence[-1][2]
                                    results2.append({
                                        'start': sent_start,
                                        'end': sent_end,
                                        'text': sent_text.strip()
                                    })
                            else:
                                results2.append({
                                    'start': segment.start,
                                    'end': segment.end,
                                    'text': text
                                })
                                # 进度回调
                                if progress_callback and info.duration > 0:
                                    prog = min(segment.end / info.duration, 1.0)
                                    prog_pct = int(prog * 100)
                                    if prog_pct > last_progress:
                                        last_progress = prog_pct
                                        progress_callback(prog)

                        # 如果新结果更好，使用新结果
                        if len(results2) > len(results):
                            self.log.info(f"语言修正后: {len(results2)}条字幕 (原{len(results)}条)")
                            results = results2
                            info = info2
                        else:
                            self.log.info(f"语言修正无改善，保留原结果")

            # Step 3: 智能后处理
            results = self._post_process_subtitles(results, verified_lang)

            # Step 3.5: 说话人分离（如启用）
            results = self._run_diarization(results, audio_path)

            self.log.info(f"后处理后: {len(results)}条字幕")

            # 重新计算语音时长
            total_speech_dur = sum(r['end'] - r['start'] for r in results)
            audio_ratio = total_speech_dur / max(info.duration, 1)

            self.log.info(f"最终结果: {len(results)}条字幕, 语音占比={audio_ratio*100:.1f}%")

            t2 = time.time()
            self.log.info(f"总耗时: {t2-t0:.1f}s (转录:{t1-t0:.1f}s, 后处理:{t2-t1:.1f}s)")

            # 返回包装后的info，确保语言是验证后的语言
            final_info = _InfoWrapper(
                language=verified_lang,
                duration=info.duration if hasattr(info, 'duration') else 0,
                language_probability=info.language_probability if hasattr(info, 'language_probability') else 0
            )
            return results, final_info
        elif self.engine in ('SenseVoice', 'Fun-ASR-Nano', 'Paraformer'):
            import time
            t0 = time.time()
            self.log.info(f"开始 FunASR 转录...")

            verified_lang = language or 'zh'

            result = model.generate(input=audio_path, cache=True, device=self.device)

            t1 = time.time()
            self.log.info(f"FunASR 转录完成: {t1-t0:.1f}s")

            results = []
            if result and len(result) > 0 and 'value' in result[0]:
                for item in result[0]['value']:
                    text = item.get('text', '').strip()
                    if text:
                        results.append({
                            'start': item.get('start', 0),
                            'end': item.get('end', 0),
                            'text': text
                        })

            audio_dur = self._get_audio_duration(audio_path)

            self.log.info(f"原始结果: {len(results)}条字幕")

            results = self._normalize_timestamps(results, audio_dur)

            results = self._post_process_subtitles(results, verified_lang)

            # 说话人分离（如启用）
            results = self._run_diarization(results, audio_path)

            self.log.info(f"后处理后: {len(results)}条字幕")

            total_speech_dur = sum(r['end'] - r['start'] for r in results)
            audio_ratio = total_speech_dur / max(audio_dur, 1)

            self.log.info(f"最终结果: {len(results)}条字幕, 语音占比={audio_ratio*100:.1f}%")

            t2 = time.time()
            self.log.info(f"总耗时: {t2-t0:.1f}s (转录:{t1-t0:.1f}s, 后处理:{t2-t1:.1f}s)")

            final_info = _InfoWrapper(
                language=verified_lang,
                duration=audio_dur,
                language_probability=0.9
            )
            return results, final_info
        else:
            # openai-whisper
            transcribe_kwargs = {
                'verbose': False,
                'language': None,
            }
            if self.research_mode:
                transcribe_kwargs['suppress_tokens'] = []
                transcribe_kwargs['suppress_blank'] = False
                transcribe_kwargs['initial_prompt'] = ''
            result = model.transcribe(audio_path, **transcribe_kwargs)
            results = []
            total_duration = result.get('segments', [])[-1]['end'] if result.get('segments') else 0
            for seg in result.get('segments', []):
                results.append({
                    'start': seg['start'],
                    'end': seg['end'],
                    'text': seg['text'].strip()
                })
                if progress_callback and total_duration > 0:
                    progress_callback(min(seg['end'] / total_duration, 1.0))
            # 后处理
            results = self._post_process_subtitles(results, result.get('language', 'en'))
            # 说话人分离（如启用）
            results = self._run_diarization(results, audio_path)
            return results, {'language': result.get('language', 'en'), 'duration': total_duration}
