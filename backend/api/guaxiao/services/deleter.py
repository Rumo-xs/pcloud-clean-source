"""视频删除服务：原文件安全删除 + 元数据目录清理 + 库存投影失效。

FR-8 合规：services 层 0 Flask 导入；所有磁盘写操作集中在本模块，
routes 层只做参数校验与调用编排。

职责边界（单一职责）：
- 删除「原视频文件」→ TrashManager 移入回收站（优先）或直接删除（fallback）；
- 删除「元数据目录」→ iter_metadata_dirs 候选目录全扫（兼容历史未截断长名目录）；
- 清理「库存投影」→ 由调用方（routes）调 store.delete_video_record/delete_video_file。

三重安全校验（全部通过才允许删原文件）：
1. FileManager.resolve_path 解析出的绝对路径必须落在用户授权根内；
2. UserManager.check_path_allowed（由 routes 层传入已解析的 real_path）；
3. root_accessible 判定存储根在线（离线时拒绝，避免误判"文件不存在"）。
"""
import os
import glob
import shutil
import logging

from src.base.paths import (
    metadata_base_candidates, sanitize_metadata_base, user_video_metadata_dir,
)

logger = logging.getLogger('guaxiao')


def _dir_size(path):
    """统计目录占用字节数（失败返回 0）。"""
    total = 0
    try:
        for root, _dirs, files in os.walk(path):
            for fn in files:
                try:
                    total += os.path.getsize(os.path.join(root, fn))
                except OSError:
                    continue
    except OSError:
        pass
    return total


def collect_metadata_dirs(username, rel_path, vid_name=''):
    """收集该视频对应的全部元数据目录（候选目录全扫）。

    历史上有两套目录名并存：未截断全名目录 与 sanitize_metadata_base 截断目录
    （实测 195 组并存）。只删单一目录会留下残留，故必须按候选顺序全扫。

    ⚠ 必须用「原名」调用 metadata_base_candidates：若先用 sanitize 截断再传进去，
    截断名已是 ≤50 字符，candidates 只会返回截断名一项，长名旧目录就漏掉了
    （实测踩过：1138 条元数据里 662 条长名目录删不掉）。

    ⚠ 视频页/数据表的 vid_id 可能是 '@0/子目录/真名.mp4' 形态，末段才是真名；
    长名视频的元数据目录也可能按「第 1/2/3 层文件名」任一命名，故每个目录段
    都纳入候选，避免漏删。

    :return: [(目录名, 绝对路径, 占用字节)]，仅含实际存在的目录。
    """
    bases = []
    for src in (vid_name, rel_path):
        if not src:
            continue
        norm = str(src).replace('\\', '/')
        for title in norm.split('/'):
            stem = os.path.splitext(title)[0]
            if stem and stem not in bases:
                bases.append(stem)
    if not bases:
        return []
    cands = set()
    for base in bases:
        # metadata_base_candidates 返回「候选目录名字符串列表」（不是 (name, path) 元组）；
        # 目录绝对路径须按 username 自行拼接，故走 user_video_metadata_dir。
        for cand in metadata_base_candidates(base):
            if cand:
                cands.add((cand, os.path.abspath(
                    user_video_metadata_dir(username, cand))))
    seen, out = set(), []
    for cand, mdir in sorted(cands):
        if mdir in seen or not os.path.isdir(mdir):
            continue
        seen.add(mdir)
        out.append((cand, mdir, _dir_size(mdir)))
    return out


def preview_delete(username, rel_path, vid_name='', real_path=None):
    """删除前预览：列出将删除的原文件与元数据目录及其大小（只读，不动磁盘）。"""
    file_info = None
    if real_path and os.path.isfile(real_path):
        try:
            file_info = {'path': real_path, 'size': os.path.getsize(real_path)}
        except OSError:
            file_info = {'path': real_path, 'size': 0}
    dirs = collect_metadata_dirs(username, rel_path, vid_name)
    return {
        'file': file_info,
        'dirs': [{'name': c, 'path': p, 'size': s} for c, p, s in dirs],
        'total_bytes': (file_info['size'] if file_info else 0) + sum(s for _, _, s in dirs),
    }


def delete_one_metadata_dir(path):
    """删除单个已解析的元数据目录（shutil.rmtree）。返回 (ok, freed_bytes)。"""
    if not path or not os.path.isdir(path):
        return False, 0
    size = _dir_size(path)
    try:
        shutil.rmtree(path)
        return True, size
    except OSError as e:
        logger.warning('删除元数据目录失败 %s: %s', path, e)
        return False, 0


def delete_original_file(real_path, original_rel_path, trash_manager=None):
    """删除原视频文件：优先移入回收站（可恢复），回收站不可用时直接删除。

    调用方必须已完成 resolve_path + check_path_allowed 校验。
    :return: (ok, freed_bytes, via_trash, error)
    """
    if not real_path or not os.path.isfile(real_path):
        return False, 0, False, '文件不存在或不是文件'
    try:
        size = os.path.getsize(real_path)
    except OSError:
        size = 0
    if trash_manager is not None:
        try:
            ok, result = trash_manager.move_to_trash(
                real_path, original_path=original_rel_path or real_path)
            if ok:
                return True, size, True, None
            logger.warning('移入回收站失败(%s)，改用直接删除: %s', result, real_path)
        except Exception as e:  # 回收站异常不应阻塞删除主流程
            logger.warning('移入回收站异常 %s: %s', real_path, e)
    try:
        os.remove(real_path)
        return True, size, False, None
    except OSError as e:
        logger.error('删除原视频文件失败 %s: %s', real_path, e)
        return False, size, False, str(e)


def delete_video_assets(username, entries, trash_manager=None, delete_files=True):
    """批量删除视频资产（原文件 + 元数据目录）。

    :param entries: [{'rel_path': str, 'name': str, 'real_path': str|None}, ...]
                    real_path 必须已由调用方通过 FileManager.resolve_path 解析并校验。
    :param delete_files: False 时只删元数据目录，保留原文件。
    :return: 明细 dict（原文件/目录/字节/错误）
    """
    files_deleted, dirs_deleted, freed_bytes = [], [], 0
    files_skipped, errors = [], []
    for ent in entries:
        rel_path = ent.get('rel_path') or ''
        name = ent.get('name') or rel_path
        real_path = ent.get('real_path')

        if delete_files:
            if not real_path:
                files_skipped.append({'path': rel_path, 'reason': '未解析到物理文件'})
            else:
                try:
                    ok, size, via_trash, err = delete_original_file(
                        real_path, rel_path, trash_manager)
                except Exception as e:  # 单项异常不得中断整批
                    ok, size, via_trash, err = False, 0, False, str(e)
                if ok:
                    files_deleted.append({'path': real_path, 'size': size,
                                          'via_trash': via_trash})
                    freed_bytes += size
                else:
                    errors.append({'path': rel_path, 'error': err or '删除失败'})

        # 每个视频的候选目录集合独立解析并逐个删除；单个失败不中断其余项
        try:
            dir_list = collect_metadata_dirs(username, rel_path, name)
        except Exception as e:
            dir_list = []
            errors.append({'path': rel_path, 'error': f'元数据目录探测失败: {e}'})
        for _cand, mdir, _sz in dir_list:
            ok, size = delete_one_metadata_dir(mdir)
            if ok:
                dirs_deleted.append(mdir)
                freed_bytes += size
            else:
                errors.append({'path': mdir, 'error': '元数据目录删除失败或已不存在'})

    return {
        'files_deleted': files_deleted,
        'files_skipped': files_skipped,
        'dirs_deleted': dirs_deleted,
        'freed_bytes': freed_bytes,
        'errors': errors,
    }


def cleanup_orphan_metadata(username, keep_rel_paths):
    """清理已无对应视频的孤儿子目录（可选增强，当前未接线）。

    仅删除 video_Metadata 下不属于 keep_rel_paths 任一基名的首层目录。
    """
    from src.base.paths import META_DIR
    user_dir = os.path.join(META_DIR, username)
    if not os.path.isdir(user_dir):
        return []
    kept = set()
    for rp in keep_rel_paths:
        base = os.path.splitext(os.path.basename(rp or ''))[0]
        if base:
            kept.add(base)
            kept.add(sanitize_metadata_base(base))
    removed = []
    try:
        for name in os.listdir(user_dir):
            full = os.path.join(user_dir, name)
            if not os.path.isdir(full) or name in kept:
                continue
            if any(name.startswith(k + '_') for k in kept if k):
                continue
            ok, _sz = delete_one_metadata_dir(full)
            if ok:
                removed.append(full)
    except OSError as e:
        logger.warning('清理孤儿元数据目录失败: %s', e)
    return removed
