"""SubtitleEngine 后处理逻辑（时间戳归一化、说话人分离、字幕后处理）"""
import os
import re
import logging
from src.base.paths import BIN_DIR

logger = logging.getLogger(__name__)


class _PostProcessMixin:
    """SubtitleEngine 后处理混入类"""

    def _get_audio_duration(self, audio_path):
        """获取音频总时长"""
        try:
            import subprocess
            ffprobe_path = os.path.join(BIN_DIR, 'ffprobe.exe' if os.name == 'nt' else 'ffprobe')
            if not os.path.isfile(ffprobe_path):
                ffprobe_path = 'ffprobe'
            cmd = [ffprobe_path, '-v', 'quiet', '-show_entries', 'format=duration',
                   '-of', 'default=noprint_wrappers=1:nokey=1', audio_path]
            result = subprocess.run(cmd, capture_output=True, text=True, timeout=10)
            return float(result.stdout.strip())
        except (subprocess.CalledProcessError, subprocess.TimeoutExpired, OSError, ValueError) as e:
            logger.warning("获取音频时长失败: %s", e)
            return 0

    def _run_diarization(self, results, audio_path):
        """如果启用，对 ASR 结果执行说话人分离"""
        if not self._diarization_enabled or not results:
            return results

        if not self._diarizer.is_available():
            self.log.info("说话人分离不可用，跳过")
            return results

        self.log.info("开始说话人分离...")
        diarization = self._diarizer.diarize(audio_path)
        if diarization is not None:
            results = self._diarizer.assign_speakers(results, diarization)
            self.log.info("说话人分离完成")
        else:
            self.log.info("说话人分离失败，跳过")

        return results

    def _normalize_timestamps(self, results, audio_duration):
        """归一化时间戳为秒浮点，自动检测毫秒单位"""
        if not results or audio_duration <= 0:
            return results

        # 检测是否为毫秒单位：如果最大时间戳远大于音频时长，则判定为毫秒
        max_ts = max(seg['start'] for seg in results)
        if max_ts > audio_duration * 2 and max_ts > 1000:
            for seg in results:
                seg['start'] = seg['start'] / 1000.0
                seg['end'] = seg['end'] / 1000.0
            self.log.info(f"检测到毫秒时间戳，已转换为秒")

        # 防御性检查：确保时间戳在合理范围内
        for seg in results:
            seg['start'] = max(0.0, min(seg['start'], audio_duration))
            seg['end'] = max(seg['start'], min(seg['end'], audio_duration))

        return results

    def _post_process_subtitles(self, results, language):
        """
        智能字幕后处理

        处理内容：
        1. 语气词/填充词缩短（ああ、はい、ええと、um、uh、嗯、啊等）
        2. 长字幕分割（超过40字符/20个单词的字幕）
        3. 空字幕过滤
        4. 单个标点/符号字幕过滤
        5. 低俗词保留（科研模式）
        """
        if not results:
            return results

        # 各语言的语气词/填充词列表
        filler_words = {
            'ja': [
                r'^あ+$', r'^あー+$', r'^は+い$', r'^え+えと$', r'^う+ん$',
                r'^ま+あ$', r'^そ+う$', r'^な+るほど$', r'^ち+ょっと$',
                r'^あの+$', r'^えーと$', r'^うん$', r'^はい$',
                r'^ああ$', r'^うーん$',
            ],
            'en': [
                r'^um+$', r'^uh+$', r'^ah+$', r'^oh+$', r'^er+$',
                r'^like$', r'^you know$', r'^i mean$', r'^well$',
                r'^so$', r'^right$', r'^okay$', r'^yeah$', r'^yep$',
            ],
            'zh': [
                r'^嗯+$', r'^啊+$', r'^哦+$', r'^呃+$', r'^哎+$',
                r'^那个$', r'^就是$', r'^然后$', r'^这个$',
                r'^好的$', r'^对$', r'^是$', r'^行$',
            ],
            'ko': [
                r'^응+$', r'^어+$', r'^아+$', r'^그래$', r'^네$',
                r'^맞아$', r'^그러니까$', r'^저기$',
            ],
            'ru': [
                r'^эм+$', r'^ах+$', r'^ох+$', r'^да$', r'^нет$',
                r'^ну$', r'^вот$', r'^значит$',
            ],
            'vi': [
                r'^ừ+$', r'^ạ+$', r'^ơi$', r'^dạ$', r'^vâng$',
                r'^đúng rồi$',
            ],
        }

        # 获取当前语言的语气词模式
        lang_fillers = filler_words.get(language, filler_words['en'])

        processed = []
        stats = {
            'filler_shortened': 0, 'long_split': 0, 'empty_filtered': 0,
            'punct_filtered': 0, 'duration_trimmed': 0, 'gap_filled': 0
        }

        for seg in results:
            text = seg['text'].strip()
            start = seg['start']
            end = seg['end']
            duration = end - start

            # 1. 空字幕过滤
            if not text:
                stats['empty_filtered'] += 1
                continue

            # 2. 纯标点/符号字幕过滤
            if re.match(r'^[。，！？；：、,.!?;:~\-…\s]+$', text):
                stats['punct_filtered'] += 1
                continue

            # 3. 语气词/填充词缩短
            is_filler = False
            for pattern in lang_fillers:
                if re.match(pattern, text, re.IGNORECASE):
                    is_filler = True
                    break

            if is_filler and duration > 1.0:
                new_end = start + 0.8
                if new_end > end:
                    new_end = end
                seg['end'] = new_end
                stats['filler_shortened'] += 1
                duration = seg['end'] - start

            # 4. 超长字幕裁剪（防止人物说完话字幕还在）
            char_count = len(text)
            is_cjk = language in ['zh', 'ja', 'ko', 'yue', 'wuu', 'cmn']
            if is_cjk:
                reasonable_dur = 0.8 + char_count * 0.2
            else:
                word_count = len(text.split())
                reasonable_dur = 0.8 + word_count * 0.25
            max_dur = max(reasonable_dur * 1.8, 2.5)
            if duration > max_dur and duration > 3.5:
                trimmed_end = start + max_dur
                if trimmed_end < end:
                    seg['end'] = trimmed_end
                    stats['duration_trimmed'] += 1

            # 4.5 最大停留时间限制（根据字幕长度动态调整）
            char_count = len(text)
            is_cjk = language in ['zh', 'ja', 'ko', 'yue', 'wuu', 'cmn']
            if is_cjk:
                max_stay_duration = max(1.0, min(2.5, 0.6 + char_count * 0.12))
            else:
                word_count = len(text.split())
                max_stay_duration = max(1.0, min(2.5, 0.6 + word_count * 0.25))
            if duration > max_stay_duration:
                seg['end'] = start + max_stay_duration
                stats['duration_trimmed'] += 1

            # 5. 长字幕分割
            char_count = len(text)
            word_count = len(text.split()) if language in ['en', 'fr', 'de', 'es', 'it', 'pt', 'ru', 'vi'] else char_count

            max_chars = 40 if language in ['zh', 'ja', 'ko'] else 20

            if char_count > max_chars and word_count > max_chars * 0.6:
                # 按标点分割
                split_texts = re.split(r'([。！？.!?；;，,])', text)

                if len(split_texts) > 1:
                    # 重新组合（标点跟前面的文字）
                    parts = []
                    current = ''
                    for part in split_texts:
                        if part in '。！？.!?；;，,':
                            current += part
                            parts.append(current)
                            current = ''
                        else:
                            current = part
                    if current:
                        parts.append(current)

                    # 过滤太短的片段
                    parts = [p.strip() for p in parts if p.strip()]

                    if len(parts) > 1:
                        # 按时间比例分配
                        total_chars = sum(len(p) for p in parts)
                        current_time = start

                        for i, part in enumerate(parts):
                            part_duration = duration * (len(part) / total_chars)
                            part_end = current_time + part_duration
                            if i == len(parts) - 1:
                                part_end = end  # 最后一个对齐原结束时间

                            new_seg = {
                                'start': current_time,
                                'end': part_end,
                                'text': part
                            }
                            if seg.get('speaker'):
                                new_seg['speaker'] = seg['speaker']
                            processed.append(new_seg)
                            current_time = part_end

                        stats['long_split'] += 1
                        continue

            processed.append(seg)

        # 按时间排序
        processed.sort(key=lambda x: x['start'])

        # Step 4.5: 强制分割超长片段（安全网：最长8秒）
        force_split_threshold = 8.0
        forced_segments = []
        for seg in processed:
            duration = seg['end'] - seg['start']
            if duration > force_split_threshold:
                text = seg['text']
                char_count = len(text)
                if char_count > 1:
                    # 按字符数均分时间
                    num_splits = max(2, int(duration / 4))
                    chars_per_split = char_count / num_splits
                    current_time = seg['start']
                    for i in range(num_splits):
                        start_char = int(i * chars_per_split)
                        end_char = int((i + 1) * chars_per_split) if i < num_splits - 1 else char_count
                        part_text = text[start_char:end_char].strip()
                        if part_text:
                            part_duration = (seg['end'] - seg['start']) * (len(part_text) / char_count)
                            part_end = current_time + part_duration
                            if i == num_splits - 1:
                                part_end = seg['end']
                            forced_segments.append({
                                'start': current_time,
                                'end': part_end,
                                'text': part_text,
                                'speaker': seg.get('speaker')
                            })
                            current_time = part_end
                    stats['long_split'] += 1
                else:
                    forced_segments.append(seg)
            else:
                forced_segments.append(seg)
        processed = forced_segments

        # Step 4.6: 间隙填充与重叠消除
        if len(processed) > 1:
            for i in range(len(processed) - 1):
                curr_end = processed[i]['end']
                next_start = processed[i + 1]['start']

                # 重叠消除：当前 end > 下一个 start
                if curr_end > next_start:
                    mid = (curr_end + next_start) / 2
                    processed[i]['end'] = mid
                    processed[i + 1]['start'] = mid
                # 间隙填充：间隙 > 1.5s 时，只延伸 0.5s，不要一直延伸到下一句
                elif next_start - curr_end > 1.5:
                    processed[i]['end'] = curr_end + 0.5
                    stats['gap_filled'] += 1

        # Step 5: 繁简体转换（对中文及中文变体都转换）
        zh_langs = ['zh', 'zh-cn', 'zh-tw', 'zh-hans', 'zh-hant', 'yue', 'wuu', 'cmn']
        if language and language.lower() in zh_langs:
            processed = self._convert_to_simplified_chinese(processed)

        self.log.info(f"后处理统计: 语气词缩短={stats['filler_shortened']}, 超长裁剪={stats['duration_trimmed']}, 长字幕分割={stats['long_split']}, 空字幕过滤={stats['empty_filtered']}, 纯标点过滤={stats['punct_filtered']}, 间隙填充={stats['gap_filled']}")

        return processed
