"""文件下载路由：单文件下载（send_file + 可选节拍限速）、文件预览、离线下载任务管理。

FR-8 合规：routes 层禁 subprocess/sqlite3/open('w')；文本预览的 open('r') 为只读，
下载字节由 send_file 负责。
"""
import os
import time
import logging

from flask import request, session, jsonify, send_file, current_app

from backend.api.file.routes.ops import file_bp, fm
from backend.api.file.services.path_service import find_actual_file

logger = logging.getLogger('file_api')

# 文件预览支持的后缀集合
IMAGE_EXTS = {'.jpg', '.jpeg', '.png', '.gif', '.webp', '.bmp', '.svg'}
TEXT_EXTS = {'.txt', '.md', '.json', '.xml', '.csv', '.log', '.sh', '.bat', '.py', '.js', '.html', '.css'}
MEDIA_EXTS = {'.mp4', '.mkv', '.avi', '.mov', '.flv', '.wmv', '.webm',
              '.mp3', '.wav', '.flac', '.aac', '.ogg', '.wma', '.m4a'}
MAX_TEXT_SIZE = 1 * 1024 * 1024  # 1MB


def _get_download_speed_limit_kb():
    """获取下载限速值（KB/s），0=不限"""
    try:
        cfg = current_app.config.get('CONFIG_MANAGER')
        if cfg:
            return int(cfg.get_server_config().get('download_speed_limit_kb', 0))
    except Exception:
        pass
    return 0


_PACE_CHUNK = 256 * 1024


def _paced_stream(stream, limit_kb):
    """按 limit_kb（KB/s）节流字节流。

    补眠基准是「累计字节数应耗时的绝对时刻」而非每轮固定时长：Windows 计时
    粒度（~15ms）造成的偏差会被后续轮次追平，不会像固定 sleep 那样累积成倍误差。
    """
    rate = limit_kb * 1024.0
    start = time.monotonic()
    sent = 0
    buf = bytearray()
    try:
        for chunk in stream:
            buf += chunk
            while len(buf) >= _PACE_CHUNK:
                yield bytes(buf[:_PACE_CHUNK])
                del buf[:_PACE_CHUNK]
                sent += _PACE_CHUNK
                ahead = sent / rate - (time.monotonic() - start)
                if ahead > 0.002:
                    time.sleep(ahead)
        if buf:
            yield bytes(buf)
    finally:
        close = getattr(stream, 'close', None)
        if close:
            close()


@file_bp.route('/download')
def download():
    logger.info(f"📥 下载请求: username={session.get('username')}, path={request.args.get('path')}")

    if 'username' not in session:
        logger.warning(f"❌ 下载失败: 用户未登录")
        return jsonify({'error': '未登录'}), 401
    um = current_app.config['USER_MANAGER']
    user = um.get_user_info(session['username'])
    if not um.check_permission(session['username'], 'download'):
        logger.warning(f"❌ 下载失败: 用户无下载权限, username={session.get('username')}")
        return jsonify({'error': '无下载权限'}), 403
    path = request.args.get('path')
    if not path:
        logger.warning(f"❌ 下载失败: 缺少路径")
        return jsonify({'error': '缺少路径'}), 400

    real_path = find_actual_file(user, path)
    if not real_path:
        logger.warning(f"❌ 下载失败: 文件不存在, requested={path}")
        return jsonify({'error': '文件不存在', 'requested': path}), 404

    if not os.path.isfile(real_path):
        logger.warning(f"❌ 下载失败: 不是文件, path={real_path}")
        return jsonify({'error': '不是文件', 'path': real_path}), 400

    logger.info(f"📥 准备下载: 文件={real_path}, 大小={os.path.getsize(real_path)} bytes")

    filename = os.path.basename(real_path)
    # conditional=True：交给 send_file 生成正确的 Range/Content-Length/中文文件名头
    resp = send_file(real_path, as_attachment=True, download_name=filename, conditional=True)
    limit_kb = _get_download_speed_limit_kb()
    if limit_kb > 0:
        resp.response = _paced_stream(resp.response, limit_kb)
    return resp


# ========== 文件预览 ==========

@file_bp.route('/preview')
def preview_file():
    """文件预览"""
    if 'username' not in session:
        return jsonify({'error': '未登录'}), 401
    um = current_app.config['USER_MANAGER']
    user = um.get_user_info(session['username'])
    path = request.args.get('path')
    if not path:
        return jsonify({'error': '缺少路径'}), 400

    real_path = find_actual_file(user, path)
    if not real_path or not os.path.isfile(real_path):
        return jsonify({'error': '文件不存在'}), 404

    ext = os.path.splitext(real_path)[1].lower()

    # 图片：直接返回
    if ext in IMAGE_EXTS:
        return send_file(real_path)

    # 文本文件：读取内容返回 JSON
    if ext in TEXT_EXTS:
        try:
            file_size = os.path.getsize(real_path)
            if file_size > MAX_TEXT_SIZE:
                with open(real_path, 'r', encoding='utf-8', errors='replace') as f:
                    content = f.read(MAX_TEXT_SIZE)
                return jsonify({
                    'type': 'text',
                    'content': content,
                    'truncated': True,
                    'message': '文件超过 1MB，已截断显示'
                })
            with open(real_path, 'r', encoding='utf-8', errors='replace') as f:
                content = f.read()
            return jsonify({
                'type': 'text',
                'content': content,
                'truncated': False
            })
        except Exception as e:
            return jsonify({'error': f'读取失败: {str(e)}'}), 500

    # 视频/音频：返回下载链接
    if ext in MEDIA_EXTS:
        from urllib.parse import quote
        return jsonify({
            'type': 'media',
            'url': f'/api/file/download?path={quote(path)}'
        })

    # 其他类型
    return jsonify({
        'type': 'unknown',
        'message': '不支持预览'
    })


# ========== 离线下载管理 ==========

def _get_download_task_manager():
    from src.core.file.download_task_manager import get_download_task_manager
    return get_download_task_manager()


@file_bp.route('/download/add', methods=['POST'])
def add_download_task():
    """添加离线下载任务"""
    if 'username' not in session:
        return jsonify({'error': '未登录'}), 401

    data = request.get_json(silent=True) or {}
    url = data.get('url', '').strip()
    save_path = data.get('save_path', '').strip()
    filename = data.get('filename', '').strip() or None

    if not url:
        return jsonify({'error': '缺少下载链接'}), 400
    if not save_path:
        return jsonify({'error': '缺少保存路径'}), 400

    um = current_app.config['USER_MANAGER']
    user = um.get_user_info(session['username'])

    try:
        abs_path = fm.resolve_path(user, save_path)
        if not abs_path or not os.path.isdir(abs_path):
            return jsonify({'error': '无效的保存路径'}), 400

        if not um.check_path_allowed(session['username'], abs_path):
            return jsonify({'error': '无权访问此路径'}), 403

        dm = _get_download_task_manager()
        task_id = dm.add_task(session['username'], url, abs_path, filename)
        logger.info(f"[离线下载] 添加任务: user={session['username']}, url={url[:60]}, path={abs_path}")
        return jsonify({'success': True, 'task_id': task_id})
    except Exception as e:
        logger.error(f"[离线下载] 添加任务失败: {e}")
        return jsonify({'error': str(e)}), 500


@file_bp.route('/download/list')
def list_download_tasks():
    """获取离线下载任务列表"""
    if 'username' not in session:
        return jsonify({'error': '未登录'}), 401

    try:
        dm = _get_download_task_manager()
        tasks = dm.get_tasks(session['username'])
        return jsonify({'success': True, 'tasks': tasks})
    except Exception as e:
        logger.error(f"[离线下载] 获取列表失败: {e}")
        return jsonify({'error': str(e)}), 500


@file_bp.route('/download/cancel', methods=['POST'])
def cancel_download_task():
    """取消离线下载任务"""
    if 'username' not in session:
        return jsonify({'error': '未登录'}), 401

    data = request.get_json(silent=True) or {}
    task_id = data.get('task_id', '').strip()

    if not task_id:
        return jsonify({'error': '缺少任务ID'}), 400

    try:
        dm = _get_download_task_manager()
        success = dm.cancel_task(task_id)
        if success:
            logger.info(f"[离线下载] 取消任务: user={session['username']}, task_id={task_id}")
            return jsonify({'success': True})
        else:
            return jsonify({'error': '任务不存在或无法取消'}), 404
    except Exception as e:
        logger.error(f"[离线下载] 取消任务失败: {e}")
        return jsonify({'error': str(e)}), 500


@file_bp.route('/download/pause', methods=['POST'])
def pause_download_task():
    """暂停离线下载任务"""
    if 'username' not in session:
        return jsonify({'error': '未登录'}), 401

    data = request.get_json(silent=True) or {}
    task_id = data.get('task_id', '').strip()

    if not task_id:
        return jsonify({'error': '缺少任务ID'}), 400

    try:
        dm = _get_download_task_manager()
        success = dm.pause_task(task_id)
        if success:
            logger.info(f"[离线下载] 暂停任务: user={session['username']}, task_id={task_id}")
            return jsonify({'success': True})
        else:
            return jsonify({'error': '任务不存在或无法暂停'}), 404
    except Exception as e:
        logger.error(f"[离线下载] 暂停任务失败: {e}")
        return jsonify({'error': str(e)}), 500


@file_bp.route('/download/resume', methods=['POST'])
def resume_download_task():
    """恢复离线下载任务"""
    if 'username' not in session:
        return jsonify({'error': '未登录'}), 401

    data = request.get_json(silent=True) or {}
    task_id = data.get('task_id', '').strip()

    if not task_id:
        return jsonify({'error': '缺少任务ID'}), 400

    try:
        dm = _get_download_task_manager()
        success = dm.resume_task(task_id)
        if success:
            logger.info(f"[离线下载] 恢复任务: user={session['username']}, task_id={task_id}")
            return jsonify({'success': True})
        else:
            return jsonify({'error': '任务不存在或无法恢复'}), 404
    except Exception as e:
        logger.error(f"[离线下载] 恢复任务失败: {e}")
        return jsonify({'error': str(e)}), 500


@file_bp.route('/download/remove', methods=['DELETE'])
def remove_download_task():
    """删除离线下载任务记录"""
    if 'username' not in session:
        return jsonify({'error': '未登录'}), 401

    data = request.get_json(silent=True) or {}
    task_id = data.get('task_id', '').strip()

    if not task_id:
        return jsonify({'error': '缺少任务ID'}), 400

    try:
        dm = _get_download_task_manager()
        success = dm.remove_task(session['username'], task_id)
        if success:
            logger.info(f"[离线下载] 删除任务: user={session['username']}, task_id={task_id}")
            return jsonify({'success': True})
        else:
            return jsonify({'error': '任务不存在'}), 404
    except Exception as e:
        logger.error(f"[离线下载] 删除任务失败: {e}")
        return jsonify({'error': str(e)}), 500
