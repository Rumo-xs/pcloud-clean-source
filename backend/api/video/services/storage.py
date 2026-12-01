"""文件存储服务：JSON/文本写入（FR-8 routes 层禁 open('w') 下沉）。

FR-8 合规：services 层禁 from flask import request/jsonify/session。
本模块提供通用文件写入接口，供 routes 层调用。
"""
import os
import json


def write_json_file(path, data, ensure_ascii=False, indent=2):
    """写入 JSON 文件，自动创建父目录。失败返回 False。"""
    try:
        parent = os.path.dirname(path)
        if parent:
            os.makedirs(parent, exist_ok=True)
        with open(path, 'w', encoding='utf-8') as f:
            json.dump(data, f, ensure_ascii=ensure_ascii, indent=indent)
        return True
    except Exception:
        return False


def write_text_file(path, content):
    """写入文本文件（UTF-8），自动创建父目录。失败返回 False。"""
    try:
        parent = os.path.dirname(path)
        if parent:
            os.makedirs(parent, exist_ok=True)
        with open(path, 'w', encoding='utf-8') as f:
            f.write(content)
        return True
    except Exception:
        return False


def save_series_meta(series_dir, series):
    """保存系列元数据到 series.json。"""
    os.makedirs(series_dir, exist_ok=True)
    return write_json_file(os.path.join(series_dir, 'series.json'), series)
