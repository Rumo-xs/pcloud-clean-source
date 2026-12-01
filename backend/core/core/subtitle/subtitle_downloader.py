"""在线字幕下载器（re-export 兼容层）

实际实现已拆分到同目录:
- subtitle_source_base.py     公共常量与工具函数
- subtitle_avsub.py           avsubtitles.com 字幕源
- subtitle_opensubtitles.py   OpenSubtitles 字幕源
- subtitle_assrt.py           射手网（assrt.net）字幕源
- subtitle_aggregator.py      SubtitleDownloader 多源聚合器 + get_downloader

本文件仅做 re-export，以保持旧的 `from subtitle_downloader import XXX` 兼容。
"""
from .subtitle_source_base import (
    _log,
    AVSUBTITLES_BASE,
    SEARCH_TIMEOUT,
    DOWNLOAD_TIMEOUT,
    DEFAULT_HEADERS,
    AVSUB_HEADERS,
    LANG_PRIORITY,
    AVSUB_LANG_MAP,
    VIDEO_EXTS,
    SUBTITLE_EXTS,
    _clean_keyword,
    _lang_score,
    _parse_avsub_lang,
)
from .subtitle_avsub import AvSubtitlesSource
from .subtitle_opensubtitles import OpenSubtitlesSource
from .subtitle_assrt import ShooterSource
from .subtitle_aggregator import SubtitleDownloader, get_downloader

__all__ = [
    '_log',
    'AVSUBTITLES_BASE',
    'SEARCH_TIMEOUT',
    'DOWNLOAD_TIMEOUT',
    'DEFAULT_HEADERS',
    'AVSUB_HEADERS',
    'LANG_PRIORITY',
    'AVSUB_LANG_MAP',
    'VIDEO_EXTS',
    'SUBTITLE_EXTS',
    '_clean_keyword',
    '_lang_score',
    '_parse_avsub_lang',
    'AvSubtitlesSource',
    'OpenSubtitlesSource',
    'ShooterSource',
    'SubtitleDownloader',
    'get_downloader',
]
