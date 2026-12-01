"""批量清洗路由：清洗规则预设 CRUD + 批量预览 / 应用 / 回滚。

定义 book_clean_bp（url_prefix='/api/book_clean'）。
FR-8 合规：本文件不碰 sqlite3、不写文件，全部下沉到 services。
"""
import logging

from flask import Blueprint, request, session, jsonify, current_app

from src.control.security.decorators import require_login
from src.control.security.csrf import validate_csrf

from backend.api.books.services import clean_preset_store as presets
from backend.api.books.services import batch_clean_service as batch
from backend.api.books.services import clean_repo

book_clean_bp = Blueprint('book_clean', __name__)
logger = logging.getLogger('book_meta')


def _current_user():
    username = session['username']
    um = current_app.config['USER_MANAGER']
    return username, um.get_user_info(username)


def _body():
    return request.get_json(silent=True) or {}


# ---------- 清洗规则预设 ----------

@book_clean_bp.route('/presets', methods=['GET'])
@require_login
def get_presets():
    username = session['username']
    return jsonify(presets.load_store(username))


@book_clean_bp.route('/presets', methods=['POST'])
@validate_csrf
@require_login
def create_preset():
    # 清洗规则是按用户隔离的私有配置（不写书籍记录、不影响他人），
    # 只需登录即可编辑，与扫描入库同级的权限模型。
    username = session['username']
    data = _body()
    preset, err = presets.create_preset(username, data.get('name'), data.get('rule'))
    if err:
        return jsonify({'error': err}), 400
    return jsonify({'success': True, 'preset': preset})


@book_clean_bp.route('/presets/<preset_id>', methods=['PUT'])
@validate_csrf
@require_login
def update_preset(preset_id):
    # 同上：规则是用户私有配置，仅需登录即可修改。
    username = session['username']
    data = _body()
    patch = data.get('rule') if isinstance(data.get('rule'), dict) else data
    preset, err = presets.update_preset(username, preset_id, patch)
    if err:
        return jsonify({'error': err}), 404
    return jsonify({'success': True, 'preset': preset})


@book_clean_bp.route('/presets/<preset_id>', methods=['DELETE'])
@validate_csrf
@require_login
def delete_preset(preset_id):
    # 同上：规则是用户私有配置，仅需登录即可删除。
    username = session['username']
    ok, err = presets.delete_preset(username, preset_id)
    if not ok:
        return jsonify({'error': err}), 400
    return jsonify({'success': True})


@book_clean_bp.route('/presets/<preset_id>/active', methods=['POST'])
@validate_csrf
@require_login
def activate_preset(preset_id):
    # 同上：设置默认规则是用户私有配置操作，仅需登录即可。
    username = session['username']
    ok, err = presets.set_active(username, preset_id)
    if not ok:
        return jsonify({'error': err}), 404
    return jsonify({'success': True, 'active_id': preset_id})


# ---------- 规则试算 ----------

@book_clean_bp.route('/trial', methods=['POST'])
@require_login
def trial_rule():
    """在规则页对示例文件名做即时试算，不落库。"""
    data = _body()
    rule = data.get('rule')
    if not isinstance(rule, dict):
        username = session['username']
        rule = presets.get_active_rule(username, data.get('preset_id', ''))
    rows = batch.preview_sample(rule, data.get('samples'))
    return jsonify({'items': rows})


# ---------- 批量预览 / 应用 ----------

@book_clean_bp.route('/preview', methods=['POST'])
@require_login
def preview_batch():
    username, user = _current_user()
    data = _body()
    rule = data.get('rule') if isinstance(data.get('rule'), dict) else \
        presets.get_active_rule(username, data.get('preset_id', ''))

    result = batch.build_preview(
        username, user,
        target_dir=data.get('dir', ''),
        rule=rule,
        include_protected=bool(data.get('include_protected')),
        limit=data.get('limit'),
        offset=data.get('offset') or 0,
        dir_tag=data.get('dir_tag') or '',
    )
    if result.get('error'):
        return jsonify({'error': result['error']}), 400
    return jsonify(result)


@book_clean_bp.route('/apply', methods=['POST'])
@validate_csrf
@require_login
def apply_batch():
    # 批量清洗写入的是用户自己解析得到的元数据（manual=1），默认跳过真刮削记录，
    # 与「扫描入库」同级信任模型，仅需登录即可。强制覆盖受保护项仍为显式确认操作。
    username = session['username']
    data = _body()
    items = data.get('items') or []
    if not isinstance(items, list) or not items:
        return jsonify({'error': '没有待写入的条目'}), 400

    stats = batch.apply_results(username, items, overwrite=bool(data.get('overwrite')))
    logger.info('批量清洗写入 user=%s updated=%s skipped=%s', username, stats['updated'], stats['skipped'])
    return jsonify({'success': True, **stats})


@book_clean_bp.route('/reset', methods=['POST'])
@validate_csrf
@require_login
def reset_batch():
    """把目标目录下由批量清洗生成的元数据还原为未刮削。

    回滚仅作用于批量生成的 manual=1 记录，不动真刮削数据；与扫描同级的
    信任模型，仅需登录即可。
    """
    username, user = _current_user()
    data = _body()
    prefix, label, err = batch.resolve_dir_prefix(user, data.get('dir', ''))
    if err:
        return jsonify({'error': err}), 400
    count = clean_repo.reset_batch_results(username, prefix)
    return jsonify({'success': True, 'reverted': count, 'label': label})
