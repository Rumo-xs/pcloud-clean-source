"""SubtitleManager 字幕格式化与解析逻辑"""
import os
import re
import subprocess
import logging
from src.base.paths import BIN_DIR

logger = logging.getLogger(__name__)


class _FormatMixin:
    """SubtitleManager 字幕格式化与解析混入类"""

    # 判定行内是否有实际内容：字母/汉字任一（不含数字，避免 [1] 编号被当作内容）
    # （覆盖 vivo 等插件导出的超长下划线、破折号、等号线等占位内容）
    _HAS_LETTER_RE = re.compile(r'[A-Za-z\u4e00-\u9fff]')

    # 纯数字 speaker（声纹聚类编号）不做标注——vivo 等云引擎返回的就是裸编号，
    # 渲染成 "[1] xxx" 只会污染观感；只有语义标签（如 "说话人1"）才值得显示。
    _NUMERIC_SPEAKER_RE = re.compile(r'^\d+$')

    # 句中/畸形残留的 [数字] 片段（用于存量清洗与兜底兜底）。
    # 覆盖三种历史污染形态：
    #   1) 行首 / 标签后编号     → "[1] xxx" / "<c.chinese>[1] xxx"
    #   2) 句中编号（翻译拼接）  → "也[1]。"
    #   3) ASR 抖动畸形串        → "[1 [1 [1 [1] I"（只吃掉编号片段，保留正文 I）
    _STRAY_INDEX_RE = re.compile(r'\[\s*\d+\s*(?=[\]\s])[^\]]*?\]?\s*')

    @classmethod
    def _speaker_prefix(cls, speaker):
        """把 speaker 渲染成字幕前缀；纯数字编号返回 ''（不显示）。

        历史背景：vivo 引擎把声纹聚类编号当 speaker 透出，格式化器无脑包成
        "[N] "，导致每条字幕都带 "[1]"/"[2]" 前缀（2026-09 用户反馈）。
        现改为：仅当 speaker 含非数字字符（如 "说话人1"）时才生成前缀。
        """
        if speaker in (None, 0, '', '0'):
            return ''
        label = str(speaker).strip()
        if not label or cls._NUMERIC_SPEAKER_RE.match(label):
            return ''
        return f'[{label}] '

    @staticmethod
    def _clean_subtitle_text(text, strip_index=True):
        """清洗字幕文本：过滤纯符号/超长下划线行，可选去掉 [N] 编号前缀。

        保留 <c.chinese>/<c.original> 等 WebVTT 标签结构，只清洗标签内外文本。
        返回清洗后的文本；若全部被清空返回 ''。
        """
        if not text:
            return text
        cleaned_lines = []
        for line in text.split('\n'):
            # 去标签后的裸文本（用于内容判定）
            bare = re.sub(r'<[^>]+>', '', line).strip()
            if strip_index:
                bare = re.sub(r'^\[\s*\d+\s*\]\s*', '', bare)
            # 无字母/汉字 → 纯符号装饰行（下划线/破折号/等号线等）丢弃
            if bare and _FormatMixin._HAS_LETTER_RE.search(bare) is None:
                continue
            if strip_index:
                # 去掉标签外行首编号：[1] xxx → xxx
                line = re.sub(r'^\[\s*\d+\s*\]\s*', '', line)
                # 去掉标签后紧跟的编号：<c.chinese>[1] xxx → <c.chinese>xxx
                line = re.sub(r'(<[^>]+>)\s*\[\s*\d+\s*\]\s*', r'\1', line)
                # 兜底：句中/畸形残留编号（历史 vivo 产物，翻译拼接与 ASR 抖动所致）
                line = _FormatMixin._STRAY_INDEX_RE.sub('', line)
            cleaned_lines.append(line)
        cleaned = '\n'.join(cleaned_lines)
        # 移除被清空的标签对：<c.chinese></c.chinese>
        cleaned = re.sub(r'<[^>]+>\s*</[^>]+>', '', cleaned)
        return cleaned.strip()

    @classmethod
    def _clean_vtt_content(cls, content):
        """对整份 VTT/SRT 文本按"块"清洗，去掉 [N] 编号与纯符号行。

        用于"复制/繁简转换"等直接搬运文件的场景——这些路径不经过
        `_segments_to_vtt`，也就享受不到逐条清洗，会让既有污染（尤其 vivo
        历史产物里的 "[1] xxx"）原样传递下去（2026-09 用户反馈）。
        以空行分块，仅清洗正文行、保留 WEBVTT 头与时间轴行。
        """
        if not content:
            return content
        blocks = content.split('\n\n')
        kept = []
        for block in blocks:
            lines = block.split('\n')
            new_lines = []
            for line in lines:
                s = line.strip()
                # 时间轴行 / WEBVTT 头 / SRT 序号行 原样保留
                if (not s) or ('-->' in s) or s.upper().startswith('WEBVTT') or s.isdigit():
                    new_lines.append(line)
                    continue
                cleaned = cls._clean_subtitle_text(line)
                if cleaned:
                    new_lines.append(cleaned)
                elif new_lines and new_lines[-1].strip() == '':
                    continue
            merged = '\n'.join(new_lines).strip('\n')
            if merged:
                kept.append(merged)
        return '\n\n'.join(kept).strip() + '\n'

    @staticmethod
    def get_audio_duration(video_path):
        ffprobe_path = os.path.join(BIN_DIR, 'ffprobe.exe' if os.name == 'nt' else 'ffprobe')
        if not os.path.isfile(ffprobe_path):
            ffprobe_path = 'ffprobe'
        try:
            cmd = [
                ffprobe_path, '-v', 'quiet', '-show_entries', 'format=duration',
                '-of', 'default=noprint_wrappers=1:nokey=1', video_path
            ]
            output = subprocess.check_output(cmd, timeout=10).decode().strip()
            return float(output)
        except (subprocess.CalledProcessError, subprocess.TimeoutExpired, OSError, ValueError) as e:
            logger.warning("获取音频时长失败: %s", e)
            return 0.0

    def _segments_to_vtt(self, segments, output_path):
        with open(output_path, 'w', encoding='utf-8') as f:
            f.write('WEBVTT\n\n')
            for seg in segments:
                text = self._clean_subtitle_text(seg['text'])
                if not text:
                    continue  # 清洗后为空（纯符号行）时跳过该条
                f.write(f'{self._format_time(seg["start"])} --> {self._format_time(seg["end"])}\n')
                prefix = self._speaker_prefix(seg.get('speaker'))
                if prefix:
                    text = f'{prefix}{text}'
                f.write(f'{text}\n\n')

    def _segments_to_srt(self, segments, output_path):
        with open(output_path, 'w', encoding='utf-8') as f:
            idx = 0
            for seg in segments:
                text = self._clean_subtitle_text(seg['text'])
                if not text:
                    continue  # 清洗后为空（纯符号行）时跳过该条
                idx += 1
                start = self._format_time(seg['start']).replace('.', ',')
                end = self._format_time(seg['end']).replace('.', ',')
                prefix = self._speaker_prefix(seg.get('speaker'))
                if prefix:
                    text = f'{prefix}{text}'
                f.write(f"{idx}\n{start} --> {end}\n{text}\n\n")

    def _format_time(self, s):
        ms = int((s - int(s)) * 1000)
        m, s = divmod(int(s), 60)
        h, m = divmod(m, 60)
        return f'{h:02d}:{m:02d}:{s:02d}.{ms:03d}'

    def _apply_time_offset(self, segments, offset_ms):
        """对所有 segment 应用全局时间偏移（毫秒）"""
        offset_s = offset_ms / 1000.0
        for seg in segments:
            seg['start'] = max(0, seg['start'] + offset_s)
            seg['end'] = max(0, seg['end'] + offset_s)
        return segments

    def _parse_vtt_captions(self, vtt_path):
        """解析 VTT 文件返回 [(start, end, text), ...] 列表，不依赖 webvtt 库"""
        results = []
        try:
            with open(vtt_path, 'r', encoding='utf-8', errors='replace') as f:
                lines = f.readlines()
        except Exception as e:
            self.log(f"读取 VTT 失败 {vtt_path}: {e}")
            return results

        i = 0
        # 跳过 WEBVTT header
        while i < len(lines) and '-->' not in lines[i]:
            i += 1
        while i < len(lines):
            line = lines[i].strip()
            if '-->' in line:
                parts = line.split('-->')
                start = parts[0].strip()
                end = parts[1].strip()
                i += 1
                text_parts = []
                while i < len(lines):
                    cur = lines[i]
                    if cur.strip() == '':
                        break
                    if '-->' in cur:
                        break
                    text_parts.append(cur.strip())
                    i += 1
                results.append((start, end, '\n'.join(text_parts)))
            else:
                i += 1
        return results

    def _segments_to_bilingual_vtt(self, orig_vtt_path, zh_vtt_path, output_path):
        orig_entries = self._parse_vtt_captions(orig_vtt_path)
        zh_entries = self._parse_vtt_captions(zh_vtt_path)
        if not orig_entries or not zh_entries:
            self.log("双语字幕生成失败：解析 VTT 结果为空")
            return
        max_idx = min(len(orig_entries), len(zh_entries))
        with open(output_path, 'w', encoding='utf-8') as f:
            f.write('WEBVTT\n\n')
            for i in range(max_idx):
                o_start, o_end, orig_text = orig_entries[i]
                zh_text = zh_entries[i][2]
                # 清洗中/原文，去掉编号前缀与纯符号/超长下划线行
                zh_text = self._clean_subtitle_text(zh_text)
                orig_text = self._clean_subtitle_text(orig_text)
                if not zh_text and not orig_text:
                    continue  # 双语都为空时跳过该条
                f.write(f'{o_start} --> {o_end}\n')
                if zh_text:
                    f.write(f'<c.chinese>{zh_text}</c.chinese>\n')
                if orig_text:
                    f.write(f'<c.original>{orig_text}</c.original>\n\n')

    def _segments_to_bilingual_srt(self, orig_srt_path, zh_srt_path, output_path):
        """生成双语字幕（SRT格式）"""
        try:
            with open(orig_srt_path, 'r', encoding='utf-8') as f:
                orig_lines = f.readlines()
            with open(zh_srt_path, 'r', encoding='utf-8') as f:
                zh_lines = f.readlines()
        except Exception as e:
            self.log(f"读取 SRT 失败: {e}")
            return

        # 解析 SRT → 时间-文本列表
        def parse_srt(lines):
            entries = []
            i = 0
            while i < len(lines):
                if '-->' in lines[i]:
                    timing = lines[i].strip()
                    i += 1
                    text_parts = []
                    while i < len(lines) and lines[i].strip() != '' and '-->' not in lines[i]:
                        if not lines[i].strip().isdigit() or len(text_parts) > 0:
                            text_parts.append(lines[i].strip())
                        i += 1
                    entries.append((timing, ' '.join(text_parts)))
                else:
                    i += 1
            return entries

        orig_entries = parse_srt(orig_lines)
        zh_entries = parse_srt(zh_lines)

        with open(output_path, 'w', encoding='utf-8') as f:
            max_idx = min(len(orig_entries), len(zh_entries))
            idx = 0
            for i in range(max_idx):
                timing, _ = orig_entries[i]
                zh_text = self._clean_subtitle_text(zh_entries[i][1] if i < len(zh_entries) else '')
                orig_text = self._clean_subtitle_text(orig_entries[i][1])
                if not zh_text and not orig_text:
                    continue  # 双语都为空时跳过该条
                idx += 1
                f.write(f'{idx}\n{timing}\n')
                if zh_text:
                    f.write(f'{zh_text}\n')
                if orig_text:
                    f.write(f'{orig_text}\n')
                f.write('\n')
