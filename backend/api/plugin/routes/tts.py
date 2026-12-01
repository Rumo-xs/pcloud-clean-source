"""TTS（朗读 / 听书）统一门面路由 —— /api/plugin/tts/*。

多引擎**热切换的唯一入口**：引擎靠 `engine` 参数路由，能力/音色/分段策略一律由后端下发
（plugins/tts_engines.py 是单一来源），前端不得硬编码引擎 id 或音色表。

端点：`engines` / `status` / `voices` ｜ `synth` / `audio/<key>` ｜
`cache/stats`、`cache/clear`（CSRF）｜ `chapter_task` + `/<tid>` + `/<tid>/cancel`（CSRF）｜
`probe`（诊断）。公共设施（缓存路径 / CSRF / 错误分类）见 `_tts_common`。

**合成一律异步**：`synth` 命中缓存才回音频，未命中只提交后台作业并立即 202（原因见该端点）。
音频缓存落 <用户目录>/.temp/tts/，索引记 tts_cache.db；两条引擎共用一个目录，
缓存键含引擎维度故互不污染。插件缺失 → 404 + plugin_missing。
"""
from __future__ import annotations

import logging

from flask import Blueprint, jsonify, request

from src.control.security.decorators import require_login

from backend.api.plugin.plugins import tts_cache_store as TCS
from backend.api.plugin.plugins import tts_engines as TE
from backend.api.plugin.plugins import tts_jobs as TJ
from backend.api.plugin.plugins import tts_tasks as TT
from backend.api.plugin.plugins import tts_text as TX
from backend.api.plugin.plugins import tts_role as TR
from backend.api.plugin.routes import _tts_common as C

_log = logging.getLogger('tts_routes')

bp = Blueprint('plugin_tts', __name__)


# ---------- 能力下发 ----------
@bp.route('/api/plugin/tts/engines', methods=['GET'])
@require_login
def engines():
    """引擎矩阵 + 音色 + 分段/预取/轮询建议（前端引擎切换器与音色表的唯一来源）。

    `?refresh=1` 强制重读插件目录的音色表（跳过 6h 缓存）—— 新增/改名音色后
    无需重启服务即可生效。
    """
    try:
        caps = TE.capabilities(force_refresh=(request.args.get('refresh') == '1'))
    except Exception as e:
        _log.exception('tts capabilities 失败')
        return jsonify({'success': False, 'error': str(e)}), 500
    return jsonify({'success': True, 'engines': caps,
                    'default_engine': TE.normalize('')})


@bp.route('/api/plugin/tts/status', methods=['GET'])
@require_login
def status():
    """可用引擎概要（轻量：不加载音色表，供前端初始化探测）。"""
    try:
        brief = [{'id': c['id'], 'name': c['name'], 'available': c['available'],
                  'ready': c['ready']}
                 for c in TE.capabilities(include_voices=False)]
    except Exception as e:
        _log.exception('tts status 失败')
        return jsonify({'success': False, 'error': str(e)}), 500
    return jsonify({'success': True, 'engines': brief,
                    'available': any(b['available'] for b in brief),
                    'default_engine': TE.normalize('')})


@bp.route('/api/plugin/tts/voices', methods=['GET'])
@require_login
def voice_list():
    try:
        eng = C.engine_arg()
    except C.Missing as e:
        return C.missing_resp(e)
    return jsonify({'success': True, 'engine': eng,
                    'voices': TE.voices(eng, force_refresh=(request.args.get('refresh') == '1'))})


@bp.route('/api/plugin/tts/probe', methods=['GET'])
@require_login
def probe():
    """引擎通道自检（诊断用）。

    由引擎适配器自己决定要不要实现 `probe()`；没实现的引擎返回 `probe: null`，
    宿主不按引擎 id 分支。
    """
    try:
        eng = C.engine_arg()
    except C.Missing as e:
        return C.missing_resp(e)
    fn = getattr(TE._mod(eng), 'probe', None)
    if not callable(fn):
        return jsonify({'success': True, 'engine': eng, 'probe': None})
    try:
        return jsonify({'success': True, 'engine': eng, 'probe': fn()})
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 500


# ---------- 合成 / 音频 ----------
@bp.route('/api/plugin/tts/synth', methods=['GET'])
@require_login
def synth():
    """单段即时合成（`<audio src>` 与预取队列都打这里）。

    - **命中缓存** → 直接回音频字节流（`X-Audio-Ms/Engine/Voice/Key` 头）
    - **未命中** → 提交后台作业并立即 `202 {key, retry_after}`；调用方按 retry_after
      重试本接口，合成完成后自然拿到音频

    为什么不让请求线程等合成：DeepSeek 单段 5~15s 且音色账号级必须串行，请求线程一堵，
    几次并发预取就会打满 waitress 线程池 → **整站请求（含其它页面）排队**
    （实测 `waitress.queue: Task queue depth` 一路涨到 8）。合成全部交给 tts_jobs 的单线程 worker。
    """
    try:
        eng = C.engine_arg()
    except C.Missing as e:
        return C.missing_resp(e)
    hint = TE.engine_hint(eng)
    if hint:      # 引擎暂时不可用（如账号被禁言）→ 提交前就拦住，不占队列也不白等
        return jsonify({'success': False, 'error': hint}), 502
    text = (request.args.get('text') or '').strip()
    if not text:
        return jsonify({'success': False, 'error': '缺少朗读文本'}), 400
    # 纯标点/符号段落送云端必失败（no-audio），在这里就拦住，不占队列也不浪费额度
    if not TX.has_meaningful(text):
        return jsonify({'success': False,
                        'error': '文本无可朗读内容（纯标点/符号）'}), 400
    mc = min(TE.max_chars(eng), C.HARD_MAX_CHARS)
    if len(text) > mc:
        return jsonify({'success': False, 'error': '单段文本过长（≤%d 字）' % mc}), 400
    fmt = TE.norm_fmt(eng, request.args.get('fmt') or '')
    try:
        voice = TE.resolve_voice(eng, request.args.get('voice')
                                 or request.args.get('vcn') or '')
    except ValueError as e:
        return C.synth_error(e)
    db, cdir = C.cache_paths()
    key = TE.cache_key(eng, text, voice, fmt)
    path = TCS.find(cdir, key, TE.formats(eng))
    if path:
        return C.audio_response(path, eng, voice, key, db)
    st = TJ.state(key, cdir)
    if st.get('state') == 'error':
        return jsonify({'success': False, 'error': st.get('err') or '合成失败'}), 502
    # prio=1 表示「预取」（可等），其余按「用户正在等这一句」插队
    prio = TJ.PRIO_PREFETCH if str(request.args.get('prio') or '') == '1' else TJ.PRIO_PLAY
    TJ.submit(eng, text, voice, fmt, cdir, key, priority=prio)
    delay = TE.retry_after(eng)
    resp = jsonify({'success': False, 'pending': True, 'key': key, 'engine': eng,
                    'voice': voice, 'retry_after': delay})
    resp.headers['Retry-After'] = '%.1f' % delay
    return resp, 202


@bp.route('/api/plugin/tts/audio/<key>', methods=['GET'])
@require_login
def audio_file(key):
    """读缓存音频（按缓存 key，不触发合成）。"""
    if not TCS.is_cache_file(key):
        return jsonify({'success': False, 'error': '非法音频 key'}), 400
    base, ext = key.rsplit('.', 1)
    try:
        db, cdir = C.cache_paths()
        rec = TCS.get(db, base)
        path = (rec or {}).get('path') or TCS.find(cdir, base, (ext,))
        if not path:
            return jsonify({'success': False, 'error': '音频不存在'}), 404
        TCS.touch(db, base)
        return C.file_response(path)
    except OSError:
        return jsonify({'success': False, 'error': '音频读取失败'}), 500


# ---------- 缓存管理 ----------
@bp.route('/api/plugin/tts/cache/stats', methods=['GET'])
@require_login
def cache_stats():
    """朗读缓存统计（索引 + 磁盘实际文件，两者对照可发现失配）+ 合成队列概况。"""
    try:
        db, cdir = C.cache_paths()
        st = TCS.stats(db)
        fs = TCS.dir_stats(cdir)
        return jsonify({'success': True, 'dir': cdir, 'db_count': st['count'],
                        'db_bytes': st['bytes'], 'file_count': fs['count'],
                        'file_bytes': fs['bytes'], 'jobs': TJ.stats()})
    except Exception as e:
        _log.exception('tts cache stats 失败')
        return jsonify({'success': False, 'error': str(e)}), 500


@bp.route('/api/plugin/tts/cache/clear', methods=['POST'])
@require_login
def cache_clear():
    """清空朗读音频缓存（索引 + 文件）。播放中的句若被清除会自动跳下一句。"""
    if not C.csrf_ok():
        return jsonify({'success': False, 'error': 'CSRF 校验失败'}), 403
    try:
        db, cdir = C.cache_paths()
        removed, freed = TCS.purge(db, cdir)
        return jsonify({'success': True, 'removed': removed, 'freed': freed})
    except Exception as e:
        _log.exception('tts cache clear 失败')
        return jsonify({'success': False, 'error': str(e)}), 500


# ---------- 整章后台预合成 ----------
@bp.route('/api/plugin/tts/chapter_task', methods=['POST'])
@require_login
def chapter_task_create():
    if not C.csrf_ok():
        return jsonify({'success': False, 'error': 'CSRF 校验失败'}), 403
    body = request.get_json(silent=True) or {}
    eng = TE.normalize(body.get('engine') or '')
    if not TE.available(eng):
        return C.missing_resp(C.Missing('%s 插件不可用' % TE.name(eng)))
    hint = TE.engine_hint(eng)
    if hint:
        return jsonify({'success': False, 'error': hint}), 502
    text = (body.get('text') or '').strip()
    if not text:
        return jsonify({'success': False, 'error': '缺少章节文本'}), 400
    if len(text) > 40000:
        return jsonify({'success': False, 'error': '章节过长（≤40000 字）'}), 400
    try:
        task = TT.create(text, eng, body.get('voice') or '',
                         body.get('user') or C.username(), fmt=body.get('fmt') or '')
    except Exception as e:
        _log.warning('tts 章节任务创建失败: %s', e)
        return C.synth_error(e)
    return jsonify({'success': True, 'task': task})


@bp.route('/api/plugin/tts/chapter_task/<tid>', methods=['GET'])
@require_login
def chapter_task_get(tid):
    task = TT.get(tid)
    if task is None:
        return jsonify({'success': False, 'error': '任务不存在'}), 404
    resp = jsonify({'success': True, 'task': task})
    resp.headers['X-Log-Quiet'] = '1'    # 前端按秒级轮询进度，不该刷请求日志
    return resp


@bp.route('/api/plugin/tts/chapter_task/<tid>/cancel', methods=['POST'])
@require_login
def chapter_task_cancel(tid):
    if not C.csrf_ok():
        return jsonify({'success': False, 'error': 'CSRF 校验失败'}), 403
    ok, err = TT.cancel(tid)
    if not ok:
        return jsonify({'success': False, 'error': err}), 404 if err == '任务不存在' else 400
    return jsonify({'success': True})


# ---------- 分角色朗读：章节角色结构化分析 ----------
@bp.route('/api/plugin/tts/role/analyze', methods=['POST'])
@require_login
def role_analyze():
    """整章角色结构化 + 音色分配（前端分角色听书用）。

    请求体：{engine, paragraphs:[{idx, text}]}
    返回：{success, segments:[{idx,role,speaker,voice}], roles:[{key,label,voice}]}

    云 LLM 配置复用「设置 → AI管理」的 translate_api_*（与校对/翻译同源），
    未配置时友好提示用户去设置页开启。
    """
    if not C.csrf_ok():
        return jsonify({'success': False, 'error': 'CSRF 校验失败'}), 403
    body = request.get_json(silent=True) or {}
    eng = TE.normalize(body.get('engine') or '')
    if not TE.available(eng):
        return C.missing_resp(C.Missing('%s 插件不可用' % TE.name(eng)))
    paras = body.get('paragraphs') or []
    if not isinstance(paras, list) or not paras:
        return jsonify({'success': False, 'error': '缺少段落数据'}), 400
    # 规整：只保留 idx / text，text 非空且可朗读
    clean = []
    for i, p in enumerate(paras):
        if not isinstance(p, dict):
            continue
        text = (p.get('text') or '').replace('\u00a0', ' ').strip()
        if not text or not TX.has_meaningful(text):
            continue
        clean.append({'idx': int(p.get('idx', i)), 'text': text})
    if not clean:
        return jsonify({'success': False, 'error': '本章无可朗读段落'}), 400
    if len(clean) > 2000:
        return jsonify({'success': False, 'error': '章节过长（≤2000 段）'}), 400
    try:
        res = TR.analyze(eng, clean)
    except RuntimeError as e:
        # 云模型未配置等：提示去设置页，而不是笼统报错
        return jsonify({'success': False,
                        'error': '%s（请在「设置 → AI管理」配置云模型）' % str(e)}), 400
    except Exception as e:
        _log.exception('tts 角色分析失败')
        return C.synth_error(e)
    return jsonify({'success': True, 'engine': eng,
                    'segments': res['segments'], 'roles': res['roles']})
