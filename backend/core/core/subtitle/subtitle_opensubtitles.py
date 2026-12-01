"""OpenSubtitles 字幕源（新 API v1，需要 API Key）"""
import io
import os
import zipfile

import requests

from .subtitle_source_base import (
    SEARCH_TIMEOUT,
    DOWNLOAD_TIMEOUT,
    SUBTITLE_EXTS,
    _clean_keyword,
    _log,
)


class OpenSubtitlesSource:
    """OpenSubtitles 字幕源（新 API v1，需要 API Key）"""

    BASE_URL = 'https://api.opensubtitles.com/api/v1'

    def __init__(self, session: requests.Session):
        self.session = session
        self.api_key = ''

    def set_api_key(self, key: str):
        self.api_key = key or ''

    def search(self, keyword: str, timeout: int = SEARCH_TIMEOUT) -> list:
        """搜索字幕"""
        if not self.api_key:
            _log.warning('OpenSubtitles 未配置 API Key，跳过')
            return []

        kw = _clean_keyword(keyword)
        if not kw:
            kw = keyword

        _log.info(f'OpenSubtitles 搜索: {kw!r}')
        try:
            headers = {
                'User-Agent': 'PCloud v1.0',
                'Api-Key': self.api_key,
                'Accept': 'application/json',
                'Content-Type': 'application/json',
            }
            # 搜索字幕
            params = {
                'query': kw,
                'languages': 'zh,en,ja',
                'order_by': 'ratings',
                'order_direction': 'desc',
            }
            r = self.session.get(
                f'{self.BASE_URL}/subtitles',
                headers=headers,
                params=params,
                timeout=timeout
            )
            if r.status_code != 200:
                _log.warning(f'OpenSubtitles 搜索失败 HTTP {r.status_code}')
                return []

            data = r.json()
            items = data.get('data') or []
            results = []
            for it in items:
                files = it.get('attributes', {}).get('files', [])
                if not files:
                    continue
                f = files[0]
                lang = it.get('attributes', {}).get('language', '')
                results.append({
                    'name': f'[OSub] {it.get("attributes", {}).get("release_name", "") or it.get("attributes", {}).get("title", "")}',
                    'ext': 'srt',
                    'languages': [lang],
                    'duration': 0,
                    'url': f'opensubtitles:{f.get("file_id", "")}',
                    'score': it.get('attributes', {}).get('ratings', 0),
                    'source': 'opensubtitles',
                    'mt': 0,
                    'file_id': f.get('file_id', ''),
                    'file_name': f.get('file_name', ''),
                })

            _log.info(f'OpenSubtitles 搜索到 {len(results)} 个字幕')
            return results

        except requests.Timeout:
            _log.error('OpenSubtitles 搜索超时')
            return []
        except Exception as e:
            _log.error(f'OpenSubtitles 搜索出错: {e}')
            return []

    def download(self, download_url: str, save_path: str, timeout: int = DOWNLOAD_TIMEOUT) -> bool:
        """下载字幕（先获取下载链接，再下载文件）"""
        if not self.api_key:
            _log.error('OpenSubtitles 未配置 API Key')
            return False
        try:
            # 解析 file_id
            parts = download_url.split(':', 1)
            if len(parts) != 2 or parts[0] != 'opensubtitles':
                return False
            file_id = parts[1]
            if not file_id:
                return False

            headers = {
                'User-Agent': 'PCloud v1.0',
                'Api-Key': self.api_key,
                'Accept': 'application/json',
                'Content-Type': 'application/json',
            }

            # 请求下载链接
            r = self.session.post(
                f'{self.BASE_URL}/download',
                headers=headers,
                json={'file_id': int(file_id)},
                timeout=timeout
            )
            if r.status_code != 200:
                _log.warning(f'OpenSubtitles 获取下载链接失败 HTTP {r.status_code}')
                return False

            dl_data = r.json()
            dl_link = dl_data.get('link', '')
            if not dl_link:
                _log.error('OpenSubtitles 未返回下载链接')
                return False

            # 下载字幕文件
            r2 = self.session.get(dl_link, timeout=timeout, stream=True)
            if r2.status_code != 200:
                _log.warning(f'OpenSubtitles 下载失败 HTTP {r2.status_code}')
                return False

            os.makedirs(os.path.dirname(save_path), exist_ok=True)
            content = r2.content

            # 检测是否是 ZIP
            if content[:2] == b'PK':
                try:
                    zf = zipfile.ZipFile(io.BytesIO(content))
                    sub_files = [
                        f for f in zf.namelist()
                        if f.lower().endswith(('.srt', '.vtt', '.ass', '.ssa', '.sub', '.smi'))
                    ]
                    if sub_files:
                        content = zf.read(sub_files[0])
                        zip_ext = os.path.splitext(sub_files[0])[1]
                        if zip_ext and zip_ext.lower() in SUBTITLE_EXTS:
                            save_path = os.path.splitext(save_path)[0] + zip_ext
                except zipfile.BadZipFile:
                    pass

            with open(save_path, 'wb') as f:
                f.write(content)
            _log.info(f'OpenSubtitles 字幕已保存: {save_path}')
            return True

        except Exception as e:
            _log.error(f'OpenSubtitles 下载出错: {e}')
            return False
