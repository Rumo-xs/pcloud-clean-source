"""文件列表与搜索路由：目录浏览、路径列表、关键词搜索。

FR-8 合规：routes 层禁 subprocess/sqlite3/open('w')；
搜索的 os.walk 与缓存逻辑已下沉 services/file_service.py。
"""
import os

from flask import request, session, jsonify, current_app

from src.core.file.file_manager import FileManager
from backend.api.file.routes.ops import file_bp, fm
from backend.api.file.services.path_service import get_user_allowed_paths, find_actual_file
from backend.api.file.services.file_service import search_files_parallel


@file_bp.route('/paths')
def list_paths():
    """返回用户可用的允许目录列表（用于文件夹选择器切换根目录）"""
    if 'username' not in session:
        return jsonify({'error': '未登录'}), 401
    um = current_app.config['USER_MANAGER']
    user = um.get_user_info(session['username'])
    paths = get_user_allowed_paths(user)
    result = []
    for p in paths:
        display = os.path.basename(p) if p.strip(os.sep) else p
        result.append({
            'path': p,
            'display': display or p,
            'exists': os.path.exists(p)
        })
    return jsonify(result)


@file_bp.route('/list')
def list_files():
    if 'username' not in session:
        return jsonify({'error': '未登录'}), 401
    um = current_app.config['USER_MANAGER']
    user = um.get_user_info(session['username'])
    dir = request.args.get('dir', '')
    files = fm.list_files(user, dir)
    return jsonify(files)


@file_bp.route('/search')
def search_files():
    """搜索文件：GET /api/file/search?q=xxx&dir=subdir&sort=name&order=asc
    在指定目录（或根目录）下递归搜索匹配的文件/目录
    最多返回 100 条结果，超时 5 秒自动停止
    """
    if 'username' not in session:
        return jsonify({'error': '未登录'}), 401
    um = current_app.config['USER_MANAGER']
    user = um.get_user_info(session['username'])
    keyword = request.args.get('q', '').strip()
    search_path = request.args.get('dir', '').strip()

    if not search_path and not keyword:
        return fm.list_files(user, '')

    if not keyword:
        return fm.list_files(user, search_path)

    allowed = get_user_allowed_paths(user)

    # 确定搜索的起始目录
    search_bases = []
    if search_path:
        resolved = FileManager.resolve_path(user, search_path)
        if resolved and os.path.isdir(resolved):
            search_bases.append((resolved, search_path))
    else:
        for base in allowed:
            abs_base = os.path.abspath(base)
            if os.path.isdir(abs_base):
                search_bases.append((abs_base, ''))

    results = search_files_parallel(search_bases, keyword, timeout=5.0, max_results=100)
    return jsonify(results[:100])
