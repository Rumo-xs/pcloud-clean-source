"""元数据增强 API 路由。

提供视频元数据的增量增强接口，保留原有标签并补充缺失字段。
路由挂在共享 guaxiao_bp 上（与域内其他子路由一致），由 discover_blueprints 统一注册。
"""
import logging

from flask import request, session, jsonify, current_app

from src.control.security.decorators import require_login
from src.control.security.csrf import validate_csrf

from backend.api.guaxiao.routes.status import guaxiao_bp

logger = logging.getLogger('meta_enhancer_api')


@guaxiao_bp.route('/api/guaxiao/enhance_video', methods=['POST'])
@validate_csrf
@require_login
def enhance_video():
    """增强单个视频的元数据（保留原有标签）。

    Request JSON:
        rel_path: str (视频相对路径)
        force: bool (是否强制重扫，默认 false)

    Response JSON:
        success: bool
        merged: dict (合并后的元数据)
        changes: dict (变更统计)
    """
    username = session['username']
    data = request.get_json(silent=True) or {}
    rel_path = (data.get('rel_path') or '').strip()
    force = bool(data.get('force', False))

    if not rel_path:
        return jsonify({'success': False, 'error': '缺少 rel_path'}), 400

    try:
        from backend.api.guaxiao.services.meta_enhancer import enhance_single_video

        config_mgr = current_app.config.get('CONFIG_MANAGER')
        result = enhance_single_video(username, rel_path, config_mgr, force)

        return jsonify(result), (200 if result.get('success') else 400)

    except Exception as e:
        logger.error(f'元数据增强失败: {e}', exc_info=True)
        return jsonify({'success': False, 'error': str(e)}), 500


@guaxiao_bp.route('/api/guaxiao/batch_enhance', methods=['POST'])
@validate_csrf
@require_login
def batch_enhance():
    """批量增强视频元数据。

    Request JSON:
        rel_paths: list[str] (视频相对路径列表)
        force: bool

    Response JSON:
        success: bool
        results: list[dict]
        summary: dict (汇总统计)
    """
    username = session['username']
    data = request.get_json(silent=True) or {}
    rel_paths = data.get('rel_paths') or []
    force = bool(data.get('force', False))

    if not rel_paths:
        return jsonify({'success': False, 'error': '缺少 rel_paths'}), 400

    try:
        from backend.api.guaxiao.services.meta_enhancer import batch_enhance_videos

        config_mgr = current_app.config.get('CONFIG_MANAGER')
        results = batch_enhance_videos(username, rel_paths, config_mgr, force)

        summary = {
            'total': len(results),
            'success': sum(1 for r in results if r.get('success')),
            'failed': sum(1 for r in results if not r.get('success')),
            'skipped': sum(1 for r in results if r.get('changes', {}).get('skipped')),
            'code_added': sum(1 for r in results if r.get('changes', {}).get('code_added')),
            'actors_added': sum(1 for r in results if r.get('changes', {}).get('actors_added')),
            'tags_added_total': sum(r.get('changes', {}).get('tags_added', 0) or 0 for r in results),
        }

        return jsonify({'success': True, 'results': results, 'summary': summary})

    except Exception as e:
        logger.error(f'批量元数据增强失败: {e}', exc_info=True)
        return jsonify({'success': False, 'error': str(e)}), 500


@guaxiao_bp.route('/api/guaxiao/check_missing_meta', methods=['GET'])
@require_login
def check_missing_meta():
    """检查视频缺失的元数据字段。

    Query:
        rel_path: str

    Response JSON:
        success: bool
        missing_fields: list[str]
        existing: dict
    """
    username = session['username']
    rel_path = (request.args.get('rel_path') or '').strip()

    if not rel_path:
        return jsonify({'success': False, 'error': '缺少 rel_path'}), 400

    try:
        from backend.api.guaxiao.services.meta_enhancer import check_missing_fields

        result = check_missing_fields(username, rel_path)
        return jsonify(result), (200 if result.get('success') else 404)

    except Exception as e:
        logger.error(f'检查缺失元数据失败: {e}')
        return jsonify({'success': False, 'error': str(e)}), 500
