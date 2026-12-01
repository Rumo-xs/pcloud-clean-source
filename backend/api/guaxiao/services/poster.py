"""海报工具服务：图片下载 + 默认站点配置。

FR-8 合规：services 层 0 Flask 导入。
注意：_generate_fallback_poster 使用 session.get('username')，
按约束#3 保留在 routes 层（routes/_helpers.py）。
"""
import os
import logging
import requests

logger = logging.getLogger('guaxiao')

# 海报搜索配置默认值（2026-10-25 清空：不再预置任何站点，由用户自行添加）
DEFAULT_POSTER_SITES = []


def _download_image(url, save_path):
    """下载图片到本地。返回 True/False。"""
    try:
        r = requests.get(url, timeout=30, headers={'User-Agent': 'Mozilla/5.0'})
        if r.status_code == 200:
            os.makedirs(os.path.dirname(save_path), exist_ok=True)
            with open(save_path, 'wb') as f:
                f.write(r.content)
            return True
    except Exception as e:
        logger.error(f'下载图片失败 {url}: {e}')
    return False
