"""射手网（assrt.net）字幕源，需要 API Token"""
import io
import os
import re
import zipfile

import requests

from .subtitle_source_base import (
    SEARCH_TIMEOUT,
    DOWNLOAD_TIMEOUT,
    SUBTITLE_EXTS,
    _clean_keyword,
    _log,
)


class ShooterSource:
    """射手网（assrt.net）字幕源，需要 API Token"""

    BASE_URL = 'https://api.assrt.net/v1'

    def __init__(self, session: requests.Session):
        self.session = session
        self.token = ''

    def set_token(self, token: str):
        self.token = token or ''

    def search(self, keyword: str, timeout: int = SEARCH_TIMEOUT) -> list:
        """搜索字幕"""
        if not self.token:
            _log.warning('射手网未配置 API Token，跳过')
            return []

        kw = _clean_keyword(keyword)
        if not kw:
            kw = keyword
        # 提取媒体编号进行精准搜索
        short_kw = self._extract_code(kw)
        search_kw = short_kw or kw

        _log.info(f'射手网搜索: {search_kw!r}')
        try:
            r = self.session.get(
                f'{self.BASE_URL}/sub/search',
                params={'token': self.token, 'q': search_kw, 'is_file': 0},
                headers={'User-Agent': 'Mozilla/5.0'},
                timeout=timeout
            )
            if r.status_code != 200:
                _log.warning(f'射手网搜索失败 HTTP {r.status_code}')
                return []

            data = r.json()
            sub_data = data.get('sub', {})
            subs_list = sub_data.get('subs', []) if isinstance(sub_data, dict) else []
            results = []
            for s in subs_list:
                native = s.get('native_name', '') or s.get('title', '')
                video_name = s.get('videoname', '')
                name = native or video_name or f'字幕 #{s.get("id", "")}'
                results.append({
                    'name': f'[射手] {name}',
                    'ext': 'srt',
                    'languages': ['未知'],
                    'duration': 0,
                    'url': f'shooter:{s.get("id", "")}',
                    'score': 0,
                    'source': 'shooter',
                    'mt': 0,
                    'sub_id': s.get('id', ''),
                })

            _log.info(f'射手网搜索到 {len(results)} 个字幕')
            return results

        except requests.Timeout:
            _log.error('射手网搜索超时')
            return []
        except Exception as e:
            _log.error(f'射手网搜索出错: {e}')
            return []

    def _extract_code(self, keyword: str) -> str:
        """提取媒体编号"""
        m = re.search(r'\b([a-zA-Z]{2,8})[-_]?(\d{2,5})\b', keyword)
        if m:
            return f'{m.group(1).upper()}-{m.group(2)}'
        return ''

    def download(self, download_url: str, save_path: str, timeout: int = DOWNLOAD_TIMEOUT) -> bool:
        """下载字幕（获取详情页中的文件列表，下载第一个）"""
        if not self.token:
            _log.error('射手网未配置 API Token')
            return False
        try:
            parts = download_url.split(':', 1)
            if len(parts) != 2 or parts[0] != 'shooter':
                return False
            sub_id = parts[1]
            if not sub_id:
                return False

            # 获取字幕详情（含下载链接）
            r = self.session.get(
                f'{self.BASE_URL}/sub/detail',
                params={'token': self.token, 'id': sub_id},
                headers={'User-Agent': 'Mozilla/5.0'},
                timeout=timeout
            )
            if r.status_code != 200:
                _log.warning(f'射手网获取详情失败 HTTP {r.status_code}')
                return False

            data = r.json()
            sub = data.get('sub', {})
            subs = sub.get('subs', [])
            if not subs:
                _log.error('射手网未返回字幕文件列表')
                return False

            file_list = subs[0].get('filelist', [])
            if not file_list:
                _log.error('射手网字幕文件列表为空')
                return False

            # 下载第一个文件
            file_info = file_list[0]
            file_url = file_info.get('url', '')
            if not file_url:
                _log.error('射手网字幕下载链接为空')
                return False

            r2 = self.session.get(file_url, timeout=timeout, stream=True)
            if r2.status_code != 200:
                _log.warning(f'射手网下载失败 HTTP {r2.status_code}')
                return False

            os.makedirs(os.path.dirname(save_path), exist_ok=True)
            content = r2.content

            # 检测是否是 ZIP 或 RAR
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
            _log.info(f'射手网字幕已保存: {save_path}')
            return True

        except Exception as e:
            _log.error(f'射手网下载出错: {e}')
            return False
