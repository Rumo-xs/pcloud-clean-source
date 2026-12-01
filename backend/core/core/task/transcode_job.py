"""转码任务数据类

从 transcode_manager.py 拆分而来，提供：
- TranscodeJob 数据类 + to_dict 序列化方法
"""
from dataclasses import dataclass


@dataclass
class TranscodeJob:
    """单个转码任务"""
    job_id: str = ''
    video_path: str = ''
    video_name: str = ''
    output_path: str = ''
    output_format: str = 'mp4'
    video_codec: str = 'libx264'
    audio_codec: str = 'aac'
    bitrate_mode: str = 'percent'  # value / percent / crf / auto_crf
    bitrate_value: str = '100'
    slim_level: str = 'standard'   # auto_crf 模式下的瘦身档位: light / standard / extreme
    delete_source: bool = False
    output_dir: str = ''
    temp_dir: str = ''               # 临时文件目录（空=源文件同目录，跨盘符瘦身用）
    inherit_metadata: bool = False
    use_temp_output: bool = False  # 继承元数据模式下，输出与源同名时使用临时文件

    # 调色烧录：3D LUT（.cube）路径与强度（0-100）。仅当 lut_path 非空时启用 ffmpeg lut3d。
    lut_path: str = ''
    lut_strength: float = 100.0

    status: str = 'queued'  # queued / running / completed / error / cancelled
    progress: float = 0.0
    current_time: float = 0.0
    total_duration: float = 0.0
    speed: str = '0x'
    error_msg: str = ''
    size_before: int = 0
    size_after: int = 0
    started_at: float = 0.0
    finished_at: float = 0.0
    process_pid: int = 0

    def to_dict(self):
        return {
            'job_id': self.job_id,
            'video_path': self.video_path,
            'video_name': self.video_name,
            'output_path': self.output_path,
            'output_format': self.output_format,
            'video_codec': self.video_codec,
            'audio_codec': self.audio_codec,
            'bitrate_mode': self.bitrate_mode,
            'bitrate_value': self.bitrate_value,
            'slim_level': self.slim_level,
            'delete_source': self.delete_source,
            'output_dir': self.output_dir,
            'temp_dir': self.temp_dir,
            'inherit_metadata': self.inherit_metadata,
            'lut_path': self.lut_path,
            'lut_strength': self.lut_strength,
            'status': self.status,
            'progress': self.progress,
            'current_time': self.current_time,
            'total_duration': self.total_duration,
            'speed': self.speed,
            'error_msg': self.error_msg,
            'size_before': self.size_before,
            'size_after': self.size_after,
            'started_at': self.started_at,
            'finished_at': self.finished_at,
        }
