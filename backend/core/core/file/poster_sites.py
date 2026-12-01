"""内置站点海报搜索器
- avsubtitles.com:  视频/字幕站，电影详情页可直接访问
- javplay.org:      海外影视 视频站，搜索后跳详情页（需先搜索）
- douban.com:       综合影视（反爬严，频次限制）
- njavtv.art:       海外影视 视频站，自动刮削优先（繁转简）
"""
import re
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


class AvSubtitlesSearcher:
    """avsubtitles.com 视频/字幕站
    详情页URL格式: https://www.avsubtitles.com/movie{id}-{code}
    """

    name = 'avsubtitles'
    base = 'https://www.avsubtitles.com'

    def __init__(self, session: requests.Session = None):
        self.session = session or requests.Session()

    def search(self, keyword: str, timeout: int = SEARCH_TIMEOUT) -> list:
        code = _extract_code(keyword)
        if not code:
            return []

        results = []
        try:
            # 直接搜索电影
            search_url = f'{self.base}/search_results.php?search={quote(code)}'
            r = self.session.get(search_url, headers=COMMON_HEADERS, timeout=timeout)
            if r.status_code != 200:
                return []

            # 抓取电影链接与海报
            links = re.findall(r'href="(/movie(\d+)-[^"]+)"', r.text)
            seen = set()
            for full_link, movie_id in links:
                if full_link in seen or not movie_id:
                    continue
                seen.add(full_link)

                # 1. 先从搜索结果页提取封面图
                poster = ''
                title = code

                # 尝试匹配搜索结果页中该电影块的海报
                block = re.search(
                    rf'<a[^>]+href="{re.escape(full_link)}"[^>]*>(.*?)</a>',
                    r.text, re.DOTALL
                )
                if block:
                    img = re.search(r'<img[^>]+src="([^"]+)"', block.group(1))
                    if img:
                        poster = urljoin(self.base, img.group(1))
                    alt = re.search(r'alt="([^"]+)"', block.group(1))
                    if alt:
                        title = alt.group(1)

                # 2. 搜索结果页没拿到封面，则访问电影详情页提取 .subtitles_cover img[src]
                if not poster:
                    poster = self._fetch_cover_from_detail(full_link, timeout)

                results.append({
                    'source': self.name,
                    'title': title,
                    'url': urljoin(self.base, full_link),
                    'poster': poster,
                    'year': '',
                    'code': code,
                })
                time.sleep(0.15)  # 礼貌延迟
        except requests.Timeout:
            _log.warning(f'avsubtitles 搜索超时: {keyword}')
        except Exception as e:
            _log.error(f'avsubtitles 搜索出错: {e}')

        return results

    def _fetch_cover_from_detail(self, movie_link: str, timeout: int) -> str:
        """访问电影详情页，从 .subtitles_cover img 提取封面图
        HTML 结构:
        <div class="subtitles_cover">
            <a class="link_explore" href="/movie79938/...">
                <img title="Back to the movie page" src="/covers/938/79938_cover.jpg" />
        """
        try:
            detail_url = urljoin(self.base, movie_link)
            r = self.session.get(detail_url, headers=COMMON_HEADERS, timeout=timeout)
            if r.status_code != 200:
                return ''

            # 优先匹配 .subtitles_cover 中的 img
            cover = re.search(
                r'<div[^>]+class=["\']subtitles_cover["\'][^>]*>.*?<img[^>]+src=["\']([^"\']+)["\']',
                r.text, re.DOTALL
            )
            if cover:
                return urljoin(self.base, cover.group(1))

            # 回退：任意匹配页面中的封面图
            cover = re.search(r'<img[^>]+src=["\'](/covers/[^"\']+_cover\.jpg)["\']', r.text)
            if cover:
                return urljoin(self.base, cover.group(1))

            return ''
        except Exception as e:
            _log.warning(f'avsubtitles 详情页封面提取失败 {movie_link}: {e}')
            return ''


# =========================================================
# javplay.org
# =========================================================
class JavPlaySearcher:
    """javplay.org 视频站
    搜索URL: https://javplay.org/?s={keyword}&type=post
    详情页URL: https://javplay.org/post-{id}.html
    """

    name = 'javplay'
    base = 'https://javplay.org'

    def __init__(self, session: requests.Session = None):
        self.session = session or requests.Session()

    def search(self, keyword: str, timeout: int = SEARCH_TIMEOUT) -> list:
        results = []
        try:
            search_url = f'{self.base}/?s={quote(keyword)}&type=post'
            r = self.session.get(search_url, headers=COMMON_HEADERS, timeout=timeout)
            if r.status_code != 200:
                return []

            # 解析搜索结果：post 链接 + 标题 + 海报缩略图
            # 通常格式: <article ...><a href="https://javplay.org/post-xxxx.html"><img .../></a><h2>...</h2>
            article_pattern = re.compile(
                r'<article[^>]*>.*?<a[^>]+href="([^"]+)"[^>]*>.*?<img[^>]+(?:src|data-src)="([^"]+)"[^>]*>.*?</article>',
                re.DOTALL
            )
            title_pattern = re.compile(r'<h[12][^>]*>\s*<a[^>]+>([^<]+)</a>', re.DOTALL)

            for m in article_pattern.finditer(r.text):
                post_url = m.group(1)
                poster = urljoin(self.base, m.group(2))
                # 尝试提取标题（紧接其后）
                tail = r.text[m.end():m.end() + 500]
                t = title_pattern.search(tail)
                title = t.group(1).strip() if t else keyword

                results.append({
                    'source': self.name,
                    'title': title,
                    'url': post_url,
                    'poster': poster,
                    'year': '',
                    'code': _extract_code(title),
                })
        except requests.Timeout:
            _log.warning(f'javplay 搜索超时: {keyword}')
        except Exception as e:
            _log.error(f'javplay 搜索出错: {e}')

        return results


# =========================================================
# douban.com
# =========================================================
class DoubanSearcher:
    """douban.com 综合影视搜索
    反爬较严，仅作轻量实现
    """

    name = 'douban'
    base = 'https://search.douban.com/movie/subject_search'

    def __init__(self, session: requests.Session = None):
        self.session = session or requests.Session()

    def search(self, keyword: str, timeout: int = SEARCH_TIMEOUT) -> list:
        results = []
        try:
            # 豆瓣搜索API
            params = {'search_text': keyword, 'cat': '1002'}
            r = self.session.get(
                self.base,
                params=params,
                headers=COMMON_HEADERS,
                timeout=timeout
            )
            if r.status_code != 200:
                # 失败回退到主站搜索
                return self._search_via_html(keyword, timeout)

            # 返回可能是 JSON
            try:
                data = r.json()
                items = data.get('items', [])
                for it in items:
                    results.append({
                        'source': self.name,
                        'title': it.get('title', ''),
                        'url': it.get('url', ''),
                        'poster': it.get('cover_url', it.get('image', '')),
                        'year': str(it.get('year', '')),
                        'code': _extract_code(it.get('title', '')),
                    })
            except ValueError:
                pass
        except requests.Timeout:
            _log.warning(f'douban 搜索超时: {keyword}')
        except Exception as e:
            _log.error(f'douban 搜索出错: {e}')

        return results

    def _search_via_html(self, keyword: str, timeout: int) -> list:
        """HTML 页面搜索回退（仅当 API 失败时）"""
        try:
            url = f'https://www.douban.com/search?cat=1002&q={quote(keyword)}'
            r = self.session.get(url, headers=COMMON_HEADERS, timeout=timeout)
            if r.status_code != 200:
                return []

            results = []
            # 抓取结果块（豆瓣 HTML 结构可能变化）
            block_pattern = re.compile(
                r'<a[^>]+href="(https?://movie\.douban\.com/subject/\d+/)"[^>]*>.*?'
                r'<img[^>]+src="([^"]+)".*?</a>',
                re.DOTALL
            )
            for m in block_pattern.finditer(r.text):
                results.append({
                    'source': self.name,
                    'title': keyword,
                    'url': m.group(1),
                    'poster': m.group(2),
                    'year': '',
                    'code': _extract_code(keyword),
                })
            return results
        except Exception:
            return []


class NjavtvSearcher:
    """njavtv.art 海外影视 视频站
    详情页URL格式: https://www.njavtv.art/{code}
    支持直接访问媒体编号页面获取完整元数据
    """

    name = 'njavtv'
    base = 'https://www.njavtv.art'

    def __init__(self, session: requests.Session = None):
        self.session = session or requests.Session()

    def search(self, keyword: str, timeout: int = SEARCH_TIMEOUT) -> list:
        code = _extract_code(keyword)
        if not code:
            return []

        results = []
        for attempt in range(2):
            try:
                # 直接访问媒体编号页面
                detail_url = f'{self.base}/{code.lower()}'
                r = self.session.get(detail_url, headers=COMMON_HEADERS, timeout=timeout,
                                    verify=False)
                if r.status_code != 200:
                    time.sleep(0.5)
                    continue

                # 解析页面元数据
                data = self._parse_detail_page(r.text, detail_url)
                if data:
                    results.append(data)
                return results
            except requests.Timeout:
                _log.warning(f'njavtv 搜索超时: {keyword} (attempt {attempt+1})')
            except Exception as e:
                _log.error(f'njavtv 搜索出错: {e} (attempt {attempt+1})')
            if attempt < 1:
                time.sleep(0.5 * (attempt + 1))

        return results

    def _parse_detail_page(self, html: str, url: str) -> dict:
        """解析详情页，提取完整元数据"""
        result = {
            'source': self.name,
            'title': '',
            'url': url,
            'poster': '',
            'year': '',
            'code': '',
            'actors': [],
            'tags': [],
            'publisher': '',
            'director': '',
            'description': '',
            'release_date': '',
            'duration': '',
            'actor_images': [],
        }

        # 提取 og:image 海报
        poster_match = re.search(r'<meta[^>]+property=["\']og:image["\'][^>]+content=["\']([^"\']+)["\']', html)
        if poster_match:
            result['poster'] = poster_match.group(1)

        # 提取 og:title 标题（繁转简）
        title_match = re.search(r'<meta[^>]+property=["\']og:title["\'][^>]+content=["\']([^"\']+)["\']', html)
        if title_match:
            result['title'] = _to_simplified(title_match.group(1))

        # 提取 keywords（包含演员、类型、发行商等，繁转简）
        keywords_match = re.search(r'<meta[^>]+name=["\']keywords["\'][^>]+content=["\']([^"\']+)["\']', html)
        if keywords_match:
            keywords = keywords_match.group(1)
            parts = [_to_simplified(p.strip()) for p in keywords.split(',') if p.strip()]
            result['tags'].extend(parts)

        # 提取 og:video:actor 演员（繁转简）
        actor_matches = re.findall(r'<meta[^>]+property=["\']og:video:actor["\'][^>]+content=["\']([^"\']+)["\']', html)
        if actor_matches:
            result['actors'] = [_to_simplified(a.strip()) for a in actor_matches]

        # 提取 og:video:director 导演（繁转简）
        director_match = re.search(r'<meta[^>]+property=["\']og:video:director["\'][^>]+content=["\']([^"\']+)["\']', html)
        if director_match:
            result['director'] = _to_simplified(director_match.group(1).strip())

        # 提取 og:video:release_date 发行日期
        date_match = re.search(r'<meta[^>]+property=["\']og:video:release_date["\'][^>]+content=["\']([^"\']+)["\']', html)
        if date_match:
            result['release_date'] = date_match.group(1).strip()
            result['year'] = result['release_date'][:4]

        # 提取 og:video:duration 时长（秒）
        duration_match = re.search(r'<meta[^>]+property=["\']og:video:duration["\'][^>]+content=["\']([^"\']+)["\']', html)
        if duration_match:
            try:
                seconds = int(duration_match.group(1))
                hours = seconds // 3600
                minutes = (seconds % 3600) // 60
                secs = seconds % 60
                result['duration'] = f'{hours:02d}:{minutes:02d}:{secs:02d}'
            except ValueError:
                pass

        # 从标题中提取媒体编号
        result['code'] = _extract_code(result['title'] or url)

        # 尝试从页面文本中提取更多信息（发行商等，繁转简）
        publisher_match = re.search(r'發行商[:：]\s*([^\n<>]+)', html)
        if publisher_match:
            result['publisher'] = _to_simplified(publisher_match.group(1).strip())

        description_match = re.search(r'<meta[^>]+property=["\']og:description["\'][^>]+content=["\']([^"\']+)["\']', html)
        if description_match:
            desc = description_match.group(1).strip()
            if desc:
                result['description'] = _to_simplified(desc)

        # 主演图片：从页面中提取演员图片，找不到则设为 None
        # 格式: [{'name': '演员名', 'image': None|url}, ...]
        actress_img_pattern = re.compile(
            r'<img[^>]+src="([^"]*actress[^"]*\.(?:jpg|jpeg|png|webp))"[^>]*alt="([^"]*)"[^>]*>',
            re.DOTALL
        )
        actress_imgs = actress_img_pattern.findall(html)
        actress_img_map = {alt: src for src, alt in actress_imgs}

        for actor_name in result['actors']:
            img_url = None
            for alt, src in actress_img_map.items():
                if actor_name in alt or alt in actor_name:
                    if not src.startswith('http'):
                        src = urljoin('https://imgcdn9.piccdn2.mom', src)
                    img_url = src
                    break
            result['actor_images'].append({'name': actor_name, 'image': img_url})

        return result
