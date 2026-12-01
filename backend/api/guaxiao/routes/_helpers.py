"""guaxiao 路由层共享辅助函数：依赖 Flask current_app/session 的工具函数。

FR-8 合规说明：
- 这些函数使用 current_app/session，按约束#3 必须保留在 routes 层。
- services 层的纯工具函数通过参数传递配置，不依赖 Flask。
- 本文件不定义任何路由，仅提供共享辅助函数供其他 routes 文件调用。
"""
import os
import glob
import time
import shutil
import logging
import threading
from urllib.parse import quote

from flask import current_app, session

from src.base.paths import JOIN_USER_DATA_DIR, META_DIR, iter_metadata_dirs, sanitize_metadata_base
from src.core.engine.ai_translator import AITranslator
from src.core.file.file_manager import FileManager

from backend.api.guaxiao.services.config import (
    _get_guaxiao_config, _save_guaxiao_config,
)
from backend.api.guaxiao.services.scanner import (
    _get_video_info_extractor, _get_user_allowed_paths,
)
from backend.api.guaxiao.services.dynamic import (
    _is_valid_group_name, _update_dynamics_array, _remove_from_dynamics_array,
    _parse_dynamic_group_from_filename,
)
from backend.core.core.file.name_clean import clean_video_name
from backend.api.guaxiao.services.metadata import (
    _write_json_file, _read_json_file,
)

logger = logging.getLogger('guaxiao')

# 翻译器单例（依赖 current_app.config，必须在 routes 层初始化）
_video_translator = None
_translator_lock = threading.Lock()


def _get_translator():
    """获取全局 AITranslator 单例（需要 current_app.config 中的 CONFIG_MANAGER）。"""
    global _video_translator
    with _translator_lock:
        if _video_translator is None:
            cfg_mgr = current_app.config.get('CONFIG_MANAGER')
            _video_translator = AITranslator(config_manager=cfg_mgr, research_mode=True)
        return _video_translator


def _find_video_path(vid_id):
    """根据视频ID找到实际文件路径（依赖 current_app.config 与 session）。"""
    um = current_app.config.get('USER_MANAGER')
    if not um or not session.get('username'):
        return None
    user = um.get_user_info(session['username'])

    # 先尝试用 FileManager.resolve_path 解析
    video_path = FileManager.resolve_path(user, vid_id)
    if video_path and os.path.isfile(video_path):
        return video_path

    # 如果 resolve_path 失败，尝试在所有视频目录中查找
    allowed = _get_user_allowed_paths(user)
    if not allowed:
        cfg_mgr = current_app.config.get('CONFIG_MANAGER')
        if cfg_mgr:
            cfg = cfg_mgr.get_server_config()
            hls_cache_dir = cfg.get('hls_cache_dir', '')
            if hls_cache_dir and os.path.isdir(hls_cache_dir):
                allowed = [hls_cache_dir]

    if not allowed:
        return None

    # 清理路径前缀
    clean_path = vid_id
    if clean_path.startswith('@'):
        try:
            first_seg = clean_path.split('/', 1)[0]
            idx = int(first_seg[1:])
            if 0 <= idx < len(allowed):
                clean_path = clean_path[len(first_seg):].lstrip('/')
            else:
                clean_path = clean_path.split('/', 1)[1] if '/' in clean_path else clean_path
        except (ValueError, IndexError):
            pass

    for base in allowed:
        # 引用安全：拒绝含 .. 段或空段的分隔路径，且候选必须落在 allowed 根内，
        # 防止 vid_id 携带 ../ 逃逸出用户授权目录（FileManager.resolve_path 已拦截，
        # 此回退分支同样收敛）。
        try:
            segs = clean_path.replace('\\', '/').split('/')
        except Exception:
            continue
        if any(s in ('', '..', '.') for s in segs):
            continue
        candidate = os.path.join(base, clean_path)
        try:
            abs_cand = os.path.abspath(candidate)
            abs_base = os.path.abspath(base)
            if abs_cand != abs_base and not abs_cand.startswith(abs_base + os.sep):
                continue
        except Exception:
            continue
        if os.path.isfile(candidate):
            return candidate

    return None


def _get_all_videos_for_user():
    """扫描当前用户授权目录下的所有视频文件（依赖 current_app/session）。"""
    um = current_app.config.get('USER_MANAGER')
    if not um or not session.get('username'):
        return []
    user = um.get_user_info(session['username'])
    allowed = _get_user_allowed_paths(user)

    if not allowed:
        cfg_mgr = current_app.config.get('CONFIG_MANAGER')
        if cfg_mgr:
            cfg = cfg_mgr.get_server_config()
            hls_cache_dir = cfg.get('hls_cache_dir', '')
            if hls_cache_dir and os.path.isdir(hls_cache_dir):
                allowed = [hls_cache_dir]

    if not allowed:
        return []

    # 延迟导入避免循环依赖
    from backend.api.guaxiao.services.scanner import _scan_videos

    videos = []
    for base_idx, base in enumerate(allowed):
        try:
            abs_base = os.path.abspath(base)
            if not os.path.isdir(abs_base):
                continue
            prefix = f'@{base_idx}/' if len(allowed) > 1 else ''
            videos.extend(_scan_videos(abs_base, prefix))
        except Exception:
            continue
    return videos


def _get_video_info_safe(vid_id):
    """安全获取视频元数据（时长/大小/帧率/格式/分辨率/码率）。

    内部统一调用 VideoInfoExtractor.get_video_info()。
    """
    try:
        video_path = _find_video_path(vid_id)
        if not video_path or not os.path.isfile(video_path):
            return {}
        extractor = _get_video_info_extractor()
        info = extractor.get_video_info(video_path) or {}
        return {
            'duration': info.get('duration_str', ''),
            'size': info.get('file_size_str', ''),
            'fps': (str(round(info.get('fps', 0), 2)) if info.get('fps') else ''),
            'format': info.get('format', ''),
            'resolution': info.get('resolution', ''),
            'bitrate': info.get('bit_rate_str', ''),
        }
    except Exception as e:
        logger.error(f'_get_video_info_safe 失败 {vid_id}: {e}')
        return {}


def _generate_fallback_poster(vid_id, frame_time='00:00:20'):
    """无法匹配网络海报时，用 ffmpeg 截取指定帧作为海报。

    会同时写入缓存目录与 video_Metadata 目录，
    返回本地海报 URL（如 /api/guaxiao/poster/{vid_id}）；失败返回空串。
    """
    try:
        video_path = _find_video_path(vid_id)
        if not video_path or not os.path.isfile(video_path):
            return ''

        extractor = _get_video_info_extractor()
        if not extractor.ffmpeg_available:
            return ''

        poster_path = extractor.generate_poster(video_path, frame_time=frame_time)
        if not poster_path or not os.path.exists(poster_path):
            return ''

        # 同步复制到 video_Metadata 目录
        try:
            video_base_name = os.path.splitext(os.path.basename(video_path))[0]
            username = session.get('username', 'user')
            metadata_dir = os.path.join(JOIN_USER_DATA_DIR, username, 'video_Metadata',
                                        sanitize_metadata_base(video_base_name))
            os.makedirs(metadata_dir, exist_ok=True)
            metadata_poster_path = os.path.join(metadata_dir,
                                                f'{sanitize_metadata_base(video_base_name)}_poster.jpg')
            shutil.copy2(poster_path, metadata_poster_path)
        except Exception as e:
            logger.error(f'_generate_fallback_poster: 复制到 video_Metadata 失败: {e}')

        return f'/api/guaxiao/poster/{quote(vid_id)}'
    except Exception as e:
        logger.error(f'_generate_fallback_poster 失败 {vid_id}: {e}')
        return ''


def _generate_dynamic_preview(vid_id, frame_count=10, fps=8, position_percent=50,
                              fmt='webp', group="1"):
    """生成动态图并存储到 video_Metadata 目录。

    :param group: 动态图组名，"1" 为默认组（向后兼容文件名），其他组文件名带 _{group} 后缀
    :return: (dynamic_url, dynamic_path) 或 (None, None)
    """
    try:
        if not _is_valid_group_name(group):
            logger.error(f'_generate_dynamic_preview 非法组名 {group}')
            return None, None

        video_path = _find_video_path(vid_id)
        if not video_path or not os.path.isfile(video_path):
            return None, None

        extractor = _get_video_info_extractor()
        if not extractor.ffmpeg_available:
            return None, None

        dynamic_path = extractor.generate_dynamic_image(
            video_path, frame_count=frame_count, fps=fps,
            position_percent=position_percent, fmt=fmt
        )
        if not dynamic_path or not os.path.exists(dynamic_path):
            return None, None

        # 复制到 video_Metadata 目录
        video_base_name = os.path.splitext(os.path.basename(video_path))[0]
        username = session.get('username', 'user')
        safe_base = sanitize_metadata_base(video_base_name)
        metadata_dir = os.path.join(JOIN_USER_DATA_DIR, username, 'video_Metadata', safe_base)
        os.makedirs(metadata_dir, exist_ok=True)
        # 默认组保持原文件名以向后兼容；其他组在文件名中带组名后缀
        if group == "1":
            dynamic_filename = f'{safe_base}_dynamic.{fmt}'
        else:
            dynamic_filename = f'{safe_base}_dynamic_{group}.{fmt}'
        metadata_dynamic_path = os.path.join(metadata_dir, dynamic_filename)
        shutil.copy2(dynamic_path, metadata_dynamic_path)

        # 默认组 URL 不带 query 参数以保持向后兼容
        if group == "1":
            dynamic_url = f'/api/guaxiao/dynamic/{quote(vid_id)}'
        else:
            dynamic_url = f'/api/guaxiao/dynamic/{quote(vid_id)}?group={group}'
        return dynamic_url, metadata_dynamic_path
    except Exception as e:
        logger.error(f'_generate_dynamic_preview 失败 {vid_id}: {e}')
        return None, None


def _cleanup_group_from_all_videos(group):
    """清理所有视频中指定组的动态图文件和 dynamics 数组记录。

    不写回 guaxiao.json，由调用方持久化。
    """
    if not _is_valid_group_name(group) or group == "1":
        return
    guaxiao = _get_guaxiao_config()
    videos = guaxiao.get('videos', {})
    username = session.get('username', 'user')
    meta_dir = META_DIR

    for vid_id, record in videos.items():
        if not isinstance(record, dict):
            continue
        try:
            video_path = _find_video_path(vid_id)
            if video_path:
                _base = os.path.splitext(os.path.basename(video_path))[0]
                # 候选目录全扫（兼容历史上未截断的全名目录），否则旧目录里的残留删不掉
                for _cand, _mdir in iter_metadata_dirs(username, _base):
                    # 转义 glob 特殊字符，避免文件名含 [] 时被误判为字符集
                    for fp in glob.glob(os.path.join(_mdir, f'{glob.escape(_cand)}_dynamic_{group}.*')):
                        try:
                            os.remove(fp)
                        except OSError:
                            pass
        except Exception as e:
            logger.warning(f'_cleanup_group_from_all_videos 删除文件失败 {vid_id}: {e}')

        _remove_from_dynamics_array(record, group)

        # 同步 metadata.json
        try:
            meta_path = os.path.join(meta_dir, f'{os.path.basename(vid_id)}.json')
            meta_data = _read_json_file(meta_path)
            if meta_data is not None:
                _remove_from_dynamics_array(meta_data, group)
                _write_json_file(meta_path, meta_data)
        except Exception as e:
            logger.warning(f'_cleanup_group_from_all_videos 更新 metadata.json 失败 {vid_id}: {e}')


def _repair_dynamic_field(vid_id, video_record):
    """惰性修复视频记录的 dynamic 字段与 dynamics 数组。

    若 dynamic 已有值，直接返回；否则检查磁盘上默认组动态图文件是否存在，
    存在则补齐 dynamic 字段和 dynamics 数组中的默认组记录。
    此函数只修改内存中的 video_record，不写回 guaxiao.json，避免每次请求都触发磁盘写入。
    """
    if not isinstance(video_record, dict):
        return video_record
    if video_record.get('dynamic'):
        # dynamic 已有值，确保 dynamics 数组至少包含默认组（一致性）
        dynamics = video_record.get('dynamics')
        if not isinstance(dynamics, list):
            dynamics = []
            video_record['dynamics'] = dynamics
        if not any(isinstance(d, dict) and d.get('group') == "1" for d in dynamics):
            dynamics.append({'group': "1", 'url': video_record['dynamic']})
        return video_record

    try:
        video_path = _find_video_path(vid_id)
        if not video_path:
            return video_record
        video_base_name = os.path.splitext(os.path.basename(video_path))[0]
        username = session.get('username', 'user')

        # 候选目录探测（兼容历史上未截断的全名目录）：
        # 只查截断式会把"动态图其实存在于旧目录"的视频误判为无动态图 → 字段被误清空。
        default_file = ''
        for _cand, _mdir in iter_metadata_dirs(username, video_base_name):
            # 转义 glob 特殊字符，避免文件名含 [] 时被误判为字符集
            matching = glob.glob(os.path.join(_mdir, f'{glob.escape(_cand)}_dynamic.*'))
            if not matching:
                continue
            # 仅当文件名就是 {目录名}_dynamic.{ext} 时才视为默认组
            for fp in matching:
                if _parse_dynamic_group_from_filename(fp, _cand) == "1":
                    default_file = fp
                    break
            if default_file:
                break
        if not default_file:
            return video_record

        url = f'/api/guaxiao/dynamic/{quote(vid_id)}'
        video_record['dynamic'] = url
        dynamics = video_record.get('dynamics')
        if not isinstance(dynamics, list):
            dynamics = []
            video_record['dynamics'] = dynamics
        if not any(isinstance(d, dict) and d.get('group') == "1" for d in dynamics):
            dynamics.append({'group': "1", 'url': url})
        return video_record
    except Exception as e:
        logger.warning(f'_repair_dynamic_field 失败 {vid_id}: {e}')
        return video_record


def _build_video_data(vid_id, vid_name, *, code='', title='', poster='', author='',
                      actors='', actor_images=None, tags=None, description=None,
                      manual=False, reason=''):
    """统一构建一条视频刮削记录（应用默认值规则）。

    默认规则：
      - 媒体编号/主演/厂商 缺失 -> "未知"
      - 标签 缺失 -> []
      - 简介 缺失 -> 视频文件名（去掉扩展名）
      - 海报 缺失 -> 第20秒截帧
      - 标题由调用方显式传入（待手工处理时使用清理后的视频文件名）
    """
    guaxiao = _get_guaxiao_config()
    video_info = _get_video_info_safe(vid_id)
    # 保留已存在的 dynamic 字段，重新刮削时不丢失
    existing_info = guaxiao.get('videos', {}).get(vid_id, {})

    code = (code or '').strip() or '未知'
    title = (title or '').strip() or '未知'
    author = (author or '').strip() or '未知'
    actors = (actors or '').strip() or '未知'
    tags = tags if tags else []
    if not isinstance(tags, list):
        tags = [t for t in str(tags).replace('，', ',').split(',') if t.strip()]
    actor_images = actor_images or []

    # 简介缺失 -> 使用清理后的视频名（去掉扩展名、域名前缀，点号转空格）
    if description is None or (isinstance(description, str) and not description.strip()):
        description = clean_video_name(vid_name)

    # 海报缺失 -> 第20秒截帧
    if not poster:
        poster = _generate_fallback_poster(vid_id, frame_time='00:00:20')

    video_data = {
        'id': vid_id,
        'code': code,
        'name': vid_name,
        'title': title,
        'poster': poster,
        'dynamic': existing_info.get('dynamic', ''),
        'dynamics': existing_info.get('dynamics', []) if isinstance(existing_info.get('dynamics', []), list) else [],
        'author': author,
        'actors': actors,
        'actor_images': actor_images,
        'tags': tags,
        'description': description,
        'duration': video_info.get('duration', ''),
        'size': video_info.get('size', ''),
        'fps': video_info.get('fps', ''),
        'format': video_info.get('format', ''),
        'resolution': video_info.get('resolution', ''),
        'bitrate': video_info.get('bitrate', ''),
        'index': str(guaxiao.get('next_index', 1)),
        'scraped': not manual,
        'manual': bool(manual),
        'updated_at': time.time()
    }
    if reason and manual:
        video_data['manual_reason'] = reason

    guaxiao['videos'][vid_id] = video_data
    guaxiao['next_index'] = guaxiao.get('next_index', 1) + 1
    _save_guaxiao_config(guaxiao)

    # 写入 .meta 元数据文件
    try:
        meta_dir = META_DIR
        meta_path = os.path.join(meta_dir, f'{os.path.basename(vid_id)}.json')
        _write_json_file(meta_path, video_data)
    except Exception as e:
        logger.error(f'_build_video_data: 写入元数据失败 {vid_id}: {e}')

    return video_data


def _save_manual_video(guaxiao, vid_id, vid_name, reason=''):
    """将未找到结果或刮削失败的视频保存为待手工处理记录。

    写入 guaxiao.json（manual=True）和 .meta 元数据文件。
    应用统一默认值规则：
      - 媒体编号/主演/厂商=未知
      - 标题=清理后的视频文件名（去扩展名、去域名前缀、点号转空格）
      - 简介=视频名
      - 海报=第20秒截帧
    """
    cleaned_name = clean_video_name(vid_name)
    _build_video_data(
        vid_id, vid_name,
        code='未知',
        title=cleaned_name or '未知',
        poster='',
        author='未知',
        actors='未知',
        actor_images=[],
        tags=[],
        description=None,  # 自动用视频名
        manual=True,
        reason=reason or '待手工刮削'
    )
    logger.info(f'_save_manual_video: {vid_name} 已保存为待手工处理')
