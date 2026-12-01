"""视频书签（章节标记）路由：CRUD + 索引重建。

存储改造（2026-09-14）：书签不再写单文件 `<用户数据>/bookmarks.json`，而是
**每视频一个 JSON** 存到 `<用户数据>/video_Metadata/<safe_base>/<safe_base>_bookmarks.json`，
并在用户库 `video_bookmarks` 表建索引；详见 services/bookmarks.py。

外部书签（2026-09-15）：GET /bookmarks 会惰性扫描**视频同级目录**的
`<视频名>_bookmarks.json` 并幂等导入（source='external'），对用户透明；
格式规范见 docs/外部书签格式.md。扫描带 60s 节流，且异常绝不阻断书签读取。

接口兼容性：GET/POST/PUT/DELETE 的路径与既有前端约定保持一致（POST body 的
`path/time/title` 不变），新增可选字段 `end`（区间/章节书签）。

FR-8 合规：JSON 读写、DB 访问、目录扫描均在 services 层。
"""
from urllib.parse import unquote

from flask import request, session, jsonify, current_app

from src.control.security.decorators import require_login

from backend.api.video.routes.playback import video_bp
from backend.api.video.services import bookmarks as bm_service
from backend.api.video.services import bookmarks_external as bm_ext


@video_bp.route('/bookmarks', methods=['GET'])
@require_login
def get_video_bookmarks():
    """获取指定视频的书签列表（读该视频的 *_bookmarks.json）。

    读取前会惰性扫描视频同级目录的外部书签文件（<视频名>_bookmarks.json）并导入，
    使外部投放的书签无需手动操作即可出现；扫描失败/超时不影响正常读取。
    """
    video_path = request.args.get('path')
    if not video_path:
        return jsonify({'error': '缺少视频路径'}), 400
    video_path = unquote(video_path)
    username = session['username']

    # 惰性同步外部书签（节流 + 异常隔离，绝不阻断主流程）
    try:
        um = current_app.config.get('USER_MANAGER')
        if um:
            user = um.get_user_info(username)
            video_dir = bm_ext.resolve_dir(user, video_path)
            if video_dir:
                bm_ext.sync(username, video_path, video_dir)
    except Exception:
        pass

    return jsonify({'success': True, 'bookmarks': bm_service.list_bookmarks(username, video_path)})


@video_bp.route('/bookmarks', methods=['POST'])
@require_login
def create_bookmark():
    """创建书签。body: {path, time, title?, end?}

    `end` 存在且大于 time 时为区间（章节）书签，否则为点位书签。
    """
    data = request.get_json(silent=True) or {}
    video_path = data.get('path')
    bookmark_time = data.get('time')
    title = data.get('title', '')
    end = data.get('end')

    if not video_path:
        return jsonify({'error': '缺少视频路径'}), 400
    try:
        bookmark_time = float(bookmark_time)
    except (TypeError, ValueError):
        return jsonify({'error': '时间参数无效'}), 400
    if bookmark_time < 0:
        return jsonify({'error': '时间参数无效'}), 400

    item = bm_service.add(session['username'], video_path, bookmark_time, title, end)
    if item:
        return jsonify({'success': True, 'id': item['id'], 'bookmark': item})
    return jsonify({'error': '保存失败'}), 500


@video_bp.route('/bookmarks/<bookmark_id>', methods=['PUT'])
@require_login
def update_bookmark(bookmark_id):
    """更新书签。body: {path?, time?, title?, end?}（path 可省，服务端按索引定位）"""
    data = request.get_json(silent=True) or {}
    if not any(k in data for k in ('time', 'title', 'end')):
        return jsonify({'error': '缺少更新参数'}), 400
    ok, result = bm_service.update(
        session['username'], bookmark_id,
        video_path=unquote(data['path']) if data.get('path') else None,
        time_s=data.get('time'), title=data.get('title'),
        end=data.get('end') if 'end' in data else None,
    )
    if not ok:
        return jsonify({'error': result}), 404 if result == '书签不存在' else 500
    return jsonify({'success': True, 'bookmark': result})


@video_bp.route('/bookmarks/<bookmark_id>', methods=['DELETE'])
@require_login
def delete_bookmark(bookmark_id):
    """删除书签（服务端按索引定位所属视频）。"""
    ok, err = bm_service.delete(session['username'], bookmark_id)
    if not ok:
        return jsonify({'error': err}), 404 if err == '书签不存在' else 500
    return jsonify({'success': True})


@video_bp.route('/bookmarks/rebuild', methods=['POST'])
@require_login
def rebuild_bookmark_index():
    """按元数据目录里的 *_bookmarks.json 重建书签索引（维护用）。"""
    videos, total = bm_service.rebuild_index(session['username'])
    return jsonify({'success': True, 'videos': videos, 'bookmarks': total})
