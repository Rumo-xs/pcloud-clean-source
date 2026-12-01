from flask import Blueprint, request, jsonify, session, current_app

recent_bp = Blueprint('recent', __name__, url_prefix='/api/recent')


def require_login(f):
    from functools import wraps
    @wraps(f)
    def decorated(*args, **kwargs):
        if 'username' not in session:
            return jsonify({'error': '未登录'}), 401
        return f(*args, **kwargs)
    return decorated


def _get_udm():
    return current_app.config.get('USER_DATA_MANAGER')


@recent_bp.route('/record', methods=['POST'])
@require_login
def record_recent():
    data = request.get_json(silent=True) or {}
    item_type = data.get('type')
    path = data.get('path')
    title = data.get('title', '')
    thumbnail = data.get('thumbnail', '')
    position = data.get('position', 0)
    duration = data.get('duration', 0)

    if not item_type or not path:
        return jsonify({'error': '缺少必要参数'}), 400

    valid_types = {'video', 'book', 'comic', 'music', 'file'}
    if item_type not in valid_types:
        return jsonify({'error': '无效的类型'}), 400

    udm = _get_udm()
    if not udm:
        return jsonify({'error': '服务未启用'}), 503

    username = session['username']
    udm.record_recent(username, item_type, path, title, thumbnail, position, duration)
    return jsonify({'success': True})


@recent_bp.route('', methods=['GET'])
@require_login
def get_recent():
    item_type = request.args.get('type', '')
    limit = int(request.args.get('limit', 20))

    udm = _get_udm()
    if not udm:
        return jsonify({'error': '服务未启用'}), 503

    username = session['username']
    recent = udm.get_recent(username)

    items = []
    for item in recent:
        if item_type and item.get('type') != item_type:
            continue
        items.append(item)

    items.sort(key=lambda x: x.get('last_access_at', 0), reverse=True)
    items = items[:limit]

    return jsonify({'success': True, 'items': items})


@recent_bp.route('/remove', methods=['DELETE'])
@require_login
def remove_recent():
    data = request.get_json(silent=True) or {}
    item_type = data.get('type')
    path = data.get('path')

    if not item_type or not path:
        return jsonify({'error': '缺少必要参数'}), 400

    udm = _get_udm()
    if not udm:
        return jsonify({'error': '服务未启用'}), 503

    username = session['username']
    udm.remove_recent(username, item_type, path)
    return jsonify({'success': True})


@recent_bp.route('/clear', methods=['POST'])
@require_login
def clear_recent():
    udm = _get_udm()
    if not udm:
        return jsonify({'error': '服务未启用'}), 503

    username = session['username']
    udm.clear_recent(username)
    return jsonify({'success': True})