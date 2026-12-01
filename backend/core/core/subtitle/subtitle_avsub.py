"""avsubtitles.com 字幕源"""
import io
import os
import re
import time
import zipfile
from urllib.parse import quote, urljoin

import requests

from .subtitle_source_base import (
    AVSUBTITLES_BASE,
    AVSUB_HEADERS,
    SEARCH_TIMEOUT,
    DOWNLOAD_TIMEOUT,
    SUBTITLE_EXTS,
    _clean_keyword,
    _parse_avsub_lang,
    _log,
)


class AvSubtitlesSource:
    """avsubtitles.com 字幕源"""

    def __init__(self, session: requests.Session):
        self.session = session
        self.base = AVSUBTITLES_BASE

    def search(self, keyword: str, timeout: int = SEARCH_TIMEOUT) -> list:
        """
        搜索字幕
        流程: 搜索 → 电影列表 → 逐个访问详情页获取字幕列表
        :return: 字幕列表
        """
        kw = _clean_keyword(keyword)
        if not kw:
            kw = keyword
        # avsubtitles 搜索用短关键词更精准，提取媒体编号
        # 如 "DLDSS-494 - xxx" → "DLDSS-494"
        short_kw = self._extract_code(kw)
        search_kw = short_kw or kw

        _log.info(f'avsubtitles 搜索: {search_kw!r}')
        try:
            # 1. 搜索电影
            search_url = f'{self.base}/search_results.php?search={quote(search_kw)}'
            r = self.session.get(search_url, headers=AVSUB_HEADERS, timeout=timeout)
            if r.status_code != 200:
                _log.warning(f'avsubtitles 搜索失败 HTTP {r.status_code}')
                return []

            # 解析电影链接（去重）
            movie_links = re.findall(r'href="(/movie\d+/[^"]+)"', r.text)
            seen = set()
            unique_movies = []
            for link in movie_links:
                if link not in seen:
                    seen.add(link)
                    unique_movies.append(link)

            if not unique_movies:
                _log.info('avsubtitles 未找到电影')
                return []

            _log.info(f'avsubtitles 找到 {len(unique_movies)} 部电影')

            # 2. 逐个访问电影详情页获取字幕（限制数量避免太慢）
            results = []
            max_movies = min(len(unique_movies), 5)
            for movie_link in unique_movies[:max_movies]:
                try:
                    subs = self._fetch_movie_subtitles(movie_link, timeout)
                    results.extend(subs)
                except Exception as e:
                    _log.warning(f'avsubtitles 获取字幕失败 {movie_link}: {e}')
                time.sleep(0.3)  # 礼貌延迟

            _log.info(f'avsubtitles 共找到 {len(results)} 个字幕')
            return results

        except requests.Timeout:
            _log.error('avsubtitles 搜索超时')
            return []
        except Exception as e:
            _log.error(f'avsubtitles 搜索出错: {e}')
            return []

    def _extract_code(self, keyword: str) -> str:
        """从关键词中提取媒体编号（如 DLDSS-494）"""
        # 匹配常见媒体编号格式: 字母-数字
        m = re.search(r'\b([a-zA-Z]{2,8})[-_]?(\d{2,5})\b', keyword)
        if m:
            return f'{m.group(1).upper()}-{m.group(2)}'
        return ''

    def _fetch_movie_subtitles(self, movie_link: str, timeout: int) -> list:
        """访问电影详情页，解析字幕列表"""
        detail_url = urljoin(self.base, movie_link)
        r = self.session.get(detail_url, headers=AVSUB_HEADERS, timeout=timeout)
        if r.status_code != 200:
            return []

        results = []
        # 解析字幕列表表格
        # 每行: 语言图标 + 字幕详情链接 + 名称
        # 格式: <tr><td><img class="language-flag" src="/icons/language_ja.svg" />...
        #         <a href="/movie.../subtitles/ja/127737">Subtitles details</a>...
        #         <td class="hide_below_500">DLDSS-494 - Japanese</td>

        # 提取字幕详情链接
        sub_links = re.findall(
            r'href="(/movie\d+/[^"]*subtitles/(\w+)/(\d+))"',
            r.text
        )
        if not sub_links:
            return []

        # 提取语言图标
        lang_flags = re.findall(
            r'language-flag"\s+src="/icons/language_(\w+)\.svg"',
            r.text
        )

        # 提取字幕名称
        sub_names = re.findall(
            r'<td class="hide_below_500">([^<]+)</td>',
            r.text
        )

        # 提取电影标题
        title_match = re.search(r'<title>([^<]+)</title>', r.text)
        movie_title = title_match.group(1).strip() if title_match else ''

        for i, (sub_link, lang_code, sub_id) in enumerate(sub_links):
            lang_name = _parse_avsub_lang(lang_code)
            name = sub_names[i] if i < len(sub_names) else f'字幕 #{sub_id}'

            # 从名称推断格式
            ext = 'srt'
            name_lower = name.lower()
            if '.vtt' in name_lower:
                ext = 'vtt'
            elif '.ass' in name_lower:
                ext = 'ass'
            elif '.ssa' in name_lower:
                ext = 'ssa'

            # 构造下载 URL（使用特殊前缀标识 avsubtitles 源）
            # 下载时需要 subid 和 revid，revid 需要访问字幕详情页获取
            # 这里存储字幕详情页链接，下载时再获取 revid
            detail_sub_url = urljoin(self.base, sub_link)
            download_url = f'avsubtitles:{sub_id}:{detail_sub_url}'

            results.append({
                'name': f'[AVSub] {name}',
                'ext': ext,
                'languages': [lang_name],
                'duration': 0,
                'url': download_url,
                'score': 0,
                'source': 'avsubtitles',
                'mt': 0,
                'sub_id': sub_id,
                'detail_url': detail_sub_url,
                'movie_title': movie_title,
            })

        return results

    def download(self, download_url: str, save_path: str, timeout: int = DOWNLOAD_TIMEOUT) -> bool:
        """
        下载 avsubtitles 字幕
        download_url 格式: avsubtitles:{sub_id}:{detail_url}
        流程: 访问字幕详情页获取 revid → 带 Referer 下载 ZIP → 解压
        """
        try:
            # 解析 URL
            parts = download_url.split(':', 2)
            if len(parts) != 3 or parts[0] != 'avsubtitles':
                _log.error(f'avsubtitles 下载 URL 格式错误: {download_url}')
                return False
            sub_id = parts[1]
            detail_url = parts[2]

            # 1. 访问字幕详情页获取 revid
            _log.info(f'avsubtitles 获取 revid: {detail_url}')
            r = self.session.get(detail_url, headers=AVSUB_HEADERS, timeout=timeout)
            if r.status_code != 200:
                _log.warning(f'avsubtitles 详情页访问失败 HTTP {r.status_code}')
                return False

            revid_match = re.search(r'name="revid"\s+value="(\d+)"', r.text)
            if not revid_match:
                _log.error('avsubtitles 未找到 revid')
                return False
            revid = revid_match.group(1)

            # 2. 带 Referer 下载 ZIP
            dl_url = f'{self.base}/download_sub.php?subid={sub_id}&revid={revid}'
            dl_page_url = f'{self.base}/download_page.php?subid={sub_id}&revid={revid}'
            _log.info(f'avsubtitles 下载: {dl_url}')

            # 先访问 download_page.php 中间页（可能设置必要的 cookie/session）
            try:
                self.session.get(
                    dl_page_url,
                    headers=AVSUB_HEADERS,
                    timeout=timeout
                )
            except Exception:
                pass

            r2 = self.session.get(
                dl_url,
                headers={**AVSUB_HEADERS, 'Referer': dl_page_url},
                timeout=timeout,
                stream=True
            )
            if r2.status_code != 200:
                _log.warning(f'avsubtitles 下载失败 HTTP {r2.status_code}')
                return False

            content_type = r2.headers.get('Content-Type', '')
            content = r2.content

            # 检测是否返回了 HTML（下载条件未满足）
            if 'text/html' in content_type.lower() or content[:15].strip().startswith(b'<!DOCTYPE'):
                _log.error('avsubtitles 下载返回 HTML 而非字幕文件（可能需要登录或被限制）')
                return False

            # 3. 如果是 ZIP 则解压，否则直接保存
            os.makedirs(os.path.dirname(save_path), exist_ok=True)

            if 'zip' in content_type.lower() or content[:2] == b'PK':
                # ZIP 文件，解压取第一个字幕文件
                try:
                    zf = zipfile.ZipFile(io.BytesIO(content))
                    sub_files = [
                        f for f in zf.namelist()
                        if f.lower().endswith(('.srt', '.vtt', '.ass', '.ssa', '.sub', '.smi'))
                    ]
                    if not sub_files:
                        # 取所有文件
                        sub_files = zf.namelist()
                    if not sub_files:
                        _log.error('avsubtitles ZIP 中无文件')
                        return False

                    # 取第一个字幕文件
                    sub_data = zf.read(sub_files[0])

                    # 根据解压出的文件扩展名调整保存路径
                    zip_ext = os.path.splitext(sub_files[0])[1]
                    if zip_ext and zip_ext.lower() in SUBTITLE_EXTS:
                        save_path = os.path.splitext(save_path)[0] + zip_ext

                    with open(save_path, 'wb') as f:
                        f.write(sub_data)
                    _log.info(f'avsubtitles 字幕已保存(解压): {save_path}')
                    return True
                except zipfile.BadZipFile:
                    _log.error('avsubtitles ZIP 解压失败')
                    return False
            else:
                # 直接是字幕文件
                with open(save_path, 'wb') as f:
                    f.write(content)
                _log.info(f'avsubtitles 字幕已保存: {save_path}')
                return True

        except requests.Timeout:
            _log.error('avsubtitles 下载超时')
            return False
        except Exception as e:
            _log.error(f'avsubtitles 下载出错: {e}')
            return False
