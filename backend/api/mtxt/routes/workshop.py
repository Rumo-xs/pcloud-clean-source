"""mtxt workshop 路由：加工坊主入口，定义 mtxt_bp 实例。

负责：任务提交、任务列表、任务状态、任务取消/删除、引擎列表。
FR-8 合规：routes 层不直接做识别/VAD/打包，下沉 services。
"""
from __future__ import annotations

import json
import os
import logging

from flask import Blueprint, request, session, jsonify, send_file, current_app

from src.base.paths import JOIN_USER_DATA_DIR, user_mtxt_dir, user_mtxt_proofreading_memory_file
from src.control.security.decorators import require_login
from src.control.security.csrf import validate_csrf
from src.core.file.file_manager import FileManager

from backend.core.core.task.mtxt_task import get_task_queue
from backend.core.core.mtxt.recognizer import list_available_engines

_log = logging.getLogger('mtxt_route')

# ===== 唯一 mtxt_bp 实例 =====
mtxt_bp = Blueprint('mtxt', __name__)


def _user_mtxt_dir(username: str) -> str:
    """用户 mtxt 成品输出目录。"""
    d = user_mtxt_dir(username)
    os.makedirs(d, exist_ok=True)
    return d


def _resolve_user_path(rel_path: str, expect_file: bool = True) -> str | None:
    """把前端传来的相对路径（可能是 @i/xxx/yyy 形式）解析为真实物理路径。

    支持两种输入：
    1. 绝对路径：直接返回（若存在）
    2. 相对路径或带 @i 前缀：通过 FileManager.resolve_path 解析
    expect_file=True 校验文件存在；False 校验目录存在。
    返回 None 表示解析失败或无权访问。
    """
    if not rel_path:
        return None
    # 绝对路径直接返回（兼容旧调用）
    if os.path.isabs(rel_path):
        if expect_file and os.path.isfile(rel_path):
            return rel_path
        if not expect_file and os.path.isdir(rel_path):
            return rel_path
    # 通过 FileManager 解析（支持 @0/sub/path 形式）
    username = session.get('username', '')
    if not username:
        return None
    um = current_app.config.get('USER_MANAGER')
    if um is None:
        return None
    user_info = um.get_user_info(username)
    if not user_info:
        return None
    try:
        real = FileManager.resolve_path(user_info, rel_path)
        if not real:
            return None
        exists_ok = os.path.isfile(real) if expect_file else os.path.isdir(real)
        if exists_ok:
            # 二次校验：路径必须在用户允许范围内
            if um.check_path_allowed(username, real):
                return real
        return None
    except Exception as e:
        _log.warning('解析路径失败 rel=%s err=%s', rel_path, e)
        return None


@mtxt_bp.route('/api/mtxt/engines', methods=['GET'])
@require_login
def list_engines():
    """列出可用识别引擎（统一引擎视图，供加工坊重建下拉）。

    返回 engines(引擎 id 数组)/labels(id→显示名)/default(有声小说默认引擎，
    由「设置-识别与模型」写入 server_config.mtxt_default_engine，缺失回退 auto)。
    """
    from src.base.config.config_manager import ConfigManager
    engines = list_available_engines()
    cfg = ConfigManager().get_server_config()
    default = (cfg.get('mtxt_default_engine') or 'auto').strip() or 'auto'
    if default not in engines and default != 'auto':
        default = 'auto'
    # 标签与中心页一致（避免加工坊与统一中心文案漂移）
    from backend.api.aihub.catalog import mtxt_engine_labels
    return jsonify({
        'success': True,
        'engines': engines,
        'default': default,
        'labels': mtxt_engine_labels(),
    })


@mtxt_bp.route('/api/mtxt/tasks', methods=['GET'])
@require_login
def list_tasks():
    """列出当前用户的识别任务。

    为 done 状态任务额外返回 rel_path 字段（@i/sub/path/file.mtxt），
    前端用此字段构造 reader URL，支持自定义输出目录。
    """
    from backend.api.mtxt.routes.reader import _abs_to_user_rel, _get_user_info
    limit = request.args.get('limit', 50, type=int)
    offset = request.args.get('offset', 0, type=int)
    if limit < 1:
        limit = 50
    if limit > 500:
        limit = 500
    if offset < 0:
        offset = 0
    q = get_task_queue()
    tasks = q.list_tasks(limit=limit, offset=offset)
    total = q.count_tasks()
    failed_count = q.count_failed()
    _, user_info = _get_user_info()
    if user_info:
        for t in tasks:
            if t.get('status') == 'done' and t.get('output_path'):
                t['rel_path'] = _abs_to_user_rel(t['output_path'], user_info)
    return jsonify({'success': True, 'tasks': tasks, 'total': total, 'failed_count': failed_count})


@mtxt_bp.route('/api/mtxt/task/<task_id>', methods=['GET'])
@require_login
def get_task(task_id: str):
    """查询单个任务状态。"""
    task = get_task_queue().get_task(task_id)
    if not task:
        return jsonify({'success': False, 'error': '任务不存在'}), 404
    return jsonify({'success': True, 'task': task.to_dict()})


@mtxt_bp.route('/api/mtxt/submit', methods=['POST'])
@require_login
@validate_csrf
def submit_task():
    """提交识别任务。

    参数（JSON）:
    - audio_path: 源音频路径（必填，支持 @i/sub/path 相对路径或绝对路径）
    - title: 书名（可选，默认取文件名）
    - engine: 识别引擎 auto/funasr/whisper/cloud_api（可选）
    - mode: 存储模式 1=zip+sqlite, 2=sqlite+blob（可选，默认 1）
    - output_name: 输出文件名（可选，不含扩展名）
    - output_dir: 输出目录（可选，@i/sub/path 形式，留空则用用户默认 mtxt 目录）
    - language: 识别语言 auto/zh/ja/en/ko/...（可选，默认 auto）
    - paragraph_silence_ms: 段落分割静音阈值（毫秒，可选，默认 1500）
    - paragraph_max_sentences: 段落最大句数（可选，默认 5）
    """
    data = request.get_json(silent=True) or {}
    audio_path_raw = data.get('audio_path', '').strip()
    if not audio_path_raw:
        return jsonify({'success': False, 'error': '缺少 audio_path'}), 400

    # 解析为真实物理路径（FileSelector 返回的是 @i/sub/path 相对路径）
    audio_path = _resolve_user_path(audio_path_raw)
    if not audio_path:
        return jsonify({'success': False, 'error': '音频文件不存在或无权访问: ' + audio_path_raw}), 404

    username = session.get('username', 'user')
    title = data.get('title', '').strip() or os.path.splitext(os.path.basename(audio_path))[0]
    engine = data.get('engine', 'auto')
    mode = int(data.get('mode', 1))
    output_name = data.get('output_name', '').strip() or title
    # 清理输出文件名
    output_name = ''.join(c for c in output_name if c not in r'\/:*?"<>|')

    # 输出目录：用户自定义时校验；留空用默认 mtxt 目录
    output_dir_raw = data.get('output_dir', '').strip()
    if output_dir_raw:
        output_dir = _resolve_user_path(output_dir_raw, expect_file=False)
        if not output_dir:
            return jsonify({'success': False, 'error': '输出目录不存在或无权访问: ' + output_dir_raw}), 404
    else:
        output_dir = _user_mtxt_dir(username)
    output_path = os.path.join(output_dir, f'{output_name}.mtxt')

    # v2 参数：识别语言、段落划分、繁转简
    language = data.get('language', 'auto').strip() or 'auto'
    paragraph_silence_ms = int(data.get('paragraph_silence_ms', 1500))
    paragraph_max_sentences = int(data.get('paragraph_max_sentences', 5))
    auto_t2s = bool(data.get('auto_t2s', False))
    # 范围校验
    if paragraph_silence_ms < 200 or paragraph_silence_ms > 10000:
        paragraph_silence_ms = 1500
    if paragraph_max_sentences < 1 or paragraph_max_sentences > 50:
        paragraph_max_sentences = 5

    task_id = get_task_queue().submit(
        audio_path=audio_path,
        output_path=output_path,
        title=title,
        engine=engine,
        mode=mode,
        language=language,
        paragraph_silence_ms=paragraph_silence_ms,
        paragraph_max_sentences=paragraph_max_sentences,
        auto_t2s=auto_t2s,
        username=username,
    )

    # 自动记忆用户上次选择的转写参数（语言/输出目录/段落划分/繁转简）
    # 下次打开加工坊时回显，减少重复设置
    try:
        from src.base.config.config_manager import ConfigManager
        cfg_mgr = ConfigManager()
        cfg = cfg_mgr.get_server_config()
        cfg['mtxt_workshop_defaults'] = {
            'language': language,
            'output_dir': output_dir_raw,
            'paragraph_silence_ms': paragraph_silence_ms,
            'paragraph_max_sentences': paragraph_max_sentences,
            'auto_t2s': auto_t2s,
        }
        cfg_mgr.save_server_config(cfg)
    except Exception as e:
        _log.warning('保存加工坊默认参数失败: %s', e)

    return jsonify({'success': True, 'task_id': task_id})


@mtxt_bp.route('/api/mtxt/workshop/defaults', methods=['GET'])
@require_login
def get_workshop_defaults():
    """获取用户上次提交任务时记忆的转写参数。

    返回：{language, output_dir, paragraph_silence_ms, paragraph_max_sentences, auto_t2s}
    无记忆时返回默认值。
    """
    defaults = {
        'language': 'auto',
        'output_dir': '',
        'paragraph_silence_ms': 1500,
        'paragraph_max_sentences': 5,
        'auto_t2s': False,
    }
    try:
        from src.base.config.config_manager import ConfigManager
        cfg = ConfigManager().get_server_config()
        saved = cfg.get('mtxt_workshop_defaults', {})
        if isinstance(saved, dict):
            defaults.update({
                'language': str(saved.get('language', 'auto')) or 'auto',
                'output_dir': str(saved.get('output_dir', '')),
                'paragraph_silence_ms': int(saved.get('paragraph_silence_ms', 1500)),
                'paragraph_max_sentences': int(saved.get('paragraph_max_sentences', 5)),
                'auto_t2s': bool(saved.get('auto_t2s', False)),
            })
    except Exception as e:
        _log.warning('读取加工坊默认参数失败: %s', e)
    return jsonify({'success': True, 'defaults': defaults})


@mtxt_bp.route('/api/mtxt/task/<task_id>/cancel', methods=['POST'])
@require_login
@validate_csrf
def cancel_task(task_id: str):
    """取消任务。"""
    ok = get_task_queue().cancel(task_id)
    if not ok:
        return jsonify({'success': False, 'error': '任务无法取消（可能已完成或不存在）'}), 400
    return jsonify({'success': True})


@mtxt_bp.route('/api/mtxt/workshop/concurrency', methods=['GET'])
@require_login
def get_concurrency():
    """获取任务队列并发配置与实时统计。

    返回：
    - concurrency: 当前并发数
    - max_concurrency / min_concurrency: 上下限
    - alive_workers: 活跃 worker 线程数
    - pending_tasks: 等待中任务数
    - running_tasks: 运行中任务数
    - queue_size: 队列剩余长度
    """
    q = get_task_queue()
    return jsonify({'success': True, 'stats': q.get_queue_stats()})


@mtxt_bp.route('/api/mtxt/workshop/concurrency', methods=['POST'])
@require_login
@validate_csrf
def set_concurrency():
    """设置任务队列并发数（1-8）。

    参数（JSON）:
    - concurrency: 目标并发数，超出范围自动夹取
    """
    data = request.get_json(silent=True) or {}
    raw = data.get('concurrency')
    try:
        n = int(raw)
    except (TypeError, ValueError):
        return jsonify({'success': False, 'error': 'concurrency 参数必须是整数'}), 400
    q = get_task_queue()
    actual = q.set_concurrency(n)
    return jsonify({'success': True, 'concurrency': actual, 'stats': q.get_queue_stats()})


@mtxt_bp.route('/api/mtxt/workshop/pause', methods=['POST'])
@require_login
@validate_csrf
def pause_queue():
    """暂停任务队列：不再领取新的待执行任务，正在执行的任务自然收尾。"""
    q = get_task_queue()
    q.pause()
    return jsonify({'success': True, 'stats': q.get_queue_stats()})


@mtxt_bp.route('/api/mtxt/workshop/resume', methods=['POST'])
@require_login
@validate_csrf
def resume_queue():
    """恢复任务队列：继续领取待执行任务。"""
    q = get_task_queue()
    q.resume()
    return jsonify({'success': True, 'stats': q.get_queue_stats()})


@mtxt_bp.route('/api/mtxt/task/<task_id>', methods=['DELETE'])
@require_login
@validate_csrf
def delete_task(task_id: str):
    """删除任务记录。"""
    ok = get_task_queue().delete_task(task_id)
    if not ok:
        return jsonify({'success': False, 'error': '任务无法删除（运行中或不存在）'}), 400
    return jsonify({'success': True})


@mtxt_bp.route('/api/mtxt/task/<task_id>/retry', methods=['POST'])
@require_login
@validate_csrf
def retry_task(task_id: str):
    """重试失败/取消的任务。

    清空错误状态并重新入队，保留原任务参数（音频路径/引擎/语言/段落划分等）。
    """
    ok = get_task_queue().retry_task(task_id)
    if not ok:
        return jsonify({'success': False, 'error': '任务无法重试（运行中/等待中/不存在）'}), 400
    return jsonify({'success': True})


@mtxt_bp.route('/api/mtxt/tasks/retry-failed', methods=['POST'])
@require_login
@validate_csrf
def retry_all_failed():
    """一键重试全部失败任务：普通任务走队列；书集子任务交给对应书集会话统一重试。

    书集重试会重置 merged 状态并重启 watcher，全部跑完后自动补齐合并。
    """
    q = get_task_queue()
    n = q.retry_all_failed()  # 普通任务
    # 书集失败子任务：按书集聚合后交给书集会话管理
    with q._lock:
        book_ids = sorted({t.book_id for t in q._tasks.values()
                           if t.book_id and t.status in ('error', 'canceled')})
    if book_ids:
        try:
            from backend.api.mtxt.services.arsm_book import get_book_store
            store = get_book_store()
            for bid in book_ids:
                before = sum(1 for e in (store.get(bid) or {}).get('episodes', [])
                             if e.get('status') in ('error', 'canceled'))
                store.retry_failed(bid)
                b2 = store.get(bid) or {}
                after = sum(1 for e in b2.get('episodes', [])
                            if e.get('status') in ('error', 'canceled'))
                n += max(0, before - after)
        except Exception as e:
            _log.warning('书集失败任务联动重试异常: %s', e)
    return jsonify({'success': True, 'retried': n, 'stats': q.get_queue_stats()})


def scan_mtxt_library(username: str, user_info) -> list[dict]:
    """扫描用户有声书库文件列表（路由 + 后台预热线程复用）。

    扫描策略：
    1. 从任务队列读取所有 done 任务的 output_path（覆盖自定义输出目录）
    2. 扫描默认 mtxt 目录（兜底，防止任务记录丢失）

    性能：单本/目录书元数据按 (mtime_ns,size) 指纹缓存（services/mtxt_library_cache），
    命中时直接复用已解析结果，跳过 MtxtReader 全量打开 —— 请求从每本 ~100ms
    降到几十 ms 级。仅文件新增/变化时解析一次。

    user_info 为 None（预热线程）时 rel_path 退化为 basename，仅供占位——
    缓存条目不存 rel_path，真实请求会按实际 user_info 重算，不影响展示。
    """
    from backend.api.mtxt.routes.reader import _abs_to_user_rel
    from backend.api.mtxt.services.mtxt_reader import MtxtReader
    from backend.api.mtxt.services.mtxt_library_cache import (
        load_cache, save_cache, fingerprint, drop_stale,
    )

    mtxt_dir = _user_mtxt_dir(username)
    seen_paths = set()      # 去重（绝对路径小写）
    seen_books = {}         # 已识别目录书（abs 小写）
    seen_book_files = set() # 已归属目录书的子文件（abs 小写）
    keep_paths: list[str] = []   # 实际存在的条目载体（用于缓存清理）
    cache = load_cache(username)
    cache_dirty = False
    files = []

    def _rel(path: str) -> str:
        return _abs_to_user_rel(path, user_info)

    def _add_file(abs_path: str):
        """读取 mtxt 元数据并加入列表（缓存优先）。"""
        nonlocal cache_dirty
        norm = os.path.abspath(abs_path).lower()
        if norm in seen_paths:
            return
        if not os.path.isfile(abs_path):
            return
        seen_paths.add(norm)
        keep_paths.append(abs_path)
        name = os.path.basename(abs_path)

        # 缓存命中：文件未变 → 直接用缓存条目（补算 rel_path）
        cached = None
        # 命中判定需要读取 mtime，仍轻量；失败文件条目同样缓存避免每请求重试
        try:
            from backend.api.mtxt.services.mtxt_library_cache import get_item
            cached = get_item(abs_path, cache)
        except Exception:
            cached = None
        if cached is not None:
            cached['rel_path'] = _rel(abs_path)
            files.append(cached)
            return

        try:
            reader = MtxtReader(abs_path)
            meta = reader.get_metadata()
            chapters = reader.get_chapters()
            tracks = reader.get_tracks()
            files.append({
                'filename': name,
                'rel_path': _rel(abs_path),
                'path': abs_path,
                'title': meta.get('title', name[:-5]),
                'duration_ms': int(meta.get('duration_ms', 0)),
                'engine': meta.get('engine', ''),
                'created_at': int(meta.get('created_at', 0)),
                'chapter_count': len(chapters),
                'track_count': len(tracks),
                'size_bytes': os.path.getsize(abs_path),
            })
            reader.close()
            # 写缓存（file 本身为指纹；缓存不含 rel_path，避免映射过期）
            cache.setdefault('entries', {})[norm] = {
                'fp': fingerprint(abs_path),
                'item': {
                    'filename': name, 'path': abs_path,
                    'title': meta.get('title', name[:-5]),
                    'duration_ms': int(meta.get('duration_ms', 0)),
                    'engine': meta.get('engine', ''),
                    'created_at': int(meta.get('created_at', 0)),
                    'chapter_count': len(chapters),
                    'track_count': len(tracks),
                    'size_bytes': os.path.getsize(abs_path),
                },
            }
            cache_dirty = True
        except Exception as e:
            _log.warning('读取 mtxt 文件失败 %s: %s', name, e)
            files.append({'filename': name, 'rel_path': _rel(abs_path), 'path': abs_path,
                          'title': name[:-5], 'error': str(e)})
            # 失败也缓存（带 fp），避免每次请求都对损坏文件全量重试
            cache.setdefault('entries', {})[norm] = {
                'fp': fingerprint(abs_path),
                'item': {'filename': name, 'path': abs_path,
                         'title': name[:-5], 'error': str(e)},
            }
            cache_dirty = True

    def _add_book_from_dir(bdir: str, rel_label: str):
        """目录书：book.json 聚合（读索引本身很快，仍按 book.json 指纹缓存）。"""
        nonlocal cache_dirty
        bj = os.path.join(bdir, 'book.json')
        if not os.path.isfile(bj):
            return
        norm = os.path.abspath(bdir).lower()
        if norm in seen_books:
            return
        seen_books[norm] = True
        keep_paths.append(bj)   # 缓存条目以 book.json 为 key/指纹

        cached = None
        try:
            from backend.api.mtxt.services.mtxt_library_cache import get_item
            cached = get_item(bj, cache)
        except Exception:
            cached = None
        if cached is not None:
            files.append(cached)
            return

        try:
            with open(bj, 'r', encoding='utf-8') as f:
                idx = json.load(f)
        except Exception as e:
            _log.warning('读取目录书索引失败 %s: %s', bj, e)
            return
        eps = idx.get('episodes') or []
        missing = idx.get('missing') or []
        item = {
            'type': 'book',
            'filename': rel_label,                 # _mtxt_书名（库内目录名）
            'rel_path': rel_label,                 # reader 用 book=<rel_label> 打开
            'path': bdir,
            'title': idx.get('book_name') or rel_label[6:],
            'narrator': idx.get('narrator', ''),
            'engine': idx.get('engine', ''),
            'duration_ms': sum(e.get('duration_ms') or 0 for e in eps),
            'chapter_count': len(eps),             # 章 = 集
            'episode_count': len(eps),
            'missing_count': len(missing),
            'created_at': int(idx.get('created_at') or 0),
            'size_bytes': 0,
        }
        files.append(item)
        cache.setdefault('entries', {})[os.path.abspath(bj).lower()] = {
            'fp': fingerprint(bj), 'item': item,
        }
        cache_dirty = True

    try:
        for name in os.listdir(mtxt_dir):
            p = os.path.join(mtxt_dir, name)
            if os.path.isdir(p) and name.startswith('_mtxt_'):
                _add_book_from_dir(p, name)
            elif name.endswith('.mtxt') and os.path.isfile(p):
                _add_file(p)
    except OSError:
        pass

    # 2. 队列兜底：目录书内的子任务输出并入书（不外露单集），其余单文件照常列出
    try:
        for t in get_task_queue().list_tasks(limit=500):
            if t.get('status') != 'done' or not t.get('output_path'):
                continue
            op = t['output_path']
            if op.lower() in seen_book_files:
                continue
            parent = os.path.dirname(op)
            if os.path.basename(parent).startswith('_mtxt_') and os.path.isfile(os.path.join(parent, 'book.json')):
                _add_book_from_dir(parent, os.path.basename(parent))
                seen_book_files.add(op.lower())
            else:
                _add_file(op)
    except Exception as e:
        _log.warning('从任务队列补扫 mtxt 失败: %s', e)

    if cache_dirty:
        save_cache(username, cache)
    drop_stale(username, cache, keep_paths)

    files.sort(key=lambda f: f.get('created_at', 0), reverse=True)
    return files


@mtxt_bp.route('/api/mtxt/library', methods=['GET'])
@require_login
def list_library():
    """列出用户已生成的 mtxt 文件（薄壳：鉴权 + 调用扫描，见 scan_mtxt_library）。"""
    from backend.api.mtxt.routes.reader import _get_user_info
    username, user_info = _get_user_info()
    if not username:
        return jsonify({'success': False, 'error': '未登录'}), 401
    files = scan_mtxt_library(username, user_info)
    return jsonify({'success': True, 'files': files})


@mtxt_bp.route('/api/mtxt/download/<path:filename>', methods=['GET'])
@require_login
def download_mtxt(filename: str):
    """下载 mtxt 文件（支持自定义输出目录）。"""
    from backend.api.mtxt.routes.reader import _resolve_mtxt_path
    path = _resolve_mtxt_path(filename)
    if not path:
        return jsonify({'success': False, 'error': '文件不存在'}), 404
    safe_name = os.path.basename(path)
    return send_file(path, as_attachment=True, download_name=safe_name)
