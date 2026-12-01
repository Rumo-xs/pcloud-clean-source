"""视频扫描服务：VideoInfoExtractor 单例 + 目录扫描 + 用户路径解析。

FR-8 合规：services 层 0 Flask 导入。
注意：_find_video_path / _get_all_videos_for_user 使用 current_app/session，
按约束#3 保留在 routes 层（routes/_helpers.py）。
"""
import os
import threading
import logging

from src.core.file.video_info_extractor import VideoInfoExtractor
from src.core.file.file_manager import FileManager
from src.core.file.tree_search import search_tree, strip_base_prefix

logger = logging.getLogger('guaxiao')

VIDEO_EXTS = tuple(ext.lower() for ext in [
    '.mp4', '.mkv', '.avi', '.mov', '.flv', '.wmv', '.webm',
    '.m4v', '.ts', '.mpeg', '.mpg', '.3gp', '.f4v', '.m2ts', '.mts',
])

_video_info_extractor = None
_extractor_lock = threading.Lock()


def _get_video_info_extractor():
    """获取全局 VideoInfoExtractor 单例（线程安全）。"""
    global _video_info_extractor
    with _extractor_lock:
        if _video_info_extractor is None:
            _video_info_extractor = VideoInfoExtractor()
        return _video_info_extractor


def _get_user_allowed_paths(user_info):
    """获取用户被授权的视频目录列表（薄封装，便于将来扩展）。"""
    return FileManager._get_allowed_paths(user_info)


def _scan_videos(abs_base, prefix):
    """递归扫描 abs_base 下的视频文件，返回相对路径与文件元信息列表。

    遍历统一委托 tree_search.search_tree（scandir DFS + 线程池分片）。

    :param abs_base: 绝对路径根目录
    :param prefix:   多目录场景下的 @<idx>/ 前缀；单目录传 ''
    """
    if not os.path.isdir(abs_base):
        return []
    items = search_tree([(abs_base, prefix)], '', exts=VIDEO_EXTS, dirs=False,
                        timeout=3600.0, max_results=10 ** 9)
    results = []
    for it in items:
        path = it['path']
        inner = strip_base_prefix(path)
        results.append({
            'id': path,
            'name': it['name'],
            'size': it.get('size', 0),
            'mtime': it.get('modified', 0),
            'full_path': os.path.join(abs_base, inner.replace('/', os.sep))
        })
    return results
