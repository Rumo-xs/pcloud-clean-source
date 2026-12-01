"""刮削配置服务：guaxiao 读写 + 已刮削 ID 集合。

数据保存以 SQLite 索引为准（backend.core.core.guaxiao.store）；
guaxiao.json 仅是旧版一次性迁移来源与可选显式导出快照，不再自动写回。

FR-8 合规：services 层 0 Flask 导入，不使用 current_app/request/session。
所有路径与配置通过参数或常量传入。
"""
from src.base.paths import GUAXIAO_FILE
import logging

from backend.core.core.guaxiao.store import load_all, save_all

logger = logging.getLogger('guaxiao')

GUAXIAO_CONFIG_FILE = GUAXIAO_FILE


def _get_guaxiao_config():
    """读取全量刮削数据（来自当前用户的 SQLite 库，必要时从 guaxiao.json 一次性迁移）。"""
    return load_all()


def _save_guaxiao_config(data):
    """写入全量刮削数据到当前用户的 SQLite 库（唯一事实源）。返回 True/False。"""
    return save_all(data)


def _strip_path_prefix(vid_id):
    """去掉视频ID的 @<idx>/ 前缀，返回纯相对路径。"""
    if vid_id and vid_id.startswith('@'):
        parts = vid_id.split('/', 1)
        if len(parts) == 2:
            return parts[1]
    return vid_id


def _build_scraped_id_set(guaxiao):
    """构建已刮削ID集合，同时包含原始ID和去前缀的ID，兼容单目录和多目录场景。"""
    raw_ids = guaxiao.get('videos', {}).keys()
    result = set()
    for vid_id in raw_ids:
        result.add(vid_id)
        clean = _strip_path_prefix(vid_id)
        if clean != vid_id:
            result.add(clean)
    return result


def _is_scraped(vid_id, scraped_id_set):
    """判断视频是否已刮削，兼容带@<idx>/前缀和不带前缀的ID。"""
    if vid_id in scraped_id_set:
        return True
    clean = _strip_path_prefix(vid_id)
    return clean in scraped_id_set
