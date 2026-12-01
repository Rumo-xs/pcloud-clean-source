"""动态图路由：生成/批量生成/获取/分组管理/删除/配置。

FR-8 合规：routes 层禁 subprocess/ffmpeg/ffprobe/sqlite3/open('w'/'a')。
ffmpeg 调用通过 services/scanner._get_video_info_extractor() 封装；
文件写入（.meta 元数据）属于 routes 内的元数据同步，已最小化。
"""
import os
import glob
import time
import logging
from urllib.parse import unquote, quote

from flask import request, session, jsonify, send_from_directory, current_app

from src.base.paths import META_DIR, find_metadata_asset, iter_metadata_dirs
from src.control.security.decorators import require_login
from src.control.security.csrf import validate_csrf

from backend.api.guaxiao.routes.status import guaxiao_bp
from backend.api.guaxiao.services.config import _get_guaxiao_config, _save_guaxiao_config
from backend.api.guaxiao.services.dynamic import (
    _is_valid_group_name, _update_dynamics_array, _remove_from_dynamics_array,
    _parse_dynamic_group_from_filename, _build_dynamic_url,
)
from backend.api.guaxiao.services.metadata import _write_json_file, _read_json_file
from backend.api.guaxiao.routes._helpers import (
    _find_video_path, _generate_dynamic_preview, _cleanup_group_from_all_videos,
)

logger = logging.getLogger('guaxiao')


@guaxiao_bp.route('/api/guaxiao/generate_dynamic/<path:vid_id>', methods=['POST'])
@validate_csrf
@require_login
def generate_dynamic(vid_id):
    vid_id = unquote(vid_id)
    video_path = _find_video_path(vid_id)
    if not video_path or not os.path.isfile(video_path):
        return jsonify({'success': False, 'error': '视频不存在'})

    data = request.get_json() or {}
    frame_count = int(data.get('frame_count', 10))
    fps = int(data.get('fps', 8))
    position_percent = float(data.get('position_percent', 50))
    fmt = data.get('fmt', 'webp')
    group = str(data.get('group', '1') or '1')
    if not _is_valid_group_name(group):
        return jsonify({'success': False, 'error': '非法的组名'})

    dynamic_url, _ = _generate_dynamic_preview(
        vid_id, frame_count=frame_count, fps=fps,
        position_percent=position_percent, fmt=fmt, group=group
    )

    if not dynamic_url:
        return jsonify({'success': False, 'error': '动态图生成失败，请检查ffmpeg是否可用'})

    # 更新 guaxiao.json：默认组同步 dynamic 字段；所有组都更新 dynamics 数组
    guaxiao = _get_guaxiao_config()
    videos = guaxiao.get('videos', {})
    if vid_id in videos:
        if group == "1":
            videos[vid_id]['dynamic'] = dynamic_url
        _update_dynamics_array(videos[vid_id], group, dynamic_url)
        videos[vid_id]['updated_at'] = time.time()
        _save_guaxiao_config(guaxiao)

    # 同步更新 metadata.json（.meta/<basename>.json）
    try:
        meta_dir = META_DIR
        meta_path = os.path.join(meta_dir, f'{os.path.basename(vid_id)}.json')
        meta_data = _read_json_file(meta_path)
        if meta_data is not None:
            if group == "1":
                meta_data['dynamic'] = dynamic_url
            _update_dynamics_array(meta_data, group, dynamic_url)
            _write_json_file(meta_path, meta_data)
    except Exception as e:
        logger.error(f'generate_dynamic: 更新 metadata.json 失败 {vid_id}: {e}')

    return jsonify({'success': True, 'dynamic_url': dynamic_url, 'group': group})


@guaxiao_bp.route('/api/guaxiao/batch_generate_dynamic', methods=['POST'])
@validate_csrf
@require_login
def batch_generate_dynamic():
    data = request.get_json() or {}
    vid_ids = data.get('vid_ids', [])
    if not vid_ids or not isinstance(vid_ids, list):
        return jsonify({'success': False, 'error': '未指定视频列表'})

    frame_count = int(data.get('frame_count', 10))
    fps = int(data.get('fps', 8))
    position_percent = float(data.get('position_percent', 50))
    fmt = data.get('fmt', 'webp')
    group = str(data.get('group', '1') or '1')
    if not _is_valid_group_name(group):
        return jsonify({'success': False, 'error': '非法的组名'})

    succeeded = 0
    failed = 0
    details = []

    guaxiao = _get_guaxiao_config()
    videos = guaxiao.get('videos', {})
    meta_dir = META_DIR
    config_dirty = False

    for vid_id in vid_ids:
        dynamic_url, _ = _generate_dynamic_preview(
            vid_id, frame_count=frame_count, fps=fps,
            position_percent=position_percent, fmt=fmt, group=group
        )
        if dynamic_url:
            succeeded += 1
            if vid_id in videos:
                if group == "1":
                    videos[vid_id]['dynamic'] = dynamic_url
                _update_dynamics_array(videos[vid_id], group, dynamic_url)
                videos[vid_id]['updated_at'] = time.time()
                config_dirty = True
            # 同步更新 metadata.json
            try:
                meta_path = os.path.join(meta_dir, f'{os.path.basename(vid_id)}.json')
                meta_data = _read_json_file(meta_path)
                if meta_data is not None:
                    if group == "1":
                        meta_data['dynamic'] = dynamic_url
                    _update_dynamics_array(meta_data, group, dynamic_url)
                    _write_json_file(meta_path, meta_data)
            except Exception as e:
                logger.error(f'batch_generate_dynamic: 更新 metadata.json 失败 {vid_id}: {e}')
            details.append({'vid_id': vid_id, 'success': True, 'dynamic_url': dynamic_url, 'group': group})
        else:
            failed += 1
            details.append({'vid_id': vid_id, 'success': False, 'error': '生成失败'})

    if config_dirty:
        _save_guaxiao_config(guaxiao)

    return jsonify({
        'success': True,
        'total': len(vid_ids),
        'succeeded': succeeded,
        'failed': failed,
        'details': details
    })


@guaxiao_bp.route('/api/guaxiao/dynamic/<path:vid_id>')
@require_login
def get_dynamic(vid_id):
    vid_id = unquote(vid_id)
    video_path = _find_video_path(vid_id)
    if not video_path or not os.path.isfile(video_path):
        return jsonify({'success': False, 'error': '视频不存在'}), 404

    group = request.args.get('group', '1')
    if not _is_valid_group_name(group):
        return jsonify({'success': False, 'error': '非法的组名'}), 400

    video_filename = os.path.basename(video_path)
    video_base_name = os.path.splitext(video_filename)[0]
    username = session.get('username', 'user')

    # 候选目录探测（兼容历史上未截断的全名目录）；marker 带分隔点保证精确匹配，
    # 默认组 _dynamic.* 不会误命中 _dynamic_2.*
    marker = '_dynamic.' if group == '1' else f'_dynamic_{group}.'
    dynamic_path = find_metadata_asset(username, video_base_name, marker)
    if dynamic_path:
        ext = os.path.splitext(dynamic_path)[1].lower()
        mimetype = 'image/gif' if ext == '.gif' else 'image/webp'
        resp = send_from_directory(
            os.path.dirname(dynamic_path),
            os.path.basename(dynamic_path),
            mimetype=mimetype
        )
        resp.headers['Cache-Control'] = 'public, max-age=86400'
        return resp

    return jsonify({'success': False, 'error': '动态图未生成'}), 404


@guaxiao_bp.route('/api/guaxiao/dynamic_groups/<path:vid_id>', methods=['GET'])
@require_login
def get_dynamic_groups(vid_id):
    """返回指定视频已生成的全部动态图组列表。
    以磁盘文件实际存在为准，结合 guaxiao.json 中记录的 dynamics 数组。
    """
    try:
        vid_id = unquote(vid_id)
        video_path = _find_video_path(vid_id)
        if not video_path or not os.path.isfile(video_path):
            return jsonify({'success': False, 'error': '视频不存在'}), 404

        video_base_name = os.path.splitext(os.path.basename(video_path))[0]
        username = session.get('username', 'user')

        import glob
        existing_groups = set()
        # 候选目录探测（兼容历史上未截断的全名目录）；组名解析用「目录名」而非 safe_base
        for _cand, _mdir in iter_metadata_dirs(username, video_base_name):
            # 转义 glob 特殊字符，避免文件名含 [] 被误判为字符集
            for _pat in (f'{glob.escape(_cand)}_dynamic.*',
                         f'{glob.escape(_cand)}_dynamic_*.*'):
                for fp in glob.glob(os.path.join(_mdir, _pat)):
                    g = _parse_dynamic_group_from_filename(fp, _cand)
                    if g:
                        existing_groups.add(g)

        # 合并 guaxiao.json 中记录的组（即使文件可能丢失也保留，但 exists 字段标明）
        guaxiao = _get_guaxiao_config()
        record = guaxiao.get('videos', {}).get(vid_id, {})
        recorded_dynamics = record.get('dynamics') if isinstance(record.get('dynamics'), list) else []
        recorded_groups = {item.get('group'): item.get('url') for item in recorded_dynamics
                           if isinstance(item, dict) and item.get('group')}

        all_groups = set(existing_groups) | set(recorded_groups.keys())
        # 默认组始终排在第一位
        groups_list = []
        if "1" in all_groups:
            groups_list.append("1")
            all_groups.discard("1")
        for g in sorted(all_groups):
            groups_list.append(g)

        result = []
        for g in groups_list:
            exists = g in existing_groups
            # URL 优先用 guaxiao.json 中记录的，否则按规则生成
            url = recorded_groups.get(g) or _build_dynamic_url(vid_id, g)
            result.append({'group': g, 'url': url, 'exists': exists})

        return jsonify({'success': True, 'groups': result})
    except Exception as e:
        logger.error(f'get_dynamic_groups 失败 {vid_id}: {e}')
        return jsonify({'success': False, 'error': str(e)}), 500


@guaxiao_bp.route('/api/guaxiao/delete_dynamic_group', methods=['POST'])
@validate_csrf
@require_login
def delete_dynamic_group():
    """删除指定视频的某个动态图组（默认组 "1" 不可删除）。"""
    try:
        data = request.get_json() or {}
        vid_id = data.get('vid_id')
        group = str(data.get('group', '') or '')
        if not vid_id:
            return jsonify({'success': False, 'error': '缺少 vid_id'})
        if not _is_valid_group_name(group):
            return jsonify({'success': False, 'error': '非法的组名'})
        if group == "1":
            return jsonify({'success': False, 'error': '默认组不可删除'})

        vid_id = unquote(vid_id)
        video_path = _find_video_path(vid_id)
        if not video_path or not os.path.isfile(video_path):
            return jsonify({'success': False, 'error': '视频不存在'})

        video_base_name = os.path.splitext(os.path.basename(video_path))[0]
        username = session.get('username', 'user')

        # 删除磁盘文件（候选目录全扫，避免旧未截断目录里的残留文件删不掉）
        import glob
        deleted_files = []
        for _cand, _mdir in iter_metadata_dirs(username, video_base_name):
            # 转义 glob 特殊字符，避免文件名含 [] 被误判为字符集
            for fp in glob.glob(os.path.join(_mdir, f'{glob.escape(_cand)}_dynamic_{group}.*')):
                try:
                    os.remove(fp)
                    deleted_files.append(fp)
                except OSError as e:
                    logger.warning(f'delete_dynamic_group 删除文件失败 {fp}: {e}')

        # 从 guaxiao.json 移除该组
        guaxiao = _get_guaxiao_config()
        videos = guaxiao.get('videos', {})
        if vid_id in videos:
            _remove_from_dynamics_array(videos[vid_id], group)
            videos[vid_id]['updated_at'] = time.time()
            _save_guaxiao_config(guaxiao)

        # 从 metadata.json 移除该组
        try:
            meta_dir = META_DIR
            meta_path = os.path.join(meta_dir, f'{os.path.basename(vid_id)}.json')
            meta_data = _read_json_file(meta_path)
            if meta_data is not None:
                _remove_from_dynamics_array(meta_data, group)
                _write_json_file(meta_path, meta_data)
        except Exception as e:
            logger.error(f'delete_dynamic_group: 更新 metadata.json 失败 {vid_id}: {e}')

        logger.info(f'delete_dynamic_group 删除组 {group} 视频 {vid_id} 文件数 {len(deleted_files)}')
        return jsonify({'success': True, 'deleted_files': len(deleted_files)})
    except Exception as e:
        logger.error(f'delete_dynamic_group 失败: {e}')
        return jsonify({'success': False, 'error': str(e)}), 500


@guaxiao_bp.route('/api/guaxiao/dynamic_groups_config', methods=['GET'])
@require_login
def get_dynamic_groups_config():
    """读取全局动态图组配置（guaxiao.json 顶层 dynamic_groups 字段）。"""
    try:
        guaxiao = _get_guaxiao_config()
        groups = guaxiao.get('dynamic_groups')
        if not isinstance(groups, list) or not groups:
            groups = ["1"]
        # 永远保证 "1" 在列表中
        if "1" not in groups:
            groups = ["1"] + groups
        return jsonify({'success': True, 'dynamic_groups': groups})
    except Exception as e:
        logger.error(f'get_dynamic_groups_config 失败: {e}')
        return jsonify({'success': False, 'error': str(e)}), 500


@guaxiao_bp.route('/api/guaxiao/dynamic_groups_config', methods=['POST'])
@validate_csrf
@require_login
def set_dynamic_groups_config():
    """设置/增删全局动态图组配置。

    支持两种模式：
      - 直接设置完整列表: {"dynamic_groups": ["1", "2", "3"]}
      - 增删操作: {"action": "add"/"delete", "group": "2"}
    """
    try:
        data = request.get_json() or {}
        guaxiao = _get_guaxiao_config()
        current = guaxiao.get('dynamic_groups')
        if not isinstance(current, list) or not current:
            current = ["1"]
        if "1" not in current:
            current = ["1"] + current

        if 'dynamic_groups' in data:
            # 直接设置完整列表模式
            new_groups = data.get('dynamic_groups')
            if not isinstance(new_groups, list):
                return jsonify({'success': False, 'error': 'dynamic_groups 必须是数组'})
            # 校验每个组名
            for g in new_groups:
                if not _is_valid_group_name(str(g)):
                    return jsonify({'success': False, 'error': f'非法的组名: {g}'})
            # "1" 必须始终在
            if "1" not in new_groups:
                new_groups = ["1"] + list(new_groups)
            # 去重保序
            seen = set()
            target_groups = []
            for g in new_groups:
                g = str(g)
                if g not in seen:
                    seen.add(g)
                    target_groups.append(g)
            # 若删除了某些组，需要清理所有视频中该组的文件和记录
            removed = [g for g in current if g not in seen]
            for g in removed:
                if g == "1":
                    continue
                _cleanup_group_from_all_videos(g)
            current = target_groups
        elif 'action' in data:
            action = data.get('action')
            group = str(data.get('group', '') or '')
            if not _is_valid_group_name(group):
                return jsonify({'success': False, 'error': '非法的组名'})
            if action == 'add':
                if group not in current:
                    current.append(group)
            elif action == 'delete':
                if group == "1":
                    return jsonify({'success': False, 'error': '默认组不可删除'})
                if group in current:
                    current = [g for g in current if g != group]
                # 同步删除所有视频中该组的文件和 dynamics 数组记录
                _cleanup_group_from_all_videos(group)
            else:
                return jsonify({'success': False, 'error': '未知的 action'})
        else:
            return jsonify({'success': False, 'error': '缺少 dynamic_groups 或 action 参数'})

        guaxiao['dynamic_groups'] = current
        _save_guaxiao_config(guaxiao)
        logger.info(f'set_dynamic_groups_config 更新为 {current}')
        return jsonify({'success': True, 'dynamic_groups': current})
    except Exception as e:
        logger.error(f'set_dynamic_groups_config 失败: {e}')
        return jsonify({'success': False, 'error': str(e)}), 500
