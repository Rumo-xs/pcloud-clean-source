"""字幕文件迁移工具：将旧路径 huanchun/subtitles/ 的字幕迁移到 video_Metadata/{safe_base}/subtitles/。

旧路径: data/huanchun/subtitles/{video_base_name}/
新路径: data/join/user_data/{username}/video_Metadata/{safe_base}/subtitles/
"""
import os
import shutil
import json
import logging

from src.base.paths import HUANCHUN_SUBTITLES_DIR, JOIN_USER_DATA_DIR, sanitize_metadata_base
from backend.core.core.guaxiao import store as guaxiao_store

logger = logging.getLogger('subtitle.migrate')

# 字幕文件扩展名
SUBTITLE_EXTS = frozenset({'.srt', '.vtt', '.ass', '.ssa', '.sub', '.smi', '.idx'})


def _is_subtitle_file(filename: str) -> bool:
    """判断是否为字幕文件。"""
    ext = os.path.splitext(filename)[1].lower()
    return ext in SUBTITLE_EXTS


def _load_guaxiao_videos_union() -> dict:
    """从各用户 SQLite（唯一事实源）汇总 vid_id -> 记录 的只读视图。

    仅用于字幕迁移的名称映射；不参与任何写回。
    """
    videos = {}
    for u in guaxiao_store._list_user_dbs():
        try:
            data = guaxiao_store.load_all(u).get('videos', {}) or {}
            videos.update(data)
        except Exception:
            continue
    return videos


def _get_safe_base_from_old_sub(old_sub_dir_name: str, guaxiao_videos: dict) -> str:
    """从旧字幕子目录名查找对应的 safe_base。"""
    # 尝试在 guaxiao.json 中查找匹配的视频
    for vid_id, info in guaxiao_videos.items():
        name = info.get('name', '')
        base_name = os.path.splitext(name)[0] if name else ''
        safe_base = sanitize_metadata_base(base_name) if base_name else ''
        if safe_base and (safe_base == old_sub_dir_name or base_name == old_sub_dir_name):
            return safe_base
    # 回退：直接用 paths.sanitize_metadata_base 处理
    return sanitize_metadata_base(old_sub_dir_name)


def migrate_all_users() -> dict:
    """迁移所有用户的旧字幕到新路径。
    
    :return: {total: int, migrated: int, skipped: int, errors: int}
    """
    if not os.path.isdir(HUANCHUN_SUBTITLES_DIR):
        logger.info('旧字幕目录不存在，无需迁移: %s', HUANCHUN_SUBTITLES_DIR)
        return {'total': 0, 'migrated': 0, 'skipped': 0, 'errors': 0}
    
    guaxiao_videos = _load_guaxiao_videos_union()
    
    # 获取所有旧字幕子目录
    old_sub_dirs = []
    for entry in os.listdir(HUANCHUN_SUBTITLES_DIR):
        sub_path = os.path.join(HUANCHUN_SUBTITLES_DIR, entry)
        if os.path.isdir(sub_path):
            old_sub_dirs.append((entry, sub_path))
    
    total = len(old_sub_dirs)
    migrated = 0
    skipped = 0
    errors = 0
    
    for dir_name, dir_path in old_sub_dirs:
        try:
            # 查找该目录下的字幕文件
            sub_files = [f for f in os.listdir(dir_path) if os.path.isfile(os.path.join(dir_path, f)) and _is_subtitle_file(f)]
            if not sub_files:
                skipped += 1
                continue
            
            # 尝试确定 safe_base
            safe_base = _get_safe_base_from_old_sub(dir_name, guaxiao_videos)
            
            # 遍历所有用户，查找匹配的 video_Metadata
            target_dir = None
            if os.path.isdir(JOIN_USER_DATA_DIR):
                for username in os.listdir(JOIN_USER_DATA_DIR):
                    user_meta_dir = os.path.join(JOIN_USER_DATA_DIR, username, 'video_Metadata')
                    if os.path.isdir(user_meta_dir) and safe_base in os.listdir(user_meta_dir):
                        target_dir = os.path.join(user_meta_dir, safe_base, 'subtitles')
                        break
            
            if not target_dir:
                # 无法确定目标用户，尝试用第一个可用用户
                try:
                    first_user = os.listdir(JOIN_USER_DATA_DIR)[0] if os.path.isdir(JOIN_USER_DATA_DIR) else None
                    if first_user:
                        target_dir = os.path.join(JOIN_USER_DATA_DIR, first_user, 'video_Metadata', safe_base, 'subtitles')
                except Exception:
                    pass
            
            if not target_dir:
                skipped += 1
                continue
            
            os.makedirs(target_dir, exist_ok=True)
            
            # 复制文件
            for fname in sub_files:
                src = os.path.join(dir_path, fname)
                dst = os.path.join(target_dir, fname)
                if not os.path.exists(dst):
                    shutil.copy2(src, dst)
                    logger.info('迁移字幕: %s -> %s', src, dst)
                else:
                    logger.info('目标已存在，跳过: %s', dst)
            
            migrated += 1
            logger.info('字幕目录迁移完成: %s -> %s (共 %d 个文件)', dir_name, target_dir, len(sub_files))
            
        except Exception as e:
            logger.warning('迁移字幕目录 %s 失败: %s', dir_name, e)
            errors += 1
    
    logger.info('字幕迁移完成: 总计 %d, 已迁移 %d, 跳过 %d, 错误 %d', total, migrated, skipped, errors)
    return {'total': total, 'migrated': migrated, 'skipped': skipped, 'errors': errors}


if __name__ == '__main__':
    logging.basicConfig(level=logging.INFO, format='%(asctime)s [%(name)s] %(levelname)s: %(message)s')
    result = migrate_all_users()
    print(json.dumps(result, ensure_ascii=False, indent=2))