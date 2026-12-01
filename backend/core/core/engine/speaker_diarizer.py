"""
说话人分离模块 (Speaker Diarization)

使用 pyannote-audio 进行说话人分离，将结果与 ASR segments 对齐。
采用延迟导入策略，避免因 C 扩展被阻止导致启动失败。
"""

import os


class SpeakerDiarizer:
    """说话人分离器，基于 pyannote-audio"""

    def __init__(self, hf_token='', device='cpu', logger=None):
        self.hf_token = hf_token
        self.device = device
        self.log = logger
        self._pipeline = None
        self._available = None

    def _ensure_pipeline(self):
        """延迟加载 pyannote-audio pipeline"""
        if self._available is not None:
            return self._pipeline

        try:
            from pyannote.audio import Pipeline
            model_name = "pyannote/speaker-diarization-3.1"

            if self.hf_token:
                self._pipeline = Pipeline.from_pretrained(
                    model_name,
                    use_auth_token=self.hf_token
                )
            else:
                self._pipeline = Pipeline.from_pretrained(model_name)

            if self._pipeline and self.device != 'cpu':
                try:
                    import torch
                    if torch.cuda.is_available() and self.device in ('cuda', 'auto'):
                        self._pipeline.to(torch.device('cuda'))
                except (ImportError, OSError, RuntimeError):
                    pass

            self._available = True
            if self.log:
                self.log.info("pyannote-audio 说话人分离已加载")

        except (ImportError, OSError, RuntimeError, Exception) as e:
            self._available = False
            self._pipeline = None
            if self.log:
                self.log.info(f"pyannote-audio 不可用: {e}")

        return self._pipeline

    def is_available(self):
        """检查说话人分离是否可用"""
        return self._ensure_pipeline() is not None

    def diarize(self, audio_path, min_speakers=None, max_speakers=None):
        """
        对音频进行说话人分离

        Args:
            audio_path: 音频文件路径
            min_speakers: 最少说话人数（可选）
            max_speakers: 最多说话人数（可选）

        Returns:
            pyannote Annotation 对象，或 None（不可用时）
        """
        pipeline = self._ensure_pipeline()
        if pipeline is None:
            return None

        try:
            kwargs = {}
            if min_speakers is not None:
                kwargs['min_speakers'] = min_speakers
            if max_speakers is not None:
                kwargs['max_speakers'] = max_speakers

            diarization = pipeline(audio_path, **kwargs)

            if self.log:
                speaker_count = len(diarization.labels())
                self.log.info(f"说话人分离完成: 检测到 {speaker_count} 个说话人")

            return diarization

        except Exception as e:
            if self.log:
                self.log.info(f"说话人分离失败: {e}")
            return None

    def assign_speakers(self, segments, diarization):
        """
        将说话人标签分配给 ASR segments

        Args:
            segments: ASR segments 列表 [{'start', 'end', 'text'}, ...]
            diarization: pyannote Annotation 对象

        Returns:
            带 speaker 字段的 segments 列表
        """
        if diarization is None:
            return segments

        try:
            for seg in segments:
                mid = (seg['start'] + seg['end']) / 2
                # 在该时间点查找说话人
                speaker_label = None
                for turn, _, speaker in diarization.itertracks(yield_label=True):
                    if turn.start <= mid <= turn.end:
                        speaker_label = speaker
                        break

                if speaker_label is None:
                    # 找最近的说话人段
                    best_dist = float('inf')
                    for turn, _, speaker in diarization.itertracks(yield_label=True):
                        dist = min(abs(mid - turn.start), abs(mid - turn.end))
                        if dist < best_dist:
                            best_dist = dist
                            speaker_label = speaker

                if speaker_label is not None:
                    # 将 SPEAKER_00 转为 说话人1
                    num = int(speaker_label.split('_')[-1]) if '_' in speaker_label else 0
                    seg['speaker'] = f"说话人{num + 1}"

            if self.log:
                labeled = sum(1 for s in segments if s.get('speaker'))
                self.log.info(f"说话人标签分配: {labeled}/{len(segments)} 条已标注")

        except Exception as e:
            if self.log:
                self.log.info(f"说话人标签分配失败: {e}")

        return segments
