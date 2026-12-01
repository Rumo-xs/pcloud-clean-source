"""转码全局设置（数据类 + 设置管理 Mixin）

从 transcode_manager.py 拆分而来，提供：
- TranscodeSettings 数据类
- TranscodeSettingsMixin：设置加载/保存/查询方法（混入 TranscodeManager）
"""
import os
import logging
from dataclasses import dataclass, field
from typing import List

# 统一从 paths.py 导入路径常量，避免 __file__ 计算导致数据分散
from src.base.paths import APP_DIR, BIN_DIR

_log = logging.getLogger('transcode')


@dataclass
class TranscodeSettings:
    """转码全局设置（存储在 server_config.json）"""
    max_concurrent: int = 1          # 最大并发任务数
    gpu_enabled: bool = False        # 是否开启 GPU 加速
    gpu_guard_enabled: bool = True   # GPU 资源保护总开关（限制占用/显存，减少转码时卡顿）
    gpu_util_limit: int = 80         # GPU 利用率上限（%），超限则让出时间片
    gpu_mem_limit_mb: int = 0        # 显存占用上限（MB），0=自动（显卡总显存 60%）
    gpu_max_concurrent: int = 1      # 同时使用 GPU 的转码路数上限
    default_output_format: str = 'mp4'    # 默认输出格式
    default_codec: str = 'libx264'        # 默认编码器
    default_bitrate_mode: str = 'percent'  # 码率模式: value / percent / crf / auto_crf
    default_bitrate_value: str = '100'     # 码率值（kbps / 百分比 / CRF值）
    default_crf_value: str = '26'          # 默认 CRF 值
    default_slim_level: str = 'standard'   # 动态CRF瘦身档位: light / standard / extreme
    default_output_dir: str = ''           # 默认输出目录（空=源文件同目录）
    default_temp_dir: str = ''            # 默认临时文件目录（空=源文件同目录，跨盘符瘦身用）
    default_delete_source: bool = False    # 默认是否删除源文件
    output_formats: List[str] = field(default_factory=lambda: ['mp4', 'mkv', 'mov', 'webm', 'avi', 'ts'])
    video_codecs: List[str] = field(default_factory=lambda: ['libx264', 'libx265', 'copy'])
    audio_codecs: List[str] = field(default_factory=lambda: ['aac', 'mp3', 'copy'])
    gpu_codecs: List[str] = field(default_factory=lambda: ['h264_nvenc', 'hevc_nvenc', 'h264_qsv', 'hevc_qsv'])


class TranscodeSettingsMixin:
    """转码设置相关方法（混入 TranscodeManager）"""

    def _load_settings(self) -> TranscodeSettings:
        s = TranscodeSettings()
        try:
            server_cfg = self.cfg.get_server_config()
            ts = server_cfg.get('transcode', {})
            s.max_concurrent = int(ts.get('max_concurrent', 1))
            s.gpu_enabled = bool(ts.get('gpu_enabled', False))
            s.gpu_guard_enabled = bool(ts.get('gpu_guard_enabled', True))
            s.gpu_util_limit = int(ts.get('gpu_util_limit', 80))
            s.gpu_mem_limit_mb = int(ts.get('gpu_mem_limit_mb', 0))
            s.gpu_max_concurrent = int(ts.get('gpu_max_concurrent', 1))
            s.default_output_format = ts.get('default_output_format', 'mp4')
            s.default_codec = ts.get('default_codec', 'libx264')
            s.default_bitrate_mode = ts.get('default_bitrate_mode', 'percent')
            s.default_bitrate_value = str(ts.get('default_bitrate_value', '100'))
            s.default_crf_value = str(ts.get('default_crf_value', '26'))
            s.default_slim_level = ts.get('default_slim_level', 'standard')
            s.default_output_dir = ts.get('default_output_dir', '')
            s.default_temp_dir = ts.get('default_temp_dir', '')
            s.default_delete_source = bool(ts.get('default_delete_source', False))
        except Exception as e:
            _log.warning(f"加载转码设置失败: {e}")
        return s

    def save_settings(self, settings: dict):
        """保存转码设置到 server_config"""
        try:
            server_cfg = self.cfg.get_server_config()
            ts = server_cfg.get('transcode', {})
            ts.update(settings)
            server_cfg['transcode'] = ts
            self.cfg.save_server_config(server_cfg)

            # 更新内存中的设置
            old_concurrent = self.settings.max_concurrent
            self.settings = self._load_settings()

            # 如果并发数改变，调整信号量
            if self.settings.max_concurrent != old_concurrent:
                self._adjust_workers(old_concurrent, self.settings.max_concurrent)
        except Exception as e:
            _log.error(f"保存转码设置失败: {e}")
            raise

    def get_settings_dict(self) -> dict:
        s = self.settings
        return {
            'max_concurrent': s.max_concurrent,
            'gpu_enabled': s.gpu_enabled,
            'gpu_available': self._detect_gpu(),
            'gpu_guard_enabled': s.gpu_guard_enabled,
            'gpu_util_limit': s.gpu_util_limit,
            'gpu_mem_limit_mb': s.gpu_mem_limit_mb,
            'gpu_max_concurrent': s.gpu_max_concurrent,
            'default_output_format': s.default_output_format,
            'default_codec': s.default_codec,
            'default_bitrate_mode': s.default_bitrate_mode,
            'default_bitrate_value': s.default_bitrate_value,
            'default_crf_value': s.default_crf_value,
            'default_slim_level': s.default_slim_level,
            'default_output_dir': s.default_output_dir,
            'default_temp_dir': s.default_temp_dir,
            'default_delete_source': s.default_delete_source,
            'output_formats': s.output_formats,
            'video_codecs': s.video_codecs,
            'audio_codecs': s.audio_codecs,
            'gpu_codecs': s.gpu_codecs if s.gpu_enabled else [],
        }
