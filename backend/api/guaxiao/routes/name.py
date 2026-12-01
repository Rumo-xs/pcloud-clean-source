"""名称操作路由：查询原文件名 + 缩短超长文件名。

FR-8 合规：routes 层禁 subprocess/ffmpeg/ffprobe/sqlite3。
"""
from src.base.paths import JOIN_USER_DATA_DIR, sanitize_metadata_base
from src.core.file.tree_search import search_tree
import os
import time
import logging

from flask import request, session, jsonify, current_app

from src.control.security.decorators import require_login
from src.control.security.csrf import validate_csrf

from backend.api.guaxiao.routes.status import guaxiao_bp
from backend.api.guaxiao.services.config import _get_guaxiao_config, _save_guaxiao_config
from backend.api.guaxiao.services.name import (
     _read_mapping, _write_mapping, _gen_short_name,
)
from backend.api.guaxiao.routes._helpers import _find_video_path

logger = logging.getLogger('guaxiao')


@guaxiao_bp.route('/api/guaxiao/copy_original_name', methods=['POST'])
@validate_csrf
@require_login
def api_copy_original_name():
    """查询某个短文件名对应的原文件名（或直接返回 vid_id 对应的当前文件名）

    入参: {vid_id: "..."}
    出参: {success, current_name, original_name, is_shortened, mapping_info}
    """
    data = request.get_json(silent=True) or {}
    vid_id = data.get('vid_id', '')
    if not vid_id:
        return jsonify({'success': False, 'error': '缺少vid_id'}), 400

    guaxiao = _get_guaxiao_config()
    videos = guaxiao.get('videos', {})
    info = videos.get(vid_id)
    if not info:
        return jsonify({'success': False, 'error': '视频不存在于刮削列表'}), 404

    current_name = info.get('name', os.path.basename(vid_id))
    real_path = _find_video_path(vid_id)

    # 检查是否在映射表中（用完整路径匹配）
    mapping = _read_mapping()
    mapping_info = None
    original_name = current_name

    if real_path:
        abs_real = os.path.abspath(real_path).replace('\\', '/')
        if abs_real in mapping:
            mapping_info = mapping[abs_real]
            original_name = mapping_info.get('original_name', current_name)

    return jsonify({
        'success': True,
        'vid_id': vid_id,
        'current_name': current_name,
        'original_name': original_name,
        'is_shortened': mapping_info is not None,
        'mapping_info': mapping_info,
    })


@guaxiao_bp.route('/api/guaxiao/shorten_name', methods=['POST'])
@validate_csrf
@require_login
def api_shorten_name():
    """将超长文件名的视频物理重命名为短文件名，并建立映射关系

    同步更新：guaxiao.json、video_Metadata目录名、字幕目录名
    入参: {vid_id: "...", confirm: true}
    """
    import shutil
    data = request.get_json(silent=True) or {}
    vid_id = data.get('vid_id', '')
    confirm = bool(data.get('confirm', False))

    if not vid_id:
        return jsonify({'success': False, 'error': '缺少vid_id'}), 400
    if not confirm:
        return jsonify({'success': False, 'error': '请确认操作'}), 400

    guaxiao = _get_guaxiao_config()
    videos = guaxiao.get('videos', {})
    info = videos.get(vid_id)
    if not info:
        return jsonify({'success': False, 'error': '视频不存在于刮削列表'}), 404

    original_name = info.get('name', os.path.basename(vid_id))
    original_dir = os.path.dirname(vid_id)
    base_name, ext = os.path.splitext(original_name)

    if len(base_name) <= 18:
        return jsonify({
            'success': False,
            'error': '文件名不长（≤18字符），无需缩短',
            'current_len': len(base_name),
        }), 400

    # 1. 找到实际物理路径
    real_path = _find_video_path(vid_id)
    if not real_path or not os.path.isfile(real_path):
        return jsonify({'success': False, 'error': '视频物理文件不存在，无法重命名'}), 404

    video_dir = os.path.dirname(real_path)
    short_name = _gen_short_name(original_name)
    new_real_path = os.path.join(video_dir, short_name)

    if new_real_path == real_path:
        return jsonify({'success': False, 'error': '生成的短名与原名相同'}), 400

    # 2. 检查目标文件是否已存在
    if os.path.exists(new_real_path):
        return jsonify({
            'success': False,
            'error': '目标路径已存在同名文件，请先处理冲突',
            'conflict_path': new_real_path,
        }), 409

    username = session.get('username', 'user')
    metadata_root = os.path.join(JOIN_USER_DATA_DIR, username, 'video_Metadata')
    subtitle_root = None
    try:
        from src.base.config.config_manager import ConfigManager
        cfg_mgr = current_app.config.get('CONFIG_MANAGER') or ConfigManager()
        cfg = cfg_mgr.get_server_config()
        subtitle_root = cfg.get('subtitle_output_dir', 'huanchun/subtitles')
    except Exception:
        subtitle_root = 'huanchun/subtitles'

    try:
        # 3. 物理重命名视频文件
        os.rename(real_path, new_real_path)
        logger.info(f'[shorten_name] 重命名文件: {real_path} -> {new_real_path}')

        # 4. 重命名 metadata 目录（如果存在）
        safe_old = sanitize_metadata_base(os.path.splitext(original_name)[0])
        safe_new = sanitize_metadata_base(os.path.splitext(short_name)[0])
        if safe_old != safe_new:
            old_meta_dir = os.path.join(metadata_root, safe_old)
            new_meta_dir = os.path.join(metadata_root, safe_new)
            if os.path.isdir(old_meta_dir) and not os.path.exists(new_meta_dir):
                shutil.move(old_meta_dir, new_meta_dir)
                logger.info(f'[shorten_name] 重命名元数据目录: {old_meta_dir} -> {new_meta_dir}')
            elif os.path.isdir(old_meta_dir) and os.path.exists(new_meta_dir):
                # 合并（若冲突则只复制不存在的文件；遍历统一委托 tree_search）
                try:
                    for it in search_tree([(old_meta_dir, '')], '', timeout=60.0, max_results=10 ** 9):
                        src = os.path.join(old_meta_dir, it['path'].replace('/', os.sep))
                        rel = it['path']
                        dst = os.path.join(new_meta_dir, rel.replace('/', os.sep))
                        os.makedirs(os.path.dirname(dst), exist_ok=True)
                        if not os.path.exists(dst):
                            shutil.copy2(src, dst)
                    shutil.rmtree(old_meta_dir)
                    logger.info(f'[shorten_name] 合并元数据目录到已存在的: {new_meta_dir}')
                except Exception as e:
                    logger.warning(f'[shorten_name] 合并元数据目录失败: {e}')

        # 5. 重命名字幕目录（如果存在）
        if subtitle_root:
            old_sub_dir = os.path.join(subtitle_root, os.path.splitext(original_name)[0])
            new_sub_dir = os.path.join(subtitle_root, os.path.splitext(short_name)[0])
            if os.path.isdir(old_sub_dir) and not os.path.exists(new_sub_dir):
                shutil.move(old_sub_dir, new_sub_dir)
                logger.info(f'[shorten_name] 重命名字幕目录: {old_sub_dir} -> {new_sub_dir}')
            elif os.path.isdir(old_sub_dir) and os.path.exists(new_sub_dir):
                # 合并：逐个复制文件
                try:
                    for f in os.listdir(old_sub_dir):
                        src = os.path.join(old_sub_dir, f)
                        if os.path.isfile(src):
                            dst = os.path.join(new_sub_dir, f)
                            if not os.path.exists(dst):
                                shutil.copy2(src, dst)
                    shutil.rmtree(old_sub_dir)
                    logger.info(f'[shorten_name] 合并字幕目录到已存在的: {new_sub_dir}')
                except Exception as e:
                    logger.warning(f'[shorten_name] 合并字幕目录失败: {e}')

        # 6. 更新 guaxiao.json 中的条目
        # 计算新 vid_id（保持路径结构，只替换文件名部分）
        if original_dir:
            new_vid_id = original_dir.rstrip('/') + '/' + short_name
        else:
            new_vid_id = short_name

        info['name'] = short_name
        # 从旧键迁移到新键
        del videos[vid_id]
        videos[new_vid_id] = info

        # 7. 写入文件名映射表（key为绝对路径的短文件名）
        mapping = _read_mapping()
        abs_new = os.path.abspath(new_real_path).replace('\\', '/')
        mapping[abs_new] = {
            'original_name': original_name,
            'original_dir': original_dir,
            'original_ext': ext,
            'old_vid_id': vid_id,
            'new_vid_id': new_vid_id,
            'created_at': time.strftime('%Y-%m-%d %H:%M:%S'),
            'created_by': username,
        }
        _write_mapping(mapping)

        # 重新排序索引
        sorted_videos = sorted(videos.items(), key=lambda x: int(x[1].get('index', 0) or 0))
        new_idx = 1
        for _, v_info in sorted_videos:
            v_info['index'] = str(new_idx)
            new_idx += 1
        guaxiao['videos'] = {vid: info for vid, info in sorted_videos}
        _save_guaxiao_config(guaxiao)

        return jsonify({
            'success': True,
            'message': '文件名缩短成功',
            'original_name': original_name,
            'short_name': short_name,
            'new_vid_id': new_vid_id,
            'old_vid_id': vid_id,
        })

    except OSError as e:
        logger.error(f'[shorten_name] 重命名失败: {e}')
        # 回滚：若部分完成，尽力恢复
        return jsonify({
            'success': False,
            'error': f'重命名失败: {str(e)}',
            'stage': 'file_rename',
        }), 500
    except Exception as e:
        logger.error(f'[shorten_name] 未知错误: {e}', exc_info=True)
        return jsonify({
            'success': False,
            'error': f'操作失败: {str(e)}',
        }), 500
