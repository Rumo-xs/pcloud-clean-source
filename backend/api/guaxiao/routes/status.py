"""刮削状态管理路由：未刮削/已刮削/待手工 列表 + 完成手工 + 回退未刮削。

定义唯一的 guaxiao_bp Blueprint 实例（所有子路由文件 from .status import guaxiao_bp）。
FR-8 合规：routes 层禁 subprocess/ffmpeg/ffprobe/sqlite3/open('w'/'a')（文件写入已下沉 services）。
"""
from src.base.paths import JOIN_USER_DATA_DIR, metadata_base_candidates
import os
import time
import logging

from flask import Blueprint, request, session, jsonify

from src.control.security.decorators import require_login
from src.control.security.csrf import validate_csrf

from backend.api.guaxiao.services.config import (
    _get_guaxiao_config, _save_guaxiao_config,
    _build_scraped_id_set, _is_scraped,
)
from backend.api.guaxiao.routes._helpers import _get_all_videos_for_user

logger = logging.getLogger('guaxiao')

# ===== 唯一 guaxiao_bp 实例（其他子路由文件 from .status import guaxiao_bp）=====
guaxiao_bp = Blueprint('guaxiao', __name__)


@guaxiao_bp.route('/api/guaxiao/unscraped', methods=['GET'])
@require_login
def get_unscraped():
    all_videos = _get_all_videos_for_user()
    guaxiao = _get_guaxiao_config()
    scraped_id_set = _build_scraped_id_set(guaxiao)

    unscraped = []
    idx = 1
    for vid in sorted(all_videos, key=lambda x: x['name'].lower()):
        if not _is_scraped(vid['id'], scraped_id_set):
            unscraped.append({
                'index': idx,
                'id': vid['id'],
                'name': vid['name']
            })
            idx += 1

    return jsonify({
        'success': True,
        'videos': unscraped,
        'count': len(unscraped)
    })


@guaxiao_bp.route('/api/guaxiao/scraped', methods=['GET'])
@require_login
def get_scraped():
    guaxiao = _get_guaxiao_config()
    videos = guaxiao.get('videos', {})

    scraped = []
    idx = 1
    for vid_id in sorted(videos.keys()):
        info = videos[vid_id]
        if not info.get('manual', False):
            scraped.append({
                'index': idx,
                'id': vid_id,
                'name': info.get('name', ''),
                'title': info.get('title', '')
            })
            idx += 1

    return jsonify({
        'success': True,
        'videos': scraped,
        'count': len(scraped)
    })


@guaxiao_bp.route('/api/guaxiao/manual', methods=['GET'])
@require_login
def get_manual():
    guaxiao = _get_guaxiao_config()
    videos = guaxiao.get('videos', {})

    manual = []
    idx = 1
    for vid_id in sorted(videos.keys()):
        info = videos[vid_id]
        if info.get('manual', False):
            manual.append({
                'index': idx,
                'id': vid_id,
                'name': info.get('name', ''),
                'title': info.get('title', '')
            })
            idx += 1

    return jsonify({
        'success': True,
        'videos': manual,
        'count': len(manual)
    })


@guaxiao_bp.route('/api/guaxiao/complete_manual', methods=['POST'])
@validate_csrf
@require_login
def complete_manual():
    data = request.get_json() or {}
    vid_id = data.get('vid_id', '')
    if not vid_id:
        return jsonify({'success': False, 'error': '视频ID不能为空'})

    guaxiao = _get_guaxiao_config()
    videos = guaxiao.get('videos', {})

    if vid_id not in videos:
        return jsonify({'success': False, 'error': '视频不存在'})

    if not videos[vid_id].get('manual', False):
        return jsonify({'success': False, 'error': '该视频不是待手工处理状态'})

    videos[vid_id]['manual'] = False
    videos[vid_id]['updated_at'] = time.time()
    _save_guaxiao_config(guaxiao)

    return jsonify({'success': True, 'message': '已转换为已刮削视频'})


@guaxiao_bp.route('/api/guaxiao/restore_unscraped', methods=['POST'])
@validate_csrf
@require_login
def restore_unscraped():
    """将待手工处理视频回退为未刮削状态（删除其在 guaxiao.json 中的记录，
    可选地同时删除对应的 video_Metadata 目录）。

    入参: {vid_ids: ["..."], delete_metadata: true}
    仅 manual=True 的视频可被回退；非 manual 状态的视频会被跳过并返回原因。
    """
    data = request.get_json() or {}
    vid_ids = data.get('vid_ids', [])
    delete_metadata = bool(data.get('delete_metadata', True))

    if not vid_ids:
        return jsonify({'success': False, 'error': '未指定要回退的视频'})

    guaxiao = _get_guaxiao_config()
    videos = guaxiao.get('videos', {})
    username = session.get('username', 'user')
    metadata_root = os.path.join(JOIN_USER_DATA_DIR, username, 'video_Metadata')

    restored = []
    skipped = []
    for vid_id in vid_ids:
        if not vid_id or vid_id not in videos:
            skipped.append({'vid_id': vid_id, 'reason': '视频不存在'})
            continue
        info = videos[vid_id]
        if not info.get('manual', False):
            skipped.append({'vid_id': vid_id, 'reason': '该视频不是待手工处理状态'})
            continue

        # 删除 metadata 目录（候选形态全删：历史上未截断的全名目录也要清掉，
        # 否则回退后旧海报/动态图还会被候选探测读出来）
        if delete_metadata:
            try:
                vid_name = info.get('name') or vid_id
                video_base_name = os.path.splitext(vid_name)[0]
                import shutil
                for _cand in metadata_base_candidates(video_base_name):
                    meta_dir = os.path.join(metadata_root, _cand)
                    if os.path.isdir(meta_dir):
                        shutil.rmtree(meta_dir)
            except Exception as e:
                logger.warning(f'restore_unscraped: 删除元数据目录失败 {vid_name}: {e}')

        del videos[vid_id]
        restored.append(vid_id)

    # 重新排序
    sorted_videos = sorted(videos.items(), key=lambda x: int(x[1].get('index', 0) or 0))
    new_index = 1
    for _, info in sorted_videos:
        info['index'] = str(new_index)
        new_index += 1
    guaxiao['videos'] = {vid: info for vid, info in sorted_videos}
    if not _save_guaxiao_config(guaxiao):
        return jsonify({'success': False, 'error': '保存配置失败'})

    logger.info(f'restore_unscraped: 成功回退 {len(restored)} 个待手工处理视频')
    return jsonify({
        'success': True,
        'restored': restored,
        'restored_count': len(restored),
        'skipped': skipped,
        'skipped_count': len(skipped),
        'message': f'已回退 {len(restored)} 个视频为未刮削状态'
    })
