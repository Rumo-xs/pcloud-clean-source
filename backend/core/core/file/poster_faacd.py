"""faacd.com - 主演图片搜索（基于 njavtv.art 搜索接口）"""
import re
import time
import requests
from urllib.parse import quote, urljoin

from .poster_base import COMMON_HEADERS, SEARCH_TIMEOUT, _log


class FaacdSearcher:
    """从 njavtv.art 搜索演员图片
    搜索URL: https://www.njavtv.art/search/{keyword}
    主演图片: <img src="https://imgcdn9.piccdn2.mom/actress/xxx.jpg" alt="演员名">
    """

    name = 'faacd'
    base = 'https://www.njavtv.art'
    img_base = 'https://imgcdn9.piccdn2.mom'

    def __init__(self, session: requests.Session = None):
        self.session = session or requests.Session()

    def search_actor_images(self, actor_name: str, timeout: int = SEARCH_TIMEOUT) -> list:
        """搜索演员图片，返回图片URL列表"""
        if not actor_name or not actor_name.strip():
            return []

        actor_name = actor_name.strip()
        results = []
        for attempt in range(2):
            try:
                search_url = f'{self.base}/search/{quote(actor_name)}'
                r = self.session.get(search_url, headers=COMMON_HEADERS, timeout=timeout,
                                    verify=False)
                if r.status_code != 200:
                    time.sleep(0.5)
                    continue

                img_pattern = re.compile(
                    r'<img[^>]+src="([^"]*actress[^"]*\.(?:jpg|jpeg|png|webp))"[^>]*alt="([^"]*)"[^>]*>',
                    re.DOTALL
                )
                matches = img_pattern.findall(r.text)
                for img_url, alt in matches:
                    if not img_url.startswith('http'):
                        img_url = urljoin(self.img_base, img_url)
                    results.append(img_url)

                if not results and matches:
                    img_url = matches[0][0]
                    if not img_url.startswith('http'):
                        img_url = urljoin(self.img_base, img_url)
                    results.append(img_url)

                return list(set(results))[:10]

            except requests.Timeout:
                _log.warning(f'njavtv 演员图片搜索超时: {actor_name} (attempt {attempt+1})')
            except Exception as e:
                _log.error(f'njavtv 演员图片搜索出错: {e} (attempt {attempt+1})')
            if attempt < 1:
                time.sleep(0.5 * (attempt + 1))

        return results
