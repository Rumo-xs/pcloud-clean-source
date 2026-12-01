"""元数据+表格工具服务：纯工具函数 + 文件写入工具。

FR-8 合规：services 层 0 Flask 导入。
注意：原文件中的 _get_video_info_safe / _build_video_data / _save_manual_video /
_collect_full_scraped_metadata / _apply_table_filters_from_args / _build_rows_from_body_or_cache
均使用 current_app/session/request，按约束#3 保留在 routes 层（routes/_helpers.py 与 routes/table.py）。
本文件提供：
1. 纯工具函数（_build_export_headers_and_keys）
2. 文件写入工具函数（供 routes 层调用以满足 FR-8：routes 层禁 open('w'/'a')）
"""
import os
import json
import logging

from src.base.paths import GUAXIAO_FILE

logger = logging.getLogger('guaxiao')


def _build_export_headers_and_keys():
    """返回表格导出用的中文表头与字段键列表。"""
    headers = ['序号', '视频名', '视频文件名', '格式', '码率', '大小', '分辨率', '时长', '帧率',
               '文件编码类型', '演员', '厂商', '媒体编号', '标签', '评分', '年份', '修改时间']
    keys_map = [
        'index', 'title', 'name', 'format', 'bitrate', 'size', 'resolution', 'duration', 'fps',
        'vcodec', 'actors', 'studio', 'code', 'tags', 'rating', 'year', 'file_mtime'
    ]
    return headers, keys_map


def _write_json_file(file_path, data, indent=2):
    """写入 JSON 文件（自动创建父目录）。返回 True/False。

    供 routes 层调用以满足 FR-8：routes 层禁 open('w'/'a')。

    当目标为 guaxiao.json 时，路由到 SQLite 索引存储（store.save_all），
    由 store 写入当前用户的 SQLite 库（唯一事实源，不再写回 json 镜像）。
    """
    if file_path == GUAXIAO_FILE:
        from backend.core.core.guaxiao.store import save_all
        return save_all(data)
    try:
        parent = os.path.dirname(file_path)
        if parent:
            os.makedirs(parent, exist_ok=True)
        with open(file_path, 'w', encoding='utf-8') as f:
            json.dump(data, f, ensure_ascii=False, indent=indent)
        return True
    except Exception as e:
        logger.error(f'写入 JSON 文件失败 {file_path}: {e}')
        return False


def _write_text_file(file_path, content):
    """写入文本文件（自动创建父目录）。返回 True/False。

    供 routes 层调用以满足 FR-8：routes 层禁 open('w'/'a')。
    """
    try:
        parent = os.path.dirname(file_path)
        if parent:
            os.makedirs(parent, exist_ok=True)
        with open(file_path, 'w', encoding='utf-8') as f:
            f.write(content)
        return True
    except Exception as e:
        logger.error(f'写入文本文件失败 {file_path}: {e}')
        return False


def _read_json_file(file_path):
    """读取 JSON 文件，失败返回 None。

    当目标为 guaxiao.json 时，路由到 SQLite 索引存储（store.load_all），
    由 store 统一读取（必要时从 guaxiao.json 自动迁移）。
    """
    if file_path == GUAXIAO_FILE:
        from backend.core.core.guaxiao.store import load_all
        return load_all()
    try:
        if not os.path.exists(file_path):
            return None
        with open(file_path, 'r', encoding='utf-8') as f:
            return json.load(f)
    except Exception as e:
        logger.error(f'读取 JSON 文件失败 {file_path}: {e}')
        return None
