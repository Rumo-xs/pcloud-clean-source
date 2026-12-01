"""动态图工具服务：组名校验 + dynamics 数组维护 + URL/文件名解析。

FR-8 合规：services 层 0 Flask 导入。
注意：_generate_dynamic_preview / _cleanup_group_from_all_videos /
_repair_dynamic_field 使用 session/current_app，按约束#3 保留在 routes 层。
"""
import os
import re
import logging
from urllib.parse import quote

logger = logging.getLogger('guaxiao')

_GROUP_NAME_RE = re.compile(r'^[a-zA-Z0-9_]+$')


def _is_valid_group_name(group):
    """校验动态图组名：仅允许字母、数字、下划线，防止路径遍历。"""
    return bool(group) and isinstance(group, str) and _GROUP_NAME_RE.match(group) is not None


def _update_dynamics_array(record, group, url):
    """更新记录中的 dynamics 数组：存在同组则替换 url，否则追加。
    原地修改 record，不返回值。
    """
    if not isinstance(record, dict):
        return
    dynamics = record.get('dynamics')
    if not isinstance(dynamics, list):
        dynamics = []
        record['dynamics'] = dynamics
    for item in dynamics:
        if isinstance(item, dict) and item.get('group') == group:
            item['url'] = url
            return
    dynamics.append({'group': group, 'url': url})


def _remove_from_dynamics_array(record, group):
    """从记录的 dynamics 数组中移除指定组（原地修改）。"""
    if not isinstance(record, dict):
        return
    dynamics = record.get('dynamics')
    if not isinstance(dynamics, list):
        return
    record['dynamics'] = [d for d in dynamics
                          if not (isinstance(d, dict) and d.get('group') == group)]


def _parse_dynamic_group_from_filename(filename, safe_base):
    """从动态图文件名解析组名。返回组名字符串；无法解析返回 None。

    - {safe_base}_dynamic.{ext}            -> "1"
    - {safe_base}_dynamic_{group}.{ext}    -> group
    """
    name = os.path.basename(filename)
    stem, _ = os.path.splitext(name)
    prefix = f'{safe_base}_dynamic'
    if not stem.startswith(prefix):
        return None
    rest = stem[len(prefix):]
    if rest == '':
        return "1"
    if rest.startswith('_'):
        candidate = rest[1:]
        if _is_valid_group_name(candidate):
            return candidate
    return None


def _build_dynamic_url(vid_id, group):
    """根据组名生成对应的动态图访问 URL。"""
    if group == "1":
        return f'/api/guaxiao/dynamic/{quote(vid_id)}'
    return f'/api/guaxiao/dynamic/{quote(vid_id)}?group={group}'
