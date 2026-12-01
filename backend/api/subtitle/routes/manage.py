"""字幕管理路由：AI 生成 / 任务状态 / 批量提交 / 翻译提示词预设。

复用 download.py 中的 subtitle_dl_bp 实例和 _resolve_user_path 辅助函数。
FR-8 合规：routes 层禁 subprocess/ffmpeg/sqlite3/open('w')（已下沉 services/source_service.py）。
"""
from src.base.paths import JOIN_USER_DATA_DIR, sanitize_metadata_base
import os
import time as _time

from flask import jsonify, request, session, current_app

from src.control.security.decorators import require_login, require_permission
from src.core.file.file_manager import FileManager
from src.base.config.config_manager import ConfigManager
from src.core.subtitle.subtitle_downloader import get_downloader

from backend.api.subtitle.routes.download import subtitle_dl_bp, _resolve_user_path, _compute_lang_suffix
from backend.api.subtitle.services.source_service import (
    sync_downloader_config,
    read_subtitle_source,
    write_subtitle_source,
    SUBTITLE_EXTS,
)


def _get_subtitle_manager():
    """获取字幕管理器实例（优先 _get_subtitle_manager 工厂，回退 SUBTITLE_MANAGER）。"""
    get_fn = current_app.config.get('_get_subtitle_manager')
    if get_fn:
        return get_fn()
    return current_app.config.get('SUBTITLE_MANAGER')


def _check_engine_ready(subtitle_mgr):
    """检查字幕引擎和模型是否可用，返回 (error_response, None) 或 (None, None)。

    error_response 为 (jsonify_dict, status_code) 元组，可直接 return。
    """
    try:
        engine_name = (subtitle_mgr.cfg.get_server_config().get('subtitle_engine')
                       or subtitle_mgr.downloader.get_installed_engine()
                       or 'faster-whisper')
        size = subtitle_mgr.cfg.get_server_config().get('subtitle_model', 'small')
        if not subtitle_mgr.model_exists(engine=engine_name, size=size):
            available = subtitle_mgr.list_local_models(engine_name) or []
            return ({
                'success': False,
                'error': f'模型文件不存在（引擎: {engine_name}, 尺寸: {size}）。已下载: {", ".join(available) if available else "无"}，请在管理后台下载对应模型'
            }, 503)
        if subtitle_mgr.engine is None:
            subtitle_mgr._init_engine(force=True)
            if subtitle_mgr.engine is None:
                error_info = subtitle_mgr._last_init_error or {}
                return ({
                    'success': False,
                    'error': f'字幕引擎初始化失败: {error_info.get("reason", "未知原因")}'
                }, 503)
    except Exception as e:
        return ({'success': False, 'error': f'引擎检查失败: {str(e)}'}, 503)
    return (None, None)


def _validate_provider(provider):
    """校验字幕语音识别提供方 provider：local=本地/云端ASR；vivo=外部应用插件。

    返回 (None, normalized_provider) 或 (error_dict, None)。
    provider=vivo 时同步校验插件存在（缺失时前端本就应隐藏入口，这里兜底报错）。
    """
    p = (provider or 'local').strip().lower() or 'local'
    if p == 'local':
        return (None, 'local')
    if p == 'vivo':
        try:
            from backend.api.plugin.adapters import load_asr_part
            api = load_asr_part('api')
            if api is None:
                raise RuntimeError('未安装可用的语音转写插件')
            api.require_client()
            return (None, 'vivo')
        except Exception as e:
            return ({
                'success': False,
                'error': f'vivo 语音转写插件不可用: {e}。请在「插件管理」中确认该插件已放置并重启服务'
            }, None)
    return ({'success': False, 'error': f'不支持的识别提供方: {provider}（仅支持 local / vivo）'}, None)


def _normalize_source_lang(provider, source_lang):
    """vivo 插件路径下按插件实测能力矩阵归一源语种；不支持 → None（走自动检测）。

    插件 v0.2 支持：文件引擎 中/英；实时引擎 中/英/日/韩；翻译机同传
    英/日/韩/俄/法/德/西/泰（免账号）。前端语言选项即由同一能力矩阵下发，
    此处兜底防止 API 直连时提交无模型的语种。
    """
    if provider != 'vivo' or not source_lang:
        return source_lang
    try:
        from backend.api.plugin.adapters import load_asr_part
        vl = load_asr_part('langs')
        api = load_asr_part('api')
        if vl is None or api is None:
            raise RuntimeError('语音转写插件不可用')
        if not vl.is_supported(source_lang, api.require_client().langs()):
            return None
    except Exception:
        if source_lang not in ('zh', 'en', 'ja', 'ko'):
            return None
    return source_lang


def _resolve_vid_id_real_path(user, vid_id):
    """解析 vid_id 到真实路径，支持 @<idx>/ 前缀和直接相对路径。

    失败时回退到允许目录逐个尝试。
    """
    real_path = FileManager.resolve_path(user, vid_id)
    if real_path and os.path.isfile(real_path):
        return real_path

    allowed = FileManager._get_allowed_paths(user)
    clean = vid_id
    if clean.startswith('@'):
        try:
            seg = clean.split('/', 1)[0]
            idx = int(seg[1:])
            if 0 <= idx < len(allowed):
                clean = clean[len(seg):].lstrip('/')
        except Exception:
            clean = clean.split('/', 1)[1] if '/' in clean else clean
    for d in allowed:
        candidate = os.path.join(d, clean.replace('/', os.sep))
        if os.path.isfile(candidate):
            return candidate
    return None


@subtitle_dl_bp.route('/manage/prompts', methods=['GET'])
@require_login
@require_permission('video')
def manage_list_prompts():
    """获取翻译提示词预设列表（仅返回名称和分类，不返回内容，供前端下拉选择）
    可选参数 ?category=subtitle 只返回指定分类
    """
    cfg = ConfigManager().get_server_config()
    prompts = cfg.get('translate_prompts', {})
    category_filter = (request.args.get('category') or '').strip()

    result = []
    for name, raw in prompts.items():
        if isinstance(raw, str):
            cat = 'general'
        elif isinstance(raw, dict):
            cat = raw.get('category', 'general')
        else:
            cat = 'general'
        if category_filter and cat != category_filter:
            continue
        result.append({'name': name, 'category': cat})

    defaults_by_cat = cfg.get('translate_default_prompt_by_category', {}) or {}
    subtitle_default = defaults_by_cat.get('subtitle', '')
    global_default = cfg.get('translate_default_prompt', '')

    return jsonify({
        'success': True,
        'prompts': result,
        'subtitle_default': subtitle_default,
        'global_default': global_default,
    })


@subtitle_dl_bp.route('/manage/list', methods=['GET'])
@require_login
@require_permission('video')
def manage_list():
    """列出所有视频的字幕情况，分为有字幕和无字幕两组"""
    import json as _json

    cfg = ConfigManager()
    config = cfg.get_server_config()
    subtitle_dir = config.get('subtitle_output_dir', 'huanchun/subtitles')

    # 先从当前用户刮削数据（SQLite 唯一事实源，按用户隔离）构建 base_name -> safe_base 反查表，
    # 用于将 video_Metadata 的 sanitized 目录名映射回原始视频名
    guaxiao_videos = {}
    try:
        from backend.core.core.guaxiao import store as _gstore
        guaxiao_videos = _gstore.load_all(session.get('username', '')).get('videos', {})
    except Exception:
        pass

    video_name_to_info = {}
    safe_to_base = {}
    for vid_id, info in guaxiao_videos.items():
        name = info.get('name', '')
        if name:
            base_name = os.path.splitext(name)[0]
            video_name_to_info[base_name] = {
                'vid_id': vid_id,
                'name': name,
                'title': info.get('title', name),
            }
            safe_to_base[sanitize_metadata_base(base_name)] = base_name

    has_subtitles_map = {}
    # 1. 扫描旧路径 huanchun/subtitles/{video_base}/
    if os.path.isdir(subtitle_dir):
        for entry in os.listdir(subtitle_dir):
            sub_path = os.path.join(subtitle_dir, entry)
            if not os.path.isdir(sub_path):
                continue
            files = [f for f in os.listdir(sub_path) if f.lower().endswith(SUBTITLE_EXTS)]
            if files:
                has_subtitles_map[entry] = (sub_path, files)

    # 2. 扫描新路径 video_Metadata/{safe_base}/subtitles/（当前用户）
    username = session.get('username', '')
    vm_root = os.path.join(JOIN_USER_DATA_DIR, username, 'video_Metadata')
    if os.path.isdir(vm_root):
        for entry in os.listdir(vm_root):
            vm_sub = os.path.join(vm_root, entry, 'subtitles')
            if not os.path.isdir(vm_sub):
                continue
            files = [f for f in os.listdir(vm_sub) if f.lower().endswith(SUBTITLE_EXTS)]
            if files:
                # entry 是 safe_base，反查原始 base_name；查不到则用 safe_base 兜底
                original_base = safe_to_base.get(entry, entry)
                if original_base not in has_subtitles_map:
                    has_subtitles_map[original_base] = (vm_sub, files)

    with_subtitles = []
    for sub_dir_name, (sub_dir_path, sub_files) in has_subtitles_map.items():
        info = video_name_to_info.get(sub_dir_name, {})
        source_map = read_subtitle_source(sub_dir_path)
        subtitles_info = []
        for f in sub_files:
            ext = os.path.splitext(f)[1].lower().lstrip('.')
            src_info = source_map.get(f, {})
            source = src_info.get('source', 'unknown')
            subtitles_info.append({
                'filename': f,
                'type': ext,
                'source': source,
                'language': src_info.get('language', ''),
                'translated': bool(src_info.get('translated', False)),
            })
        with_subtitles.append({
            'video_name': info.get('title', sub_dir_name),
            'video_file': info.get('name', sub_dir_name),
            'vid_id': info.get('vid_id', ''),
            'subtitles': subtitles_info,
            'subtitle_count': len(subtitles_info),
        })

    without_subtitles = []
    for base_name, info in video_name_to_info.items():
        if base_name not in has_subtitles_map:
            without_subtitles.append({
                'video_name': info.get('title', base_name),
                'video_file': info.get('name', base_name),
                'vid_id': info.get('vid_id', ''),
            })

    return jsonify({
        'success': True,
        'with_subtitles': with_subtitles,
        'without_subtitles': without_subtitles,
        'with_count': len(with_subtitles),
        'without_count': len(without_subtitles),
    })


@subtitle_dl_bp.route('/manage/search', methods=['POST'])
@require_login
@require_permission('video')
def manage_search():
    """单个视频联网搜索字幕（用于字幕任务设置页）
    入参: {vid_id: "...", keyword: "可选自定义关键词"}
    出参: {success, subtitles: [...], count}
    """
    cfg = ConfigManager()
    config = cfg.get_server_config()
    if not config.get('online_subtitle_enabled', True):
        return jsonify({'success': False, 'error': '联网搜索字幕功能已关闭', 'disabled': True}), 403

    sync_downloader_config()

    data = request.get_json(silent=True) or {}
    vid_id = (data.get('vid_id') or '').strip()
    keyword = (data.get('keyword') or '').strip()

    if not vid_id:
        return jsonify({'success': False, 'error': '缺少视频路径'}), 400

    real_video = _resolve_user_path(vid_id)
    if not real_video or not os.path.isfile(real_video):
        return jsonify({'success': False, 'error': '视频文件不存在'}), 404

    search_text = keyword or os.path.basename(real_video)
    dl = get_downloader()
    subs = dl.search(search_text)
    return jsonify({
        'success': True,
        'subtitles': subs,
        'count': len(subs),
        'video_name': os.path.splitext(os.path.basename(real_video))[0],
    })


@subtitle_dl_bp.route('/manage/download', methods=['POST'])
@require_login
@require_permission('video')
def manage_download():
    """字幕任务设置页：下载指定字幕到视频对应的字幕目录
    入参: {vid_id, url, name, ext, languages}
    """
    data = request.get_json(silent=True) or {}
    vid_id = (data.get('vid_id') or '').strip()
    sub_url = (data.get('url') or '').strip()
    name = data.get('name') or ''
    ext = data.get('ext') or 'srt'
    languages = data.get('languages') or []

    if not vid_id or not sub_url:
        return jsonify({'success': False, 'error': '缺少视频路径或字幕链接'}), 400

    real_video = _resolve_user_path(vid_id)
    if not real_video or not os.path.isfile(real_video):
        return jsonify({'success': False, 'error': '视频文件不存在'}), 404

    video_base_name = os.path.splitext(os.path.basename(real_video))[0]
    safe_base = sanitize_metadata_base(video_base_name)
    # 优先写入 video_Metadata 字幕目录
    subtitle_mgr = _get_subtitle_manager()
    vm_sub_dir = os.path.join(JOIN_USER_DATA_DIR, session.get('username', ''), 'video_Metadata', safe_base, 'subtitles')
    os.makedirs(vm_sub_dir, exist_ok=True)
    save_dir = vm_sub_dir

    base = video_base_name
    if not ext.startswith('.'):
        ext = '.' + ext

    lang_suffix = _compute_lang_suffix(languages)
    save_path = os.path.join(save_dir, base + lang_suffix + ext)

    if os.path.exists(save_path):
        i = 1
        while os.path.exists(os.path.join(save_dir, base + lang_suffix + '.' + str(i) + ext)):
            i += 1
        save_path = os.path.join(save_dir, base + lang_suffix + '.' + str(i) + ext)

    dl = get_downloader()
    ok = dl.download(sub_url, save_path)
    if ok:
        write_subtitle_source(save_dir, os.path.basename(save_path), 'downloaded',
                              extra={'languages': languages} if languages else None)
        return jsonify({
            'success': True,
            'saved_path': save_path,
            'filename': os.path.basename(save_path),
        })
    return jsonify({'success': False, 'error': '字幕下载失败'}), 500


@subtitle_dl_bp.route('/manage/generate', methods=['POST'])
@require_login
@require_permission('video')
def manage_generate():
    """字幕任务设置页：单个视频AI生成字幕
    入参: {vid_id, source_lang, prompt_name, task_modes: [...]}
    task_modes 支持: ['asr'] / ['translate'] / ['t2s'] / ['asr','translate'] / 不传则默认
    """
    data = request.get_json(silent=True) or {}
    vid_id = (data.get('vid_id') or '').strip()
    source_lang = data.get('source_lang') or None
    prompt_name = (data.get('prompt_name') or '').strip() or None
    task_modes = data.get('task_modes')
    provider = data.get('provider')

    if not vid_id:
        return jsonify({'success': False, 'error': '缺少视频路径'}), 400

    err, _ = _validate_task_modes(task_modes)
    if err:
        return jsonify(err), 400
    if task_modes is not None and not task_modes:
        task_modes = None

    # 识别提供方（vivo 插件时跳过本地引擎/模型就绪检查）
    err, provider = _validate_provider(provider)
    if err:
        return jsonify(err), 400
    source_lang = _normalize_source_lang(provider, source_lang)

    um = current_app.config.get('USER_MANAGER')
    if not um:
        return jsonify({'success': False, 'error': '用户管理器未初始化'}), 500
    user = um.get_user_info(session['username'])

    subtitle_mgr = _get_subtitle_manager()
    if not subtitle_mgr:
        return jsonify({'success': False, 'error': '字幕服务未启用'}), 503

    if provider != 'vivo':
        err_resp, _ = _check_engine_ready(subtitle_mgr)
        if err_resp:
            return jsonify(err_resp), 503

    real_path = _resolve_vid_id_real_path(user, vid_id)
    if not real_path or not os.path.isfile(real_path):
        return jsonify({'success': False, 'error': '视频文件不存在'}), 404

    try:
        task_id = subtitle_mgr.submit_task(real_path, source_lang=source_lang,
                                           prompt_name=prompt_name, task_modes=task_modes,
                                           engine_provider=provider)
        return jsonify({
            'success': True,
            'task_id': task_id,
            'video_name': os.path.splitext(os.path.basename(real_path))[0],
            'provider': provider,
        })
    except Exception as e:
        return jsonify({'success': False, 'error': f'提交任务失败: {str(e)}'}), 500


def _validate_task_modes(task_modes):
    """校验 task_modes 参数，返回 (error_dict, normalized_modes)。
    error_dict 为 None 表示通过；normalized_modes 为 None 表示回退默认。
    """
    if task_modes is None:
        return (None, None)
    if not isinstance(task_modes, list):
        return ({'success': False, 'error': 'task_modes 必须为列表'}, None)
    allowed = {'asr', 'translate', 't2s', 'transcribe'}
    for m in task_modes:
        if m not in allowed:
            return ({'success': False, 'error': f'不支持的任务模式: {m}'}, None)
    return (None, task_modes)


@subtitle_dl_bp.route('/manage/task_status', methods=['GET'])
@require_login
@require_permission('video')
def manage_task_status():
    """查询AI生成字幕任务状态
    入参: ?task_id=xxx
    """
    task_id = request.args.get('task_id', '').strip()
    if not task_id:
        return jsonify({'success': False, 'error': '缺少 task_id'}), 400

    subtitle_mgr = _get_subtitle_manager()
    if not subtitle_mgr:
        return jsonify({'success': False, 'error': '字幕服务未启用'}), 503

    task = subtitle_mgr.get_task_status(task_id)
    if not task:
        return jsonify({'success': False, 'error': '任务不存在'}), 404

    return jsonify({
        'success': True,
        'status': getattr(task, 'status', 'unknown'),
        'progress': getattr(task, 'progress', 0),
        'error': getattr(task, 'error', None),
    })


@subtitle_dl_bp.route('/manage/tasks', methods=['GET'])
@require_login
@require_permission('video')
def manage_list_tasks():
    """列出所有字幕任务（含进度日志）
    可选参数: ?status=running|queued|done|error|cancelled  ?limit=200
    出参: {success, tasks: [...], count, stats: {...}}
    """
    status_filter = (request.args.get('status') or '').strip() or None
    try:
        limit = int(request.args.get('limit', '200'))
    except ValueError:
        limit = 200

    subtitle_mgr = _get_subtitle_manager()
    if not subtitle_mgr:
        return jsonify({'success': False, 'error': '字幕服务未启用'}), 503

    tasks = subtitle_mgr.list_tasks(status_filter=status_filter, limit=limit)

    all_tasks = subtitle_mgr.list_tasks(status_filter=None, limit=0)
    stats = {'running': 0, 'queued': 0, 'done': 0, 'error': 0, 'cancelled': 0, 'total': len(all_tasks)}
    for t in all_tasks:
        s = t.get('status', '')
        if s in stats:
            stats[s] += 1

    return jsonify({
        'success': True,
        'tasks': tasks,
        'count': len(tasks),
        'stats': stats,
    })


@subtitle_dl_bp.route('/manage/cancel', methods=['POST'])
@require_login
@require_permission('video')
def manage_cancel_task():
    """取消字幕生成任务
    入参: {task_id: "xxx"}
    """
    data = request.get_json(silent=True) or {}
    task_id = (data.get('task_id') or '').strip()
    if not task_id:
        return jsonify({'success': False, 'error': '缺少 task_id'}), 400

    subtitle_mgr = _get_subtitle_manager()
    if not subtitle_mgr:
        return jsonify({'success': False, 'error': '字幕服务未启用'}), 503

    ok = subtitle_mgr.cancel_task(task_id)
    if ok:
        return jsonify({'success': True, 'message': '任务已取消'})
    return jsonify({'success': False, 'error': '任务不存在或无法取消'}), 404


@subtitle_dl_bp.route('/manage/clear', methods=['POST'])
@require_login
@require_permission('video')
def manage_clear_tasks():
    """清理已完成/已取消的任务记录
    入参: {keep_errors: true}
    """
    data = request.get_json(silent=True) or {}
    keep_errors = bool(data.get('keep_errors', True))

    subtitle_mgr = _get_subtitle_manager()
    if not subtitle_mgr:
        return jsonify({'success': False, 'error': '字幕服务未启用'}), 503

    removed = subtitle_mgr.clear_finished_tasks(keep_errors=keep_errors)
    return jsonify({'success': True, 'removed': removed, 'message': f'已清理 {removed} 个任务记录'})


@subtitle_dl_bp.route('/manage/batch_generate', methods=['POST'])
@require_login
@require_permission('video')
def manage_batch_generate():
    """批量AI生成字幕
    入参: {
        videos: [{vid_id, source_lang, prompt_name, task_modes}],
        max_concurrent: 2,
        prompt_name: "批量共享提示词",
        task_modes: ["asr", "translate", "t2s"]
    }
    """
    data = request.get_json(silent=True) or {}
    videos = data.get('videos', [])
    max_concurrent = int(data.get('max_concurrent', 1))
    batch_prompt_name = (data.get('prompt_name') or '').strip() or None
    batch_task_modes = data.get('task_modes')
    provider = data.get('provider')

    err, batch_task_modes = _validate_task_modes(batch_task_modes)
    if err:
        return jsonify(err), 400
    if batch_task_modes is not None and not batch_task_modes:
        batch_task_modes = None

    err, provider = _validate_provider(provider)
    if err:
        return jsonify(err), 400

    if not videos:
        return jsonify({'success': False, 'error': '请选择至少一个视频'}), 400

    um = current_app.config.get('USER_MANAGER')
    if not um:
        return jsonify({'success': False, 'error': '用户管理器未初始化'}), 500
    user = um.get_user_info(session['username'])

    subtitle_mgr = _get_subtitle_manager()
    if not subtitle_mgr:
        return jsonify({'success': False, 'error': '字幕服务未启用'}), 503

    if provider != 'vivo':
        err_resp, _ = _check_engine_ready(subtitle_mgr)
        if err_resp:
            return jsonify(err_resp), 503

    submitted = []
    failed = []
    for v in videos:
        vid_id = v.get('vid_id', '')
        source_lang = _normalize_source_lang(provider, v.get('source_lang') or None)
        prompt_name = (v.get('prompt_name') or '').strip() or batch_prompt_name
        v_task_modes = v.get('task_modes')
        if v_task_modes is None:
            v_task_modes = batch_task_modes
        if v_task_modes is not None:
            err, v_task_modes = _validate_task_modes(v_task_modes)
            if err:
                failed.append({'vid_id': vid_id, 'reason': err.get('error', 'task_modes 校验失败')})
                continue
            if not v_task_modes:
                v_task_modes = None

        if not vid_id:
            continue

        real_path = _resolve_vid_id_real_path(user, vid_id)
        if not real_path or not os.path.isfile(real_path):
            failed.append({'vid_id': vid_id, 'reason': '视频文件不存在'})
            continue

        try:
            task_id = subtitle_mgr.submit_task(real_path, source_lang=source_lang,
                                               prompt_name=prompt_name,
                                               task_modes=v_task_modes,
                                               engine_provider=provider)
            submitted.append({'vid_id': vid_id, 'task_id': task_id})
        except Exception as e:
            failed.append({'vid_id': vid_id, 'reason': str(e)})

    return jsonify({
        'success': True,
        'submitted': submitted,
        'failed': failed,
        'submitted_count': len(submitted),
        'failed_count': len(failed),
        'max_concurrent': max_concurrent,
        'provider': provider,
    })


__all__ = [
    'manage_list_prompts', 'manage_list', 'manage_search', 'manage_download',
    'manage_generate', 'manage_task_status', 'manage_list_tasks',
    'manage_cancel_task', 'manage_clear_tasks', 'manage_batch_generate',
]
