"""字幕源公共基础设施
提供所有字幕源共享的常量与工具函数。具体字幕源实现见:
- subtitle_avsub.py         avsubtitles.com 字幕源
- subtitle_opensubtitles.py OpenSubtitles 字幕源
- subtitle_assrt.py         射手网（assrt.net）字幕源
- subtitle_aggregator.py    SubtitleDownloader 多源聚合器
"""
import os
import re
import logging

import requests

_log = logging.getLogger('subtitle_dl')

# 迅雷字幕 API 已按合规要求从主程序移除，改由 external/Plugin/xunlei_subtitle/ 侧载。
# 不要再在这里硬编码任何第三方字幕站点地址。

# avsubtitles.com 基础 URL
AVSUBTITLES_BASE = 'https://www.avsubtitles.com'

# 默认请求超时（秒）
SEARCH_TIMEOUT = 15
DOWNLOAD_TIMEOUT = 30

# 默认请求头
# 注意：这里不要放任何特定站点的 Referer —— 迅雷源移除后它已无归属，
# 留着会让所有字幕请求都带上无关站点标识。各源需要时在自己的 source 类里加。
DEFAULT_HEADERS = {
    'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 '
                  '(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36',
    'Accept': 'application/json, text/plain, */*',
    'Accept-Language': 'zh-CN,zh;q=0.9,en;q=0.8',
}

# avsubtitles 专用请求头
AVSUB_HEADERS = {
    'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 '
                  '(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36',
    'Accept': 'text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8',
    'Accept-Language': 'en-US,en;q=0.9',
}

# 语言优先级（数值越小越优先）
LANG_PRIORITY = {
    '简体': 1, '简体中文': 1, 'chs': 1, 'zh-CN': 1, 'zh-Hans': 1,
    '双语': 2, '中英': 2, '英中': 2, '简英': 2,
    '繁体': 3, '繁体中文': 3, 'cht': 3, 'zh-TW': 3, 'zh-Hant': 3,
    '英文': 4, '英语': 4, 'eng': 4, 'en': 4,
    'Japanese': 5, 'ja': 5, 'japanese': 5,
    'Chinese': 3, 'chinese': 3, 'zh': 3,
}

# avsubtitles 语言代码映射
AVSUB_LANG_MAP = {
    'ja': '日语', 'japanese': '日语',
    'en': '英文', 'english': '英文',
    'zh': '中文', 'chinese': '中文', 'cn': '简体',
    'ko': '韩语', 'korean': '韩语',
    'fr': '法语', 'french': '法语',
    'de': '德语', 'german': '德语',
    'es': '西班牙语', 'spanish': '西班牙语',
    'pt': '葡萄牙语', 'portuguese': '葡萄牙语',
    'ru': '俄语', 'russian': '俄语',
    'it': '意大利语', 'italian': '意大利语',
    'th': '泰语', 'thai': '泰语',
    'vi': '越南语', 'vietnamese': '越南语',
}

# 视频扩展名（用于判断和清理文件名）
VIDEO_EXTS = {
    '.mp4', '.mkv', '.avi', '.mov', '.wmv', '.flv', '.webm', '.mpg', '.mpeg',
    '.ts', '.m2ts', '.mts', '.3gp', '.f4v', '.rmvb', '.rm', '.vob', '.m4v',
}

# 字幕扩展名
SUBTITLE_EXTS = {'.srt', '.ass', '.ssa', '.vtt', '.sub', '.smi'}


def _clean_keyword(filename: str) -> str:
    """从视频文件名提取适合搜索的关键词（去除扩展名、分辨率标签等干扰）"""
    name = os.path.basename(filename)
    # 去扩展名
    base, ext = os.path.splitext(name)
    if ext.lower() in VIDEO_EXTS or ext.lower() in SUBTITLE_EXTS:
        name = base
    # 去除常见分辨率/编码标签，如 1080p, 720p, x264, h264, BluRay, WEB-DL 等
    name = re.sub(r'(?i)\b(1080p|720p|480p|2160p|4k|x264|h264|h265|hevc|10bit|bluray|web-?dl|webrip|bdrip|hdrip|dvdrip|remux|atmos|truehd|dts|aac|ac3|2ch|6ch)\b', ' ', name)
    # 去除方括号/圆括号内容
    name = re.sub(r'[\[\(][^\]\)]*[\]\)]', ' ', name)
    # 去除年份后的多余内容（保留年份本身有助于匹配）
    name = re.sub(r'\s+', ' ', name).strip()
    return name


def _lang_score(langs) -> int:
    """计算字幕语言得分，越小越优先"""
    if not langs:
        return 99
    if isinstance(langs, str):
        langs = [langs]
    best = 99
    for l in langs:
        s = LANG_PRIORITY.get(l, 99)
        if s < best:
            best = s
    return best


def _parse_avsub_lang(lang_code: str) -> str:
    """将 avsubtitles 语言代码转为可读语言名"""
    if not lang_code:
        return '未知'
    code = lang_code.lower().strip()
    return AVSUB_LANG_MAP.get(code, lang_code)
