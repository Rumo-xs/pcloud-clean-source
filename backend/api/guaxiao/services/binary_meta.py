"""二进制元数据自动更新服务：扫描视频文件并更新 SQLite（唯一事实源）中的二进制元数据字段。

二进制元数据指由视频文件本身自动提取的信息，包括：
- 文件名、格式、编码类型（vcodec）
- 物理路径、文件大小、时长、分辨率、码率、帧率
- 文件修改时间

人工元数据（标题、演员、媒体编号、海报等）不受此服务影响。
本服务按用户隔离写入各自 SQLite 库；不再写 *_metadata.json 备份（由用户显式导出）。

FR-8 合规：services 层 0 Flask 导入。
"""
import os
import time
import threading
import logging

from backend.core.core.guaxiao import store as guaxiao_store
from src.core.file.video_info_extractor import VideoInfoExtractor

logger = logging.getLogger('guaxiao.binary_meta')

# 视频文件扩展名列表
VIDEO_EXTS = frozenset({
    '.mp4', '.mkv', '.avi', '.mov', '.flv', '.wmv', '.webm',
    '.m4v', '.ts', '.mpeg', '.mpg', '.3gp', '.f4v', '.m2ts', '.mts',
})

# 全局扫描锁，防止并发扫描
_scan_lock = threading.Lock()

# 二进制元数据的关键字段列表（用于识别哪些字段属于二进制元数据）
BINARY_META_FIELDS = frozenset({
    'name', 'format', 'vcodec', 'size', 'duration', 'fps',
    'resolution', 'bitrate', 'file_mtime', 'file_path',
})


def _is_binary_meta_field(field_name: str) -> bool:
    """判断字段名是否属于二进制元数据字段。"""
    return field_name in BINARY_META_FIELDS


def _get_video_info_extractor():
    """获取全局 VideoInfoExtractor 单例。"""
    return VideoInfoExtractor()


def _normalize_codec_name(codec_name: str) -> str:
    """将 ffprobe 返回的编码名统一为标准格式。

    例: 'hevc' -> 'h265(hevc)', 'h264' -> 'h264(avc)', 'vp9' -> 'vp9'
    """
    if not codec_name:
        return ''
    codec_lower = codec_name.lower().strip()
    mapping = {
        'h264': 'h264(avc)',
        'avc': 'h264(avc)',
        'h265': 'h265(hevc)',
        'hevc': 'h265(hevc)',
        'vp9': 'vp9',
        'av1': 'av1',
        'mpeg4': 'mpeg4',
        'mpeg2video': 'mpeg2',
        'vc1': 'vc1',
    }
    return mapping.get(codec_lower, codec_lower)


def _extract_binary_info(video_path: str) -> dict:
    """用 ffprobe 提取视频文件的二进制元数据。

    返回 dict 包含二进制字段，失败返回空 dict。
    """
    extractor = _get_video_info_extractor()
    info = extractor.get_video_info(video_path)
    if not info:
        return {}

    # 文件大小（原始字节）
    file_size_bytes = info.get('file_size', 0)
    if not file_size_bytes:
        try:
            file_size_bytes = os.path.getsize(video_path)
        except OSError:
            file_size_bytes = 0

    # 文件修改时间
    file_mtime = ''
    try:
        st = os.stat(video_path)
        file_mtime = time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(st.st_mtime))
    except OSError:
        pass

    # 格式化文件大小
    size_str = ''
    if file_size_bytes:
        s = file_size_bytes
        for unit in ['B', 'KB', 'MB', 'GB', 'TB']:
            if s < 1024 or unit == 'TB':
                size_str = f'{s:.2f} {unit}' if unit != 'B' else f'{s} {unit}'
                break
            s /= 1024

    # 格式
    ext = os.path.splitext(video_path)[1].upper()

    # 编码名标准化
    raw_codec = info.get('video_codec', '') or ''
    vcodec = _normalize_codec_name(raw_codec)

    result = {
        'name': os.path.basename(video_path),
        'format': ext.lstrip('.'),
        'vcodec': vcodec,
        'size': size_str,
        'size_bytes': file_size_bytes,
        'duration': info.get('duration_str', ''),
        'fps': f'{info.get("fps", 0)} fps' if info.get('fps') else '',
        'resolution': info.get('resolution', ''),
        'bitrate': info.get('bit_rate_str', ''),
        'file_mtime': file_mtime,
    }
    # 移除空值字段
    return {k: v for k, v in result.items() if v}


def _sync_binary_meta_to_record(record: dict, binary_info: dict) -> dict:
    """将二进制元数据同步到视频记录中，仅覆盖二进制字段，不影响人工字段。

    返回更新后的 record（原地修改 + 返回引用）。
    """
    if not binary_info:
        return record

    for key in ('name', 'format', 'vcodec', 'size', 'duration', 'fps', 'resolution', 'bitrate', 'file_mtime'):
        if key in binary_info:
            record[key] = binary_info[key]

    record['updated_at'] = time.time()
    return record


def _scan_and_update_all(users_video_map: dict) -> dict:
    """按用户扫描所有视频文件，把二进制元数据回填到各自用户的 SQLite 库。

    读/写均以 SQLite 为唯一事实源（load_all/save_all per user）；
    :param users_video_map: {username: [(vid_id, full_path), ...]}
    :return: {total: int, updated: int, errors: int}
    """
    total = 0
    updated = 0
    errors = 0

    for username, vids in users_video_map.items():
        try:
            data = guaxiao_store.load_all(username)
        except Exception as e:
            logger.warning('读取用户 %s 的刮削库失败: %s', username, e)
            errors += 1
            continue
        videos = data.get('videos', {})
        if not videos:
            continue

        user_updated = 0
        for vid_id, full_path in vids:
            if vid_id not in videos:
                continue
            total += 1
            try:
                if not os.path.isfile(full_path):
                    continue
                binary_info = _extract_binary_info(full_path)
                if not binary_info:
                    continue
                record = videos[vid_id]
                _sync_binary_meta_to_record(record, binary_info)
                user_updated += 1
                updated += 1
            except Exception as e:
                logger.warning('扫描二进制元数据失败 %s: %s', vid_id, e)
                errors += 1

        if user_updated:
            try:
                guaxiao_store.save_all(data, username)
            except Exception as e:
                logger.warning('保存用户 %s 的二进制元数据失败: %s', username, e)
                errors += 1
        logger.info('用户 %s 二进制元数据更新完成: 扫描 %d, 更新 %d',
                    username, len(vids), user_updated)

    logger.info('二进制元数据更新汇总: 总扫描 %d, 更新 %d, 错误 %d', total, updated, errors)
    return {'total': total, 'updated': updated, 'errors': errors}


def run_binary_meta_scan(users_video_map: dict) -> dict:
    """对外入口：执行二进制元数据全量扫描（线程安全）。

    可在系统启动时调用，或在后台定时任务中调用。
    :param users_video_map: {username: [(vid_id, full_path), ...]}
    :return: {total, updated, errors}
    """
    if not _scan_lock.acquire(blocking=False):
        logger.info('二进制元数据扫描已在运行中，跳过')
        return {'total': 0, 'updated': 0, 'errors': 0, 'skipped': True}

    try:
        return _scan_and_update_all(users_video_map)
    finally:
        _scan_lock.release()


def run_binary_meta_scan_background(users_video_map: dict):
    """后台线程执行二进制元数据扫描，不阻塞调用方。"""
    thread = threading.Thread(
        target=run_binary_meta_scan,
        args=(users_video_map,),
        name='binary-meta-scan',
        daemon=True,
    )
    thread.start()
    logger.info('二进制元数据后台扫描线程已启动')


__all__ = [
    'BINARY_META_FIELDS', '_is_binary_meta_field', '_normalize_codec_name',
    '_extract_binary_info', '_sync_binary_meta_to_record',
    'run_binary_meta_scan', 'run_binary_meta_scan_background',
]