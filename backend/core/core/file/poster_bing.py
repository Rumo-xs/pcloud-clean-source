"""Bing 图片搜索 - 演员图片搜索"""
import re
import time
import requests
from urllib.parse import quote

from .poster_base import _log


class BingImageSearcher:
    """从Bing图片搜索演员图片
    搜索URL: https://www.bing.com/images/search?q={keyword}
    """

    name = 'bing_image'
    base = 'https://www.bing.com'

    def __init__(self, session: requests.Session = None):
        self.session = session or requests.Session()
        self.session.headers.update({
            'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36',
            'Accept': 'text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8',
            'Accept-Language': 'zh-CN,zh;q=0.9,en;q=0.8',
            'Accept-Encoding': 'gzip, deflate, br',
            'Connection': 'keep-alive',
        })

    def search_actor_images(self, actor_name: str, timeout: int = 10) -> list:
        """搜索演员图片，返回图片URL列表"""
        if not actor_name or not actor_name.strip():
            return []

        actor_name = actor_name.strip()
        results = []
        for attempt in range(2):
            try:
                search_url = f'{self.base}/images/search?q={quote(actor_name)}'

                headers = {
                    'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36',
                    'Accept': 'text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8',
                    'Accept-Language': 'zh-CN,zh;q=0.9,en;q=0.8',
                }

                r = requests.get(search_url, headers=headers, timeout=timeout, verify=False)
                if r.status_code != 200:
                    _log.warning(f'Bing图片返回 {r.status_code}: {actor_name}')
                    time.sleep(0.5)
                    continue

                import html
                decoded_text = html.unescape(r.text)

                img_patterns = [
                    re.compile(r'"(https?://[^"]*\.jpg[^"]*)"'),
                    re.compile(r'"(https?://[^"]*\.jpeg[^"]*)"'),
                    re.compile(r'"(https?://[^"]*\.png[^"]*)"'),
                ]

                for pattern in img_patterns:
                    matches = pattern.findall(decoded_text)
                    for img_url in matches:
                        if '.jpg' in img_url.lower() or '.jpeg' in img_url.lower() or '.png' in img_url.lower():
                            results.append(img_url)

                return list(set(results))[:10]

            except requests.Timeout:
                _log.warning(f'Bing图片搜索超时: {actor_name} (attempt {attempt+1})')
            except Exception as e:
                _log.error(f'Bing图片搜索出错: {e} (attempt {attempt+1})')
            if attempt < 1:
                time.sleep(0.5 * (attempt + 1))

        return results
