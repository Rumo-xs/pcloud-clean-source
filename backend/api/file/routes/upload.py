"""文件上传路由：普通上传、分片上传（支持断点续传 / 并发分片）。

服务端不对上传做限速：请求体到达即已占用带宽，事后重写只会拖慢响应并多耗
一倍磁盘 I/O。限速只在下载侧（/download）有意义。

两条分片通道（前端默认走 /upload/chunk）：
  POST /upload/chunked  multipart/form-data，字段 chunk + 元数据（历史通道，保留兼容）
  POST /upload/chunk    裸 body（application/octet-stream），元数据走 query string
      实测 16MB 分片：multipart 180.9ms → 裸 body 91.8ms（省掉表单解析与一次中转落盘）

FR-8 合规：routes 层禁 subprocess/sqlite3/open('w')；分片落盘与合并下沉
services/file_service.py（write_chunk / finalize_upload）。
"""
import os
import logging

from flask import request, session, jsonify, current_app

from src.core.file.file_manager import FileManager
from backend.api.file.routes.ops import file_bp, fm
from backend.api.file.services.path_service import resolve_upload_dest
from backend.api.file.services.file_service import write_chunk, finalize_upload

logger = logging.getLogger('file_api')

LARGE_FILE_THRESHOLD = 100 * 1024 * 1024  # 100MB


def _record_large_file(final_path, dest_dir, safe_name, file_size, mime_type):
    """统一库存双写：大文件追踪（>100MB）。失败不影响上传结果。"""
    try:
        if not file_size or file_size <= LARGE_FILE_THRESHOLD:
            return
        from backend.core.base.storage import unified_inventory as ui
        import time

        rel_path = os.path.relpath(final_path, dest_dir)
        ext = os.path.splitext(safe_name)[1].lower().lstrip('.')
        ui.batch_upsert_unified(
            username=session['username'],
            domain='file',
            records=[{
                'rel_path': rel_path,
                'name': safe_name,
                'size': file_size,
                'mtime': os.path.getmtime(final_path),
                'format': ext,
                'type_specific_meta': {
                    'upload_time': int(time.time()),
                    'uploader': session['username'],
                    'mime_type': mime_type or '',
                },
            }]
        )
        logger.info(f"📦 大文件已记录到统一库存: {rel_path} ({file_size / 1024 / 1024:.1f} MB)")
    except Exception as e:
        logger.warning(f"⚠️ 统一库存双写失败: {e}")


def _finalize_response(final_path, temp_dir, file_id, total_chunks, dest_dir, safe_name, mime_type):
    """分片齐了就合并；未齐返回 waiting，让前端继续传其余分片。"""
    state, file_size, info = finalize_upload(final_path, temp_dir, file_id, total_chunks)
    if state == 'error':
        logger.error(f"❌ 上传合并时发生错误: {info}, file_id={file_id}")
        return jsonify({'error': f'合并失败: {info}'}), 500
    if state == 'waiting':
        return jsonify({'success': True, 'done': False, 'missing': info})
    if state == 'merged':
        _record_large_file(final_path, dest_dir, safe_name, file_size, mime_type)
        logger.info(f"✅ 上传完成: 用户={session.get('username')}, 文件={final_path}, 大小={file_size} bytes")
    return jsonify({'success': True, 'path': final_path, 'done': True, 'size': file_size})


@file_bp.route('/upload', methods=['POST'])
def upload():
    if 'username' not in session:
        return jsonify({'error': '未登录'}), 401
    um = current_app.config['USER_MANAGER']
    user = um.get_user_info(session['username'])
    if not um.check_permission(session['username'], 'upload'):
        return jsonify({'error': '无上传权限'}), 403
    file = request.files.get('file')
    subdir = request.form.get('dir', '')
    if not file:
        return jsonify({'error': '没有文件'}), 400
    try:
        # 使用限速写入
        safe_filename = FileManager._sanitize_filename(file.filename)
        path = fm.upload_file(user, subdir, file)

        # === 统一库存双写：大文件追踪（>100MB）===
        try:
            if os.path.exists(path):
                _record_large_file(
                    path, fm._get_upload_base(user), safe_filename,
                    os.path.getsize(path), file.content_type,
                )
        except Exception as e:
            logger.warning(f"⚠️ 统一库存双写失败: {e}")

        # 上传完成
        return jsonify({'success': True, 'path': path})
    except Exception as e:
        return jsonify({'error': str(e)}), 500


@file_bp.route('/upload/chunked', methods=['POST'])
def upload_chunked():
    """分片上传（断点续传）——multipart 通道，保留兼容旧前端缓存。"""
    logger.info(f"📤 分片上传请求: username={session.get('username')}, chunkIndex={request.form.get('chunkIndex')}, totalChunks={request.form.get('totalChunks')}, filename={request.form.get('filename')}")

    if 'username' not in session:
        logger.warning(f"❌ 分片上传失败: 用户未登录")
        return jsonify({'error': '未登录'}), 401
    um = current_app.config['USER_MANAGER']
    if not um.check_permission(session['username'], 'upload'):
        logger.warning(f"❌ 分片上传失败: 用户无上传权限, username={session.get('username')}")
        return jsonify({'error': '无上传权限'}), 403

    chunk = request.files.get('chunk')
    filename = request.form.get('filename', '')
    chunk_index = int(request.form.get('chunkIndex', 0))
    total_chunks = int(request.form.get('totalChunks', 1))
    subdir = request.form.get('dir', '')
    file_id = request.form.get('fileId', filename)

    if not chunk:
        logger.warning(f"❌ 分片上传失败: 没有分片数据, filename={filename}")
        return jsonify({'error': '没有分片数据'}), 400

    user = um.get_user_info(session['username'])

    # 解析 subdir（含路径遍历与越界校验），失败直接返回
    dest_dir, err = resolve_upload_dest(user, subdir)
    if err:
        logger.warning(f"❌ 分片上传失败: {err}, subdir={subdir}")
        code = 403 if err == '无上传权限目录' else 400
        return jsonify({'error': err}), code

    safe_name = FileManager._sanitize_filename(filename)
    temp_dir = os.path.join(dest_dir, '.upload_temp')
    os.makedirs(temp_dir, exist_ok=True)
    chunk_path = os.path.join(temp_dir, f'{file_id}_part_{chunk_index}')

    # 分片直接落盘：客户端已把字节发完，服务端不再做任何「事后限速」
    chunk.save(chunk_path)

    final_path = os.path.join(dest_dir, safe_name)
    return _finalize_response(final_path, temp_dir, file_id, total_chunks,
                              dest_dir, safe_name, request.content_type)


@file_bp.route('/upload/chunk', methods=['POST'])
def upload_chunk_raw():
    """分片上传（裸 body）——元数据走 query string，body 即分片字节。

    前端默认通道。相比 multipart 省掉表单解析与 SpooledTemporaryFile 中转，
    整条链路只落盘一次；配合前端多路并发（默认 4）可把吞吐提上去。
    """
    args = request.args
    if 'username' not in session:
        return jsonify({'error': '未登录'}), 401
    um = current_app.config['USER_MANAGER']
    if not um.check_permission(session['username'], 'upload'):
        return jsonify({'error': '无上传权限'}), 403

    filename = args.get('filename', '')
    try:
        chunk_index = int(args.get('chunkIndex', 0))
        total_chunks = int(args.get('totalChunks', 1))
    except (TypeError, ValueError):
        return jsonify({'error': '分片参数非法'}), 400
    subdir = args.get('dir', '')
    file_id = args.get('fileId', filename)

    if not filename or chunk_index < 0 or total_chunks < 1 or chunk_index >= total_chunks:
        return jsonify({'error': '分片参数非法'}), 400

    user = um.get_user_info(session['username'])
    dest_dir, err = resolve_upload_dest(user, subdir)
    if err:
        code = 403 if err == '无上传权限目录' else 400
        return jsonify({'error': err}), code

    safe_name = FileManager._sanitize_filename(filename)
    temp_dir = os.path.join(dest_dir, '.upload_temp')
    os.makedirs(temp_dir, exist_ok=True)
    chunk_path = os.path.join(temp_dir, f'{file_id}_part_{chunk_index}')

    try:
        written = write_chunk(request.stream, chunk_path)
    except Exception as e:
        logger.error(f"❌ 分片落盘失败: {e}, file_id={file_id}, part={chunk_index}", exc_info=True)
        return jsonify({'error': f'分片落盘失败: {e}'}), 500
    logger.debug(f"分片落盘: {filename} [{chunk_index}/{total_chunks}] {written} bytes")

    final_path = os.path.join(dest_dir, safe_name)
    resp = _finalize_response(final_path, temp_dir, file_id, total_chunks,
                              dest_dir, safe_name, request.content_type)
    return resp
