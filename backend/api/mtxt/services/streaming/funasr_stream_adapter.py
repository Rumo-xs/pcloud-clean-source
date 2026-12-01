"""FunASR 伪流式适配器。

职责：把 FunASR-Nano 批量识别包装为流式接口。
策略：VAD 预切分音频 → 逐段调用 FunASR 识别 → 每段识别完即 yield。
复用现有 vad.detect_silence_segments 和 recognizer.FunasrRecognizer。

单句重识别场景：start_ms/end_ms 限定区间，VAD 在区间内切分。
整文件场景：start_ms=0, end_ms=-1，VAD 切分整个文件。
"""
from __future__ import annotations

import logging
import os
import tempfile
from typing import Callable, Iterator

from backend.api.mtxt.services.streaming.engine_base import (
    StreamConfig, StreamEngineBase, StreamSegment,
)
from backend.core.core.mtxt.recognizer import FunasrRecognizer, RecognizedSentence
from backend.core.core.mtxt.vad import detect_silence_segments, get_audio_duration_ms

_log = logging.getLogger('mtxt_stream_funasr')

# 单例模型（跨会话复用，避免重复加载）
_funasr_instance: FunasrRecognizer | None = None
_funasr_lock = __import__('threading').Lock()


def _get_funasr(config: dict | None = None) -> FunasrRecognizer:
    """获取 FunASR 识别器单例。"""
    global _funasr_instance
    if _funasr_instance is None:
        with _funasr_lock:
            if _funasr_instance is None:
                _funasr_instance = FunasrRecognizer(config or {})
    return _funasr_instance


class FunasrStreamAdapter(StreamEngineBase):
    """FunASR 伪流式适配器。

    通过 VAD 预切分 + 逐段识别实现流式效果。
    每段识别完成后立即 yield，前端可实时看到分段文本。
    """

    @property
    def name(self) -> str:
        return 'funasr'

    def is_available(self) -> bool:
        """检查 FunASR 模型目录是否存在。"""
        from backend.core.core.mtxt.recognizer import _funasr_available
        return _funasr_available()

    def recognize_stream(
        self,
        audio_path: str,
        start_ms: int,
        end_ms: int,
        config: StreamConfig,
        stop_check: Callable[[], bool] = lambda: False,
    ) -> Iterator[StreamSegment]:
        """流式识别音频区间。

        流程：
        1. 用 ffmpeg 截取 [start_ms, end_ms] 区间到临时文件
        2. VAD 切分临时文件为多个语音片段
        3. 逐段调用 FunASR 识别，每段完即 yield
        4. 时间戳偏移到全局（加上 start_ms）
        """
        if not os.path.isfile(audio_path):
            yield StreamSegment(
                text='', start_ms=0, end_ms=0, error=f'音频文件不存在: {audio_path}',
            )
            return

        # 确定结束时间
        actual_end_ms = end_ms
        if end_ms <= 0:
            actual_end_ms = get_audio_duration_ms(audio_path)
        if actual_end_ms <= start_ms:
            yield StreamSegment(
                text='', start_ms=start_ms, end_ms=actual_end_ms,
                error='时间区间无效',
            )
            return

        # 截取区间到临时文件
        from backend.core.core.mtxt.audio_processor import extract_segment
        tmp_dir = tempfile.mkdtemp(prefix='stream_seg_')
        tmp_path = os.path.join(tmp_dir, 'seg.wav')
        try:
            extract_segment(audio_path, tmp_path, start_ms, actual_end_ms)
        except Exception as e:
            _log.exception('截取音频区间失败')
            yield StreamSegment(
                text='', start_ms=start_ms, end_ms=actual_end_ms,
                error=f'截取音频失败: {e}',
            )
            _cleanup_tmp(tmp_path, tmp_dir)
            return

        # VAD 切分
        try:
            segments = detect_silence_segments(
                tmp_path,
                min_silence_ms=config.extra.get('min_silence_ms', 700),
                silence_thresh_db=config.extra.get('silence_thresh_db', -40.0),
                min_segment_ms=config.min_segment_ms,
                max_segment_ms=config.max_segment_ms,
            )
        except Exception as e:
            _log.exception('VAD 切分失败')
            yield StreamSegment(
                text='', start_ms=start_ms, end_ms=actual_end_ms,
                error=f'VAD 切分失败: {e}',
            )
            _cleanup_tmp(tmp_path, tmp_dir)
            return

        if not segments:
            # 无语音片段，整段作为一段识别
            segments = [_DummySeg(0, actual_end_ms - start_ms)]

        # 逐段识别
        recognizer = _get_funasr()
        total = len(segments)
        for idx, seg in enumerate(segments):
            if stop_check():
                _log.info('流式识别被用户停止，已完成 %d/%d 段', idx, total)
                break

            # 截取该段音频
            seg_tmp = os.path.join(tmp_dir, f'seg_{idx}.wav')
            try:
                extract_segment(tmp_path, seg_tmp, seg.start_ms, seg.end_ms)
            except Exception as e:
                yield StreamSegment(
                    text='', start_ms=seg.start_ms + start_ms, end_ms=seg.end_ms + start_ms,
                    segment_index=idx, error=f'截取段失败: {e}',
                )
                continue

            try:
                sents = recognizer.recognize(seg_tmp, language=config.language)
            except Exception as e:
                _log.exception('段 %d 识别失败', idx)
                yield StreamSegment(
                    text='', start_ms=seg.start_ms + start_ms, end_ms=seg.end_ms + start_ms,
                    segment_index=idx, error=f'识别失败: {e}',
                )
                _safe_remove(seg_tmp)
                continue

            # 合并该段内所有句子为一段文本（保持段级流式）
            if sents:
                text = ''.join(s.text for s in sents).strip()
                seg_start = sents[0].start_ms + seg.start_ms + start_ms
                seg_end = sents[-1].end_ms + seg.start_ms + start_ms
            else:
                text = ''
                seg_start = seg.start_ms + start_ms
                seg_end = seg.end_ms + start_ms

            yield StreamSegment(
                text=text, start_ms=seg_start, end_ms=seg_end,
                is_final=True, segment_index=idx,
            )
            _safe_remove(seg_tmp)

        _cleanup_tmp(tmp_path, tmp_dir)


class _DummySeg:
    """无 VAD 片段时的兜底虚拟段。"""
    def __init__(self, start_ms: int, end_ms: int):
        self.start_ms = start_ms
        self.end_ms = end_ms
        self.duration_ms = end_ms - start_ms


def _safe_remove(path: str) -> None:
    """安全删除文件，忽略错误。"""
    try:
        os.remove(path)
    except OSError:
        pass


def _cleanup_tmp(tmp_path: str, tmp_dir: str) -> None:
    """清理临时文件和目录。"""
    _safe_remove(tmp_path)
    try:
        os.rmdir(tmp_dir)
    except OSError:
        pass
