"""文件路径解析与用户目录工具（无 Flask 依赖）。

FR-8 合规：services 层禁 from flask import *；本模块仅使用 os/logging/FileManager。
从 backend/compat/api_grop/file_api.py 迁移，行为保持一致。
"""
import os
import logging

from src.core.file.file_manager import FileManager

_logger = logging.getLogger('file_api')

from src.base.paths import HUANCHUN_USERS_DIR


def get_user_base_dir(username):
    """用户的回退基础目录（当 allowed_paths 缺失或不可创建时使用）。"""
    return os.path.join(HUANCHUN_USERS_DIR, username)


def get_user_allowed_paths(user_info):
    """规范化用户允许访问的目录列表；目录不存在时尝试创建，失败则回退到用户基础目录。"""
    username = user_info.get('username', '')
    allowed = user_info.get('allowed_paths', [])
    normalized = []
    for p in allowed:
        ap = os.path.abspath(p)
        if os.path.exists(ap):
            normalized.append(ap)
        else:
            try:
                os.makedirs(ap, exist_ok=True)
                _logger.info("已创建用户目录: %s (用户: %s)", ap, username)
                normalized.append(ap)
            except OSError as e:
                _logger.warning("无法创建目录 %s: %s，使用回退 (用户: %s)", ap, e, username)
                user_dir = get_user_base_dir(username)
                os.makedirs(user_dir, exist_ok=True)
                _logger.info("使用回退目录: %s", user_dir)
                normalized.append(user_dir)
    if not normalized:
        user_dir = get_user_base_dir(username)
        os.makedirs(user_dir, exist_ok=True)
        _logger.info("用户无配置路径，使用默认目录: %s", user_dir)
        normalized.append(user_dir)
    return normalized


def find_actual_file(user_info, rel_path):
    """使用统一的路径解析（支持 @<i>/ 前缀）。"""
    return FileManager.resolve_path(user_info, rel_path)


def resolve_and_check_path(user_info, username, path, user_manager):
    """解析路径并校验权限，返回绝对路径或 None。

    user_manager 由调用方从 current_app.config['USER_MANAGER'] 获取后传入，
    使本函数保持 Flask 无关。
    """
    real_path = FileManager.resolve_path(user_info, path)
    if not real_path or not os.path.exists(real_path):
        return None
    if not user_manager.check_path_allowed(username, real_path):
        return None
    return real_path


def resolve_upload_dest(user_info, subdir):
    """解析上传目标目录（支持 @<i>/ 前缀），返回 (dest_dir, error)。

    成功时 error 为 None；失败时 dest_dir 为 None。
    路径遍历与越界校验在此完成；目录不存在时自动创建。
    """
    allowed = FileManager._get_allowed_paths(user_info)
    if not allowed:
        return None, '无上传权限目录'

    selected_base = allowed[0]
    real_subdir = subdir or ''
    if subdir and subdir.startswith('@'):
        parts = subdir.split('/', 1)
        try:
            idx = int(parts[0][1:])
            if 0 <= idx < len(allowed):
                selected_base = allowed[idx]
            real_subdir = parts[1] if len(parts) > 1 else ''
        except ValueError:
            real_subdir = subdir

    # 使用 normpath 规范化路径并确保不会跳出 allowed 目录
    real_subdir = os.path.normpath(real_subdir).lstrip(os.sep).lstrip('/')
    # 防止路径遍历：确保规范化后不包含 ..
    if real_subdir.startswith('..') or '..' + os.sep in real_subdir or '/' + '..' in real_subdir:
        return None, '非法路径'

    dest_dir = os.path.join(selected_base, real_subdir) if real_subdir else selected_base
    # 最终验证：确保目标目录在允许的基础目录内
    dest_dir_abs = os.path.abspath(dest_dir)
    selected_base_abs = os.path.abspath(selected_base)
    if not dest_dir_abs.startswith(selected_base_abs + os.sep) and dest_dir_abs != selected_base_abs:
        return None, '路径越界'
    os.makedirs(dest_dir, exist_ok=True)
    return dest_dir, None
