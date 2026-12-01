"""TTS 门面路由的公共基础设施（非 bp，只被 routes/tts.py 复用）。

放 routes 层而非 plugins 层：这些函数依赖 flask（session / request），
而 plugins/ 下的引擎适配模块必须保持「不 import flask」的分层铁律。
"""
from __future__ import annotations

import logging
import os
import threading
from urllib.parse import quote

from flask import Response, jsonify, request, session

from src.base.paths import PROJECT_ROOT

from backend.api.plugin.plugins import tts_audio as TA
from backend.api.plugin.plugins import tts_cache_store as TCS
from backend.api.plugin.plugins import tts_engines as TE

_log = logging.getLogger('tts_routes')

# 单次即时合成请求的宽松上限（各引擎硬上限更小，见 capabilities.max_chars）
HARD_MAX_CHARS = 600

# 旧版全局缓存 → 用户缓存目录迁移（每进程每用户仅一次）
_MIGRATED: set = set()
_MIGRATE_LOCK = threading.Lock()


def _legacy_cache_dirs() -> list:
    """旧版「按插件分目录」的全局音频缓存（data/plugin_state/<任意>/audio_cache）。

    只作为一次性迁移源；这里按目录形态扫描而不是从某个插件模块 import 常量 ——
    路由层不该依赖具体插件的实现细节，插件卸载后迁移仍要能跑。
    """
    base = os.path.join(PROJECT_ROOT, 'data', 'plugin_state')
    out = []
    try:
        for name in sorted(os.listdir(base)):
            d = os.path.join(base, name, 'audio_cache')
            if os.path.isdir(d):
                out.append(d)
    except OSError:
        pass
    return out


class Missing(RuntimeError):
    """引擎/插件不可用 → 404 + plugin_missing。"""


def username() -> str:
    return session.get('username') or 'default'


def cache_paths() -> tuple:
    """当前用户的 (db_path, cache_dir)；首次调用顺带迁移旧全局缓存。"""
    u = username()
    db = TCS.db_path_for(u)
    cdir = TCS.tts_cache_dir_for(u)
    TCS.init_db(db)
    if u not in _MIGRATED:
        with _MIGRATE_LOCK:
            if u not in _MIGRATED:
                try:
                    for legacy in _legacy_cache_dirs():
                        if TCS.migrate_legacy_dir(db, legacy, cdir):
                            _log.info('tts 遗留缓存已迁移至 %s（源 %s）', cdir, legacy)
                finally:
                    _MIGRATED.add(u)
    return db, cdir


def engine_arg() -> str:
    """取并校验 engine 参数（不可用 → Missing）。"""
    eng = TE.normalize(request.args.get('engine') or '')
    if not TE.available(eng):
        raise Missing('%s 插件不可用（external/Plugin/%s 缺失）' % (TE.name(eng), eng))
    return eng


def missing_resp(e) -> tuple:
    return jsonify({'success': False, 'error': str(e), 'plugin_missing': True}), 404


def synth_error(e) -> tuple:
    """失败分类：插件缺失 → 404；参数类（音色/文本）→ 400；上游限流 → 429；其余（网络/凭据）→ 502。

    ★ 429 必须单独成类：它是「上游并发/容量闸门」，语义是**稍后再试**，不是"服务挂了"。
    前端不按状态码分支（`throw new Error(d.error || 'HTTP ' + r.status)`），所以改状态码是安全的；
    但日志/排障时能一眼和真故障区分开。
    """
    msg = str(e)
    if '插件不可用' in msg or '插件缺失' in msg:
        code = 404
    elif ('音色不存在' in msg or '缺少朗读文本' in msg or '过长' in msg
          or '可朗读内容' in msg):
        code = 400
    elif '[429]' in msg or '限流' in msg or 'Too many requests' in msg:
        code = 429
    else:
        code = 502
    return jsonify({'success': False, 'error': msg,
                    'plugin_missing': code == 404}), code


def csrf_ok() -> bool:
    tok = request.headers.get('X-CSRF-Token') or ''
    return bool(tok) and tok == (session.get('csrf_token') or '')


def hdr_safe(v) -> str:
    """响应头值必须能被 latin-1 编码 —— waitress 在 build_response_header 里对
    整段响应头做 `res.encode("latin-1")`，任何非 ASCII（中文音色名/样例名）都会抛
    UnicodeEncodeError：视图明明返回 200，客户端却收到 500。

    特别注意：Werkzeug 的 test_client 不做这个校验，所以这类 bug 在单测里
    **永远看不到**，只有真机跑 waitress 才暴露 ⇒ 所有可能含中文的头值都要过这里。
    百分号编码保留可读性且可逆（urllib.parse.unquote 即还原）。
    """
    if isinstance(v, bytes):
        return v.decode('latin-1', 'replace')
    v = str(v)
    try:
        v.encode('latin-1')
        return v
    except UnicodeEncodeError:
        return quote(v, safe='')


def file_response(path: str) -> Response:
    """缓存文件 → 音频响应（不登记索引、不探时长，供纯读取端点用）。"""
    with open(path, 'rb') as f:
        data = f.read()
    return Response(data, mimetype='audio/mpeg' if path.endswith('.mp3') else 'audio/wav')


def audio_response(path: str, eng: str, voice: str, key: str, db: str) -> Response:
    """缓存音频 → HTTP 响应（登记索引 + 播报引擎/音色/时长头）。"""
    with open(path, 'rb') as f:
        data = f.read()
    try:
        TCS.upsert(db, key, voice, path.rsplit('.', 1)[-1], path, len(data))
    except Exception:
        pass
    resp = Response(data, mimetype='audio/mpeg' if path.endswith('.mp3') else 'audio/wav')
    resp.headers['X-Audio-Ms'] = str(TA.duration_ms(path))
    resp.headers['X-Audio-Engine'] = hdr_safe(eng)
    resp.headers['X-Audio-Voice'] = hdr_safe(voice)
    resp.headers['X-Audio-Key'] = hdr_safe(key)
    resp.headers['Cache-Control'] = 'no-cache'
    return resp
