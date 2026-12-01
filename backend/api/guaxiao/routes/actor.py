"""演员图片路由：搜索演员图片 + 获取本地演员图片。

FR-8 合规：routes 层禁 subprocess/ffmpeg/ffprobe/sqlite3/open('w'/'a')。
"""
from src.base.paths import find_metadata_asset, sanitize_metadata_base
import os
import logging
from urllib.parse import unquote

from flask import request, session, jsonify, send_from_directory

from src.control.security.decorators import require_login
from src.core.file.poster_searcher import FaacdSearcher, BingImageSearcher

from backend.api.guaxiao.routes.status import guaxiao_bp
from backend.api.guaxiao.services.config import _get_guaxiao_config
from backend.api.guaxiao.services.poster import DEFAULT_POSTER_SITES
from backend.api.guaxiao.routes._helpers import _find_video_path

logger = logging.getLogger('guaxiao')


@guaxiao_bp.route('/api/guaxiao/search_actor_images', methods=['GET'])
@require_login
def search_actor_images():
    actor_name = request.args.get('name', '').strip()
    if not actor_name:
        return jsonify({'success': False, 'error': '演员名不能为空'})

    logger.info(f'search_actor_images: name={actor_name!r}')

    guaxiao = _get_guaxiao_config()
    enabled_sites = guaxiao.get('poster_sites', DEFAULT_POSTER_SITES)

    all_images = []

    if 'faacd' in enabled_sites:
        try:
            faacd_searcher = FaacdSearcher()
            images = faacd_searcher.search_actor_images(actor_name)
            all_images.extend(images)
        except Exception as e:
            logger.error(f'faacd search failed: {e}')

    if 'bing_image' in enabled_sites:
        try:
            bing_searcher = BingImageSearcher()
            images = bing_searcher.search_actor_images(actor_name)
            all_images.extend(images)
        except Exception as e:
            logger.error(f'bing_image search failed: {e}')

    all_images = list(set(all_images))[:20]

    return jsonify({
        'success': True,
        'images': all_images,
        'count': len(all_images)
    })


@guaxiao_bp.route('/api/guaxiao/actor_image/<path:vid_id>/<actor_name>', methods=['GET'])
@require_login
def get_actor_image(vid_id, actor_name):
    vid_id = unquote(vid_id)
    actor_name = unquote(actor_name)

    video_path = _find_video_path(vid_id)
    if not video_path or not os.path.isfile(video_path):
        return jsonify({'success': False, 'error': '视频不存在'}), 404

    video_filename = os.path.basename(video_path)
    video_base_name = os.path.splitext(video_filename)[0]
    username = session.get('username', 'user')

    # 候选目录探测（兼容历史上未截断的全名目录）
    actor_image_path = find_metadata_asset(
        username, video_base_name,
        f'_Starring_{sanitize_metadata_base(actor_name)}.')

    if actor_image_path:
        resp = send_from_directory(
            os.path.dirname(actor_image_path),
            os.path.basename(actor_image_path),
            mimetype='image/jpeg'
        )
        resp.headers['Cache-Control'] = 'public, max-age=86400'
        return resp

    return jsonify({'success': False, 'error': '演员图片未找到'}), 404
