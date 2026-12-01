"""字幕管理路由：本地/生成/搜索/下载。

FR-8 合规：routes 层允许 import flask；无 subprocess/ffmpeg/sqlite3/open('w') 违规。
"""
import os
import re
import json
import zlib
import io
import traceback
from urllib.parse import quote, unquote

import requests
from flask import request, session, jsonify, send_from_directory, make_response, current_app

from src.control.security.decorators import require_login

from backend.api.video.routes.playback import video_bp
from backend.api.video.services.scanner import _find_actual_file
from backend.core.core.media.metadata import _clean_video_title
from backend.api.video.services.storage import write_text_file
from src.base.paths import JOIN_USER_DATA_DIR, HUANCHUN_SUBTITLES_DIR, sanitize_metadata_base


# ===== 字幕语言映射（用于联网搜索） =====
LANG_MAP = {
    'zh': 'zho',
    'zh-CN': 'zho',
    'zh-TW': 'zho',
    'en': 'eng',
    'ja': 'jpn',
    'ko': 'kor',
    'fr': 'fre',
    'de': 'ger',
    'es': 'spa',
    'ru': 'rus',
    'vi': 'vie',
    'th': 'tha',
    'ar': 'ara',
}


@video_bp.route('/subtitle/check')
@require_login
def check_subtitle():
    video_path = request.args.get('video_path')
    um = current_app.config['USER_MANAGER']
    user = um.get_user_info(session['username'])
    real_path = _find_actual_file(user, video_path)
    if not real_path:
        return jsonify({'exists': False, 'subtitles': []})
    subtitle_manager = current_app.config.get('_get_subtitle_manager')() if current_app.config.get('_get_subtitle_manager') else current_app.config.get('SUBTITLE_MANAGER')
    if subtitle_manager:
        subs = subtitle_manager.find_local_subtitles(real_path)
        if subs:
            return jsonify({
                'exists': True,
                'subtitles': subs,
                'url': subs[0]['url']  # 兼容旧 API
            })
    return jsonify({'exists': False, 'subtitles': [], 'url': None})


@video_bp.route('/subtitle/status', methods=['POST'])
@require_login
def subtitle_status_post():
    """检查视频字幕状态（兼容前端调用）：返回已有字幕列表和正在进行的任务ID"""
    data = request.get_json(silent=True) or {}
    video_path = data.get('video_path')
    if not video_path:
        return jsonify({'available': [], 'task_id': None})
    um = current_app.config['USER_MANAGER']
    user = um.get_user_info(session['username'])
    real_path = _find_actual_file(user, video_path)
    if not real_path:
        return jsonify({'available': [], 'task_id': None})

    # 使用懒加载函数获取字幕管理器（与其他字幕 API 保持一致）
    subtitle_manager = current_app.config.get('_get_subtitle_manager')() if current_app.config.get('_get_subtitle_manager') else current_app.config.get('SUBTITLE_MANAGER')
    subs = []
    task_id = None

    if subtitle_manager:
        subs = subtitle_manager.find_local_subtitles(real_path)
        # 查找是否有正在进行的任务
        for tid, task in subtitle_manager.tasks.items():
            if task.video_path == real_path and task.status in ('queued', 'running'):
                task_id = tid
                break

    return jsonify({
        'available': subs,
        'task_id': task_id,
        'exists': len(subs) > 0,
        'subtitles': subs
    })


@video_bp.route('/subtitle/progress', methods=['POST'])
@require_login
def subtitle_progress_post():
    """查询字幕生成进度（兼容前端调用）"""
    data = request.get_json(silent=True) or {}
    task_id = data.get('task_id')
    if not task_id:
        return jsonify({'error': '缺少任务ID'}), 400

    subtitle_mgr = current_app.config.get('_get_subtitle_manager')() if current_app.config.get('_get_subtitle_manager') else current_app.config.get('SUBTITLE_MANAGER')
    if not subtitle_mgr:
        return jsonify({'error': '字幕服务未启用'}), 503

    status = subtitle_mgr.get_task_status(task_id)
    if not status:
        return jsonify({'error': '任务不存在'}), 404

    # 状态映射：queued/running/done/error/cancelled
    status_map = {
        'queued': 'queued',
        'running': 'running',
        'done': 'completed',
        'error': 'failed',
        'cancelled': 'cancelled'
    }
    front_status = status_map.get(status.status, status.status)

    # 组装字幕文件列表
    subtitles = []
    output_dir = subtitle_mgr.cfg.get_server_config().get('subtitle_output_dir', 'huanchun/subtitles')
    def _add_if_exists(label, path):
        if path and os.path.exists(path):
            fn = os.path.basename(path)
            rel_path = os.path.relpath(path, output_dir).replace('\\', '/')
            subtitles.append({
                'label': label,
                'filename': fn,
                'url': f'/api/video/subtitle/file/{quote(rel_path)}',
            })
    _add_if_exists('原版字幕', status.vtt_original)
    _add_if_exists('中文翻译', status.vtt_translated)
    _add_if_exists('双语字幕', getattr(status, 'vtt_bilingual', None))

    detail = ''
    if status.status == 'queued':
        detail = '排队中...'
    elif status.status == 'running':
        speed_text = f'{status.speed:.1f}x' if status.speed > 0 else ''
        current_min = int(status.current_time // 60)
        total_min = int(status.total_duration // 60) if status.total_duration > 0 else 0
        detail = f'{current_min}/{total_min}分钟 {speed_text}'

    return jsonify({
        'task_id': task_id,
        'status': front_status,
        'progress': round(status.progress * 100, 1),
        'current_time': status.current_time,
        'total_duration': status.total_duration,
        'speed': round(status.speed, 2),
        'error': status.error,
        'subtitles': subtitles,
        'detail': detail,
        'device_used': status.device_used,
        'logs': getattr(status, 'logs', []),
    })


@video_bp.route('/subtitle/cancel', methods=['POST'])
@require_login
def cancel_subtitle_post():
    """取消字幕生成任务（兼容前端调用）"""
    data = request.get_json(silent=True) or {}
    task_id = data.get('task_id')
    if not task_id:
        return jsonify({'error': '缺少任务ID'}), 400

    subtitle_mgr = current_app.config.get('_get_subtitle_manager')() if current_app.config.get('_get_subtitle_manager') else current_app.config.get('SUBTITLE_MANAGER')
    if not subtitle_mgr:
        return jsonify({'error': '字幕服务未启用'}), 503

    status = subtitle_mgr.get_task_status(task_id)
    if not status:
        return jsonify({'error': '任务不存在'}), 404

    if status.status in ['done', 'cancelled', 'error']:
        return jsonify({'success': False, 'error': f'任务已是 {status.status} 状态'}), 400

    success = subtitle_mgr.cancel_task(task_id)
    if success:
        return jsonify({'success': True, 'message': '任务已取消'})
    else:
        return jsonify({'success': False, 'error': '取消失败'}), 500


@video_bp.route('/subtitle/file/<path:filename>')
@require_login
def serve_subtitle_file(filename):
    filename = unquote(filename)
    cfg = current_app.config.get('CONFIG_MANAGER')
    # 尝试多个可能的字幕目录
    possible_dirs = ['huanchun/subtitles', 'subtitles']
    if cfg:
        config_dir = cfg.get_server_config().get('subtitle_output_dir', 'huanchun/subtitles')
        if config_dir not in possible_dirs:
            possible_dirs.insert(0, config_dir)

    # 附加当前用户的字幕库目录（user_data/<username>/subtitles）
    possible_dirs += _scan_user_subtitle_dirs(session['username'])

    # 先尝试标准目录
    filepath = _find_subtitle_in_dirs(filename, possible_dirs)
    if filepath:
        return _serve_subtitle_file(filepath, filename)

    # 标准目录未找到，尝试搜索 video_Metadata 目录
    vm_dirs = _scan_video_metadata_subtitle_dirs(session['username'])
    filepath = _find_subtitle_in_dirs(filename, vm_dirs)
    if filepath:
        return _serve_subtitle_file(filepath, filename)

    return jsonify({'error': '字幕文件不存在'}), 404


def _scan_user_subtitle_dirs(username=None):
    """扫描字幕库目录。传 username 时只返回该用户自己的目录（用户隔离）。"""
    dirs = []
    try:
        if os.path.isdir(JOIN_USER_DATA_DIR):
            names = [username] if username else os.listdir(JOIN_USER_DATA_DIR)
            for name in names:
                sub_dir = os.path.join(JOIN_USER_DATA_DIR, name, 'subtitles')
                if os.path.isdir(sub_dir):
                    dirs.append(sub_dir)
    except Exception:
        pass
    return dirs


def _scan_video_metadata_subtitle_dirs(username=None):
    """扫描 video_Metadata 字幕目录。传 username 时只返回该用户自己的目录。"""
    dirs = []
    try:
        if os.path.isdir(JOIN_USER_DATA_DIR):
            names = [username] if username else os.listdir(JOIN_USER_DATA_DIR)
            for name in names:
                vm_dir = os.path.join(JOIN_USER_DATA_DIR, name, 'video_Metadata')
                if os.path.isdir(vm_dir):
                    for safe_base in os.listdir(vm_dir):
                        sub_dir = os.path.join(vm_dir, safe_base, 'subtitles')
                        if os.path.isdir(sub_dir):
                            dirs.append(sub_dir)
    except Exception:
        pass
    return dirs


def _find_subtitle_in_dirs(filename, dirs):
    """在多个目录中查找字幕文件，返回第一个找到的完整路径。"""
    for directory in dirs:
        if not os.path.isdir(directory):
            continue
        filepath = os.path.join(directory, filename)
        abs_directory = os.path.abspath(directory)
        abs_filepath = os.path.abspath(filepath)
        # 结尾必须带分隔符，防兄弟前缀目录（如 subtitles_backup）绕过
        root = abs_directory if abs_directory.endswith(os.sep) else abs_directory + os.sep
        if not abs_filepath.startswith(root):
            continue
        # 也尝试子目录格式
        sub_filepath = os.path.join(directory, filename)
        if os.path.isfile(sub_filepath):
            return sub_filepath
        # 尝试子目录模式: {safe_base}/{filename}
        parts = filename.split('/')
        if len(parts) == 2:
            sub_filepath = os.path.join(directory, parts[0], parts[1])
            if os.path.isfile(sub_filepath):
                return sub_filepath
    return None


def _serve_subtitle_file(filepath, filename):
    """服务字幕文件内容，SRT/ASS/SSA/SUB/SMI 自动转 WebVTT。"""
    ext = os.path.splitext(filename)[1].lower()

    # VTT 直接返回
    if ext == '.vtt':
        return send_from_directory(os.path.dirname(filepath), os.path.basename(filepath), mimetype='text/vtt; charset=utf-8')

    # 其余格式统一转换为 WebVTT（浏览器 <track> 仅原生支持 VTT）
    if ext in ('.srt', '.ass', '.ssa', '.sub', '.smi'):
        try:
            with open(filepath, 'r', encoding='utf-8', errors='replace') as f:
                content = f.read()
            vtt_content = _any_to_vtt(content, ext)
            resp = make_response(vtt_content)
            resp.headers['Content-Type'] = 'text/vtt; charset=utf-8'
            resp.headers['Cache-Control'] = 'no-cache'
            return resp
        except Exception:
            pass

    # 兜底：原样返回
    return send_from_directory(os.path.dirname(filepath), os.path.basename(filepath))



@video_bp.route('/subtitle/list', methods=['POST'])
@require_login
def list_subtitle_files():
    """列出指定视频字幕目录下的所有字幕文件"""
    data = request.get_json(silent=True) or {}
    video_path = data.get('video_path')
    if not video_path:
        return jsonify({'files': []})
    um = current_app.config['USER_MANAGER']
    user = um.get_user_info(session['username'])
    real_path = _find_actual_file(user, video_path)
    if not real_path:
        return jsonify({'files': []})

    cfg = current_app.config.get('CONFIG_MANAGER')
    base_dirs = [
        cfg.get_server_config().get('subtitle_output_dir', 'huanchun/subtitles') if cfg else 'huanchun/subtitles',
        'huanchun/subtitles',
        'subtitles',
    ]
    directory = None
    for d in base_dirs:
        if os.path.isdir(d):
            directory = d
            break

    video_base = os.path.splitext(os.path.basename(real_path))[0]

    # 收集所有可能包含字幕的目录
    all_search_dirs = []

    # 1. video_Metadata 字幕目录（优先）
    username = session.get('username', '')
    safe_base = sanitize_metadata_base(video_base)
    vm_sub_dir = os.path.join(JOIN_USER_DATA_DIR, username, 'video_Metadata', safe_base, 'subtitles')
    if os.path.isdir(vm_sub_dir):
        all_search_dirs.append(vm_sub_dir)

    # 2. 标准字幕目录
    if directory:
        sub_dir = os.path.join(directory, video_base)
        if os.path.isdir(sub_dir) and sub_dir not in all_search_dirs:
            all_search_dirs.append(sub_dir)
        if directory not in all_search_dirs:
            all_search_dirs.append(directory)

    if not all_search_dirs:
        return jsonify({'files': []})

    files = []
    seen = set()

    def _scan_dir(dir_path):
        if not os.path.isdir(dir_path):
            return
        abs_dir = os.path.abspath(dir_path)
        for fname in os.listdir(dir_path):
            fpath = os.path.join(dir_path, fname)
            if not os.path.isfile(fpath):
                continue
            fext = os.path.splitext(fname)[1].lower()
            if fext not in ('.srt', '.vtt', '.ass', '.ssa', '.sub', '.smi'):
                continue
            try:
                if os.path.getsize(fpath) == 0:
                    continue
            except OSError:
                continue
            abs_fpath = os.path.abspath(fpath)
            if not abs_fpath.startswith(abs_dir):
                continue
            if fname in seen:
                continue
            seen.add(fname)
            # URL 使用相对于标准目录的路径
            if directory:
                rel_path = os.path.relpath(fpath, directory).replace('\\', '/')
            else:
                rel_path = fname
            files.append({
                'filename': fname,
                'path': fpath,
                'rel_path': rel_path,
                'size': os.path.getsize(fpath),
                'url': '/api/video/subtitle/file/' + quote(rel_path),
                'ext': fext.lstrip('.'),
            })

    for search_dir in all_search_dirs:
        _scan_dir(search_dir)
    files.sort(key=lambda x: x['filename'].lower())
    return jsonify({'files': files, 'sub_dir': all_search_dirs[0] if all_search_dirs else '', 'count': len(files)})


@video_bp.route('/subtitle/export', methods=['POST'])
@require_login
def export_subtitle_files():
    """导出字幕文件到指定目录（仅服务器本地生效）。
    
    请求参数:
        video_path (str): 视频路径
        target_dir (str): 目标导出目录（绝对路径）
        filenames (list): 要导出的字幕文件名列表，为空则导出全部
    
    返回:
        {success, exported: [{filename, target_path}], errors: [{filename, error}]}
    """
    data = request.get_json(silent=True) or {}
    video_path = data.get('video_path')
    target_dir = data.get('target_dir', '')
    filenames = data.get('filenames', [])

    if not video_path or not target_dir:
        return jsonify({'success': False, 'error': '缺少 video_path 或 target_dir 参数'}), 400

    um = current_app.config['USER_MANAGER']
    user = um.get_user_info(session['username'])
    real_path = _find_actual_file(user, video_path)
    if not real_path or not os.path.isfile(real_path):
        return jsonify({'success': False, 'error': '视频不存在'}), 404

    # 确保目标目录存在
    try:
        os.makedirs(target_dir, exist_ok=True)
    except OSError as e:
        return jsonify({'success': False, 'error': '无法创建目标目录: %s' % str(e)}), 400

    # 安全检查：防止路径遍历
    abs_target = os.path.abspath(target_dir)

    # 确定视频的元数据字幕目录
    username = session.get('username', '')
    video_base = os.path.splitext(os.path.basename(real_path))[0]
    safe_base = sanitize_metadata_base(video_base)
    vm_sub_dir = os.path.join(JOIN_USER_DATA_DIR, username, 'video_Metadata', safe_base, 'subtitles')

    # 收集源字幕文件
    source_dir = None
    if os.path.isdir(vm_sub_dir):
        source_dir = vm_sub_dir
    else:
        # 回退到标准字幕目录
        cfg = current_app.config.get('CONFIG_MANAGER')
        base_dirs = [
            cfg.get_server_config().get('subtitle_output_dir', 'huanchun/subtitles') if cfg else 'huanchun/subtitles',
            'huanchun/subtitles',
        ]
        for d in base_dirs:
            if os.path.isdir(d):
                sub_dir = os.path.join(d, video_base)
                if os.path.isdir(sub_dir):
                    source_dir = sub_dir
                    break
                if os.path.isdir(d):
                    source_dir = d
                    break

    if not source_dir:
        return jsonify({'success': False, 'error': '未找到字幕文件'}), 404

    # 扫描字幕文件
    subtitle_exts = frozenset({'.srt', '.vtt', '.ass', '.ssa', '.sub', '.smi'})
    all_subs = []
    for fname in os.listdir(source_dir):
        fpath = os.path.join(source_dir, fname)
        if not os.path.isfile(fpath):
            continue
        fext = os.path.splitext(fname)[1].lower()
        if fext not in subtitle_exts:
            continue
        if filenames and fname not in filenames:
            continue
        all_subs.append(fname)

    exported = []
    errors = []
    for fname in all_subs:
        src_path = os.path.join(source_dir, fname)
        dst_path = os.path.join(abs_target, fname)
        try:
            # 安全检查：目标路径必须在 abs_target 下
            abs_dst = os.path.abspath(dst_path)
            if not abs_dst.startswith(abs_target):
                errors.append({'filename': fname, 'error': '非法目标路径'})
                continue
            import shutil
            shutil.copy2(src_path, dst_path)
            exported.append({'filename': fname, 'target_path': dst_path})
        except Exception as e:
            errors.append({'filename': fname, 'error': str(e)})

    return jsonify({
        'success': True,
        'exported': exported,
        'errors': errors,
        'source_dir': source_dir,
        'target_dir': abs_target,
    })


def _srt_to_vtt(srt_content):
    """SRT 格式转换为 WebVTT 格式（去掉序号行）"""
    lines = srt_content.splitlines()
    vtt_lines = ['WEBVTT', '']
    i = 0
    while i < len(lines):
        line = lines[i].strip()
        # 检测序号行（纯数字，且下一行包含时间码 -->）
        if line.isdigit() and i + 1 < len(lines) and '-->' in lines[i + 1]:
            i += 1  # 跳过序号行
            continue
        # 替换时间码中的逗号为句号
        if '-->' in line:
            converted = re.sub(
                r'(\d{2}:\d{2}:\d{2}),(\d{3})',
                r'\1.\2',
                line
            )
            vtt_lines.append(converted)
        else:
            vtt_lines.append(line)
        i += 1
    return '\n'.join(vtt_lines)


def _ass_to_vtt(content):
    """ASS/SSA 格式转换为 WebVTT（解析 [Events] 段的 Dialogue 行）。"""
    vtt_lines = ['WEBVTT', '']
    in_events = False
    for raw in content.splitlines():
        line = raw.strip()
        if not line:
            continue
        if line.startswith('['):
            in_events = line.lower() == '[events]'
            continue
        if not in_events or not line.lower().startswith('dialogue:'):
            continue
        # Dialogue: Layer,Start,End,Style,Name,MarginL,MarginR,MarginV,Effect,Text
        parts = line.split(',', 9)
        if len(parts) < 10:
            continue
        start, end, text = parts[1], parts[2], parts[9]
        start_vtt = _ass_time_to_vtt(start)
        end_vtt = _ass_time_to_vtt(end)
        if not start_vtt or not end_vtt:
            continue
        # 去除 ASS 内联样式标签 {\...} 与换行符转义
        text = re.sub(r'\{[^}]*\}', '', text)
        text = text.replace('\\N', ' ').replace('\\n', ' ').strip()
        if not text:
            continue
        vtt_lines.append('%s --> %s' % (start_vtt, end_vtt))
        vtt_lines.append(text)
        vtt_lines.append('')
    return '\n'.join(vtt_lines)


def _ass_time_to_vtt(t):
    """ASS 时间 H:MM:SS.cc（百分秒）转 VTT HH:MM:SS.mmm。"""
    m = re.match(r'^(\d+):(\d{2}):(\d{2})\.(\d{2})$', t.strip())
    if not m:
        return None
    h, mi, s, cs = m.groups()
    return '%02d:%s:%s.%s%s' % (int(h), mi, s, cs, '0')


def _sub_to_vtt(content):
    """SUB 格式转换为 WebVTT。兼容 SubRip 与 MicroDVD 两种子格式。"""
    stripped = content.lstrip()
    if '-->' in content:
        return _srt_to_vtt(content)
    # MicroDVD: {startF}{endF}text（帧号，按 25fps 估算）
    vtt_lines = ['WEBVTT', '']
    for raw in content.splitlines():
        m = re.match(r'\{(\d+)\}\{(\d+)\}(.*)', raw.strip())
        if not m:
            continue
        start = _frame_to_vtt(int(m.group(1)))
        end = _frame_to_vtt(int(m.group(2)))
        text = m.group(3).strip()
        if not text:
            continue
        vtt_lines.append('%s --> %s' % (start, end))
        vtt_lines.append(text)
        vtt_lines.append('')
    return '\n'.join(vtt_lines)


def _frame_to_vtt(frame):
    """MicroDVD 帧号按 25fps 转 VTT 时间码。"""
    seconds = frame / 25.0
    ms = int(round((seconds - int(seconds)) * 1000))
    h = int(seconds // 3600)
    m = int((seconds % 3600) // 60)
    s = int(seconds % 60)
    return '%02d:%02d:%02d.%03d' % (h, m, s, ms)


def _smi_to_vtt(content):
    """SAMI(SMI) 格式转换为 WebVTT（解析 <SYNC Start=ms> 块）。"""
    vtt_lines = ['WEBVTT', '']
    pend_start = None
    pend_text = []
    for m in re.finditer(r'<SYNC\s+Start=(\d+)\s*>(.*?)(?=<SYNC|</BODY>|$)', content, re.IGNORECASE | re.DOTALL):
        start_ms = int(m.group(1))
        text = re.sub(r'<[^>]+>', '', m.group(2))
        text = text.replace('&nbsp;', ' ').strip()
        if not text:
            continue
        if pend_start is not None:
            vtt_lines.append('%s --> %s' % (_ms_to_vtt(pend_start), _ms_to_vtt(start_ms)))
            vtt_lines.append(''.join(pend_text))
            vtt_lines.append('')
        pend_start = start_ms
        pend_text = [text]
    # 收尾最后一条
    if pend_start is not None:
        vtt_lines.append('%s --> %s' % (_ms_to_vtt(pend_start), _ms_to_vtt(pend_start + 2000)))
        vtt_lines.append(''.join(pend_text))
        vtt_lines.append('')
    return '\n'.join(vtt_lines)


def _ms_to_vtt(ms):
    """毫秒转 VTT HH:MM:SS.mmm。"""
    ms = int(ms)
    h = ms // 3600000
    m = (ms % 3600000) // 60000
    s = (ms % 60000) // 1000
    r = ms % 1000
    return '%02d:%02d:%02d.%03d' % (h, m, s, r)


def _any_to_vtt(content, ext):
    """按扩展名分发到对应格式到 WebVTT 的转换。"""
    if ext == '.srt':
        return _srt_to_vtt(content)
    if ext in ('.ass', '.ssa'):
        return _ass_to_vtt(content)
    if ext == '.sub':
        return _sub_to_vtt(content)
    if ext == '.smi':
        return _smi_to_vtt(content)
    return content


@video_bp.route('/subtitle/request', methods=['POST'])
@require_login
def request_subtitle():
    """前台申请生成字幕，返回任务ID用于轮询进度

    provider: 'local'（默认，本地/云端 ASR，走中心页「识别与模型」默认方案）
              'vivo'  → vivo 语音转写插件（外部应用；仅检测到插件时前端才显示该入口）
    """
    data = request.get_json(silent=True) or {}
    video_path = data.get('video_path')
    source_lang = data.get('source_lang')
    prompt_name = (data.get('prompt_name') or '').strip() or None
    provider = (data.get('provider') or 'local').strip().lower() or 'local'
    if provider not in ('local', 'vivo'):
        return jsonify({'error': '不支持的识别引擎: %s（仅支持 local / vivo）' % provider}), 400
    if provider == 'vivo':
        # 插件缺失/不可执行时前端本就应隐藏入口，这里兜底报错
        try:
            from backend.api.plugin.adapters import load_asr_part
            _api = load_asr_part('api')
            if _api is None:
                raise RuntimeError('未安装可用的语音转写插件')
            _vivo_plugin = _api.require_client()
        except Exception as _ve:
            return jsonify({'error': 'vivo 语音转写插件不可用: %s。请在「插件管理」中确认该插件已放置并重启服务' % _ve}), 503
        # 语言能力以插件实测能力矩阵为准（v0.2：文件引擎 中/英；实时引擎 中/英/日/韩；
        # 翻译机同传 英/日/韩/俄/法/德/西/泰，免账号）。不支持的语言退回自动检测，
        # 避免任务提交后才在 worker 里报「无模型」。
        try:
            from backend.api.plugin.adapters import load_asr_part
            _vl = load_asr_part('langs')
            if _vl is not None and source_lang and not _vl.is_supported(source_lang, _vivo_plugin.langs()):
                source_lang = None
        except Exception:
            if source_lang and source_lang not in ('zh', 'en', 'ja', 'ko'):
                source_lang = None
    if not video_path:
        return jsonify({'error': '缺少视频路径'}), 400

    valid_langs = {'zh', 'ja', 'en', 'ko', 'ru', 'vi', 'th', 'ar', 'hi', 'tr', 'pl', 'cs',
                   'fr', 'de', 'es', 'it', 'pt', 'sv', 'da', 'no', 'fi', 'el', 'he', 'uk', 'ro', 'hu'}
    if source_lang and source_lang not in valid_langs:
        source_lang = None

    um = current_app.config['USER_MANAGER']
    user = um.get_user_info(session['username'])
    real_path = _find_actual_file(user, video_path)
    if not real_path or not os.path.isfile(real_path):
        return jsonify({'error': '视频不存在'}), 404
    subtitle_mgr = current_app.config.get('_get_subtitle_manager')() if current_app.config.get('_get_subtitle_manager') else current_app.config.get('SUBTITLE_MANAGER')
    if not subtitle_mgr:
        return jsonify({'error': '字幕服务未启用'}), 503
    try:
        # vivo 插件任务不依赖本地 whisper/funasr 引擎与模型，跳过本地就绪检查
        if provider != 'vivo':
            engine_name = (subtitle_mgr.cfg.get_server_config().get('subtitle_engine')
                        or subtitle_mgr.downloader.get_installed_engine()
                        or 'faster-whisper')
            size = subtitle_mgr.cfg.get_server_config().get('subtitle_model', 'small')
            if not subtitle_mgr.model_exists(engine=engine_name, size=size):
                available = subtitle_mgr.list_local_models(engine_name) or []
                return jsonify({
                    'error': '模型文件不存在（引擎: %s, 尺寸: %s）。已下载: %s，请在管理后台下载对应模型'
                               % (engine_name, size, ', '.join(available) if available else '无')
                }), 503
            if subtitle_mgr.engine is None:
                subtitle_mgr._init_engine(force=True)
                if subtitle_mgr.engine is None:
                    error_info = subtitle_mgr._last_init_error or {}
                    return jsonify({
                        'error': '字幕引擎初始化失败',
                        'reason': error_info.get('reason', '未知原因'),
                        'suggestion': error_info.get('suggestion', '请检查模型文件与 Python 依赖')
                    }), 503
        task_id = subtitle_mgr.submit_task(real_path, source_lang=source_lang,
                                           prompt_name=prompt_name, engine_provider=provider)
        return jsonify({'success': True, 'task_id': task_id, 'provider': provider})
    except Exception as e:
        current_app.logger.error(f"字幕申请失败: {e}", exc_info=True)
        return jsonify({'error': '字幕服务异常: %s' % str(e)}), 500


@video_bp.route('/subtitle/status/<task_id>')
@require_login
def subtitle_status(task_id):
    """查询字幕生成进度"""
    subtitle_mgr = current_app.config.get('_get_subtitle_manager')() if current_app.config.get('_get_subtitle_manager') else current_app.config.get('SUBTITLE_MANAGER')
    if not subtitle_mgr:
        return jsonify({'error': '字幕服务未启用'}), 503
    status = subtitle_mgr.get_task_status(task_id)
    if not status:
        return jsonify({'error': '任务不存在'}), 404
    # 组装所有字幕文件列表（URL形式，便于前端加载）
    subtitles = []
    output_dir = subtitle_mgr.cfg.get_server_config().get('subtitle_output_dir', 'huanchun/subtitles')

    def _add_if_exists(label, path):
        if path and os.path.exists(path):
            fn = os.path.basename(path)
            rel_path = os.path.relpath(path, output_dir).replace('\\', '/')
            subtitles.append({
                'label': label,
                'filename': fn,
                'path': path,
                'url': f'/api/video/subtitle/file/{quote(rel_path)}',
            })

    _add_if_exists('原版字幕', status.vtt_original)
    _add_if_exists('中文翻译', status.vtt_translated)
    _add_if_exists('双语字幕', getattr(status, 'vtt_bilingual', None))

    return jsonify({
        'id': status.id,
        'status': status.status,
        'progress': round(status.progress * 100, 1),
        'current_time': status.current_time,
        'total_duration': status.total_duration,
        'speed': round(status.speed, 2),
        'error': status.error,
        'vtt_original': status.vtt_original,
        'vtt_translated': status.vtt_translated,
        'vtt_bilingual': getattr(status, 'vtt_bilingual', None),
        'subtitles': subtitles,
        'device_used': status.device_used,
        'logs': getattr(status, 'logs', []),
    })


@video_bp.route('/subtitle/health')
@require_login
def subtitle_health():
    """字幕服务健康检查"""
    subtitle_mgr = current_app.config.get('_get_subtitle_manager')() if current_app.config.get('_get_subtitle_manager') else current_app.config.get('SUBTITLE_MANAGER')
    if not subtitle_mgr:
        return jsonify({
            'success': False,
            'error': '字幕服务未启用',
        }), 503

    result = {
        'success': True,
        'engine_status': 'running' if subtitle_mgr.engine else 'stopped',
        'hardware': subtitle_mgr.smart.hw,
        'installed_engines': subtitle_mgr.smart.get_installed_engines(),
        'available_models': subtitle_mgr.smart.plan().get('available_models', {}),
    }

    if subtitle_mgr._last_init_error:
        result['last_init_error'] = subtitle_mgr._last_init_error

    return jsonify(result)


@video_bp.route('/subtitle/cancel/<task_id>', methods=['POST'])
@require_login
def cancel_subtitle(task_id):
    """取消指定字幕生成任务"""
    subtitle_mgr = current_app.config.get('_get_subtitle_manager')() if current_app.config.get('_get_subtitle_manager') else current_app.config.get('SUBTITLE_MANAGER')
    if not subtitle_mgr:
        return jsonify({'error': '字幕服务未启用'}), 503

    status = subtitle_mgr.get_task_status(task_id)
    if not status:
        return jsonify({'error': '任务不存在'}), 404

    # 检查任务状态
    if status.status in ['done', 'cancelled', 'error']:
        return jsonify({
            'success': False,
            'error': f'任务已是 {status.status} 状态，无法取消'
        }), 400

    # 尝试取消任务
    success = subtitle_mgr.cancel_task(task_id)

    if success:
        return jsonify({
            'success': True,
            'message': '任务已取消'
        })
    else:
        return jsonify({
            'success': False,
            'error': '取消失败'
        }), 500


@video_bp.route('/subtitle/search', methods=['GET'])
@require_login
def search_online_subtitles():
    try:
        video_path = request.args.get('path')
        lang = request.args.get('lang', 'zh')

        if not video_path:
            return jsonify({'error': '缺少视频路径'}), 400

        um = current_app.config['USER_MANAGER']
        user = um.get_user_info(session['username'])
        real_path = _find_actual_file(user, video_path)
        if not real_path or not os.path.isfile(real_path):
            return jsonify({'error': '视频不存在'}), 404

        filename = os.path.basename(real_path)
        search_query = _clean_video_title(filename)
        if not search_query:
            search_query = os.path.splitext(filename)[0]

        lang_code = LANG_MAP.get(lang, lang)

        subtitles = []
        try:
            url = 'http://api.opensubtitles.org/xml-rpc'
            payload = {
                'method': 'SearchSubtitles',
                'params': [
                    None,
                    [{
                        'sublanguageid': lang_code,
                        'query': search_query[:100]
                    }]
                ]
            }

            headers = {
                'Content-Type': 'application/json',
                'User-Agent': 'OSTestUserAgent'
            }

            response = requests.post(url, json=payload, timeout=15)
            response.raise_for_status()
            data = response.json()

            if data.get('result') == '200 OK':
                for item in data.get('data', []):
                    sub_id = item.get('IDSubtitleFile')
                    sub_lang = item.get('LanguageName', 'unknown')
                    sub_filename = item.get('SubFileName', '')
                    sub_url = item.get('SubDownloadLink', '')
                    sub_score = int(item.get('SubRating', 0))

                    subtitles.append({
                        'id': str(sub_id),
                        'language': sub_lang,
                        'filename': sub_filename,
                        'url': sub_url,
                        'score': sub_score
                    })

            subtitles.sort(key=lambda x: x.get('score', 0), reverse=True)

        except requests.exceptions.RequestException as e:
            current_app.logger.warning(f"联网搜索字幕失败: {e}")

        return jsonify({
            'success': True,
            'subtitles': subtitles,
            'query': search_query
        })

    except Exception as e:
        current_app.logger.error(f"search_online_subtitles 异常: {e}\n{traceback.format_exc()}")
        return jsonify({'success': False, 'error': str(e)}), 500


@video_bp.route('/subtitle/download', methods=['POST'])
@require_login
def download_subtitle():
    try:
        data = request.get_json(silent=True) or {}
        subtitle_id = data.get('subtitle_id')
        url = data.get('url')
        video_path = data.get('path')

        if not subtitle_id or not url or not video_path:
            return jsonify({'error': '缺少参数'}), 400

        um = current_app.config['USER_MANAGER']
        user = um.get_user_info(session['username'])
        real_path = _find_actual_file(user, video_path)
        if not real_path or not os.path.isfile(real_path):
            return jsonify({'error': '视频不存在'}), 404

        # 优先写入 video_Metadata 字幕目录
        um = current_app.config.get('USER_MANAGER')
        username = session.get('username', '')
        video_name = os.path.splitext(os.path.basename(real_path))[0]
        safe_base = sanitize_metadata_base(video_name)
        vm_sub_dir = os.path.join(JOIN_USER_DATA_DIR, username, 'video_Metadata', safe_base, 'subtitles')
        os.makedirs(vm_sub_dir, exist_ok=True)
        subtitle_dir = vm_sub_dir

        try:
            response = requests.get(url, timeout=30)
            response.raise_for_status()

            import zlib
            import io
            try:
                decompressed = zlib.decompress(response.content, zlib.MAX_WBITS | 16)
                content = decompressed.decode('utf-8', errors='replace')
            except Exception:
                content = response.content.decode('utf-8', errors='replace')

            video_name = os.path.splitext(os.path.basename(real_path))[0]
            filename = f"{video_name}.srt"
            filepath = os.path.join(subtitle_dir, filename)

            if not write_text_file(filepath, content):
                return jsonify({'success': False, 'error': '字幕文件写入失败'}), 500

            if filename.lower().endswith('.srt'):
                vtt_filename = f"{video_name}.vtt"
                vtt_path = os.path.join(subtitle_dir, vtt_filename)
                with open(filepath, 'r', encoding='utf-8', errors='replace') as f:
                    srt_content = f.read()
                vtt_content = _srt_to_vtt(srt_content)
                if not write_text_file(vtt_path, vtt_content):
                    return jsonify({'success': False, 'error': 'VTT 文件写入失败'}), 500
                filename = vtt_filename

            return jsonify({
                'success': True,
                'file_path': filename,
                'url': f'/api/video/subtitle/file/{quote(filename)}'
            })

        except requests.exceptions.RequestException as e:
            current_app.logger.error(f"下载字幕失败: {e}")
            return jsonify({'success': False, 'error': '下载字幕失败'}), 500

    except Exception as e:
        current_app.logger.error(f"download_subtitle 异常: {e}\n{traceback.format_exc()}")
        return jsonify({'success': False, 'error': str(e)}), 500
