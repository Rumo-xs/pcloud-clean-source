"""联网海报搜索器（re-export 兼容层）

实际实现已拆分到同目录:
- poster_base.py     公共工具 + PosterSearcher 聚合器
- poster_sites.py    内置站点搜索器（avsubtitles/javplay/douban/njavtv）
- poster_faacd.py    njavtv 演员图片搜索
- poster_bing.py     Bing 图片搜索
- poster_custom.py   自定义解析网站

本文件仅做 re-export，以保持旧的 `from poster_searcher import XXX` 兼容。
"""
from .poster_base import (
    _to_simplified,
    COMMON_HEADERS,
    SEARCH_TIMEOUT,
    CODE_PATTERN,
    _extract_code,
    _is_jav_keyword,
    PosterSearcher,
)
from .poster_sites import (
    AvSubtitlesSearcher,
    JavPlaySearcher,
    DoubanSearcher,
    NjavtvSearcher,
)
from .poster_faacd import FaacdSearcher
from .poster_bing import BingImageSearcher
from .poster_custom import (
    _extract_next_data,
    _get_json_value,
    CustomSiteSearcher,
)

__all__ = [
    '_to_simplified',
    'COMMON_HEADERS',
    'SEARCH_TIMEOUT',
    'CODE_PATTERN',
    '_extract_code',
    '_is_jav_keyword',
    'PosterSearcher',
    'AvSubtitlesSearcher',
    'JavPlaySearcher',
    'DoubanSearcher',
    'NjavtvSearcher',
    'FaacdSearcher',
    'BingImageSearcher',
    '_extract_next_data',
    '_get_json_value',
    'CustomSiteSearcher',
]
