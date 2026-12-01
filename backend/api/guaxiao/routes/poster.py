"""海报生成路由：生成海报 + 联网搜索海报 + 从URL下载海报。

FR-8 合规：routes 层禁 subprocess/ffmpeg/ffprobe/sqlite3/open('w'/'a')。
"""
from src.base.paths import JOIN_USER_DATA_DIR, sanitize_metadata_base
import os
import shutil
import logging
from urllib.parse import quote

from flask import request, session, jsonify

from src.control.security.decorators import require_login
from src.control.security.csrf import validate_csrf
from src.core.file.poster_searcher import PosterSearcher

from backend.api.guaxiao.routes.status import guaxiao_bp
from backend.api.guaxiao.services.config import _get_guaxiao_config
from backend.api.guaxiao.services.scanner import _get_video_info_extractor
from backend.api.guaxiao.services.poster import DEFAULT_POSTER_SITES
from backend.api.guaxiao.routes._helpers import _find_video_path

logger = logging.getLogger('guaxiao')


@guaxiao_bp.route('/api/guaxiao/generate_poster/<path:vid_id>', methods=['POST'])
@validate_csrf
@require_login
def generate_poster(vid_id):
    vid_id = __import__('urllib.parse', fromlist=['unquote']).unquote(vid_id)
    logger.info('generate_poster: vid_id=%s', vid_id)
    video_path = _find_video_path(vid_id)
    logger.info('generate_poster: video_path=%s', video_path)
    if not video_path or not os.path.isfile(video_path):
        return jsonify({'success': False, 'error': '视频不存在'})

    data = request.get_json() or {}
    frame_time = data.get('frame_time', '00:00:01').strip()

    extractor = _get_video_info_extractor()
    logger.info('generate_poster: ffmpeg=%s, available=%s, frame_time=%s',
                extractor.ffmpeg, extractor.ffmpeg_available, frame_time)
    poster_path = extractor.generate_poster(video_path, frame_time=frame_time)
    logger.info('generate_poster: poster_path=%s', poster_path)

    if poster_path:
        # 同时复制到 video_Metadata 目录
        try:
            video_filename = os.path.basename(video_path)
            video_base_name = os.path.splitext(video_filename)[0]
            username = session.get('username', 'user')
            metadata_dir = os.path.join(JOIN_USER_DATA_DIR, username, 'video_Metadata',
                                        sanitize_metadata_base(video_base_name))
            os.makedirs(metadata_dir, exist_ok=True)
            metadata_poster_path = os.path.join(metadata_dir,
                                                f'{sanitize_metadata_base(video_base_name)}_poster.jpg')
            shutil.copy2(poster_path, metadata_poster_path)
            logger.info('generate_poster: copied to metadata_dir=%s', metadata_poster_path)
        except Exception as e:
            logger.error('generate_poster: failed to copy to metadata_dir: %s', e)

        poster_url = f'/api/guaxiao/poster/{quote(vid_id)}'
        return jsonify({'success': True, 'poster_url': poster_url})

    return jsonify({'success': False, 'error': '海报生成失败，请检查ffmpeg是否可用'})


@guaxiao_bp.route('/api/guaxiao/search_poster', methods=['POST'])
@validate_csrf
@require_login
def search_poster():
    """联网搜索海报"""
    data = request.get_json() or {}
    keyword = data.get('keyword', '').strip()
    if not keyword:
        return jsonify({'success': False, 'error': '关键词不能为空'})

    guaxiao = _get_guaxiao_config()
    enabled_sites = guaxiao.get('poster_sites', DEFAULT_POSTER_SITES)
    if not enabled_sites:
        return jsonify({'success': False, 'error': '未启用任何搜索网站'})

    logger.info(f'search_poster: keyword={keyword!r}, sites={enabled_sites}')
    try:
        searcher = PosterSearcher(
            enabled_sites=enabled_sites,
            custom_sites_config=guaxiao.get('custom_sites', [])
        )
        results = searcher.search(keyword)
        return jsonify({
            'success': True,
            'results': results,
            'count': len(results)
        })
    except Exception as e:
        logger.error(f'search_poster 出错: {e}')
        return jsonify({'success': False, 'error': f'搜索失败: {e}'})


@guaxiao_bp.route('/api/guaxiao/download_poster', methods=['POST'])
@validate_csrf
@require_login
def download_poster_from_url():
    """从指定URL下载海报到本地"""
    data = request.get_json() or {}
    vid_id = data.get('vid_id', '').strip()
    poster_url = data.get('poster_url', '').strip()
    if not vid_id or not poster_url:
        return jsonify({'success': False, 'error': '参数不完整'})

    video_path = _find_video_path(vid_id)
    if not video_path or not os.path.isfile(video_path):
        return jsonify({'success': False, 'error': '视频不存在'})

    extractor = _get_video_info_extractor()
    save_path = extractor._get_poster_path(video_path)

    guaxiao = _get_guaxiao_config()
    enabled_sites = guaxiao.get('poster_sites', DEFAULT_POSTER_SITES)
    searcher = PosterSearcher(
        enabled_sites=enabled_sites,
        custom_sites_config=guaxiao.get('custom_sites', [])
    )

    if searcher.download_poster(poster_url, save_path):
        poster_url_local = f'/api/guaxiao/poster/{quote(vid_id)}'
        return jsonify({'success': True, 'poster_url': poster_url_local})
    return jsonify({'success': False, 'error': '海报下载失败'})
