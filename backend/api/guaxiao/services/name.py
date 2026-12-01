"""名称工具服务：文件名清理 + 媒体编号提取 + 文件名映射表 + 短名生成。

FR-8 合规：services 层 0 Flask 导入。

注：文件名安全化（原 _sanitize_filename）已统一由 paths.sanitize_metadata_base 提供，
本模块不再重复包装。
所有函数为纯工具函数，无 Flask 依赖。
"""
from src.base.paths import FILENAME_MAPPING_FILE
import os
import re
import json
import hashlib
import logging

logger = logging.getLogger('guaxiao')

MAPPING_FILE = FILENAME_MAPPING_FILE


def _extract_code_from_filename(filename):
    """从文件名中提取搜索关键词。

    策略：直接使用文件名（去掉扩展名和常见后缀）作为搜索关键词，
    让搜索引擎自己匹配最相关的结果。

    清理规则：
      - 去掉扩展名
      - 去掉分辨率后缀（-1080p, _4k 等）
      - 去掉来源标识（carib, tokyo 等）
      - 去掉多余的分隔符
    """
    base = os.path.splitext(filename)[0]
    base = re.sub(r'[-_]?(\d{3,4}p|4k|8k|hd|sd)$', '', base, flags=re.IGNORECASE)
    base = re.sub(r'[-_]?carib(?:us)?$', '', base, flags=re.IGNORECASE)
    base = re.sub(r'[-_]?tokyo.*$', '', base, flags=re.IGNORECASE)
    base = base.strip(' -_')

    return base or filename


def _read_mapping():
    """读取文件名映射表
    {short_full_path: {original_name, original_dir, original_ext, created_at, created_by}}
    """
    try:
        os.makedirs(os.path.dirname(MAPPING_FILE), exist_ok=True)
        if not os.path.exists(MAPPING_FILE):
            return {}
        with open(MAPPING_FILE, 'r', encoding='utf-8') as f:
            data = json.load(f)
            return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _write_mapping(mapping):
    """写入文件名映射表。"""
    try:
        os.makedirs(os.path.dirname(MAPPING_FILE), exist_ok=True)
        with open(MAPPING_FILE, 'w', encoding='utf-8') as f:
            json.dump(mapping, f, ensure_ascii=False, indent=2)
        return True
    except Exception as e:
        logger.error(f'写入文件名映射表失败: {e}')
        return False


def _gen_short_name(original_name):
    """生成短文件名：前8字符 + MD5前6位 + 原扩展名。

    :param original_name: 带扩展名的文件名
    """
    if not original_name:
        return original_name
    base, ext = os.path.splitext(original_name)
    if len(base) <= 18:
        return original_name
    try:
        h = hashlib.md5(base.encode('utf-8')).hexdigest()[:6]
        # 取前8个有效字符（去掉末尾空白和标点）
        prefix = base[:8].rstrip(' ._-')
        if len(prefix) < 1:
            prefix = base[:8]
        short_base = f'{prefix}_{h}'
        return short_base + ext
    except Exception:
        return original_name
