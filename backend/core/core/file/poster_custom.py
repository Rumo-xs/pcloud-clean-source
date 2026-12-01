"""自定义解析网站搜索器
根据用户配置的正则规则解析任意网页，支持单阶段/两阶段抓取。
"""
import re
import json
import time
import requests
from urllib.parse import quote, urljoin

from .poster_base import (
    _to_simplified,
    _extract_code,
    COMMON_HEADERS,
    SEARCH_TIMEOUT,
    _log,
)


def _extract_next_data(html: str) -> dict:
    """从 Next.js 页面提取 __NEXT_DATA__ JSON"""
    m = re.search(r'<script[^>]+id=["\']__NEXT_DATA__["\'][^>]*>(.*?)</script>', html, re.DOTALL)
    if not m:
        return {}
    try:
        return json.loads(m.group(1))
    except (json.JSONDecodeError, TypeError):
        return {}


def _get_json_value(data: dict, path: str):
    """根据点路径获取 JSON 值"""
    if not path.startswith('$.'):
        return None
    keys = path[2:].split('.')
    current = data
    for key in keys:
        if isinstance(current, dict):
            current = current.get(key)
        elif isinstance(current, list):
            try:
                idx = int(key)
                current = current[idx] if 0 <= idx < len(current) else None
            except ValueError:
                return None
        else:
            return None
        if current is None:
            return None
    return current


class CustomSiteSearcher:
    """根据用户配置的正则规则解析任意网页

    支持两种模式：
    模式一（单阶段）：直接访问详情页，一次请求提取所有数据
    模式二（两阶段）：先搜索获取视频列表，再访问详情页提取完整数据

    支持两种数据来源：
    - HTML 正则提取：规则为普通正则表达式
    - JSON 路径提取：规则以 $. 开头，从 __NEXT_DATA__ 中提取

    配置结构：
        {
            'id':   'custom_xxx',
            'name': '网站名称',
            'url_template': 'https://example.com/search?q={keyword}',  # 搜索页URL
            'detail_rules': {  # 详情页解析规则（必需）
                'title':         '$.props.pageProps.video.name',  # JSON路径
                'poster':        'og:image[^>]+content=["\']([^"\']+)',  # 正则
                ...
            },
            'search_rules': {  # 搜索页解析规则（可选，启用两阶段模式）
                'result_url':    '<a[^>]+href="(/v/[^"]+)"',  # 提取视频链接
            }
        }

    规则说明：
      - 每条规则是一个正则表达式（包含捕获组）或 JSON 路径（以 $. 开头）
      - actors / tags 为多匹配字段（findall），其它为单匹配（search）
      - {keyword} 占位符会被替换为搜索关键词，{keyword_lower} 为小写版本
      - 启用 search_rules 时，先访问搜索页提取链接，再访问详情页
    """

    def __init__(self, config: dict, session: requests.Session = None):
        self.config = config
        self.name = config.get('id', 'custom')
        self.url_template = config.get('url_template', '')
        self.rules = config.get('rules', {}) or {}
        self.search_rules = config.get('search_rules', {}) or {}
        self.detail_rules = config.get('detail_rules', {}) or {}
        self.session = session or requests.Session()
        self.timeout = config.get('timeout', SEARCH_TIMEOUT)
        self.verify_ssl = config.get('verify_ssl', True)
        self.extra_headers = config.get('headers', {}) or {}

    def search(self, keyword: str, timeout: int = None) -> list:
        if not self.url_template:
            return []
        if timeout is None:
            timeout = self.timeout

        url = self.url_template\
            .replace('{keyword_lower}', quote(keyword.lower()))\
            .replace('{keyword}', quote(keyword))
        _log.info(f'CustomSite[{self.name}] 请求: {url}')

        try:
            headers = dict(COMMON_HEADERS)
            headers.update(self.extra_headers)
            r = self.session.get(
                url, headers=headers, timeout=timeout,
                verify=self.verify_ssl
            )
            if r.status_code != 200:
                _log.warning(f'CustomSite[{self.name}] HTTP {r.status_code}')
                return []

            html = r.text

            # 两阶段模式：搜索页 → 详情页
            if self.search_rules:
                return self._search_then_detail(html, url, keyword, headers, timeout)

            # 单阶段模式：直接解析当前页面
            result = self._parse_html(html, url, keyword)
            if result:
                return [result]
            return []
        except requests.Timeout:
            _log.warning(f'CustomSite[{self.name}] 超时: {keyword}')
        except Exception as e:
            _log.error(f'CustomSite[{self.name}] 出错: {e}')
        return []

    def _search_then_detail(self, search_html: str, search_url: str, keyword: str,
                           headers: dict, timeout: int) -> list:
        """两阶段抓取：先从搜索页提取链接，再访问详情页"""
        results = []
        search_rules = self.search_rules

        # 提取视频链接（支持正则和 JSON 路径）
        url_pattern = search_rules.get('result_url', '').strip()
        if not url_pattern:
            _log.warning(f'CustomSite[{self.name}] search_rules 缺少 result_url')
            return []

        links = []
        try:
            # 尝试从 NEXT_DATA JSON 提取
            if url_pattern.startswith('$.'):
                next_data = _extract_next_data(search_html)
                value = _get_json_value(next_data, url_pattern)
                if value:
                    if isinstance(value, list):
                        links = value
                    else:
                        links = [value]
            else:
                # 正则提取
                links = re.findall(url_pattern, search_html)

            if not links:
                _log.info(f'CustomSite[{self.name}] 搜索页未找到视频链接')
                return []

            seen = set()
            valid_links = []
            for link in links:
                if isinstance(link, dict):
                    link = link.get('id', '')
                link = str(link).strip()
                if link and link not in seen:
                    seen.add(link)
                    valid_links.append(link)
                    if len(valid_links) >= 3:
                        break

            _log.info(f'CustomSite[{self.name}] 找到 {len(valid_links)} 个视频链接')

            for link in valid_links:
                if not link.startswith('http'):
                    link = urljoin(search_url, '/v/' + link) if not link.startswith('/v/') else urljoin(search_url, link)

                try:
                    detail_r = self.session.get(
                        link, headers=headers, timeout=timeout,
                        verify=self.verify_ssl
                    )
                    if detail_r.status_code != 200:
                        continue

                    detail_html = detail_r.text
                    result = self._parse_html(detail_html, link, keyword)
                    if result:
                        results.append(result)

                    time.sleep(0.2)
                except Exception as e:
                    _log.warning(f'CustomSite[{self.name}] 详情页解析失败 {link}: {e}')

            return results
        except re.error as e:
            _log.warning(f'CustomSite[{self.name}] search_rules 正则错误: {e}')
            return []

    def _parse_html(self, html: str, url: str, keyword: str) -> dict:
        """按规则解析 HTML，提取元数据"""
        result = {
            'source': self.name,
            'title': '',
            'url': url,
            'poster': '',
            'year': '',
            'code': _extract_code(keyword),
            'actors': [],
            'tags': [],
            'publisher': '',
            'director': '',
            'description': '',
            'release_date': '',
            'duration': '',
            'actor_images': [],
        }

        rules = self.detail_rules or self.rules

        # 尝试提取 NEXT_DATA
        next_data = _extract_next_data(html)

        # 单匹配字段
        single_fields = ['title', 'poster', 'description', 'director',
                         'publisher', 'release_date', 'code']
        for field in single_fields:
            pattern = rules.get(field, '').strip()
            if not pattern:
                continue

            try:
                val = None
                # JSON 路径提取
                if pattern.startswith('$.'):
                    val = _get_json_value(next_data, pattern)
                else:
                    # 正则提取
                    m = re.search(pattern, html, re.DOTALL)
                    if m and m.groups():
                        val = m.group(1).strip()

                if val:
                    val = _to_simplified(str(val))
                    result[field] = val
            except re.error as e:
                _log.warning(f'CustomSite[{self.name}] {field} 正则错误: {e}')

        # 如果未从页面提取到媒体编号，回退用关键词提取
        if not result['code']:
            result['code'] = _extract_code(keyword)

        # 多匹配字段
        multi_fields = ['actors', 'tags']
        for field in multi_fields:
            pattern = rules.get(field, '').strip()
            if not pattern:
                continue

            try:
                items = []
                # JSON 路径提取
                if pattern.startswith('$.'):
                    val = _get_json_value(next_data, pattern)
                    if val:
                        if isinstance(val, list):
                            items = [_to_simplified(str(v)) for v in val if v]
                        else:
                            items = [_to_simplified(str(val))]
                else:
                    # 正则提取
                    matches = re.findall(pattern, html, re.DOTALL)
                    for m in matches:
                        if isinstance(m, tuple):
                            m = m[0] if m else ''
                        m = m.strip()
                        if m:
                            items.append(_to_simplified(m))

                if items:
                    result[field] = items
            except re.error as e:
                _log.warning(f'CustomSite[{self.name}] {field} 正则错误: {e}')

        # 标签字段特殊处理：如果是 keywords meta，按逗号分割
        if result['tags']:
            if isinstance(result['tags'], list):
                split_tags = []
                for t in result['tags']:
                    for part in re.split(r'[,，;；]', t):
                        part = part.strip()
                        if part and part not in split_tags:
                            split_tags.append(part)
                result['tags'] = split_tags

        # 演员字段：分割处理
        if result['actors']:
            split_actors = []
            for a in result['actors']:
                for part in re.split(r'[,，/、]', a):
                    part = part.strip()
                    if part and part not in split_actors:
                        split_actors.append(part)
            result['actors'] = split_actors

        # 提取年份
        if result['release_date']:
            year_match = re.search(r'(\d{4})', result['release_date'])
            if year_match:
                result['year'] = year_match.group(1)

        # 如果没有标题，尝试用关键词
        if not result['title']:
            result['title'] = keyword

        # 演员图片：默认为空
        for actor in result['actors']:
            result['actor_images'].append({'name': actor, 'image': None})

        return result
