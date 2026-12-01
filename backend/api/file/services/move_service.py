"""文件移动/复制执行器：物理搬运 + 元数据跟随，异步任务 + 进度查询。

为什么异步：跨根（往往跨盘）移动几个 GB 的视频时 `shutil.move` 是
「copy2 + 删源」，单线程同步会把 HTTP 请求挂几分钟，前端看起来像卡死。
这里改为「立即返回 job_id + 前端轮询进度」，物理搬运在后台线程完成。

路径模型（务必理解后再改）：
  · 前端路径 = `@<idx>/子目录/文件名`，idx 是 user.allowed_paths 的下标；
    单根用户没有前缀（历史形态）。
  · 新路径**不推断**，而是由「目标绝对路径」反推（abs_to_rel）——这样
    单根/多根、根目录本身/深层子目录都能得到唯一正确形态。

元数据迁移见 services/relocate.py（逐域容错，失败不阻断物理结果）。
"""
import os
import shutil
import threading
import time
import uuid
import logging

from backend.core.core.file.file_manager import FileManager
from backend.core.base.storage import path_keys
from backend.api.file.services.relocate import relocate_metadata

logger = logging.getLogger('file_move')

_JOBS = {}
_JOBS_LOCK = threading.Lock()
_JOB_TTL = 3600.0      # 任务记录保留 1 小时（足够前端轮询到结果）
_MAX_ERRORS = 50       # 单个任务最多保留的错误明细


class MoveError(Exception):
    """单条移动失败（可展示给用户的明确原因）。"""


def _prune(now=None):
    now = now or time.time()
    with _JOBS_LOCK:
        for jid in [j for j, v in _JOBS.items()
                    if now - (v.get('updated_at') or now) > _JOB_TTL]:
            _JOBS.pop(jid, None)


def get_job(job_id):
    with _JOBS_LOCK:
        job = _JOBS.get(job_id)
        return dict(job) if job else None


def _update(job_id, **fields):
    with _JOBS_LOCK:
        job = _JOBS.get(job_id)
        if not job:
            return
        job.update(fields)
        job['updated_at'] = time.time()


def _fail(job_id, path, reason):
    with _JOBS_LOCK:
        job = _JOBS.get(job_id)
        if not job:
            return
        job['failed'] += 1
        job['done'] += 1
        if len(job['errors']) < _MAX_ERRORS:
            job['errors'].append({'path': path, 'error': reason})
        job['updated_at'] = time.time()


def _ok(job_id, moved=1):
    with _JOBS_LOCK:
        job = _JOBS.get(job_id)
        if not job:
            return
        job['moved'] += moved
        job['done'] += 1
        job['updated_at'] = time.time()


def abs_to_rel(user_info, abs_path):
    """由绝对路径反推前端相对路径（含 '@<idx>/' 前缀；单根用户无前缀）。"""
    allowed = FileManager._get_allowed_paths(user_info)
    ap = os.path.abspath(abs_path)
    for i, base in enumerate(allowed):
        ab = os.path.abspath(base)
        if ap == ab:
            rel = ''
        elif ap.startswith(ab + os.sep):
            rel = os.path.relpath(ap, ab).replace('\\', '/')
        else:
            continue
        if len(allowed) > 1:
            return f'@{i}/{rel}' if rel else f'@{i}'
        return rel
    return None


def root_label_of(user_info, abs_path):
    """目标路径所属根的标签（目录名），用于更新 video_files.root / unified_files.root。"""
    allowed = FileManager._get_allowed_paths(user_info)
    ap = os.path.abspath(abs_path)
    best = None
    for base in allowed:
        ab = os.path.abspath(base)
        if ap == ab or ap.startswith(ab + os.sep):
            if best is None or len(ab) > len(best):
                best = ab
    return path_keys.root_label_from_abs(best) if best else None


def _is_inside(child_abs, parent_abs):
    c = os.path.abspath(child_abs)
    p = os.path.abspath(parent_abs)
    return c == p or c.startswith(p + os.sep)


def _physical(src, dst, kind):
    """物理搬运。move 先试同卷 rename（瞬时），失败再回退跨卷复制。"""
    if kind == 'copy':
        if os.path.isdir(src):
            shutil.copytree(src, dst)
        else:
            shutil.copy2(src, dst)
        return
    try:
        os.replace(src, dst)
    except OSError:
        shutil.move(src, dst)


def _precheck(user_info, um, username, src_rel, dest_abs):
    """单条操作的同步预检：把能立刻判定的错误在 202 之前返回给用户。

    只对单条生效 —— 批量场景里"部分成功"是正常语义，必须交给任务逐条报告。
    """
    src_abs = FileManager.resolve_path(user_info, src_rel)
    if not src_abs or not os.path.exists(src_abs):
        return '源文件不存在', 404
    if not um.check_path_allowed(username, src_abs):
        return '无权操作该路径', 403
    name = os.path.basename(src_abs.rstrip('\\/'))
    if not name:
        return '无法识别文件名', 400
    dst_abs = os.path.join(dest_abs, name)
    if os.path.abspath(dst_abs) == os.path.abspath(src_abs):
        return '源与目标位置相同', 400
    if _is_inside(dst_abs, src_abs):
        return '不能移动到自身或其子目录', 400
    if os.path.exists(dst_abs):
        return '目标位置已存在同名项', 409
    return None, 0


def start_job(kind, username, user_info, um, udm, paths, dest_rel):
    """创建并启动任务，返回 (job_id, error)。error 非空表示参数/权限校验没过。"""
    _prune()
    allowed = FileManager._get_allowed_paths(user_info)
    dest_rel = (dest_rel or '').strip()
    if len(allowed) > 1 and not dest_rel:
        return None, '请选择目标根目录'
    dest_abs = FileManager.resolve_path(user_info, dest_rel)
    if not dest_abs or not os.path.isdir(dest_abs):
        return None, '目标目录不存在'
    if not um.check_path_allowed(username, dest_abs):
        return None, '无权操作目标目录'
    paths = [p for p in (paths or []) if p]
    if not paths:
        return None, '缺少要处理的路径'
    if len(paths) == 1:
        err, _code = _precheck(user_info, um, username, paths[0], dest_abs)
        if err:
            return None, err

    job_id = uuid.uuid4().hex[:12]
    with _JOBS_LOCK:
        _JOBS[job_id] = {
            'id': job_id,
            'owner': username,
            'kind': kind,
            'status': 'running',
            'dest': dest_rel,
            'dest_abs': dest_abs,
            'total': len(paths),
            'done': 0,
            'moved': 0,
            'failed': 0,
            'current': '',
            'errors': [],
            'started_at': time.time(),
            'updated_at': time.time(),
        }
    t = threading.Thread(
        target=_run, name=f'fm-{kind}-{job_id}', daemon=True,
        args=(job_id, kind, username, user_info, um, udm, paths, dest_rel))
    t.start()
    return job_id, None


def _run(job_id, kind, username, user_info, um, udm, paths, dest_rel):
    dest_abs = FileManager.resolve_path(user_info, dest_rel)
    try:
        new_root = root_label_of(user_info, dest_abs)
        for src_rel in paths:
            _update(job_id, current=src_rel)
            try:
                src_abs = FileManager.resolve_path(user_info, src_rel)
                if not src_abs or not os.path.exists(src_abs):
                    raise MoveError('源文件不存在')
                if not um.check_path_allowed(username, src_abs):
                    raise MoveError('无权操作该路径')
                name = os.path.basename(src_abs.rstrip('\\/'))
                if not name:
                    raise MoveError('无法识别文件名')
                dst_abs = os.path.join(dest_abs, name)
                if _is_inside(dst_abs, src_abs):
                    raise MoveError('不能移动到自身或其子目录')
                if os.path.exists(dst_abs):
                    raise MoveError('目标位置已存在同名项')
                is_dir = os.path.isdir(src_abs)

                _physical(src_abs, dst_abs, kind)

                new_rel = abs_to_rel(user_info, dst_abs)
                if not new_rel:
                    raise MoveError('目标路径不在允许目录内（元数据未迁移）')
                stats, errs = relocate_metadata(
                    username, udm, src_rel, new_rel,
                    is_dir=is_dir, new_root=new_root, copy=(kind == 'copy'))
                if errs:
                    logger.warning('文件已%s但元数据部分未跟随: %s -> %s (%s)',
                                   '复制' if kind == 'copy' else '移动',
                                   src_rel, new_rel, '; '.join(errs))
                logger.info('[%s] user=%s %s -> %s meta=%s',
                            '复制' if kind == 'copy' else '移动',
                            username, src_rel, new_rel, stats)
                _ok(job_id)
            except Exception as e:  # noqa: BLE001 —— 单条失败不影响其余
                if not isinstance(e, MoveError):
                    logger.exception('移动/复制异常: %s', src_rel)
                _fail(job_id, src_rel, str(e) or '未知错误')
        _update(job_id, status='done', current='', finished_at=time.time())
    except Exception as e:  # noqa: BLE001
        logger.exception('移动任务整体失败 job=%s', job_id)
        _update(job_id, status='error', error=str(e), finished_at=time.time())
