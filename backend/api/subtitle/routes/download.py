"""字幕下载路由：联网搜索 + 多源下载 + 自动匹配。

定义唯一的 subtitle_dl_bp Blueprint 实例（manage.py 共用此实例）。
FR-8 合规：routes 层禁 subprocess/ffmpeg/sqlite3/open('w')（已下沉 services/source_service.py）。
"""
import os
from urllib.parse import quote

from flask import Blueprint, jsonify, request, session, current_app

from src.core.file.file_manager import FileManager
from src.control.security.decorators import require_login, require_permission
from src.core.subtitle.subtitle_downloader import get_downloader
from src.base.config.config_manager import ConfigManager
from src.base.paths import JOIN_USER_DATA_DIR, sanitize_metadata_base

from backend.api.subtitle.services.source_service import (
    sync_downloader_config,
    write_subtitle_source,
)

# ===== 唯一 subtitle_dl_bp 实例（manage.py from .download import subtitle_dl_bp）=====
subtitle_dl_bp = Blueprint('subtitle_dl', __name__, url_prefix='/api/subtitle')


def _resolve_user_path(rel_path):
    """将用户相对路径解析为绝对路径（依赖 current_app + session，必须留在 routes 层）。"""
    um = current_app.config.get('USER_MANAGER')
    if not um:
        return None
    user = um.get_user_info(session['username'])
    if not user:
        return None
    return FileManager.resolve_path(user, rel_path)


@subtitle_dl_bp.route('/status', methods=['GET'])
@require_login
@require_permission('video')
def get_subtitle_status():
    """获取联网搜索字幕功能的开启状态和字幕源配置"""
    cfg = ConfigManager()
    config = cfg.get_server_config()
    return jsonify({
        'online_subtitle_enabled': bool(config.get('online_subtitle_enabled', True)),
        'sources': {
            # 迅雷源已按合规要求移出主程序，改由 external/Plugin/xunlei_subtitle/ 侧载。
            # 这里只回显"是否启用侧载字幕插件"这个总开关。
            'plugin': bool(config.get('subtitle_source_plugin_enabled', True)),
            'avsub': bool(config.get('subtitle_source_avsub_enabled', True)),
            'opensubtitles': bool(config.get('subtitle_source_opensubtitles_enabled', False)),
            'shooter': bool(config.get('subtitle_source_shooter_enabled', False)),
        },
        'has_opensubtitles_key': bool(config.get('opensubtitles_api_key', '')),
        'has_assrt_token': bool(config.get('assrt_api_token', '')),
    })


@subtitle_dl_bp.route('/search', methods=['POST'])
@require_login
@require_permission('video')
def search_subtitle():
    """搜索字幕
    入参: {video_path: "..."} 或 {keyword: "..."}
    出参: {success, subtitles: [...], count}
    """
    cfg = ConfigManager()
    config = cfg.get_server_config()
    if not config.get('online_subtitle_enabled', True):
        return jsonify({'success': False, 'error': '联网搜索字幕功能已关闭', 'disabled': True}), 403

    sync_downloader_config()

    data = request.get_json(silent=True) or {}
    keyword = (data.get('keyword') or '').strip()
    video_path = (data.get('video_path') or '').strip()

    # 优先用视频路径解析为真实路径，从中取文件名搜索
    search_text = keyword
    if not search_text and video_path:
        search_text = video_path
        real = _resolve_user_path(video_path)
        if real and os.path.isfile(real):
            search_text = os.path.basename(real)

    if not search_text:
        return jsonify({'success': False, 'error': '请提供搜索关键词或视频路径'}), 400

    dl = get_downloader()
    subs = dl.search(search_text)
    return jsonify({
        'success': True,
        'subtitles': subs,
        'count': len(subs),
    })


@subtitle_dl_bp.route('/download', methods=['POST'])
@require_login
@require_permission('video')
def download_subtitle():
    """下载指定字幕
    入参: {
        url: "字幕下载链接",
        video_path: "视频路径（用于决定文件名）",
        name: "字幕名称（可选）",
        ext: "扩展名（可选，默认 srt）",
        languages: ["简体", ...] （可选，用于智能命名）,
        save_dir: "自定义保存目录（可选）",
        save_to_video_dir: false,
        overwrite: false
    }
    出参: {success, saved_path, filename, url}
    """
    data = request.get_json(silent=True) or {}
    sub_url = (data.get('url') or '').strip()
    if not sub_url:
        return jsonify({'success': False, 'error': '缺少字幕下载链接'}), 400

    video_path = (data.get('video_path') or '').strip()
    name = data.get('name') or ''
    ext = data.get('ext') or 'srt'
    overwrite = bool(data.get('overwrite', False))
    languages = data.get('languages') or []
    save_to_video_dir = bool(data.get('save_to_video_dir', False))

    real_video = None
    if video_path:
        real_video = _resolve_user_path(video_path)

    save_dir = data.get('save_dir') or ''
    saved_to_vm = False  # 标记是否保存到 video_Metadata 目录（决定 URL 格式）
    safe_base = None
    if save_dir:
        resolved_dir = _resolve_user_path(save_dir)
        if resolved_dir:
            save_dir = resolved_dir
    elif save_to_video_dir and real_video and os.path.isfile(real_video):
        save_dir = os.path.dirname(real_video)
    else:
        # 默认保存到 video_MetaData/{safe_base}/subtitles（与 join 元数据同位置）
        # 仅当无法确定视频信息时回退到 huanchun/subtitles/{video_base}
        cfg = ConfigManager()
        base_sub_dir = cfg.get_server_config().get('subtitle_output_dir', 'huanchun/subtitles')
        if real_video and os.path.isfile(real_video):
            video_base_name = os.path.splitext(os.path.basename(real_video))[0]
        elif name:
            video_base_name = os.path.splitext(name)[0]
        else:
            video_base_name = 'subtitle'
        safe_base = sanitize_metadata_base(video_base_name)
        username = session.get('username', '')
        vm_sub_dir = os.path.join(JOIN_USER_DATA_DIR, username, 'video_Metadata', safe_base, 'subtitles')
        try:
            os.makedirs(vm_sub_dir, exist_ok=True)
            save_dir = vm_sub_dir
            saved_to_vm = True
        except Exception:
            save_dir = os.path.join(base_sub_dir, video_base_name)

    os.makedirs(save_dir, exist_ok=True)

    if real_video and os.path.isfile(real_video):
        base = os.path.splitext(os.path.basename(real_video))[0]
    elif name:
        base = os.path.splitext(name)[0]
    else:
        base = 'subtitle'

    if not ext.startswith('.'):
        ext = '.' + ext

    lang_suffix = _compute_lang_suffix(languages)
    save_path = os.path.join(save_dir, base + lang_suffix + ext)

    if os.path.exists(save_path) and not overwrite:
        i = 1
        while os.path.exists(os.path.join(save_dir, base + lang_suffix + '.' + str(i) + ext)):
            i += 1
        save_path = os.path.join(save_dir, base + lang_suffix + '.' + str(i) + ext)

    dl = get_downloader()
    ok = dl.download(sub_url, save_path)
    if ok:
        write_subtitle_source(save_dir, os.path.basename(save_path), 'downloaded',
                              extra={'languages': languages} if languages else None)
        filename = os.path.basename(save_path)
        if saved_to_vm:
            # video_MetaData 目录：单段式 URL，由 serve_subtitle_file 扫描 vm_dirs 查找
            url = '/api/video/subtitle/file/' + quote(filename)
        else:
            # 旧路径（huanchun/subtitles/{video_base}）：相对路径 URL
            cfg = ConfigManager()
            base_sub_dir = cfg.get_server_config().get('subtitle_output_dir', 'huanchun/subtitles')
            rel_path = os.path.relpath(save_path, base_sub_dir).replace('\\', '/')
            url = '/api/video/subtitle/file/' + quote(rel_path)
        return jsonify({
            'success': True,
            'saved_path': save_path,
            'filename': filename,
            'url': url,
        })
    return jsonify({'success': False, 'error': '字幕下载失败'}), 500


@subtitle_dl_bp.route('/auto', methods=['POST'])
@require_login
@require_permission('video')
def auto_match_subtitle():
    """自动搜索并下载最佳匹配字幕
    入参: {video_path, prefer_lang: "简体", overwrite: false}
    出参: {success, saved_path, subtitle, all_count} 或 {success: false, reason}
    """
    data = request.get_json(silent=True) or {}
    video_path = (data.get('video_path') or '').strip()
    if not video_path:
        return jsonify({'success': False, 'error': '缺少视频路径'}), 400

    real_video = _resolve_user_path(video_path)
    if not real_video or not os.path.isfile(real_video):
        return jsonify({'success': False, 'error': '视频文件不存在'}), 404

    prefer_lang = data.get('prefer_lang') or '简体'
    overwrite = bool(data.get('overwrite', False))

    dl = get_downloader()
    result = dl.auto_match(real_video, save_dir=None,
                           prefer_lang=prefer_lang, overwrite=overwrite)
    if result.get('success'):
        return jsonify({
            'success': True,
            'saved_path': result.get('saved_path'),
            'filename': os.path.basename(result.get('saved_path', '')),
            'subtitle': result.get('subtitle'),
            'all_count': result.get('all_count', 0),
        })
    return jsonify({
        'success': False,
        'reason': result.get('reason', '匹配失败'),
        'all_count': result.get('all_count', 0),
    })


@subtitle_dl_bp.route('/batch_auto', methods=['POST'])
@require_login
@require_permission('video')
def batch_auto_match():
    """批量自动匹配下载字幕
    入参: {video_paths: [...], prefer_lang, overwrite, max_workers: 3}
    出参: {success, results: [...], total, success_count}
    """
    data = request.get_json(silent=True) or {}
    paths = data.get('video_paths') or []
    if not paths:
        return jsonify({'success': False, 'error': '请提供视频路径列表'}), 400

    prefer_lang = data.get('prefer_lang') or '简体'
    overwrite = bool(data.get('overwrite', False))
    max_workers = int(data.get('max_workers', 3))

    real_paths = []
    for p in paths:
        real = _resolve_user_path(p)
        if real and os.path.isfile(real):
            real_paths.append(real)

    if not real_paths:
        return jsonify({'success': False, 'error': '没有有效的视频文件'}), 400

    dl = get_downloader()
    results = dl.batch_auto_match(real_paths, save_dir=None,
                                  prefer_lang=prefer_lang, overwrite=overwrite,
                                  max_workers=max_workers)

    success_count = sum(1 for r in results if r and r.get('success'))
    return jsonify({
        'success': True,
        'results': [
            {
                'video_path': p,
                'success': r.get('success', False) if r else False,
                'saved_path': r.get('saved_path') if r else None,
                'reason': r.get('reason') if r and not r.get('success') else None,
                'all_count': r.get('all_count', 0) if r else 0,
            } for p, r in zip(real_paths, results)
        ],
        'total': len(real_paths),
        'success_count': success_count,
    })


def _compute_lang_suffix(languages):
    """根据语言列表计算文件名后缀（.zh/.bilingual/.cht/.en/空）。"""
    lang_suffix = ''
    lang_str = ' '.join(languages) if isinstance(languages, list) else str(languages)
    is_zh = any(k in lang_str for k in ['简体', '中文', 'chs', 'zh-CN', '简英', '中英', '双语'])
    is_bilingual = any(k in lang_str for k in ['双语', '中英', '英中', '简英'])
    is_traditional = any(k in lang_str for k in ['繁体', 'cht', 'zh-TW']) and not is_zh
    is_en = any(k in lang_str for k in ['英文', '英语', 'eng', 'en']) and not is_zh and not is_bilingual

    if is_bilingual:
        lang_suffix = '.bilingual'
    elif is_zh:
        lang_suffix = '.zh'
    elif is_traditional:
        lang_suffix = '.cht'
    elif is_en:
        lang_suffix = '.en'
    return lang_suffix


__all__ = ['subtitle_dl_bp', '_resolve_user_path', '_compute_lang_suffix']
