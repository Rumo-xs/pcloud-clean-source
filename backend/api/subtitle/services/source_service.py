"""字幕多源搜索工具：配置同步 + source.json 读写。

FR-8 合规：services 层 0 Flask 导入，不使用 current_app/request/session。
所有路径与配置通过参数或常量传入；文件写入仅限 source.json 元数据。
"""
import os
import json as _json

from src.core.subtitle.subtitle_downloader import get_downloader
from src.base.config.config_manager import ConfigManager

# 字幕扩展名常量（manage 路由用于扫描字幕目录）
SUBTITLE_EXTS = ('.srt', '.ass', '.vtt', '.ssa', '.sub', '.lrc')


def sync_downloader_config():
    """同步字幕下载器配置（开关和 API 凭证）到全局 downloader 实例。"""
    cfg = ConfigManager()
    config = cfg.get_server_config()
    dl = get_downloader()
    dl.update_config(config)


def read_subtitle_source(subtitle_dir):
    """读取字幕目录中的 source.json，返回 {文件名: {source, language, translated}}。"""
    source_path = os.path.join(subtitle_dir, 'source.json')
    if not os.path.exists(source_path):
        return {}
    try:
        with open(source_path, 'r', encoding='utf-8') as f:
            data = _json.load(f)
            return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def write_subtitle_source(subtitle_dir, filename, source, extra=None):
    """写入字幕来源信息到 source.json（合并写，失败静默）。"""
    source_path = os.path.join(subtitle_dir, 'source.json')
    try:
        data = {}
        if os.path.exists(source_path):
            with open(source_path, 'r', encoding='utf-8') as f:
                data = _json.load(f)
                if not isinstance(data, dict):
                    data = {}
        entry = {'source': source}
        if extra:
            entry.update(extra)
        data[filename] = entry
        with open(source_path, 'w', encoding='utf-8') as f:
            _json.dump(data, f, ensure_ascii=False, indent=2)
    except Exception:
        pass


__all__ = [
    'SUBTITLE_EXTS',
    'sync_downloader_config',
    'read_subtitle_source',
    'write_subtitle_source',
]
