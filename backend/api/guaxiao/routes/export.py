"""导出路由：导出元数据到 video_Metadata + 导出资产到指定目录。

FR-8 合规：routes 层禁 subprocess/ffmpeg/ffprobe/sqlite3。
元数据 JSON 写入属于业务数据同步，保留在 routes 层。
"""
from src.base.paths import JOIN_USER_DATA_DIR, sanitize_metadata_base
import os
import glob
import time
import logging

from flask import request, session, jsonify

from src.control.security.decorators import require_login
from src.control.security.csrf import validate_csrf

from backend.api.guaxiao.routes.status import guaxiao_bp
from backend.api.guaxiao.services.config import _get_guaxiao_config
from backend.api.guaxiao.services.metadata import _write_json_file, _write_text_file

logger = logging.getLogger('guaxiao')


@guaxiao_bp.route('/api/guaxiao/export_metadata', methods=['POST'])
@validate_csrf
@require_login
def export_metadata():
    """可选备份：把当前用户 SQLite（唯一事实源）中的刮削数据导出到 video_Metadata。

    每个视频：join/user_data/{user}/video_Metadata/{safe_base}/{safe_base}_metadata.json
    列表文件：join/user_data/{user}/video_Metadata/video_list.json
    由用户显式触发；业务保存不再自动写这些备份文件。
    """
    from backend.core.core.guaxiao import store as gstore
    username = session.get('username', 'user')
    try:
        stats = gstore.export_user_backup(username)
    except Exception as e:
        logger.error(f'export_metadata 失败: {e}')
        return jsonify({'success': False, 'error': f'导出失败: {e}'})

    if stats['exported'] == 0:
        return jsonify({'success': False, 'error': '没有可导出的刮削数据'})
    return jsonify({
        'success': True,
        'exported': stats['exported'],
        'failed': stats['failed'],
        'message': f"已导出 {stats['exported']} 个视频元数据"
    })


@guaxiao_bp.route('/api/guaxiao/export_assets', methods=['POST'])
@validate_csrf
@require_login
def export_assets():
    """导出视频元数据资产到指定目录

    接收 JSON: { vid_ids: [], assets: ['dynamic','poster','metadata','strm'], output_dir: '...' }
    """
    import shutil
    import glob

    data = request.get_json() or {}
    vid_ids = data.get('vid_ids', []) or []
    assets = data.get('assets', []) or []
    output_dir = (data.get('output_dir', '') or '').strip()

    # 路径安全校验
    if not output_dir:
        return jsonify({'success': False, 'error': 'output_dir 不能为空'})
    if '..' in output_dir.replace('\\', '/').split('/'):
        return jsonify({'success': False, 'error': 'output_dir 包含非法路径段'})

    # 校验资产类型
    valid_assets = {'dynamic', 'poster', 'metadata', 'strm'}
    assets = [a for a in assets if a in valid_assets]
    if not assets:
        return jsonify({'success': False, 'error': '未指定有效的资产类型'})

    guaxiao = _get_guaxiao_config()
    videos = guaxiao.get('videos', {})

    # 确定导出目标：指定 vid_ids 时导出对应视频，否则导出全部已刮削视频
    if vid_ids:
        target_videos = [(vid_id, videos[vid_id]) for vid_id in vid_ids if vid_id in videos]
    else:
        target_videos = [(vid_id, info) for vid_id, info in videos.items() if info.get('scraped', False)]

    if not target_videos:
        return jsonify({'success': False, 'error': '没有可导出的视频'})

    username = session.get('username', 'user')
    metadata_root = os.path.join(JOIN_USER_DATA_DIR, username, 'video_Metadata')

    succeeded = 0
    failed = 0
    skipped = 0
    asset_counts = {'dynamic': 0, 'poster': 0, 'metadata': 0, 'strm': 0}

    for vid_id, info in target_videos:
        try:
            vid_basename = os.path.basename(vid_id)
            safe_base = sanitize_metadata_base(os.path.splitext(vid_basename)[0])

            src_metadata_dir = os.path.join(metadata_root, safe_base)
            dest_dir = os.path.join(output_dir, safe_base)
            os.makedirs(dest_dir, exist_ok=True)

            video_skipped = True

            for asset in assets:
                if asset == 'dynamic':
                    matches = glob.glob(os.path.join(src_metadata_dir, f'{glob.escape(safe_base)}_dynamic.*'))
                    if matches:
                        shutil.copy2(matches[0], os.path.join(dest_dir, os.path.basename(matches[0])))
                        asset_counts['dynamic'] += 1
                        video_skipped = False
                elif asset == 'poster':
                    matches = glob.glob(os.path.join(src_metadata_dir, f'{glob.escape(safe_base)}_poster.*'))
                    if matches:
                        shutil.copy2(matches[0], os.path.join(dest_dir, os.path.basename(matches[0])))
                        asset_counts['poster'] += 1
                        video_skipped = False

                elif asset == 'metadata':
                    export_data = dict(info)
                    export_data['exported_at'] = time.time()
                    _write_json_file(os.path.join(dest_dir, 'metadata.json'), export_data)
                    asset_counts['metadata'] += 1
                    video_skipped = False

                elif asset == 'strm':
                    from urllib.parse import quote
                    _write_text_file(os.path.join(dest_dir, f'{safe_base}.strm'),
                                     f'pycloud://play?url={quote(vid_id)}')
                    asset_counts['strm'] += 1
                    video_skipped = False

            if video_skipped:
                skipped += 1
            else:
                succeeded += 1

        except Exception as e:
            logger.error(f'export_assets: 导出失败 {vid_id}: {e}')
            failed += 1

    total = len(target_videos)
    logger.info(f'export_assets: 导出完成 total={total}, succeeded={succeeded}, '
                f'failed={failed}, skipped={skipped}, asset_counts={asset_counts}')
    return jsonify({
        'success': True,
        'total': total,
        'succeeded': succeeded,
        'failed': failed,
        'skipped': skipped,
        'asset_counts': asset_counts
    })
