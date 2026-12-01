"""联网海报搜索器 - 公共基础设施

提供所有搜索器共享的工具函数、常量，以及 PosterSearcher 聚合入口。
具体站点搜索器实现见:
- poster_sites.py     内置站点（avsubtitles/javplay/douban/njavtv）
- poster_faacd.py     njavtv 演员图片搜索
- poster_bing.py      Bing 图片搜索
- poster_custom.py    自定义解析网站

输出统一为:
[
    {
        'source':       'avsubtitles' | 'javplay' | 'douban' | 'njavtv' | ...,
        'title':        '...',
        'url':          '详情页/搜索结果页 URL',
        'poster':       '海报图片 URL（直链）',
        'year':         '2020',
        'code':         'DLDSS-494',
        'actors':       ['演员1', '演员2'],
        'tags':         ['标签1', '标签2'],
        'publisher':    '发行商',
        'director':     '导演',
        'description':  '内容简介',
        'release_date': '2020-01-01',
        'duration':     '01:20:00',
        'actor_images': [{'name': '演员名', 'image': '图片URL'}],
    },
    ...
]
"""
import os
import re
import time
import logging
import requests

# 禁用 SSL 警告（用于 verify=False 的请求）
import urllib3
urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

try:
    import zhconv
    _ZHCONV_AVAILABLE = True
except ImportError:
    _ZHCONV_AVAILABLE = False

_log = logging.getLogger('poster_search')


def _to_simplified(text: str) -> str:
    """繁体转简体"""
    if not text:
        return text
    if _ZHCONV_AVAILABLE:
        try:
            return zhconv.convert(text, 'zh-hans')
        except Exception:
            return text
    return text

# 通用请求头
COMMON_HEADERS = {
    'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 '
                  '(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36',
    'Accept': 'text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8',
    'Accept-Language': 'zh-CN,zh;q=0.9,en;q=0.8,ja;q=0.7',
}

SEARCH_TIMEOUT = 12
CODE_PATTERN = re.compile(
    r'\b([a-zA-Z]{2,8})[-_]?(\d{2,5})\b|'
    r'\b(\d{4,8})[-_](\d{2,5})\b|'
    r'\b([a-zA-Z][a-zA-Z0-9]{1,8})[-_]?(\d{2,6})\b'
)


def _extract_code(keyword: str) -> str:
    """从关键词中提取媒体编号

    支持多种格式：
      - ABC-123:   字母前缀+数字
      - 050517-424: 日期格式（纯数字开头）
      - S240516-001: 字母+日期格式
    """
    m = CODE_PATTERN.search(keyword)
    if m:
        if m.group(1):
            return f'{m.group(1).upper()}-{m.group(2)}'
        elif m.group(3):
            return f'{m.group(3)}-{m.group(4)}'
        elif m.group(5):
            return f'{m.group(5).upper()}-{m.group(6)}'
    return ''


def _is_jav_keyword(keyword: str) -> bool:
    """判断关键词是否像 海外影视 媒体编号（形如 ABC-123）"""
    return bool(_extract_code(keyword))


# =========================================================
# 统一入口
# =========================================================
class PosterSearcher:
    """海报搜索聚合器
    enabled_sites: ['avsubtitles', 'javplay', 'douban', 'custom_xxx']
    custom_sites_config: [{'id': 'custom_xxx', 'url_template': ..., 'rules': ...}, ...]
    """

    # 内置站点注册表（延迟填充以避免与子模块循环导入）
    ALL_SITES = {}

    def __init__(self, enabled_sites: list = None, custom_sites_config: list = None):
        # 延迟导入具体搜索器，避免与子模块形成循环依赖
        from .poster_sites import AvSubtitlesSearcher, JavPlaySearcher, DoubanSearcher, NjavtvSearcher
        from .poster_custom import CustomSiteSearcher

        # 刷新类级注册表，供外部 PosterSearcher.ALL_SITES 访问
        PosterSearcher.ALL_SITES = {
            'avsubtitles': AvSubtitlesSearcher,
            'javplay': JavPlaySearcher,
            'douban': DoubanSearcher,
            'njavtv': NjavtvSearcher,
        }

        self.session = requests.Session()
        if enabled_sites is None:
            enabled_sites = list(PosterSearcher.ALL_SITES.keys())
        self.enabled_sites = list(enabled_sites)
        self.custom_sites_config = custom_sites_config or []

        # 内置站点
        self.searchers = []
        for s in self.enabled_sites:
            if s in PosterSearcher.ALL_SITES:
                self.searchers.append(PosterSearcher.ALL_SITES[s](self.session))

        # 自定义站点
        custom_ids = {c.get('id') for c in self.custom_sites_config if c.get('id')}
        for cfg in self.custom_sites_config:
            cid = cfg.get('id')
            if cid and cid in self.enabled_sites and cid in custom_ids:
                self.searchers.append(CustomSiteSearcher(cfg, self.session))

    def search(self, keyword: str, timeout: int = SEARCH_TIMEOUT) -> list:
        """并发搜索（顺序实现，避免过频请求）"""
        all_results = []
        for searcher in self.searchers:
            try:
                results = searcher.search(keyword, timeout=timeout)
                all_results.extend(results)
                time.sleep(0.2)  # 礼貌延迟
            except Exception as e:
                _log.warning(f'{searcher.name} 搜索异常: {e}')
        return all_results

    def download_poster(self, url: str, save_path: str, timeout: int = 20) -> bool:
        """下载海报图片到本地"""
        try:
            r = self.session.get(url, headers=COMMON_HEADERS, timeout=timeout, stream=True)
            if r.status_code != 200:
                return False
            os.makedirs(os.path.dirname(save_path), exist_ok=True)
            with open(save_path, 'wb') as f:
                for chunk in r.iter_content(8192):
                    f.write(chunk)
            return os.path.isfile(save_path) and os.path.getsize(save_path) > 0
        except Exception as e:
            _log.error(f'下载海报失败 {url}: {e}')
            return False
