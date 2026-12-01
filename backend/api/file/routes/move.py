"""文件移动/复制路由：支持跨根目录（@<idx>/ 前缀），元数据随文件迁移。

历史背景：前端 `js/file/ops.js` 一直在调 `/api/file/move` 与 `/api/file/copy`，
但后端从未注册这两个路由（只有 `/batch/move`），所以「移动 / 复制」按钮与
跨面板拖拽实际返回 404 —— 用户看到的是"移动失败，请检查权限或网络"。
本文件补齐这两个入口，并把「元数据跟随」做进服务层。

与 `/batch/move` 的关系：老接口保留（兼容），新接口能力更强（异步 + 元数据）。
"""
import os

from flask import request, session, jsonify, current_app

from backend.api.file.routes.ops import file_bp, _check_file_write
from backend.api.file.services import move_service
from backend.core.core.file.file_manager import FileManager
from backend.core.base.storage import path_keys


def _payload():
    data = request.get_json(silent=True) or {}
    paths = data.get('paths')
    if not paths and data.get('source'):
        paths = [data.get('source')]
    if isinstance(paths, str):
        paths = [paths]
    dest = data.get('dest')
    if dest is None:
        dest = data.get('target', '')
    return list(paths or []), (dest or '')


def _dispatch(kind):
    if 'username' not in session:
        return jsonify({'error': '未登录'}), 401
    username = session['username']
    um = current_app.config['USER_MANAGER']
    if not _check_file_write(username):
        return jsonify({'error': '无文件修改权限'}), 403
    paths, dest = _payload()
    user = um.get_user_info(username)
    udm = current_app.config.get('USER_DATA_MANAGER')
    job_id, err = move_service.start_job(kind, username, user, um, udm, paths, dest)
    if err:
        code = 400
        if '无权' in err:
            code = 403
        elif '不存在' in err:
            code = 404
        elif '已存在' in err:
            code = 409
        return jsonify({'error': err}), code
    return jsonify({'success': True, 'job_id': job_id, 'total': len(paths)}), 202


@file_bp.route('/move', methods=['POST'])
def move_items():
    """移动文件/目录到目标目录（异步任务，元数据一并迁移）。"""
    return _dispatch('move')


@file_bp.route('/copy', methods=['POST'])
def copy_items():
    """复制文件/目录到目标目录（异步任务，元数据一并复制）。"""
    return _dispatch('copy')


@file_bp.route('/op/status')
def op_status():
    """查询移动/复制任务进度。"""
    if 'username' not in session:
        return jsonify({'error': '未登录'}), 401
    job_id = request.args.get('job', '')
    if not job_id:
        return jsonify({'error': '缺少任务号'}), 400
    job = move_service.get_job(job_id)
    if not job:
        return jsonify({'error': '任务不存在或已过期'}), 404
    if job.get('owner') and job['owner'] != session['username']:
        return jsonify({'error': '无权查看该任务'}), 403
    return jsonify(job)


@file_bp.route('/roots')
def list_roots():
    """返回用户配置的根目录列表（供前端面包屑显示真实名字，而不是 @0）。

    多根时前端看到的路径是 `@<idx>/...`，直接显示会把界面变成 `@0 › movies`。
    """
    if 'username' not in session:
        return jsonify({'error': '未登录'}), 401
    um = current_app.config['USER_MANAGER']
    user = um.get_user_info(session['username'])
    allowed = FileManager._get_allowed_paths(user)
    roots = []
    for i, base in enumerate(allowed):
        ab = os.path.abspath(base)
        roots.append({
            'index': i,
            'path': f'@{i}',
            'name': path_keys.root_label_from_abs(ab, f'根目录 {i + 1}'),
            'abs': ab,
            'exists': os.path.isdir(ab),
        })
    return jsonify({'roots': roots, 'multi': len(roots) > 1})
