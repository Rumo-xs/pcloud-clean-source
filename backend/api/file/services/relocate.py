"""文件移动/复制后的元数据迁移编排。

一个文件在 pcloud 里被至少 5 处「按路径键」记录引用，任一漏迁都不会报错，
只会表现为「文件搬过去了，但卡片没元数据 / 进度归零 / 书架里消失」：

  1. guaxiao_videos.key + video_files.rel_path     —— 刮削事实源 + 扫描快照
  2. unified_files / scraped_metadata / user_progress —— 各域列表的数据源
  3. books.path + reading_progress.path + Bookmetadata/ 目录 —— 书架域独立库
  4. user_data 的 play_progress / play_counts / recent / favorites /
     playlists / unsupported_codecs —— 播放进度、收藏、播放列表
  5. 视频元数据目录（video_Metadata/<basename>/）—— 按文件名组织，跨目录移动
     不需要搬；但**改名**会失效（改名链路另行处理，不在移动语义内）

容错策略：逐域独立 try，单域失败只记录错误不阻断其他域 —— 物理文件已经搬完，
此时最坏的结果是"部分元数据没跟上"，而整段回滚反而会让文件消失。
"""
import logging

logger = logging.getLogger('file_relocate')


def relocate_metadata(username, udm, old_rel, new_rel, is_dir=False,
                      new_root=None, copy=False):
    """把 old_rel 上的全部元数据迁移/复制到 new_rel。

    Args:
        username: 用户（元数据全部按用户隔离）
        udm: UserDataManager 实例（由调用方从 app.config 取出后传入，避免 Flask 依赖）
        old_rel / new_rel: 旧/新相对路径（含 '@<idx>/' 前缀形态）
        is_dir: 目录移动（按前缀批量迁移子文件）
        new_root: 跨根时的新根标签（video_files.root / unified_files.root）
        copy: True 为复制语义（保留旧记录，新增一份）

    Returns:
        (stats, errors) —— stats 为各域迁移条数，errors 为失败域描述列表
    """
    stats = {}
    errors = []
    if not (old_rel and new_rel) or old_rel == new_rel:
        return stats, errors

    # 1) 视频域：刮削事实源 + 扫描快照
    try:
        from backend.core.core.guaxiao import store as gstore
        stats['video'] = gstore.relocate_video_paths(
            username, old_rel, new_rel, is_dir=is_dir, new_root=new_root, copy=copy)
    except Exception as e:  # noqa: BLE001 —— 单域失败不阻断
        logger.exception('视频元数据迁移失败 user=%s %s -> %s', username, old_rel, new_rel)
        errors.append(f'视频元数据: {e}')

    # 2) 统一库存（所有域的视频/书籍/漫画/音频列表数据源）
    try:
        from backend.core.base.storage import unified_inventory as ui
        stats['unified'] = ui.relocate_paths(
            username, old_rel, new_rel, is_dir=is_dir, new_root=new_root, copy=copy)
    except Exception as e:  # noqa: BLE001
        logger.exception('统一库存迁移失败 user=%s %s -> %s', username, old_rel, new_rel)
        errors.append(f'统一库存: {e}')

    # 3) 书架域：books / reading_progress / 元数据 JSON 目录
    try:
        from backend.api.books.services import meta_service
        stats['books'] = meta_service.relocate_paths(
            username, old_rel, new_rel, is_dir=is_dir, copy=copy)
    except Exception as e:  # noqa: BLE001
        logger.exception('书架元数据迁移失败 user=%s %s -> %s', username, old_rel, new_rel)
        errors.append(f'书架元数据: {e}')

    # 4) 用户数据 JSON：进度 / 计数 / 收藏 / 最近 / 播放列表
    try:
        if udm is not None:
            stats['user_data'] = udm.relocate_paths(
                username, old_rel, new_rel, is_dir=is_dir, copy=copy)
    except Exception as e:  # noqa: BLE001
        logger.exception('用户数据迁移失败 user=%s %s -> %s', username, old_rel, new_rel)
        errors.append(f'播放进度/收藏: {e}')

    if errors:
        logger.warning('元数据迁移部分失败 user=%s %s -> %s : %s',
                       username, old_rel, new_rel, '; '.join(errors))
    else:
        logger.info('元数据已随文件迁移 user=%s %s -> %s stats=%s',
                    username, old_rel, new_rel, stats)
    return stats, errors
