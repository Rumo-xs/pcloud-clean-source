"""文件操作路由：重命名/移动/删除/创建目录、批量操作、回收站。

定义唯一的 file_bp Blueprint 实例（其他子路由文件 `from .ops import file_bp`）。
fm（FileManager 单例）同样在此定义并供 list/upload/download 子路由复用。
文件预览（preview_file）位于 routes/download.py，与下载同属“向客户端输出文件内容”。

FR-8 合规：routes 层禁 subprocess/sqlite3/open('w')；本文件仅使用 os.remove /
os.rename / os.makedirs / shutil.* （均非 open('w')）。
"""
import os
import re
import shutil
import logging

from flask import Blueprint, request, session, jsonify, current_app

from src.core.file.file_manager import FileManager
from backend.api.file.services.path_service import resolve_and_check_path

logger = logging.getLogger('file_api')

# ===== 唯一 file_bp 实例（其他子路由文件 from .ops import file_bp）=====
file_bp = Blueprint('file', __name__)

# FileManager 单例（与原 file_api.py 一致：模块级共享，list/upload/download 复用）
fm = FileManager()


def _check_file_write(username):
    """文件页写操作权限：manage / modify / upload 任一即可。

    为什么把 upload 也算进来（2026-11-26 v2）：
      普通用户的默认权限集只有 upload（能往自己 allowed_paths 里写文件），
      而 `manage` / `modify` 在后台 UI 里从未暴露，任何普通账号都拿不到。
      结果就是「能上传、能在线看，却不能移动/重命名/删除自己刚传上去的文件」——
      文件页的所有写按钮对普通用户恒 403，功能等于不存在。

    安全性没有放松：每个写操作仍然逐个路径调 `UserManager.check_path_allowed`
    （按 allowed_paths 严格前缀校验），用户只能动自己根目录内的东西。

    ⚠️ 回收站的 恢复/永久删除/清空 仍只走 manage —— 那是可能涉及其他用户
    文件的全局操作，不要并进这里。
    """
    um = current_app.config['USER_MANAGER']
    if um.check_permission(username, 'manage'):
        return True
    if um.check_permission(username, 'modify'):
        return True
    return um.check_permission(username, 'upload')


def _get_trash_manager():
    return current_app.config.get('TRASH_MANAGER')


@file_bp.route('/mkdir', methods=['POST'])
def mkdir():
    """在当前目录下创建子目录（权限控制）"""
    if 'username' not in session:
        return jsonify({'error': '未登录'}), 401
    um = current_app.config['USER_MANAGER']
    if not _check_file_write(session['username']):
        return jsonify({'error': '无文件修改权限'}), 403
    user = um.get_user_info(session['username'])
    data = request.get_json(silent=True) or request.form
    parent_dir = data.get('dir', '')
    new_name = (data.get('name') or '').strip()
    if not new_name:
        return jsonify({'error': '目录名不能为空'}), 400
    # 路径安全校验
    safe_name = os.path.basename(new_name).replace('\\', '/').lstrip('/')
    if not safe_name or safe_name in ('.', '..'):
        return jsonify({'error': '无效的目录名'}), 400
    try:
        real_path = FileManager.resolve_path(user, parent_dir or '')
        if not real_path or not os.path.isdir(real_path):
            return jsonify({'error': '父目录不存在'}), 404
        # 二次确认：路径确实在允许的目录下
        if not um.check_path_allowed(session['username'], real_path):
            return jsonify({'error': '无权操作此目录'}), 403
        target = os.path.join(real_path, safe_name)
        if os.path.exists(target):
            return jsonify({'error': '目录已存在'}), 409
        os.makedirs(target, exist_ok=True)
        logger.info("[目录创建] 用户: %s | 路径: %s", session.get('username'), target)
        return jsonify({'success': True, 'name': safe_name})
    except Exception as e:
        return jsonify({'error': str(e)}), 500


@file_bp.route('/delete', methods=['POST'])
def delete_item():
    """删除文件或目录（权限控制）"""
    if 'username' not in session:
        return jsonify({'error': '未登录'}), 401
    um = current_app.config['USER_MANAGER']
    if not _check_file_write(session['username']):
        return jsonify({'error': '无文件修改权限'}), 403
    user = um.get_user_info(session['username'])
    data = request.get_json(silent=True) or request.form
    path = data.get('path', '')
    if not path:
        return jsonify({'error': '缺少路径参数'}), 400
    try:
        real_path = FileManager.resolve_path(user, path)
        if not real_path:
            return jsonify({'error': '路径不存在'}), 404
        # 二次确认：路径确实在允许的目录下
        if not um.check_path_allowed(session['username'], real_path):
            return jsonify({'error': '无权操作此路径'}), 403
        if not os.path.exists(real_path):
            return jsonify({'error': '路径不存在'}), 404
        # 执行删除
        if os.path.isdir(real_path):
            # 递归删除目录（用 shutil）
            shutil.rmtree(real_path, onerror=lambda f, p, ei: None)
            logger.info("[目录删除] 用户: %s | 路径: %s", session.get('username'), real_path)
        else:
            os.remove(real_path)
            logger.info("[文件删除] 用户: %s | 路径: %s", session.get('username'), real_path)
        return jsonify({'success': True})
    except Exception as e:
        return jsonify({'error': str(e)}), 500


# ========== 批量操作 ==========

@file_bp.route('/batch/delete', methods=['POST'])
def batch_delete():
    """批量删除文件/目录"""
    if 'username' not in session:
        return jsonify({'error': '未登录'}), 401
    um = current_app.config['USER_MANAGER']
    if not _check_file_write(session['username']):
        return jsonify({'error': '无文件修改权限'}), 403
    user = um.get_user_info(session['username'])
    data = request.get_json(silent=True) or {}
    paths = data.get('paths', [])
    if not paths:
        return jsonify({'error': '缺少路径参数'}), 400

    deleted = 0
    failed = 0
    errors = []
    for path in paths:
        try:
            real_path = resolve_and_check_path(user, session['username'], path, um)
            if not real_path:
                failed += 1
                errors.append({'path': path, 'error': '路径不存在或无权操作'})
                continue
            if os.path.isdir(real_path):
                shutil.rmtree(real_path, onerror=lambda f, p, ei: None)
            else:
                os.remove(real_path)
            deleted += 1
            logger.info("[批量删除] 用户: %s | 路径: %s", session.get('username'), real_path)
        except Exception as e:
            failed += 1
            errors.append({'path': path, 'error': str(e)})

    return jsonify({
        'success': True,
        'deleted': deleted,
        'failed': failed,
        'errors': errors
    })


@file_bp.route('/batch/move', methods=['POST'])
def batch_move():
    """批量移动文件/目录到指定目标目录"""
    if 'username' not in session:
        return jsonify({'error': '未登录'}), 401
    um = current_app.config['USER_MANAGER']
    if not _check_file_write(session['username']):
        return jsonify({'error': '无文件修改权限'}), 403
    user = um.get_user_info(session['username'])
    data = request.get_json(silent=True) or {}
    paths = data.get('paths', [])
    dest = data.get('dest', '')
    if not paths:
        return jsonify({'error': '缺少路径参数'}), 400
    if not dest:
        return jsonify({'error': '缺少目标路径'}), 400

    real_dest = FileManager.resolve_path(user, dest)
    if not real_dest or not os.path.isdir(real_dest):
        return jsonify({'error': '目标目录不存在'}), 404
    if not um.check_path_allowed(session['username'], real_dest):
        return jsonify({'error': '无权操作目标目录'}), 403

    moved = 0
    failed = 0
    errors = []
    # 老接口也带上元数据迁移：否则从别处调 /batch/move 会把刮削信息/进度留在旧路径上，
    # 表现为"文件动了但卡片没元数据"，且没有任何报错（静默失效）。
    from backend.api.file.services.relocate import relocate_metadata
    from backend.api.file.services.move_service import abs_to_rel, root_label_of
    udm = current_app.config.get('USER_DATA_MANAGER')
    new_root = root_label_of(user, real_dest)
    for path in paths:
        try:
            real_path = resolve_and_check_path(user, session['username'], path, um)
            if not real_path:
                failed += 1
                errors.append({'path': path, 'error': '路径不存在或无权操作'})
                continue
            is_dir = os.path.isdir(real_path)
            dest_path = os.path.join(real_dest, os.path.basename(real_path))
            if os.path.exists(dest_path):
                failed += 1
                errors.append({'path': path, 'error': '目标位置已存在同名项'})
                continue
            shutil.move(real_path, dest_path)
            new_rel = abs_to_rel(user, dest_path)
            if new_rel:
                relocate_metadata(session['username'], udm, path, new_rel,
                                  is_dir=is_dir, new_root=new_root)
            moved += 1
            logger.info("[批量移动] 用户: %s | 从: %s 到: %s", session.get('username'), real_path, dest_path)
        except Exception as e:
            failed += 1
            errors.append({'path': path, 'error': str(e)})

    return jsonify({
        'success': True,
        'moved': moved,
        'failed': failed,
        'errors': errors
    })


@file_bp.route('/batch/rename', methods=['POST'])
def batch_rename():
    """批量重命名：支持正则替换文件名
    请求体：{"paths": ["path1", ...], "pattern": "old", "replacement": "new"}
    """
    if 'username' not in session:
        return jsonify({'error': '未登录'}), 401
    um = current_app.config['USER_MANAGER']
    if not _check_file_write(session['username']):
        return jsonify({'error': '无文件修改权限'}), 403
    user = um.get_user_info(session['username'])
    data = request.get_json(silent=True) or {}
    paths = data.get('paths', [])
    pattern = data.get('pattern', '')
    replacement = data.get('replacement', '')
    if not paths:
        return jsonify({'error': '缺少路径参数'}), 400
    if not pattern:
        return jsonify({'error': '缺少匹配模式'}), 400

    try:
        regex = re.compile(pattern)
    except re.error as e:
        return jsonify({'error': f'无效的正则表达式: {e}'}), 400

    renamed = 0
    failed = 0
    for path in paths:
        try:
            real_path = resolve_and_check_path(user, session['username'], path, um)
            if not real_path:
                failed += 1
                continue
            parent = os.path.dirname(real_path)
            old_name = os.path.basename(real_path)
            new_name = regex.sub(replacement, old_name)
            if new_name == old_name:
                failed += 1
                continue
            new_name = FileManager._sanitize_filename(new_name)
            if not new_name or new_name in ('.', '..'):
                failed += 1
                continue
            dest_path = os.path.join(parent, new_name)
            if os.path.exists(dest_path):
                failed += 1
                continue
            os.rename(real_path, dest_path)
            renamed += 1
            logger.info("[批量重命名] 用户: %s | %s -> %s", session.get('username'), old_name, new_name)
        except Exception:
            failed += 1

    return jsonify({
        'success': True,
        'renamed': renamed,
        'failed': failed
    })


# ========== 回收站操作 ==========

def _find_trash_item(trash_mgr, trash_id):
    """按 trash_id 取条目（回收站是全局目录，普通用户必须先校验归属）。"""
    try:
        for it in trash_mgr.list_trash():
            if it.get('trash_id') == trash_id:
                return it
    except Exception:
        pass
    return None


@file_bp.route('/trash/list')
def list_trash():
    """列出回收站中的文件。

    回收站是**全局目录**（不按用户分区），所以非管理员只返回自己删的条目 ——
    否则任何登录用户都能看到别人删了什么、原路径在哪。
    """
    if 'username' not in session:
        return jsonify({'error': '未登录'}), 401
    trash_mgr = _get_trash_manager()
    if not trash_mgr:
        return jsonify({'error': '回收站未初始化'}), 500
    um = current_app.config['USER_MANAGER']
    items = trash_mgr.list_trash()
    is_admin = um.check_permission(session['username'], 'manage')
    if not is_admin:
        items = [i for i in items if (i.get('owner') or '') == session['username']]
    return jsonify({'success': True, 'items': items, 'count': len(items),
                    'managed': bool(is_admin)})


@file_bp.route('/trash/delete', methods=['POST'])
def move_to_trash():
    """将文件移入回收站"""
    if 'username' not in session:
        return jsonify({'error': '未登录'}), 401
    um = current_app.config['USER_MANAGER']
    if not _check_file_write(session['username']):
        return jsonify({'error': '无文件修改权限'}), 403
    user = um.get_user_info(session['username'])
    data = request.get_json(silent=True) or {}
    path = data.get('path', '')
    if not path:
        return jsonify({'error': '缺少路径参数'}), 400
    try:
        real_path = FileManager.resolve_path(user, path)
        if not real_path or not os.path.exists(real_path):
            return jsonify({'error': '文件不存在'}), 404
        if not um.check_path_allowed(session['username'], real_path):
            return jsonify({'error': '无权操作此路径'}), 403
        trash_mgr = _get_trash_manager()
        if not trash_mgr:
            return jsonify({'error': '回收站未初始化'}), 500
        success, result = trash_mgr.move_to_trash(
            real_path, original_path=path, original_real_path=real_path,
            owner=session.get('username'))
        if success:
            logger.info("[移入回收站] 用户: %s | 路径: %s", session.get('username'), real_path)
            return jsonify({'success': True, 'trash_id': result})
        else:
            return jsonify({'error': result}), 500
    except Exception as e:
        return jsonify({'error': str(e)}), 500


@file_bp.route('/trash/restore', methods=['POST'])
def restore_from_trash():
    """从回收站恢复文件。

    管理员可恢复任意条目；普通用户只能恢复**自己删的**（删完能自己撤销，
    否则放开删除权限就等于「误删只能找管理员」）。
    """
    if 'username' not in session:
        return jsonify({'error': '未登录'}), 401
    um = current_app.config['USER_MANAGER']
    data = request.get_json(silent=True) or {}
    trash_id = data.get('trash_id', '')
    if not trash_id:
        return jsonify({'error': '缺少回收站ID'}), 400
    trash_mgr = _get_trash_manager()
    if not trash_mgr:
        return jsonify({'error': '回收站未初始化'}), 500
    if not um.check_permission(session['username'], 'manage'):
        item = _find_trash_item(trash_mgr, trash_id)
        if not item:
            return jsonify({'error': '回收站记录不存在'}), 404
        if (item.get('owner') or '') != session['username']:
            return jsonify({'error': '无权操作该回收站条目'}), 403
    user = um.get_user_info(session['username'])
    success, result = trash_mgr.restore(
        trash_id,
        resolve_path=lambda p: FileManager.resolve_path(user, p),
        fallback_dir=FileManager.resolve_path(user, ''))
    if success:
        logger.info("[恢复文件] 用户: %s | 回收站ID: %s | 恢复路径: %s", session.get('username'), trash_id, result)
        return jsonify({'success': True, 'restore_path': result})
    else:
        return jsonify({'error': result}), 404


@file_bp.route('/trash/permanent_delete', methods=['POST'])
def permanent_delete():
    """永久删除回收站中的文件（管理员任意；普通用户仅限自己删的）。"""
    if 'username' not in session:
        return jsonify({'error': '未登录'}), 401
    um = current_app.config['USER_MANAGER']
    data = request.get_json(silent=True) or {}
    trash_id = data.get('trash_id', '')
    if not trash_id:
        return jsonify({'error': '缺少回收站ID'}), 400
    trash_mgr = _get_trash_manager()
    if not trash_mgr:
        return jsonify({'error': '回收站未初始化'}), 500
    if not um.check_permission(session['username'], 'manage'):
        item = _find_trash_item(trash_mgr, trash_id)
        if not item:
            return jsonify({'error': '回收站记录不存在'}), 404
        if (item.get('owner') or '') != session['username']:
            return jsonify({'error': '无权操作该回收站条目'}), 403
    success = trash_mgr.delete_permanently(trash_id)
    if success:
        logger.info("[永久删除] 用户: %s | 回收站ID: %s", session.get('username'), trash_id)
        return jsonify({'success': True})
    else:
        return jsonify({'error': '回收站记录不存在'}), 404


@file_bp.route('/trash/clear', methods=['POST'])
def clear_trash():
    """清空回收站"""
    if 'username' not in session:
        return jsonify({'error': '未登录'}), 401
    um = current_app.config['USER_MANAGER']
    if not um.check_permission(session['username'], 'manage'):
        return jsonify({'error': '无文件管理权限'}), 403
    trash_mgr = _get_trash_manager()
    if not trash_mgr:
        return jsonify({'error': '回收站未初始化'}), 500
    trash_mgr.clear_trash()
    logger.info("[清空回收站] 用户: %s", session.get('username'))
    return jsonify({'success': True})


@file_bp.route('/trash/size')
def get_trash_size():
    """获取回收站总大小"""
    if 'username' not in session:
        return jsonify({'error': '未登录'}), 401
    trash_mgr = _get_trash_manager()
    if not trash_mgr:
        return jsonify({'error': '回收站未初始化'}), 500
    size = trash_mgr.get_trash_size()
    return jsonify({'success': True, 'size': size})
