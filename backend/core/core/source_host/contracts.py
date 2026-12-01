"""详情 / 播放 / 预览三份"重契约"的归一（协议规范 §4.2 §4.3 §4.4）。

与 `validator.py` 的分工：这里面对的是**单条、字段多、有硬性判定**的契约 ——
尤其 `Playable`：判定错了会让"源不支持"伪装成"播放失败"，用户与开发者都查不出来。

三条判定必须严格（规范 §4.3）：`drm: true`、缺 `expires_at`、URL 非 http(s)
⇒ 一律视为**不可播放**，且**不尝试兜底**。
"""
from __future__ import annotations

import logging

from src.core.source_host.coerce import int_or, item_id_ok, number, text, url
from src.core.source_host.validator import MAX_ID_LEN

_log = logging.getLogger('source_host.contracts')

CONTAINERS = ('hls', 'dash', 'mp4', 'mkv', 'other')
PLAYBACK_MODES = ('proxy', 'direct', 'webrtc')

MAX_SYNOPSIS = 4000
MAX_TAGS = 40
MAX_GALLERY = 40
MAX_CAST = 60
MAX_META_ITEMS = 30
MAX_SEASONS = 20
MAX_EPISODES = 500
MAX_URLS = 40
MAX_SUBTITLES = 10


def clean_playable(raw, allowed_modes=('proxy', 'direct')):
    """归一单个 Playable；不可播放返回 None。

    `playback_mode` 必须落在**该源声明的模式**里（`manifest.playback_modes`），
    否则退回代理 —— 插件不能靠声明一个宿主没答应的模式来改变传输方式。
    """
    if not isinstance(raw, dict):
        return None
    target = url(raw.get('url'))
    if not target:
        _log.warning('丢弃无有效 url 的 Playable')
        return None
    if raw.get('drm'):
        _log.info('跳过 DRM 受保护片源（宿主不支持）')
        return None
    exp = number(raw.get('expires_at'))
    if not exp or exp <= 0:
        _log.warning('丢弃缺少 expires_at 的 Playable（缓存上限无法与源对齐）')
        return None
    allowed = tuple(allowed_modes) or ('proxy',)
    container = text(raw.get('container')).lower()
    if container not in CONTAINERS:
        container = 'other'
    mode = text(raw.get('playback_mode')).lower()
    if mode not in PLAYBACK_MODES or mode not in allowed:
        mode = 'proxy' if 'proxy' in allowed else allowed[0]
    quality = raw.get('quality') if isinstance(raw.get('quality'), dict) else {}
    subs = raw.get('subtitles') if isinstance(raw.get('subtitles'), list) else []
    audios = raw.get('audio_tracks') if isinstance(raw.get('audio_tracks'), list) else []
    return {
        'vid': text(raw.get('vid'), MAX_ID_LEN),
        'container': container,
        'url': target,
        'quality': {
            'label': text(quality.get('label'), 32),
            'height': int_or(quality.get('height')),
            'bitrate_kbps': int_or(quality.get('bitrate_kbps')),
        },
        'headers': raw.get('headers') if isinstance(raw.get('headers'), dict) else {},
        'subtitles': [{'lang': text(s.get('lang'), 24),
                       'url': url(s.get('url')),
                       'format': text(s.get('format'), 16),
                       'label': text(s.get('label'), 40)}
                      for s in subs[:MAX_SUBTITLES] if isinstance(s, dict)],
        'audio_tracks': [{'lang': text(a.get('lang'), 24),
                          'label': text(a.get('label'), 40)}
                         for a in audios[:MAX_SUBTITLES] if isinstance(a, dict)],
        'expires_at': int(exp),
        'playback_mode': mode,
        'drm': False,
        'extra': raw.get('extra') if isinstance(raw.get('extra'), dict) else {},
    }


def clean_playable_list(result, allowed_modes=('proxy', 'direct')) -> list:
    if not isinstance(result, dict):
        return []
    out = []
    for raw in (result.get('items') or []):
        item = clean_playable(raw, allowed_modes)
        if item:
            out.append(item)
    return out


def clean_detail(raw):
    """归一 `Detail`（规范 §4.2）；`id` 非法返回 None。"""
    if not isinstance(raw, dict):
        return None
    iid = raw.get('id')
    if not item_id_ok(iid, MAX_ID_LEN):
        _log.warning('丢弃非法 Detail.id: %r', iid)
        return None
    meta = {}
    for key, value in list((raw.get('meta') or {}).items())[:MAX_META_ITEMS]:
        k = text(key, 24)
        if not k:
            continue
        if isinstance(value, list):
            meta[k] = [text(v, 60) for v in value[:20]]
        else:
            meta[k] = text(value, 200)
    seasons = []
    for sn in (raw.get('seasons') or [])[:MAX_SEASONS]:
        if not isinstance(sn, dict):
            continue
        eps = []
        for ep in (sn.get('episodes') or [])[:MAX_EPISODES]:
            if not isinstance(ep, dict):
                continue
            vid = text(ep.get('vid'), MAX_ID_LEN)
            if not vid:
                continue
            eps.append({
                'vid': vid,
                'index': int_or(ep.get('index'), len(eps) + 1),
                'title': text(ep.get('title'), 200),
                'duration_sec': int_or(ep.get('duration_sec')),
            })
        seasons.append({
            'name': text(sn.get('name'), 60) or ('第 %d 季' % (len(seasons) + 1)),
            'episodes': eps,
        })
    return {
        'id': iid,
        'title': text(raw.get('title'), 300) or iid,
        'original_title': text(raw.get('original_title'), 300),
        'synopsis': text(raw.get('synopsis'), MAX_SYNOPSIS),
        'meta': meta,
        'cast': [{'name': text(c.get('name'), 80), 'role': text(c.get('role'), 80)}
                 for c in (raw.get('cast') or [])[:MAX_CAST] if isinstance(c, dict)],
        'tags': [t for t in (text(x, 32) for x in (raw.get('tags') or [])[:MAX_TAGS]) if t],
        'gallery': [u for u in (url(g) for g in
                                (raw.get('gallery') or [])[:MAX_GALLERY]) if u],
        'trailer': clean_playable(raw.get('trailer')),
        'seasons': seasons,
        'extra': raw.get('extra') if isinstance(raw.get('extra'), dict) else {},
    }


def clean_preview(raw):
    """归一 `Preview`（规范 §4.4）。

    `rich_text` 一律置空：规范要求"宿主仅在受限白名单标签下渲染"，
    而宿主侧白名单渲染器尚未实现 —— **宁可不下发，也不把插件给的 HTML
    直接塞进页面**（那是 XSS 面）。等实现白名单渲染再放开。
    """
    if not isinstance(raw, dict):
        raw = {}

    def urls(key):
        return [u for u in (url(v) for v in (raw.get(key) or [])[:MAX_URLS]) if u]

    return {
        'posters': urls('posters'),
        'backdrops': urls('backdrops'),
        'screenshots': urls('screenshots'),
        'clips': [p for p in (clean_playable(c) for c in
                              (raw.get('clips') or [])[:10]) if p],
        'rich_text': None,
    }
