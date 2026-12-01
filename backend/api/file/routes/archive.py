"""压缩/解压路由：调用 archive_manager 完成归档任务。

FR-8 合规：routes 层禁 subprocess/sqlite3/open('w')；压缩/解压实际由
src/core/file/archive_manager.py（独立工作线程）执行，本层仅创建任务并查询状态。
"""
import os
import logging

from flask import request, session, jsonify, current_app

from backend.api.file.routes.ops import file_bp
from backend.api.file.services.path_service import find_actual_file

logger = logging.getLogger('file_api')


def _get_archive_manager():
    from src.core.file.archive_manager import ArchiveManager
    return ArchiveManager()


@file_bp.route('/archive/formats')
def archive_formats():
    if 'username' not in session:
        return jsonify({'error': '未登录'}), 401
    am = _get_archive_manager()
    return jsonify({
        'has_7z': am.has_7z(),
        'formats': am.get_supported_formats()
    })


@file_bp.route('/archive/extract', methods=['POST'])
def archive_extract():
    if 'username' not in session:
        return jsonify({'error': '未登录'}), 401
    um = current_app.config['USER_MANAGER']
    user = um.get_user_info(session['username'])
    if not um.check_permission(session['username'], 'upload'):
        return jsonify({'error': '无权限'}), 403

    try:
        data = request.get_json() or {}
        source = data.get('source', '')
        target = data.get('target', '')
        password = data.get('password', '')

        if not source:
            return jsonify({'error': '缺少源文件路径'}), 400

        src_real = find_actual_file(user, source)
        if not src_real or not os.path.exists(src_real):
            return jsonify({'error': '源文件不存在'}), 404

        if target:
            target_real = find_actual_file(user, target)
        else:
            target_real = os.path.dirname(src_real)

        if not target_real:
            return jsonify({'error': '目标路径无效'}), 400

        if not um.check_path_allowed(session['username'], target_real):
            return jsonify({'error': '目标路径无权限'}), 403

        os.makedirs(target_real, exist_ok=True)

        am = _get_archive_manager()
        task_id = am.create_task(
            'extract',
            source=src_real,
            target=target_real,
            password=password,
            options={'source_rel': source, 'target_rel': target}
        )

        return jsonify({'task_id': task_id, 'status': 'started'})
    except Exception as e:
        logger.error(f'解压失败: {e}')
        return jsonify({'error': str(e)}), 500


@file_bp.route('/archive/create', methods=['POST'])
def archive_create():
    if 'username' not in session:
        return jsonify({'error': '未登录'}), 401
    um = current_app.config['USER_MANAGER']
    user = um.get_user_info(session['username'])
    if not um.check_permission(session['username'], 'upload'):
        return jsonify({'error': '无权限'}), 403

    try:
        data = request.get_json() or {}
        sources = data.get('sources', [])
        target = data.get('target', '')
        password = data.get('password', '')
        format_type = data.get('format', 'zip')
        compression_level = int(data.get('compression_level', 5))
        encrypt_filenames = data.get('encrypt_filenames', False)

        if not sources:
            return jsonify({'error': '缺少源文件路径'}), 400
        if not target:
            return jsonify({'error': '缺少目标文件路径'}), 400

        real_sources = []
        for src in sources:
            real = find_actual_file(user, src)
            if real and os.path.exists(real):
                real_sources.append(real)

        if not real_sources:
            return jsonify({'error': '源文件都不存在'}), 404

        target_real = None
        target_dir_rel = os.path.dirname(target)
        if target_dir_rel:
            target_real_dir = find_actual_file(user, target_dir_rel)
            if target_real_dir:
                target_real = os.path.join(target_real_dir, os.path.basename(target))
        else:
            target_real = find_actual_file(user, target) if target else None

        if not target_real:
            return jsonify({'error': '目标路径无效'}), 400

        if not um.check_path_allowed(session['username'], os.path.dirname(target_real)):
            return jsonify({'error': '目标路径无权限'}), 403

        am = _get_archive_manager()
        task_id = am.create_task(
            'create',
            source=target_real,
            target=target_real,
            password=password,
            options={
                'sources': real_sources,
                'format': format_type,
                'compression_level': compression_level,
                'encrypt_filenames': encrypt_filenames,
                'sources_rel': sources,
                'target_rel': target
            }
        )

        return jsonify({'task_id': task_id, 'status': 'started'})
    except Exception as e:
        logger.error(f'压缩失败: {e}')
        return jsonify({'error': str(e)}), 500


@file_bp.route('/archive/tasks')
def archive_tasks():
    if 'username' not in session:
        return jsonify({'error': '未登录'}), 401
    am = _get_archive_manager()
    return jsonify(am.list_tasks())


@file_bp.route('/archive/task/<task_id>')
def archive_task_status(task_id):
    if 'username' not in session:
        return jsonify({'error': '未登录'}), 401
    am = _get_archive_manager()
    task = am.get_task(task_id)
    if not task:
        return jsonify({'error': '任务不存在'}), 404
    return jsonify(task.to_dict())


@file_bp.route('/archive/task/<task_id>/stop', methods=['POST'])
def archive_task_stop(task_id):
    if 'username' not in session:
        return jsonify({'error': '未登录'}), 401
    um = current_app.config['USER_MANAGER']
    if not um.check_permission(session['username'], 'upload'):
        return jsonify({'error': '无权限'}), 403
    am = _get_archive_manager()
    ok = am.stop_task(task_id)
    return jsonify({'success': ok})


@file_bp.route('/archive/task/<task_id>', methods=['DELETE'])
def archive_task_remove(task_id):
    if 'username' not in session:
        return jsonify({'error': '未登录'}), 401
    am = _get_archive_manager()
    ok = am.remove_task(task_id)
    return jsonify({'success': ok})


@file_bp.route('/archive/batch_extract', methods=['POST'])
def archive_batch_extract():
    if 'username' not in session:
        return jsonify({'error': '未登录'}), 401
    um = current_app.config['USER_MANAGER']
    user = um.get_user_info(session['username'])
    if not um.check_permission(session['username'], 'upload'):
        return jsonify({'error': '无权限'}), 403

    try:
        data = request.get_json() or {}
        sources = data.get('sources', [])
        target = data.get('target', '')
        password = data.get('password', '')
        same_dir = data.get('same_dir', True)

        if not sources:
            return jsonify({'error': '缺少源文件路径'}), 400

        am = _get_archive_manager()
        task_ids = []

        for src in sources:
            src_real = find_actual_file(user, src)
            if not src_real or not os.path.exists(src_real):
                continue

            if same_dir:
                target_real = os.path.dirname(src_real)
            elif target:
                target_real = find_actual_file(user, target)
                if not target_real:
                    continue
            else:
                target_real = os.path.dirname(src_real)

            if not um.check_path_allowed(session['username'], target_real):
                continue

            os.makedirs(target_real, exist_ok=True)

            task_id = am.create_task(
                'extract',
                source=src_real,
                target=target_real,
                password=password,
                options={'source_rel': src}
            )
            task_ids.append(task_id)

        return jsonify({'task_ids': task_ids, 'count': len(task_ids)})
    except Exception as e:
        logger.error(f'批量解压失败: {e}')
        return jsonify({'error': str(e)}), 500
