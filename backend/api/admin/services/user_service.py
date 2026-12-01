"""用户管理服务：路径解析与用户数据格式化工具。

FR-8 合规：services 层 0 Flask 导入。
"""


def parse_paths(paths_raw):
    """把 paths 字段统一解析为路径列表，兼容 list 与 ';' 分隔字符串。"""
    if isinstance(paths_raw, list):
        return [p.strip() for p in paths_raw if p and str(p).strip()]
    return [p.strip() for p in str(paths_raw).split(';') if p.strip()]


def build_user_list(users):
    """把 {username: user_dict} 展开为列表，每项注入 username 字段。"""
    return [{**v, 'username': k} for k, v in users.items()]


def build_user_detail(username, user):
    """构建单用户详情响应。"""
    return {'username': username, **user}
