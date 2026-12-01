"""视频播放控制路由：raw + codec 标记（HLS 已全面停用）。

定义唯一的 video_bp Blueprint 实例（所有子路由文件共用此实例，保证 endpoint 名不变）。
FR-8 合规：routes 层禁 subprocess/ffmpeg/ffprobe（已下沉 services/stream_router.py）。

2026-08-30：HLS 播放链路全面停用，仅保留 WebRTC（前端优先）与原始文件流（raw）。
- /hls_play 只返回 type=raw 或 type=unsupported_codec，不再启动 HLS 转码 / go2rtc remux / mpegts。
- 原 HLS 流式接口（hls_stream/hls_segment/hls_status/...）整体注释，避免死代码误入。
"""
import os
import re
import uuid
import time
import logging
import traceback
from urllib.parse import quote, unquote

logger = logging.getLogger(__name__)

from flask import Blueprint, request, session, jsonify, current_app

from src.control.security.decorators import require_login, require_permission

from backend.api.video.services.scanner import _find_actual_file
from backend.api.video.services.stream_router import _detect_video_codec, _detect_video_info

# ===== 唯一 video_bp 实例（其他子路由文件 from .playback import video_bp）=====
video_bp = Blueprint('video', __name__)


# ===== 播放决策路由（HLS 已停用，仅 raw / unsupported_codec）=====
@video_bp.route('/hls_play', methods=['POST'])
@require_login
@require_permission('video')
def hls_play():
    """播放决策：仅支持 WebRTC（前端优先）与原始文件流（raw）两种通道。

    HLS 转码 / go2rtc remux / mpegts 链路已停用（2026-08-30 起只保留 webrtc+raw）。
    本接口只返回两种结果：
      - type=raw                 原生格式/可原生解码 → 前端直连 /api/video/raw
      - type=unsupported_codec   非原生编码（HEVC/AV1 等）→ 前端引导前往转码任务
    """
    try:
        data = request.get_json(silent=True) or {}
        video_path = data.get('video_path') or request.form.get('video_path')
        force_raw = data.get('force_raw', False)

        um = current_app.config.get('USER_MANAGER')
        if not um:
            return jsonify({
                'success': True,
                'type': 'raw',
                'url': f'/api/video/raw?path={quote(video_path)}',
                'error': '用户管理器未初始化'
            }), 200

        user = um.get_user_info(session['username'])
        real_path = _find_actual_file(user, video_path)
        if not real_path:
            return jsonify({'error': '视频不存在', 'path': video_path}), 404

        video_size = os.path.getsize(real_path)
        video_size_mb = video_size / (1024 * 1024)
        username = session.get('username', 'unknown')

        # ===== 播放决策：客户端能力感知（Jellyfin DeviceProfile 的轻量实现）=====
        # caps 来自前端 client_caps.js 的 mediaCapabilities 实测（按设备缓存 7 天）：
        #   caps.codecs.{h264,hevc8,hevc10,av1,vp9,mpeg4}  caps.containers.{mp4,mkv,...}
        # 决策：
        #   1) 容器：原生 <video> 不认 mkv/avi ⇒ 不支持（remux 档规划中）
        #   2) 编码：caps 实测 supported ⇒ raw 直连（含 HEVC/AV1，连 4K60 硬解也实测可播）
        #            caps 实测不支持 ⇒ 不支持
        #            caps 未覆盖该编码（None）⇒ 回退静态黑名单（旧行为兜底）
        # force_raw 仍可强制直出（用户显式覆盖）。
        NON_NATIVE_CODECS = {'hevc', 'av1', 'h265', 'mpeg4', 'mpeg2video'}
        info = _detect_video_info(real_path) or {}
        detected_codec = info.get('codec') or _detect_video_codec(real_path)
        pix_fmt = info.get('pix_fmt') or ''
        caps = data.get('caps') if isinstance(data.get('caps'), dict) else {}
        caps_codecs = caps.get('codecs') or {}
        caps_containers = caps.get('containers') or {}
        ext = os.path.splitext(real_path)[1].lower().lstrip('.')

        # 1) 容器检查：caps 缺失时按已知不兼容容器兜底（mkv/avi 原生 <video> 不认）
        container_ok = caps_containers.get(ext, ext not in ('mkv', 'avi', 'ts', 'flv')) if ext else True

        # 2) 编码检查：10-bit 源（pix_fmt 含 10）需要 Main10（hevc10）能力
        codec_key = detected_codec.lower() if detected_codec else None
        if codec_key == 'hevc' and '10' in pix_fmt:
            client_support = caps_codecs.get('hevc10')
        else:
            client_support = caps_codecs.get(codec_key) if codec_key else None

        has_non_native_codec = bool(detected_codec and codec_key in NON_NATIVE_CODECS)
        unsupported_reason = None
        if not container_ok:
            unsupported_reason = '容器 .%s 浏览器不直接支持（remux 通道规划中）' % ext
        elif client_support is False:
            unsupported_reason = '当前设备实测不支持 %s 解码' % detected_codec
        elif client_support is None and has_non_native_codec:
            unsupported_reason = '当前视频编码为 %s，此设备无法原生播放' % detected_codec

        if unsupported_reason and not force_raw:
            udm = current_app.config.get('USER_DATA_MANAGER')
            if udm:
                udm.mark_unsupported_codec(username, video_path, detected_codec)
            logger.info("[视频播放] 用户: %s | 视频: %s | 方式: 不支持(%s) 引导转码 | caps=%s",
                        username, os.path.basename(real_path), unsupported_reason,
                        str(caps_codecs) if caps_codecs else '无')
            return jsonify({
                'success': False,
                'type': 'unsupported_codec',
                'error': unsupported_reason + '，请先转码',
                'codec': detected_codec,
                'video_path': video_path,
                'transcode_url': '/settings?tab=transcode-jobs&open_transcode=1'
            }), 200

        # 原始文件流直出（HLS 已停用，无并发转码会话/无 go2rtc remux）
        udm = current_app.config.get('USER_DATA_MANAGER')
        if udm:
            udm.increment_play_count(username, video_path)
        logger.info("[视频播放] 用户: %s | 视频: %s | 方式: 原始文件流(%s) | 大小: %.1fMB",
                    username, os.path.basename(real_path), os.path.splitext(real_path)[1].lower(), video_size_mb)
        return jsonify({
            'success': True,
            'type': 'raw',
            'url': f'/api/video/raw?path={quote(video_path)}',
            'video_size_mb': round(video_size_mb, 1),
            'video_path': video_path,
            'hls_available': False,
            'async_hls': False,
            'warn': 'HLS 已停用，当前仅 WebRTC/原始文件流播放'
        })
    except Exception as e:
        current_app.logger.error(f"hls_play 异常: {e}\n{traceback.format_exc()}")
        try:
            req_data = request.get_json(silent=True) or {}
            video_path = req_data.get('video_path', '')
        except Exception:
            video_path = ''
        return jsonify({
            'success': False,
            'type': 'raw',
            'error': '播放服务异常',
            'url': f'/api/video/raw?path={quote(video_path)}' if video_path else None
        }), 500


@video_bp.route('/mark_unsupported_codec', methods=['POST'])
@require_login
@require_permission('video')
def mark_unsupported_codec():
    """手动标记视频为浏览器不支持的编码"""
    data = request.get_json(silent=True) or {}
    video_path = data.get('video_path')
    codec = data.get('codec')
    if not video_path:
        return jsonify({'success': False, 'error': '缺少视频路径'}), 400
    udm = current_app.config.get('USER_DATA_MANAGER')
    if udm:
        udm.mark_unsupported_codec(session.get('username', 'unknown'), video_path, codec or 'unknown')
    return jsonify({'success': True})


@video_bp.route('/unmark_unsupported_codec', methods=['POST'])
@require_login
@require_permission('video')
def unmark_unsupported_codec():
    """移除视频的不支持编码标记"""
    data = request.get_json(silent=True) or {}
    video_path = data.get('video_path')
    if not video_path:
        return jsonify({'success': False, 'error': '缺少视频路径'}), 400
    udm = current_app.config.get('USER_DATA_MANAGER')
    if udm:
        udm.unmark_unsupported_codec(session.get('username', 'unknown'), video_path)
    return jsonify({'success': True})


@video_bp.route('/unsupported_codecs', methods=['GET'])
@require_login
@require_permission('video')
def get_unsupported_codecs():
    """获取当前用户标记为不支持编码的视频列表"""
    udm = current_app.config.get('USER_DATA_MANAGER')
    if udm:
        data = udm.get_unsupported_codecs(session.get('username', 'unknown'))
        return jsonify({'success': True, 'data': data})
    return jsonify({'success': False, 'error': '用户数据管理器未初始化'}), 500


# ======================================================================
# 以下 HLS 流式接口已随 HLS 全面停用而整体注释（仅保留 raw + WebRTC）。
# 如需恢复 HLS 播放，取消注释并同步恢复前端决策链即可。
# ======================================================================
# @video_bp.route('/hls_status', methods=['POST'])
# @require_login
# def hls_status():
#     ...（已停用）
#
# @video_bp.route('/hls/switch_quality', methods=['POST'])
# @require_login
# def hls_switch_quality():
#     ...（已停用）
#
# @video_bp.route('/hls/cache_status/<path:video_id>')
# @require_login
# def hls_cache_status(video_id):
#     ...（已停用）
#
# @video_bp.route('/hls_stream')
# @require_login
# def hls_stream():
#     ...（已停用）
#
# @video_bp.route('/hls_segment/<quality>/<int:segment_num>')
# @require_login
# def hls_segment(quality, segment_num):
#     ...（已停用）
#
# @video_bp.route('/hls_seek', methods=['POST'])
# @require_login
# def hls_seek():
#     ...（已停用）
#
# @video_bp.route('/hls_end', methods=['POST'])
# @require_login
# def hls_end():
#     ...（已停用）
#
# @video_bp.route('/hls_position', methods=['POST'])
# @require_login
# def hls_position():
#     ...（已停用）
#
# @video_bp.route('/hls/<token>/<quality>/<path:filename>')
# def serve_hls_quality(token, quality, filename):
#     ...（已停用）
#
# @video_bp.route('/hls/<token>/<path:filename>')
# def serve_hls_legacy(token, filename):
#     ...（已停用）
#
# @video_bp.route('/hls/cache/info')
# @require_login
# def hls_cache_info():
#     ...（已停用）


# ===== 原始文件流（raw）=====
CHUNK_SIZE = 1024 * 1024


def _stream_file_range(file_path, start, end, chunk_size=CHUNK_SIZE):
    with open(file_path, 'rb') as f:
        f.seek(start)
        bytes_remaining = end - start + 1
        while bytes_remaining > 0:
            read_size = min(chunk_size, bytes_remaining)
            data = f.read(read_size)
            if not data:
                break
            yield data
            bytes_remaining -= len(data)


def _stream_file_full(file_path, chunk_size=CHUNK_SIZE):
    with open(file_path, 'rb') as f:
        while True:
            data = f.read(chunk_size)
            if not data:
                break
            yield data


@video_bp.route('/raw_token')
@require_login
def raw_token():
    """为原生播放器申请临时 raw 流鉴权 token"""
    path = request.args.get('path')
    if not path:
        return jsonify({'error': '缺少视频路径参数'}), 400

    tokens = current_app.config.setdefault('RAW_TOKENS', {})
    # 清理过期 token，避免内存无限增长
    now = time.time()
    expired = [k for k, v in tokens.items() if now - v.get('time', 0) > 3600]
    for k in expired:
        tokens.pop(k, None)

    token = str(uuid.uuid4())
    # 以解码后的真实路径保存，避免 URL 编码差异导致校验失败
    tokens[token] = {
        'username': session['username'],
        'path': unquote(path),
        'time': now
    }
    return jsonify({'success': True, 'token': token, 'expires': 3600})


@video_bp.route('/raw')
def serve_raw():
    try:
        path = request.args.get('path')
        if not path:
            return jsonify({'error': '缺少视频路径参数'}), 400

        um = current_app.config.get('USER_MANAGER')
        if not um:
            return jsonify({'error': '用户管理器未初始化'}), 500

        # 支持 token 鉴权（用于原生播放器 Cookie 不可靠的场景）
        username = None
        token = request.args.get('token')
        tokens = current_app.config.setdefault('RAW_TOKENS', {})
        if token:
            entry = tokens.get(token)
            if not entry:
                return jsonify({'error': 'Token无效'}), 403
            if time.time() - entry.get('time', 0) > 3600:
                tokens.pop(token, None)
                return jsonify({'error': 'Token已过期'}), 403
            username = entry.get('username')
            # token 与路径绑定，防止盗用；兼容 URL 编码差异
            entry_path = unquote(entry.get('path') or '')
            if entry_path != path:
                return jsonify({'error': 'Token路径不匹配'}), 403

        if not username:
            if 'username' not in session:
                return jsonify({'error': '未登录', 'code': 'ERR_UNAUTHORIZED'}), 401
            username = session['username']

        user = um.get_user_info(username)
        real_path = _find_actual_file(user, path)
        if not real_path or not os.path.isfile(real_path):
            return jsonify({'error': '文件不存在'}), 404

        size = os.path.getsize(real_path)
        logger.info("[原始文件流] 用户: %s | 视频: %s | 大小: %.1fMB", username, os.path.basename(real_path), size / 1024 / 1024)
        ext = os.path.splitext(real_path)[1].lower()
        mime_map = {
            '.mp4': 'video/mp4',
            '.mkv': 'video/x-matroska',
            '.avi': 'video/x-msvideo',
            '.mov': 'video/quicktime',
            '.flv': 'video/x-flv',
            '.wmv': 'video/x-ms-wmv',
            '.webm': 'video/webm',
            '.m4v': 'video/x-m4v',
            '.m3u8': 'application/x-mpegURL',
            '.ts': 'video/mp2t',
            '.mpg': 'video/mpeg',
            '.mpeg': 'video/mpeg',
            '.3gp': 'video/3gpp',
            '.f4v': 'video/x-f4v',
            '.m2ts': 'video/mp2t',
            '.mts': 'video/mp2t',
        }
        mimetype = mime_map.get(ext, 'application/octet-stream')

        range_header = request.headers.get('Range', None)
        if range_header:
            try:
                range_match = re.match(r'bytes=(\d+)-(\d*)', range_header)
                if range_match:
                    start = int(range_match.group(1))
                    end = int(range_match.group(2)) if range_match.group(2) else size - 1
                    end = min(end, size - 1)
                    if start > end:
                        return jsonify({'error': 'Invalid range'}), 416
                    chunk_size = end - start + 1
                    resp = current_app.response_class(
                        _stream_file_range(real_path, start, end),
                        mimetype=mimetype,
                        status=206
                    )
                    resp.headers['Content-Range'] = f'bytes {start}-{end}/{size}'
                    resp.headers['Content-Length'] = chunk_size
                    resp.headers['Accept-Ranges'] = 'bytes'
                    resp.headers['Cache-Control'] = 'public, max-age=3600'
                    return resp
            except Exception as e:
                current_app.logger.error(f"Range请求处理失败: {e}")

        resp = current_app.response_class(
            _stream_file_full(real_path),
            mimetype=mimetype
        )
        resp.headers['Content-Length'] = size
        resp.headers['Accept-Ranges'] = 'bytes'
        resp.headers['Cache-Control'] = 'public, max-age=3600'
        return resp
    except Exception as e:
        current_app.logger.error(f"serve_raw 异常: {e}\n{traceback.format_exc()}")
        return jsonify({'error': str(e)}), 500
