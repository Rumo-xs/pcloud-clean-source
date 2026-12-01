"""外部源的用户侧状态：书签 / 播放进度 / 宿主侧元数据（全部落 SQL，带归属声明）。

与本地媒体的**显式隔离**：
  - 书签表 `source_bookmarks`（本地是 `video_bookmarks`，索引键是实体文件 rel_path）
  - 进度表 `source_progress`（本地是 `user_progress`）
  - 元数据表 `source_meta`（本地是 `video_files` / `unified_files`）
每行都带 `owner = 'external:<plugin_id>'`，并在**每个响应里回显 `owner`** ——
这样"这些数据属于外部源"既是库里的机器可读声明，也是接口上可见的事实，
任何审计（`GET /api/source/state/audit`）或清理都能一条 `WHERE owner LIKE 'external%'` 捞干净，
不会误伤本地媒体，本地媒体的查询也看不到它们。

寻址一律 `u=src://<plugin_id>/<item_id>[#<vid>]`；`vid` 参与唯一键
（同剧不同集各有自己的书签与进度）。写请求需 CSRF（并受 `web_main` 全域守卫兜底）。

⚠ **`#` 在 GET 的 query 里必须百分号编码**（前端一律 `encodeURIComponent`）：
浏览器会把 `?u=src://p/i#v` 的 `#v` 当**片段**丢掉而不发给服务端，
于是"写用带 vid 的引用、读用不带 vid 的引用"会表现为**读回空列表**（不报错，最难查）。
需要不带 `#` 的写法时，用并列参数 `u=src://p/i&vid=...`。
"""
from __future__ import annotations

import logging

from flask import Blueprint, jsonify, request, session

from src.control.security.decorators import require_login

from backend.api.source.routes._helpers import _check_csrf, csrf_error, resolve_target
from backend.api.source.services import _db, catalog, source_store

_log = logging.getLogger('source_routes')

bp = Blueprint('source_state', __name__)


def _target(args=None, body=None):
    """解析 `u` 并校验该源对该用户可见；返回 `(pid, item, vid)` 或 `(None, resp)`。"""
    pid, item, vid = resolve_target(args or {}, body or {})
    if not pid or not item:
        return None, (jsonify({'success': False,
                               'error': '缺少寻址参数（u=src://plugin/item[#vid]）'}), 400)
    username = session.get('username') or ''
    try:
        catalog.require(username, pid)
    except catalog.SourceNotFound as e:
        return None, (jsonify({'success': False, 'error': str(e)}), 404)
    except catalog.SourceGated as e:
        return None, (jsonify({'success': False, 'error': str(e),
                               'code': 'ERR_GATED'}), 403)
    return (pid, item, vid), None


def _owner(pid: str) -> str:
    """归属声明：`external:<plugin_id>`。"""
    return _db.owner_of(pid)


# ===== 书签 =====

@bp.route('/bookmarks', methods=['GET'])
@require_login
def list_bookmarks():
    target, err = _target(request.args)
    if err:
        return err
    pid, item, vid = target
    username = session.get('username') or ''
    return jsonify({
        'success': True,
        'owner': _owner(pid),          # 显式归属
        'plugin_id': pid,
        'item_id': item,
        'vid': vid,
        'bookmarks': source_store.list_bookmarks(username, pid, item, vid),
    })


@bp.route('/bookmarks', methods=['POST'])
@require_login
def add_bookmark():
    if not _check_csrf():
        return csrf_error()
    body = request.get_json(silent=True) or {}
    target, err = _target(body=body)
    if err:
        return err
    pid, item, vid = target
    try:
        at = float(body.get('time'))
    except (TypeError, ValueError):
        return jsonify({'success': False, 'error': 'time 必须是数字（秒）'}), 400
    if at < 0:
        return jsonify({'success': False, 'error': 'time 不能为负'}), 400
    try:
        end = float(body.get('end') or 0)
    except (TypeError, ValueError):
        end = 0.0
    username = session.get('username') or ''
    row = source_store.add_bookmark(username, pid, item, vid, at,
                                    title=str(body.get('title') or ''),
                                    end=end, kind=str(body.get('kind') or 'point'))
    return jsonify({'success': True, 'owner': _owner(pid), 'bookmark': row})


@bp.route('/bookmarks/<bookmark_id>', methods=['DELETE'])
@require_login
def delete_bookmark(bookmark_id):
    if not _check_csrf():
        return csrf_error()
    username = session.get('username') or ''
    removed = source_store.delete_bookmark(username, str(bookmark_id)[:64])
    return jsonify({'success': True, 'removed': removed})


# ===== 播放进度 =====

@bp.route('/progress', methods=['GET'])
@require_login
def get_progress():
    target, err = _target(request.args)
    if err:
        return err
    pid, item, vid = target
    username = session.get('username') or ''
    return jsonify({
        'success': True,
        'owner': _owner(pid),
        'progress': source_store.get_progress(username, pid, item, vid),
    })


@bp.route('/progress', methods=['POST'])
@require_login
def save_progress():
    if not _check_csrf():
        return csrf_error()
    body = request.get_json(silent=True) or {}
    target, err = _target(body=body)
    if err:
        return err
    pid, item, vid = target
    try:
        position = float(body.get('position') or 0)
        duration = float(body.get('duration') or 0)
    except (TypeError, ValueError):
        return jsonify({'success': False, 'error': 'position/duration 必须是数字'}), 400
    username = session.get('username') or ''
    row = source_store.save_progress(username, pid, item, vid, position, duration,
                                     title=str(body.get('title') or ''))
    return jsonify({'success': True, 'owner': row.get('owner'), 'progress': row})


@bp.route('/progress/list', methods=['GET'])
@require_login
def list_progress():
    """最近在看的（`continue_watch=1`），供"继续观看"类入口使用。"""
    username = session.get('username') or ''
    return jsonify({'success': True, 'owner': _db.OWNER_EXTERNAL,
                    'items': source_store.list_progress(username)})


# ===== 宿主侧元数据 =====

@bp.route('/meta', methods=['GET'])
@require_login
def get_meta():
    target, err = _target(request.args)
    if err:
        return err
    pid, item, _vid = target
    username = session.get('username') or ''
    stored = source_store.get_meta(username, pid, item)
    return jsonify({
        'success': True,
        'owner': _owner(pid),
        'plugin_id': pid,
        'item_id': item,
        'meta': stored or {'owner': _owner(pid), 'data': {}},
        'declaration': ('本条目的宿主侧元数据归属外部源 %s，与本地媒体库互不可见' % pid),
    })


@bp.route('/meta', methods=['POST'])
@require_login
def save_meta():
    if not _check_csrf():
        return csrf_error()
    body = request.get_json(silent=True) or {}
    target, err = _target(body=body)
    if err:
        return err
    pid, item, _vid = target
    patch = body.get('data')
    if not isinstance(patch, dict):
        return jsonify({'success': False, 'error': 'data 必须是对象'}), 400
    username = session.get('username') or ''
    saved = source_store.save_meta(username, pid, item, patch)
    return jsonify({'success': True, 'owner': saved['owner'], 'meta': saved})


@bp.route('/state/audit', methods=['GET'])
@require_login
def audit():
    """按 `owner` 汇总本域写入的所有行 —— 归属声明的可审计入口。"""
    username = session.get('username') or ''
    return jsonify({'success': True, 'owner_prefix': _db.OWNER_EXTERNAL,
                    'tables': source_store.audit(username)})
