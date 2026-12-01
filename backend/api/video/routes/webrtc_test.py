"""WebRTC 帧级直推路由（挂载到 video_bp，独立于 HLS 播放链路）。

提供：
  - POST /api/video/webrtc/token   登录用户申请 WebRTC 信令 token（绑定真实视频路径
                                   + 播放参数：max_width 分辨率/bitrate 码率/fps 帧率/position 起点）
  - GET  /api/video/webrtc/status  查询后台 WebRTC 信令服务状态

前端测试页 /webrtc_test 与正式播放器都通过 token 连接信令服务建立帧级直推会话；
HLS/go2rtc/直出链路保持不动，作为 WebRTC 不可用时的回退。
"""
import os

import av
from flask import Blueprint, current_app, jsonify, request, session

from backend.api.video.routes.playback import video_bp  # noqa: F401
from backend.api.video.services.scanner import _find_actual_file
from src.control.security.decorators import require_login, require_permission

bp: Blueprint = video_bp


def _probe_meta(path: str) -> dict:
    """探测视频元数据（时长/帧率/分辨率/是否有音频），供播放器与画质菜单使用。

    probe_error 非空＝文件不可播放（"no_video_stream"＝无视频轨，其余为解析失败：
    半截/损坏文件）。这类文件解码源一帧都产不出，调用方必须拒绝发 token，
    否则前端只会得到"黑屏无提示"。
    """
    meta = {"duration": 0.0, "fps": 0.0, "width": 0, "height": 0,
            "has_audio": False, "probe_error": None}
    try:
        container = av.open(path)
        try:
            if not container.streams.video:
                meta["probe_error"] = "no_video_stream"
                return meta
            vstream = container.streams.video[0]
            if vstream.duration:
                meta["duration"] = round(float(vstream.duration * vstream.time_base), 1)
            rate = vstream.average_rate
            if rate and rate.numerator:
                # average_rate 是 Fraction，round 后仍是 Fraction，需转 float 才能 JSON 序列化
                meta["fps"] = float(round(rate, 2))
            vctx = vstream.codec_context
            meta["width"] = vctx.width
            meta["height"] = vctx.height
            meta["has_audio"] = bool(container.streams.audio)
        finally:
            container.close()
    except Exception as e:
        meta["probe_error"] = str(e)
    return meta


@video_bp.route('/webrtc/token', methods=['POST'])
@require_login
@require_permission('video')
def webrtc_token():
    data = request.get_json(silent=True) or {}
    video_path = data.get('video_path')
    if not video_path:
        return jsonify({'success': False, 'error': '缺少视频路径'}), 400

    um = current_app.config.get('USER_MANAGER')
    if not um:
        return jsonify({'success': False, 'error': '用户管理器未初始化'}), 500

    user = um.get_user_info(session['username'])
    real_path = _find_actual_file(user, video_path)
    if not real_path or not os.path.isfile(real_path):
        return jsonify({'success': False, 'error': '视频不存在', 'path': video_path}), 404

    # 文件必须先能解析：探测失败＝半截/损坏文件，解码源产不出任何帧，
    # 放行只会让前端进入"黑屏无提示"。直接 422 拒绝并给出明确文案
    # （先于信令服务检查：坏文件与服务状态无关，永远是 SOURCE_INVALID）。
    meta = _probe_meta(real_path)
    if meta["probe_error"]:
        current_app.logger.warning("[WebRTC] 拒绝不可播放文件 user=%s 视频=%s err=%s",
                                   session['username'], os.path.basename(real_path),
                                   meta["probe_error"])
        if meta["probe_error"] == "no_video_stream":
            msg = '该文件不含视频轨，无法播放'
        else:
            msg = '视频文件已损坏或不完整，无法解码。请重新下载或替换该文件后重试。'
        return jsonify({
            'success': False,
            'code': 'SOURCE_INVALID',
            'error': msg,
            'detail': meta["probe_error"],
        }), 422

    mgr = current_app.config.get('WEBRTC_STREAM')
    if not mgr or not mgr.started:
        return jsonify({'success': False, 'error': 'WebRTC 测试服务未启动'}), 503

    # 播放参数（画质/码率/帧率/起点），非法值忽略
    params = {}
    for key, cast in (('max_width', int), ('bitrate', int), ('fps', float), ('position', float)):
        try:
            val = cast(data.get(key) or 0)
            if val > 0:
                params[key] = val
        except (TypeError, ValueError):
            pass

    # ===== 高压源自动降档 =====
    # 实测（2026-09-27）：4K60 源原画直推（max_width=0、fps=源帧率 59.94、码率=源×1.5≈37Mbps）
    # ⇒ 客户端软解 + 核显滤镜上传 + 服务端 PyAV 帧搬运叠加，整机 CPU 75-90%、播放卡顿。
    # 原画/未显式选 4K 的请求遇到 4K 或 >40fps 源时，自动降到 1080p30@8Mbps；
    # 显式选 4K 档也把帧率钳到 30（4K60 超出本机预算）。
    src_w = int(meta.get("width") or 0)
    src_h = int(meta.get("height") or 0)
    src_fps = float(meta.get("fps") or 0)
    notice = None
    is_4k = src_w >= 3840 or src_h >= 2160
    if (is_4k or src_fps > 40) and params.get("max_width", 0) < 3840:
        params["max_width"] = 1920
        params["fps"] = min(params.get("fps") or 30.0, 30.0)
        params["bitrate"] = params.get("bitrate") or 8_000_000
        notice = '4K/高帧率源已自动降档至 1080p30（原画直推会导致严重卡顿）'
        current_app.logger.info(
            "[WebRTC] 高压源自动降档 %dx%d@%.2ffps -> 1080p30 user=%s 视频=%s",
            src_w, src_h, src_fps, session['username'], os.path.basename(real_path))
    elif is_4k and src_fps > 40:
        params["fps"] = 30.0
        notice = '4K 源帧率已限至 30fps'
    token = mgr.create_token(session['username'], real_path, params)
    # 信令地址用请求主机名（支持手机经局域网 IP 访问），不再硬编码 127.0.0.1
    host = request.host.split(':')[0] if request.host else '127.0.0.1'
    current_app.logger.info("[WebRTC] 申请 token user=%s 视频=%s params=%s",
                            session['username'], os.path.basename(real_path), params)
    return jsonify({
        'success': True,
        'token': token,
        'signal_url': f'http://{host}:{mgr.port}/offer',
        'seek_url': f'http://{host}:{mgr.port}/seek',
        'pause_url': f'http://{host}:{mgr.port}/pause',
        'fps': meta['fps'] or mgr.default_fps,
        'bitrate': params.get('bitrate') or mgr.default_bitrate,
        'metadata': meta,
        'path': real_path,
    })


@video_bp.route('/webrtc/status', methods=['GET'])
@require_login
def webrtc_status():
    mgr = current_app.config.get('WEBRTC_STREAM')
    if not mgr:
        return jsonify({'success': True, 'started': False, 'error': 'WebRTC 服务未初始化'})
    return jsonify({'success': True, 'status': mgr.get_status()})


@video_bp.route('/webrtc/loss', methods=['POST'])
@require_login
def webrtc_loss():
    """前端丢包监测上报：把浏览器 getStats 的 video/audio 丢包率写入后端日志。

    手机端看不到浏览器 Console，丢包率落 app.log 供排查（每次采样间隔 >=10s
    上报一次；丢包率超 3%/5% 立即上报）。
    """
    data = request.get_json(silent=True) or {}
    token = str(data.get('token') or '')[:8]
    current_app.logger.info(
        "[WebRTC丢包] token=%s video=%.2f%% audio=%.2f%% (vL=%d/vR=%d aL=%d/aR=%d)",
        token,
        float(data.get('video_loss') or 0),
        float(data.get('audio_loss') or 0),
        int(data.get('video_lost') or 0),
        int(data.get('video_recv') or 0),
        int(data.get('audio_lost') or 0),
        int(data.get('audio_recv') or 0),
    )
    return jsonify({'success': True})
