"""播放队列 CRUD 路由：queue.json 存 series_data/{user}/{queue_id}/。

与系列共用同一用户目录，但队列用 queue.json、系列用 series.json，互不干扰。
读取队列时可同时返回系列作为可选播放队列。
FR-8 合规：JSON 写入已下沉 services/storage.write_json_file。
"""
import os
import json
import time
import uuid
import shutil

from flask import request, session, jsonify

from src.control.security.decorators import require_login, require_permission

from backend.api.video.routes.playback import video_bp
from backend.api.video.services.storage import write_json_file
from backend.api.video.routes.series import (
    _get_series_base_dir,
    _load_series,
    _list_series_ids,
)


# ===== 路径辅助 =====

def _get_queue_dir(queue_id, username=None):
    return os.path.join(_get_series_base_dir(username), queue_id)


def _get_queue_file(queue_id, username=None):
    return os.path.join(_get_queue_dir(queue_id, username), 'queue.json')


def _load_queue(queue_id, username=None):
    path = _get_queue_file(queue_id, username)
    if os.path.exists(path):
        try:
            with open(path, 'r', encoding='utf-8') as f:
                return json.load(f)
        except Exception:
            pass
    return None


def _save_queue(queue, username=None):
    try:
        queue_dir = _get_queue_dir(queue['id'], username)
        return write_json_file(os.path.join(queue_dir, 'queue.json'), queue)
    except Exception:
        return False


def _list_queue_ids(username=None):
    """列出所有队列ID：series_data 下含 queue.json 的文件夹。"""
    base = _get_series_base_dir(username)
    if not os.path.isdir(base):
        return []
    result = []
    try:
        for d in os.listdir(base):
            if os.path.isfile(os.path.join(base, d, 'queue.json')):
                result.append(d)
    except Exception:
        pass
    return result


# ===== 路由 =====

@video_bp.route('/queues', methods=['GET'])
@require_login
@require_permission('video')
def list_queues():
    """列出所有播放队列，可附加系列作为可选队列。

    查询参数:
        include_series=1 时同时返回系列列表（用于刷视频/小说分屏选队列）
    """
    username = session.get('username', 'user')

    queues = []
    for qid in _list_queue_ids(username):
        q = _load_queue(qid, username)
        if not q:
            continue
        queues.append({
            'id': q.get('id', qid),
            'name': q.get('name', ''),
            'video_count': len(q.get('videos', [])),
            'type': 'queue',
            'created_at': q.get('created_at', 0),
            'updated_at': q.get('updated_at', 0),
        })
    queues.sort(key=lambda x: x.get('updated_at', 0), reverse=True)

    result = {'success': True, 'queues': queues}

    # 附带系列作为可选队列
    if request.args.get('include_series') == '1':
        series_list = []
        for sid in _list_series_ids(username):
            s = _load_series(sid, username)
            if not s:
                continue
            series_list.append({
                'id': s.get('id', sid),
                'name': s.get('name', ''),
                'video_count': len(s.get('videos', [])),
                'type': 'series',
                'created_at': s.get('created_at', 0),
                'updated_at': s.get('updated_at', 0),
            })
        series_list.sort(key=lambda x: x.get('updated_at', 0), reverse=True)
        result['series'] = series_list

    return jsonify(result)


@video_bp.route('/queues/<queue_id>', methods=['GET'])
@require_login
@require_permission('video')
def get_queue_detail(queue_id):
    """获取队列详情（含完整视频列表）"""
    username = session.get('username', 'user')
    q = _load_queue(queue_id, username)
    if not q:
        return jsonify({'error': '队列不存在'}), 404
    return jsonify({
        'success': True,
        'id': q.get('id', queue_id),
        'name': q.get('name', ''),
        'videos': q.get('videos', []),
        'created_at': q.get('created_at', 0),
        'updated_at': q.get('updated_at', 0),
    })


@video_bp.route('/queues', methods=['POST'])
@require_login
@require_permission('video')
def create_queue():
    """创建播放队列"""
    data = request.get_json(silent=True) or {}
    username = session.get('username', 'user')
    name = (data.get('name') or '').strip()
    if not name:
        return jsonify({'error': '队列名称不能为空'}), 400

    videos = data.get('videos', [])
    if not isinstance(videos, list) or not videos:
        return jsonify({'error': '至少选择一个视频'}), 400

    qid = str(uuid.uuid4())[:8]
    now = int(time.time())
    queue = {
        'id': qid,
        'name': name[:100],
        'videos': [{'path': v.get('path', ''), 'name': v.get('name', '')} for v in videos if v.get('path')],
        'created_at': now,
        'updated_at': now,
    }
    if not queue['videos']:
        return jsonify({'error': '没有有效的视频路径'}), 400

    if _save_queue(queue, username):
        return jsonify({'success': True, 'id': qid, 'queue': queue})
    return jsonify({'error': '保存失败'}), 500


@video_bp.route('/queues/<queue_id>', methods=['DELETE'])
@require_login
@require_permission('video')
def delete_queue(queue_id):
    """删除队列及其文件夹"""
    username = session.get('username', 'user')
    q = _load_queue(queue_id, username)
    if not q:
        return jsonify({'error': '队列不存在'}), 404
    try:
        qdir = _get_queue_dir(queue_id, username)
        if os.path.isdir(qdir):
            # 仅删除 queue.json，保留目录下可能的 series.json
            qfile = os.path.join(qdir, 'queue.json')
            if os.path.isfile(qfile):
                os.remove(qfile)
            # 若目录已无 series.json 则清理空目录
            if not os.path.isfile(os.path.join(qdir, 'series.json')):
                shutil.rmtree(qdir)
        return jsonify({'success': True})
    except Exception:
        return jsonify({'error': '删除失败'}), 500


@video_bp.route('/queues/<queue_id>', methods=['PUT'])
@require_login
@require_permission('video')
def update_queue(queue_id):
    """更新队列（重命名或替换视频列表）"""
    data = request.get_json(silent=True) or {}
    username = session.get('username', 'user')
    q = _load_queue(queue_id, username)
    if not q:
        return jsonify({'error': '队列不存在'}), 404

    if 'name' in data:
        name = (data['name'] or '').strip()
        if not name:
            return jsonify({'error': '队列名称不能为空'}), 400
        q['name'] = name[:100]
    if 'videos' in data:
        q['videos'] = [{'path': v.get('path', ''), 'name': v.get('name', '')}
                       for v in data['videos'] if v.get('path')]
    q['updated_at'] = int(time.time())

    if _save_queue(q, username):
        return jsonify({'success': True, 'queue': q})
    return jsonify({'error': '保存失败'}), 500


@video_bp.route('/queues/<queue_id>/add', methods=['POST'])
@require_login
@require_permission('video')
def add_video_to_queue(queue_id):
    """向队列添加单个视频"""
    data = request.get_json(silent=True) or {}
    username = session.get('username', 'user')
    q = _load_queue(queue_id, username)
    if not q:
        return jsonify({'error': '队列不存在'}), 404

    video_path = data.get('path', '')
    video_name = data.get('name', '')
    if not video_path:
        return jsonify({'error': '缺少视频路径'}), 400

    videos = q.get('videos', [])
    for v in videos:
        if v.get('path') == video_path:
            return jsonify({'success': True, 'message': '已在队列中'})

    videos.append({'path': video_path, 'name': video_name})
    q['videos'] = videos
    q['updated_at'] = int(time.time())

    if _save_queue(q, username):
        return jsonify({'success': True, 'queue': q})
    return jsonify({'error': '保存失败'}), 500


@video_bp.route('/queues/<queue_id>/remove', methods=['DELETE'])
@require_login
@require_permission('video')
def remove_video_from_queue(queue_id):
    """从队列移除视频"""
    data = request.get_json(silent=True) or {}
    username = session.get('username', 'user')
    q = _load_queue(queue_id, username)
    if not q:
        return jsonify({'error': '队列不存在'}), 404

    video_path = data.get('path', '')
    if not video_path:
        return jsonify({'error': '缺少视频路径'}), 400

    videos = q.get('videos', [])
    original_len = len(videos)
    videos[:] = [v for v in videos if v.get('path') != video_path]
    if len(videos) == original_len:
        return jsonify({'error': '视频不在队列中'}), 404

    q['videos'] = videos
    q['updated_at'] = int(time.time())

    if _save_queue(q, username):
        return jsonify({'success': True, 'queue': q})
    return jsonify({'error': '保存失败'}), 500
