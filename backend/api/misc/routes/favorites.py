from flask import Blueprint, request, jsonify, session, current_app
from functools import wraps

favorites_bp = Blueprint('favorites', __name__, url_prefix='/api/favorites')


def require_login(f):
    @wraps(f)
    def decorated(*args, **kwargs):
        if 'username' not in session:
            return jsonify({'error': '未登录'}), 401
        return f(*args, **kwargs)
    return decorated


def _get_udm():
    return current_app.config.get('USER_DATA_MANAGER')


@favorites_bp.route('/add', methods=['POST'])
@require_login
def add_favorite():
    data = request.get_json(silent=True) or {}
    item_type = data.get('type')
    path = data.get('path')
    title = data.get('title', '')
    thumbnail = data.get('thumbnail', '')

    if not item_type or not path:
        return jsonify({'error': '缺少必要参数'}), 400

    valid_types = {'video', 'book', 'comic', 'music', 'file'}
    if item_type not in valid_types:
        return jsonify({'error': '无效的类型'}), 400

    udm = _get_udm()
    if not udm:
        return jsonify({'error': '服务未启用'}), 503

    username = session['username']
    udm.add_favorite(username, item_type, path, title, thumbnail)
    return jsonify({'success': True})


@favorites_bp.route('/remove', methods=['DELETE'])
@require_login
def remove_favorite():
    data = request.get_json(silent=True) or {}
    item_type = data.get('type')
    path = data.get('path')

    if not item_type or not path:
        return jsonify({'error': '缺少必要参数'}), 400

    udm = _get_udm()
    if not udm:
        return jsonify({'error': '服务未启用'}), 503

    username = session['username']
    udm.remove_favorite(username, item_type, path)
    return jsonify({'success': True})


@favorites_bp.route('', methods=['GET'])
@require_login
def get_favorites():
    item_type = request.args.get('type', '')

    udm = _get_udm()
    if not udm:
        return jsonify({'error': '服务未启用'}), 503

    username = session['username']
    favorites = udm.get_favorites(username)

    items = []
    if item_type:
        if item_type in favorites:
            for item in favorites[item_type]:
                items.append({
                    'type': item_type,
                    **item
                })
    else:
        for ft, ft_items in favorites.items():
            for item in ft_items:
                items.append({
                    'type': ft,
                    **item
                })

    items.sort(key=lambda x: x.get('added_at', 0), reverse=True)
    return jsonify({'success': True, 'items': items})


@favorites_bp.route('/check', methods=['GET'])
@require_login
def check_favorite():
    item_type = request.args.get('type')
    path = request.args.get('path')

    if not item_type or not path:
        return jsonify({'error': '缺少必要参数'}), 400

    udm = _get_udm()
    if not udm:
        return jsonify({'error': '服务未启用'}), 503

    username = session['username']
    is_favorite = udm.check_favorite(username, item_type, path)
    return jsonify({'success': True, 'is_favorite': is_favorite})


@favorites_bp.route('/check_batch', methods=['POST'])
@require_login
def check_batch_favorites():
    """批量检查收藏状态，避免逐个请求造成日志爆炸
    请求体: {"type": "video", "paths": ["path1", "path2", ...]}
    返回: {"success": true, "items": {"path1": true, "path2": false, ...}}
    """
    data = request.get_json(silent=True) or {}
    item_type = data.get('type')
    paths = data.get('paths')

    if not item_type or not isinstance(paths, list):
        return jsonify({'error': '缺少必要参数'}), 400

    udm = _get_udm()
    if not udm:
        return jsonify({'error': '服务未启用'}), 503

    username = session['username']
    # 一次性获取该类型的所有收藏路径集合，避免逐条查询
    favorites = udm.get_favorites(username)
    favorite_paths = set()
    for item in favorites.get(item_type, []):
        p = item.get('path')
        if p:
            favorite_paths.add(p)

    items = {p: (p in favorite_paths) for p in paths}
    return jsonify({'success': True, 'items': items})


@favorites_bp.route('/clear', methods=['POST'])
@require_login
def clear_favorites():
    udm = _get_udm()
    if not udm:
        return jsonify({'error': '服务未启用'}), 503

    username = session['username']
    udm.clear_favorites(username)
    return jsonify({'success': True})