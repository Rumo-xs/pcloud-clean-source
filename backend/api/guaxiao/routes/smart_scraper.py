"""智能刮削 API 路由（纯 AI 解析）。

提供单视频智能刮削与媒体编号提取接口；批量智能刮削走 /api/guaxiao/batch_scrape 的
smart_scrape 开关（见 scrape.py），本文件不再提供独立批量路由。

路由挂在共享 guaxiao_bp 上（与域内其他子路由一致），由 discover_blueprints 统一注册。
"""
import logging

from flask import request, jsonify

from src.control.security.decorators import require_login
from src.control.security.csrf import validate_csrf

from backend.api.guaxiao.routes.status import guaxiao_bp

logger = logging.getLogger('smart_scraper_api')


@guaxiao_bp.route('/api/guaxiao/smart_scrape', methods=['POST'])
@validate_csrf
@require_login
def smart_scrape_single():
    """智能刮削单个视频：AI 解析文件名 → 写入待手工处理并落库。

    Request JSON:
        vid_id: 视频ID

    Response JSON:
        success: bool
        smart: true
        results: list[dict]
    """
    data = request.get_json(silent=True) or {}
    vid_id = (data.get('vid_id') or '').strip()
    if not vid_id:
        return jsonify({'success': False, 'error': '缺少 vid_id'}), 400

    from backend.api.guaxiao.routes.scrape import _smart_batch_scrape

    return _smart_batch_scrape(vid_id, limit=1)


@guaxiao_bp.route('/api/guaxiao/extract_code', methods=['POST'])
@require_login
def extract_code():
    """从文件名提取媒体编号（调试用）。

    Request JSON:
        filename: 文件名

    Response JSON:
        success: bool
        code: str (提取的媒体编号，未命中为 null)
    """
    data = request.get_json(silent=True) or {}
    filename = (data.get('filename') or '').strip()

    if not filename:
        return jsonify({'success': False, 'error': '缺少文件名'}), 400

    try:
        from backend.core.core.guaxiao.smart_scraper import extract_code_from_filename

        return jsonify({'success': True, 'code': extract_code_from_filename(filename)})

    except Exception as e:
        logger.error(f'媒体编号提取失败: {e}')
        return jsonify({'success': False, 'error': str(e)}), 500
