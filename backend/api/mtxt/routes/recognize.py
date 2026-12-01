"""mtxt recognize 路由：同步识别接口（校对页单句重识别用）。

与 mtxt_task 的批量异步识别不同，这里提供轻量同步识别：
- 单文件快速识别（用于预览）
- 单句重新识别（校对时对某句不满意，用不同引擎重识别）

FR-8 合规：routes 层调用 services，不直接 subprocess。
"""
from __future__ import annotations

import os
import logging

from flask import request, session, jsonify

from src.control.security.decorators import require_login
from src.control.security.csrf import validate_csrf

from backend.api.mtxt.routes.workshop import mtxt_bp, _resolve_user_path
from backend.core.core.mtxt.recognizer import get_recognizer, list_available_engines

_log = logging.getLogger('mtxt_recognize_route')


@mtxt_bp.route('/api/mtxt/recognize/preview', methods=['POST'])
@require_login
@validate_csrf
def recognize_preview():
    """同步识别音频文件（前 60 秒），返回预览结果。

    参数：
    - audio_path（支持 @i/sub/path 相对路径）
    - engine（可选，auto/funasr/whisper/cloud_api）
    - language（可选，auto/zh/ja/en/ko/...）
    返回：sentences 列表
    """
    data = request.get_json(silent=True) or {}
    audio_path_raw = data.get('audio_path', '').strip()
    if not audio_path_raw:
        return jsonify({'success': False, 'error': '缺少 audio_path'}), 400
    audio_path = _resolve_user_path(audio_path_raw)
    if not audio_path:
        return jsonify({'success': False, 'error': '音频文件不存在或无权访问: ' + audio_path_raw}), 400

    engine = data.get('engine', 'auto')
    language = (data.get('language') or 'auto').strip() or 'auto'
    username = session.get('username', '')
    try:
        recognizer = get_recognizer(engine=engine, language=language)
        # v3：注入热词 + 后处理规则
        from backend.core.core.mtxt.hotword_service import get_hotword_param, get_postprocess_rules
        from backend.core.core.mtxt.text_postprocess import postprocess as apply_text_postprocess
        hotword = get_hotword_param(username) if username else ''
        postprocess_rules = get_postprocess_rules(username) if username else []

        # 裁剪前 60 秒用于预览
        from backend.core.core.mtxt.audio_processor import probe_audio, extract_segment
        import tempfile
        info = probe_audio(audio_path)
        preview_ms = min(60000, info['duration_ms'])
        tmp_dir = tempfile.mkdtemp(prefix='mtxt_preview_')
        tmp_path = os.path.join(tmp_dir, 'preview.m4a')
        extract_segment(audio_path, tmp_path, 0, preview_ms)

        sentences = recognizer.recognize(tmp_path, language=language, hotword=hotword)
        # 文本后处理
        for s in sentences:
            pp = apply_text_postprocess(s.text, replacements=postprocess_rules)
            s.text = pp.text
        # 清理临时文件
        try:
            os.remove(tmp_path)
            os.rmdir(tmp_dir)
        except OSError:
            pass

        return jsonify({
            'success': True,
            'engine': recognizer.name,
            'sentences': [
                {'text': s.text, 'start_ms': s.start_ms, 'end_ms': s.end_ms}
                for s in sentences
            ],
        })
    except Exception as e:
        _log.exception('预览识别失败')
        return jsonify({'success': False, 'error': str(e)}), 500


@mtxt_bp.route('/api/mtxt/recognize/segment', methods=['POST'])
@require_login
@validate_csrf
def recognize_segment():
    """识别音频指定片段（校对时单句重识别用）。

    参数：
    - audio_path（支持 @i/sub/path 相对路径）
    - start_ms, end_ms
    - engine（可选）
    - language（可选，auto/zh/ja/en/...）
    返回：sentences 列表
    """
    data = request.get_json(silent=True) or {}
    audio_path_raw = data.get('audio_path', '').strip()
    start_ms = int(data.get('start_ms', 0))
    end_ms = int(data.get('end_ms', 0))
    if not audio_path_raw:
        return jsonify({'success': False, 'error': '缺少 audio_path'}), 400
    audio_path = _resolve_user_path(audio_path_raw)
    if not audio_path:
        return jsonify({'success': False, 'error': '音频文件不存在或无权访问: ' + audio_path_raw}), 400
    if end_ms <= start_ms:
        return jsonify({'success': False, 'error': '时间范围无效'}), 400

    engine = data.get('engine', 'auto')
    language = (data.get('language') or 'auto').strip() or 'auto'
    username = session.get('username', '')
    try:
        recognizer = get_recognizer(engine=engine, language=language)
        # v3：注入热词 + 后处理规则
        from backend.core.core.mtxt.hotword_service import get_hotword_param, get_postprocess_rules
        from backend.core.core.mtxt.text_postprocess import postprocess as apply_text_postprocess
        hotword = get_hotword_param(username) if username else ''
        postprocess_rules = get_postprocess_rules(username) if username else []

        import tempfile
        from backend.core.core.mtxt.audio_processor import extract_segment
        tmp_dir = tempfile.mkdtemp(prefix='mtxt_seg_')
        tmp_path = os.path.join(tmp_dir, 'seg.m4a')
        extract_segment(audio_path, tmp_path, start_ms, end_ms)

        sentences = recognizer.recognize(tmp_path, language=language, hotword=hotword)
        # 文本后处理
        for s in sentences:
            pp = apply_text_postprocess(s.text, replacements=postprocess_rules)
            s.text = pp.text
        # 时间偏移到全局
        result = []
        for s in sentences:
            result.append({
                'text': s.text,
                'start_ms': s.start_ms + start_ms,
                'end_ms': s.end_ms + start_ms,
            })

        try:
            os.remove(tmp_path)
            os.rmdir(tmp_dir)
        except OSError:
            pass

        return jsonify({'success': True, 'engine': recognizer.name, 'sentences': result})
    except Exception as e:
        _log.exception('片段识别失败')
        return jsonify({'success': False, 'error': str(e)}), 500
