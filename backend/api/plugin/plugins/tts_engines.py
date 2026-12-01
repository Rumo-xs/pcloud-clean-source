"""TTS 引擎注册表 —— 听书/朗读多引擎的能力来源（引擎**全部来自插件清单**）。

本模块不含任何具体引擎。每个 TTS 插件在 `head.json` 的 `tts` 段自述：

    "tts": {
      "engine": "xxx_tts",          // 引擎 id（缺省 = 插件 id）
      "order": 10,                  // 前端切换器顺序
      "adapter": "tts_engine",      // plugin_src 包内的子模块
      "name": "…", "short": "…",
      "suggest_chars": 360, "prefetch": 4, "agg_chars": 0,
      "fmts": ["wav", "mp3"], "retry_after": 0.4, "note": "…"
    }

装一个带 `tts` 段的插件 = 多一个引擎；删掉插件 = 该引擎从能力矩阵里自动消失，
其它引擎完全不受影响。新增引擎不再需要改本文件。

插件侧统一契约（见各插件 `plugin_src/tts_engine.py`）：
    SEG_MAX_CHARS                                  单段硬上限
    plugin_available() -> bool                     插件就位（不触网）
    voices_unified(force_refresh=False) -> list    统一音色结构
    default_voice() -> str
    synth_cache(text, voice, fmt='', cache_dir=None,
                cancelled_check=None, progress_cb=None, key=None) -> dict
可选：ready() / status_hint() / voice_exists() / normalize_voice()

收敛在本模块的东西（路由层与前端都不得再自行硬编码）：
- 引擎矩阵与展示名、建议分段字数、预取深度、支持的输出格式
- 统一音色结构 {id,name,gender,langs,desc,default,group,group_name,engine}
- 引擎归一化（未知引擎 / 缺失引擎的降级规则）
- 缓存键（含引擎维度，避免两条引擎在同一缓存目录里撞 key）
- 合成分发（调用方只给 engine + 文本 + 音色）
"""
from __future__ import annotations

import hashlib
from typing import Optional

from backend.api.plugin import adapters as PA
from backend.api.plugin.plugins import tts_text as TX

DEFAULT_FMT = 'wav'                # 对外统一音频容器（24k 源须重采样，见 tts_audio）


# ---------- 引擎注册表（数据源 = 插件清单） ----------
def engines() -> tuple:
    """全部已声明的引擎 id（按清单 tts.order 排序）。"""
    try:
        return tuple(PA.engine_ids())
    except Exception:
        return ()


def _spec(engine_id: str) -> dict:
    """引擎的静态参数（清单 tts 段）；未知引擎 → 空 dict。"""
    try:
        return PA.engine_spec(engine_id)
    except Exception:
        return {}


def _mod(engine_id: str):
    """按引擎 id 取插件提供的适配模块（插件缺失 → None，不影响其它引擎）。"""
    try:
        return PA.load_engine(engine_id)
    except Exception:
        return None


def _hint(engine_id: str) -> str:
    """引擎的「暂时不可用」用户可读原因（空串=正常）。"""
    m = _mod(engine_id)
    fn = getattr(m, 'status_hint', None) if m is not None else None
    try:
        return fn() if fn else ''
    except Exception:
        return ''


# ---------- 可用性 ----------
def available(engine_id: str) -> bool:
    """插件是否就位（可执行文件 / 凭证文件存在；不触网）。"""
    if (engine_id or '').strip() not in engines():
        return False
    m = _mod(engine_id)
    if m is None:
        return False
    try:
        return bool(m.plugin_available())
    except Exception:
        return False


def ready(engine_id: str) -> bool:
    """是否可立即合成。

    引擎若有额外前置条件（如需要账号凭据、可能被上游禁言），由插件自己实现
    `ready()`；没实现则退化为「可用且没有提示」。
    """
    if not available(engine_id):
        return False
    fn = getattr(_mod(engine_id), 'ready', None)
    if callable(fn):
        try:
            return bool(fn())
        except Exception:
            return False
    return not engine_hint(engine_id)


def engine_hint(engine_id: str) -> str:
    """引擎不可用时的用户可读原因（空串=可正常合成）。"""
    return _hint(engine_id) if available(engine_id) else ''


def normalize(engine_id: str = '') -> str:
    """引擎归一化：未知/空 → 第一个可用引擎；全不可用则回退到首个已声明引擎。"""
    ids = engines()
    eid = (engine_id or '').strip()
    if eid in ids:
        return eid
    for e in ids:
        if available(e):
            return e
    return ids[0] if ids else ''


def name(engine_id: str) -> str:
    return str(_spec(engine_id).get('name') or (engine_id or ''))


def max_chars(engine_id: str) -> int:
    """单段硬上限（来自插件契约，不在此处硬编码）。"""
    m = _mod(engine_id)
    try:
        return int(m.SEG_MAX_CHARS)
    except Exception:
        return 300


def suggest_chars(engine_id: str) -> int:
    """前端分段建议值：min(清单建议, 插件硬上限)。"""
    try:
        s = int(_spec(engine_id).get('suggest_chars') or 0)
    except (TypeError, ValueError):
        s = 0
    mc = max_chars(engine_id)
    return min(s, mc) if s > 0 else mc


def _stat(engine_id: str, key: str, default, cast=int):
    try:
        v = _spec(engine_id).get(key)
        return default if v is None else cast(v)
    except (TypeError, ValueError):
        return default


def prefetch_depth(engine_id: str) -> int:
    return max(1, _stat(engine_id, 'prefetch', 2))


def agg_chars(engine_id: str) -> int:
    """播放单元的聚合目标字数（0=不聚合）。

    为什么必须聚合：TTS 每次调用都有固定开销（某些引擎单段 ≈7.5s），短段落单独成一个
    单元时「合成耗时 > 音频时长」，预取队列每轮净亏、永远被追平 —— 表现为「每段之间
    都要等」。聚合到 ≥agg 字后每单元音频远长于合成耗时，预取才真正形成缓冲。
    前端 `reader_tts.js` 的 collectUnits 用同一来源的规则，两侧段边界必须一致。
    """
    return max(0, _stat(engine_id, 'agg_chars', 0))


def retry_after(engine_id: str) -> float:
    """合成未命中时前端轮询 /synth 的建议间隔（秒）。"""
    return _stat(engine_id, 'retry_after', 0.5, float)


def formats(engine_id: str) -> tuple:
    return tuple(_spec(engine_id).get('fmts') or (DEFAULT_FMT,))


def norm_fmt(engine_id: str, fmt: str = '') -> str:
    """把请求的 fmt 收敛到该引擎支持的范围。"""
    f, fmts = (fmt or '').strip().lower(), formats(engine_id)
    return f if f in fmts else (fmts[0] if fmts else DEFAULT_FMT)


# ---------- 音色 ----------
def voices(engine_id: str, force_refresh: bool = False) -> list:
    """统一音色表 [{id,name,gender,langs,desc,default,group,group_name,engine}]。"""
    if not available(engine_id):
        return []
    try:
        return _mod(engine_id).voices_unified(force_refresh=force_refresh) or []
    except Exception:
        return []


def default_voice(engine_id: str) -> str:
    try:
        v = _mod(engine_id).default_voice() or ''
        if v:
            return v
    except Exception:
        pass
    vs = voices(engine_id)
    for it in vs:
        if it.get('default'):
            return it['id']
    return vs[0]['id'] if vs else ''


def voice_exists(engine_id: str, voice: str) -> bool:
    v = (voice or '').strip()
    if not v:
        return False
    try:
        return bool(_mod(engine_id).voice_exists(v))
    except Exception:
        return False


def resolve_voice(engine_id: str, voice: str = '') -> str:
    """音色归一化。

    - 未指定 → 该引擎默认音色
    - 指定了别名（中文名/英文名）→ 归一到音色 id
    - 指定了但**无法识别** → 抛 ValueError（绝不静默换成别的音色：
      用户点了「白浪」却听到「贝壳」是比报错更糟的体验）
    """
    v = (voice or '').strip()
    if not v:
        return default_voice(engine_id)
    # 先让引擎把别名（中文名/英文名）归一成 id —— 直接返回入参会把「白浪」当 id 传下去
    try:
        norm = getattr(_mod(engine_id), 'normalize_voice', None)
        if norm:
            nv = norm(v)
            if nv and voice_exists(engine_id, nv):
                return nv
    except Exception:
        pass
    if voice_exists(engine_id, v):
        return v
    raise ValueError('音色不存在: %s' % v)


# ---------- 合成 ----------
def cache_key(engine_id: str, text: str, voice: str, fmt: str = DEFAULT_FMT) -> str:
    """统一缓存键（含引擎维度，两条引擎共用一个缓存目录也不会互相污染）。"""
    raw = '|'.join([engine_id, text, voice, fmt])
    return hashlib.md5(raw.encode('utf-8')).hexdigest()


def synth_cache(engine_id: str, text: str, voice: str, fmt: str = '',
                cache_dir: Optional[str] = None,
                cancelled_check=None, progress_cb=None) -> dict:
    """合成单段并写缓存；返回统一结构
    {ok, path, fmt, dur_ms, cached, key, voice, engine}。

    调用方只负责传 engine / 文本 / 音色；音色归一、key 计算、格式收敛都在这里。
    所有引擎适配器实现同一套签名，因此这里不按引擎分支。
    """
    eng = normalize(engine_id)
    if not eng or not available(eng):
        raise RuntimeError('%s 插件不可用' % (name(eng) or engine_id or '(未声明引擎)'))
    # 纯标点/符号送进云端会被直接拒（部分引擎回 no-audio / service_error），
    # 提前拦住，别浪费一次云端调用与十几秒等待
    if not TX.has_meaningful(text):
        raise ValueError('文本无可朗读内容（纯标点/符号）')
    f = norm_fmt(eng, fmt)
    v = resolve_voice(eng, voice)
    if not v:
        raise RuntimeError('未取到可用音色（引擎 %s）' % eng)
    key = cache_key(eng, text, v, f)
    m = _mod(eng)
    if m is None:
        raise RuntimeError('引擎适配模块缺失: %s' % eng)
    res = m.synth_cache(text, v, fmt=f, cache_dir=cache_dir,
                        cancelled_check=cancelled_check,
                        progress_cb=progress_cb, key=key)
    res['engine'] = eng
    res['voice'] = v
    return res


def capabilities(include_voices: bool = True, force_refresh: bool = False) -> list:
    """前端能力下发：引擎矩阵 + 音色 + 分段/预取建议（前端不得硬编码）。

    force_refresh：跳过引擎侧音色表缓存（TTL 6h）。新增音色后若不想重启服务，
    可调 `/api/plugin/tts/engines?refresh=1` 强制重读插件目录的 json。
    """
    out = []
    for eng in engines():
        st = _spec(eng)
        cap = {
            'id': eng,
            'name': name(eng),
            'short': st.get('short') or name(eng),
            'available': available(eng),
            'ready': ready(eng),
            'default_voice': default_voice(eng) if available(eng) else '',
            'max_chars': max_chars(eng),
            'suggest_chars': suggest_chars(eng),
            'prefetch': prefetch_depth(eng),
            'agg_chars': int(st.get('agg_chars') or 0),
            'retry_after': retry_after(eng),
            'formats': list(formats(eng)),
            'note': _hint(eng) or str(st.get('note') or ''),   # 不可用时给出原因
        }
        cap['voices'] = (voices(eng, force_refresh=force_refresh)
                         if (include_voices and cap['available']) else [])
        out.append(cap)
    return out


# 文本分段（聚合 + 切分）见 tts_text.split_segments —— 与前端 reader_tts.js
# 的 collectUnits/splitSubs 逐字对齐，两侧段边界不一致会导致缓存键对不上。
