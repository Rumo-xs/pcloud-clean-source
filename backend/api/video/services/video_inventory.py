"""视频文件清单索引：后台扫描 + 落库 + 供列表/搜索查询。

把原先 video_list 里"每次请求全量 walk + 逐文件 stat/字幕探测/海报探测 + 排序切片"
的重活，下沉为一次扫描、结果缓存进 SQLite（与 guaxiao 索引同库 video_metadata.db）。

设计要点（呼应"安全接入 SQLite 索引"）：
1. 文件系统仍是"文件是否存在"的事实源；guaxiao 仍是"元数据"事实源；
   本索引是二者的派生快照，可随时由扫描重建，绝不持有唯一真相，避免数据丢失。
2. 海报/字幕的物理路径与 serve URL 在扫描时算好落库，列表直接返回，不再每请求探测磁盘。
3. 新鲜度通过 roots_mtime 比对检测：目录未变则不重扫；变更才触发增量重建。
4. 并发安全：per-user 锁，避免重复扫描。

FR-8：本模块在 services 层，但 scan 需要 subtitle_manager / HLS 缓存目录等应用级服务，
因此这些通过参数从 routes 层注入（不在本模块直接 import flask / current_app）。
"""
import os
import re
import json
import time
import threading
from urllib.parse import quote

from src.base.paths import (
    JOIN_USER_DATA_DIR, sanitize_metadata_base, resolve_video_poster,
)
from backend.api.video.services.scanner import (
    _get_user_allowed_paths, _get_dir_mtime, _get_dir_sig,
)
from backend.core.core.guaxiao import store as guaxiao_store
from backend.core.core.file.universal_scanner import scan_file as universal_scan_file

VIDEO_EXTS = tuple(ext.lower() for ext in [
    '.mp4', '.mkv', '.avi', '.mov', '.flv', '.wmv', '.webm', '.m4v', '.ts',
    '.mpeg', '.mpg', '.3gp', '.f4v', '.m2ts', '.mts',
])
THUMB_DIR = 'huanchun/thumbnails'

# 缩略图解析器版本：改变读取逻辑后递增，会触发一次全量索引重建（见 maybe_reindex），
# 用于让"代码修复"自愈已落库的派生字段（thumbnail_url 是随索引一起写的快照）。
#   v2：resolve_video_poster 改传「原名」，修复候选目录列表被提前截断导致
#       旧（未截断）目录里的海报读不到 —— 表现为视频界面与刮削管理海报不一致。
THUMB_RESOLVER_VERSION = '2'

_scan_locks = {}


def _sanitize(name):
    """video_Metadata 子目录名（与海报写入侧同规则，见 paths.sanitize_metadata_base）。"""
    return sanitize_metadata_base(name)


def _build_hls_set(hls_cache_dir):
    s = set()
    if not hls_cache_dir or not os.path.isdir(hls_cache_dir):
        return s
    try:
        for entry in os.listdir(hls_cache_dir):
            ep = os.path.join(hls_cache_dir, entry)
            if not os.path.isdir(ep):
                continue
            if os.path.isfile(os.path.join(ep, 'index.m3u8')):
                s.add(entry)
            else:
                for q in ['480p', '720p', '1080p', '标清', '高清', '原画', 'original']:
                    if os.path.isfile(os.path.join(ep, q, 'index.m3u8')):
                        s.add(entry)
                        break
    except OSError:
        pass
    return s


def _build_tags(f):
    tags = []
    fl = f.lower()
    if '1080p' in fl or 'fullhd' in fl:
        tags.append('1080p')
    if '4k' in fl or '2160p' in fl:
        tags.append('4K')
    if 'bluray' in fl or 'blu-ray' in fl or 'bdrip' in fl:
        tags.append('蓝光')
    if 'mp4' in fl:
        tags.append('MP4')
    if 'mkv' in fl:
        tags.append('MKV')
    if 'hdr' in fl:
        tags.append('HDR')
    if 'webrip' in fl or 'web-dl' in fl:
        tags.append('WebRip')
    if 'web' in fl:
        tags.append('在线')
    sm = re.search(r's(\d+)', fl)
    if sm:
        tags.append('第' + sm.group(1) + '季')
    em = re.search(r'e(\d+)', fl)
    if em:
        tags.append('第' + em.group(1) + '集')
    return tags


def _build_record(f, full_path, rel_path, base_idx, username, abs_base, gmeta,
                  hls_set, subtitle_manager, probed=None):
    """把单个视频文件计算为清单记录（与 video_list 原逻辑一致，但只算一次、落库复用）。

    probed: universal_scan_file 已 ffprobe 出的类型专属元数据
            （{fps, vcodec, acodec, duration, resolution, bitrate, ...}）。
            传入时直接复用，避免同一文件重复 ffprobe。
    """
    from backend.core.core.media.metadata import get_video_metadata

    base_name = os.path.splitext(f)[0]

    # 缩略图：优先 video_Metadata 海报（刮削海报或自动截帧海报），
    # 其次 huanchun/thumbnails 历史缩略图缓存，最后默认占位。
    #
    # ⚠ 必须传「原名 base_name」，不能先 sanitize 再传：resolve_video_poster 内部按
    # metadata_base_candidates(base) 依次探测【截断式 + 旧未截断式】两种目录，而候选
    # 列表由传入的名字生成 —— 若先截断（>50 字的名字变成「前40 + _ + md5前8」），
    # sanitize 对它已是幂等，候选就退化成只剩截断名一项，旧目录里的海报永远探不到，
    # 于是回退到 huanchun 旧缩略图或默认占位图，表现为「视频界面海报 ≠ 刮削管理海报」
    # （实测 861 条中 53 例，且全部是"只有原名目录有海报"）。
    _pname, metadata_poster, metadata_url = resolve_video_poster(username, base_name)
    if metadata_poster and os.path.exists(metadata_poster):
        thumbnail_url = metadata_url
    else:
        thumb_full = os.path.join(THUMB_DIR, f'{base_name}.jpg')
        if os.path.exists(thumb_full):
            thumbnail_url = f'/api/video/thumbnail/{quote(base_name + ".jpg")}'
        else:
            thumbnail_url = '/static/default_video.jpg'

    # HLS 缓存检测
    bn = os.path.splitext(f)[0]
    hls_available = bn in hls_set or (bn + '_hls') in hls_set

    # 文件大小/修改时间
    try:
        size = os.path.getsize(full_path)
        mtime = os.path.getmtime(full_path)
    except OSError:
        size = 0
        mtime = 0

    # 码率与时长（ffprobe 探测，仅首建索引时调用；后续靠 mtime 签名增量跳过）
    # 时长用于「长视频(>6min)/短视频(<6min)」分流筛选，与码率共用同一次探测，无额外开销。
    # probed 由调用方（universal_scan_file）传入时直接复用，省掉重复 ffprobe。
    bitrate = 0
    duration = 0
    codec = ''
    resolution = ''
    if probed:
        try:
            bitrate = int(float(probed.get('bitrate') or 0))
        except (TypeError, ValueError):
            bitrate = 0
        try:
            duration = int(float(probed.get('duration') or 0))
        except (TypeError, ValueError):
            duration = 0
        codec = (probed.get('vcodec') or '').lower()
        resolution = probed.get('resolution') or ''
    else:
        try:
            meta = get_video_metadata(full_path)
            if meta:
                if meta.get('bitrate'):
                    bitrate = int(meta['bitrate'])
                if meta.get('duration'):
                    duration = int(float(meta['duration']))
        except Exception:
            pass

    # 标签（来自文件名）
    tags = _build_tags(f)

    # 字幕检测（通过注入的 subtitle_manager，不触发懒加载）
    subtitle_available = False
    subtitle_url = ''
    if subtitle_manager:
        try:
            subs = subtitle_manager.find_local_subtitles(full_path)
            if subs:
                subtitle_available = True
                subtitle_url = subs[0].get('url', '')
                sn = str(subs[0].get('filename') or subs[0].get('path') or '').lower()
                if 'chinese' in sn or 'chs' in sn or 'cht' in sn or '中' in sn:
                    if '中字' not in tags:
                        tags.append('中字')
                if 'eng' in sn or 'english' in sn or '英' in sn:
                    if '无中字' not in tags:
                        tags.append('无中字')
                if 'ass' in sn or 'srt' in sn or 'embed' in sn:
                    if '内封' not in tags:
                        tags.append('内封')
        except Exception:
            pass

    # 合并 guaxiao 元数据
    scraped = bool(gmeta.get('scraped', False))
    idx_val = gmeta.get('index', '')
    try:
        idx_val = int(idx_val)
    except (ValueError, TypeError):
        idx_val = None

    return {
        'rel_path': rel_path,
        'name': f,
        'size': size,
        'mtime': mtime,
        'bitrate': bitrate,
        'duration': duration,
        'resolution': resolution,
        'root': os.path.basename(abs_base.rstrip(os.sep)) or abs_base,
        'poster_url': gmeta.get('poster', '') or '',
        'thumbnail_url': thumbnail_url,
        'subtitle_url': subtitle_url,
        'subtitle_available': subtitle_available,
        'hls_available': hls_available,
        'codec': codec or '',  # 有 probed 时直接用扫描器探到的编码；否则留空由列表层按需 ffprobe
        'tags': json.dumps(tags, ensure_ascii=False),
        'tag_search': ' '.join(tags).lower(),
        'scraped': scraped,
        'title': gmeta.get('title') or f,
        'author': gmeta.get('author') or '',
        'actors': gmeta.get('actors') or '',
        'code': gmeta.get('code') or '',
        'year': str(gmeta.get('year', '') or ''),
        'rating': float(gmeta.get('rating', 0) or 0),
        'idx': idx_val,
        'description': gmeta.get('description', '') or '',
        'dynamic': gmeta.get('dynamic', '') or '',
        'dynamics': json.dumps(gmeta.get('dynamics', []) or [], ensure_ascii=False),
        'actor_images': json.dumps(gmeta.get('actor_images', []) or [], ensure_ascii=False),
    }


def _get_roots_mtime(allowed):
    """返回所有允许根目录的目录树签名（max 签名串联）。

    改用目录树签名而非 max(mtime)，以可靠检测文件增删/替换：
    新文件 mtime 若小于历史最大值，旧的 max 比对会漏检，而目录签名不受影响。
    """
    sigs = []
    for b in allowed:
        ab = os.path.abspath(b)
        if os.path.isdir(ab):
            sigs.append(_get_dir_sig(ab))
    return '|'.join(sigs) if sigs else ''


def _get_allowed_sig(allowed):
    """返回 allowed 根列表的稳定签名（用于检测用户授权目录变更）。

    用户 allowed 增减/更换目录时，旧的 video_files 索引会残留已不属于该用户的
    条目（跨用户污染来源之一）；签名变化即触发全量重建，保证列表只反映当前
    allowed 内的文件。
    """
    roots = sorted({os.path.normcase(os.path.abspath(b))
                    for b in allowed if os.path.isdir(os.path.abspath(b))})
    return '|'.join(roots)


def scan_user_videos(username, user, subtitle_manager=None, hls_cache_dir=None):
    """扫描某用户全部允许目录，构建视频清单索引并落库。返回收录视频数。
    
    改造说明：集成 universal_scanner.scan_file() 替代 _scan_directory()，
    实现单次 walk 识别所有文件类型，同时提取 type_specific_meta（fps/vcodec/acodec/bitrate）。
    保持向后兼容：仍写入 upsert_video_files() 接口。
    """
    allowed = _get_user_allowed_paths(user) if user else []
    if not allowed:
        return 0

    # 合并 guaxiao 元数据（优先从当前用户 SQLite 库读取；首次会自动从 guaxiao.json 一次性迁移）
    guaxiao_data = guaxiao_store.load_all(username).get('videos', {})
    hls_set = _build_hls_set(hls_cache_dir)

    def _gmeta_lookup(rel_path, base_idx):
        """取刮削元数据，兼容 key 的前缀形态差异。

        guaxiao 元数据键并不统一：历史/部分链路写入的是**不带** '@<idx>/' 的裸路径
        （如 'sp/xxx.mp4'），而扫描产出的是带前缀的 'rel_path'（'@0/sp/xxx.mp4'）。
        旧实现只做"加前缀"单向兜底，漏掉"元数据无前缀、索引有前缀"的情形 →
        标题退回文件名、code 为空、scraped=0（表现为卡片名与刮削页不一致）。
        这里做对称匹配：带前缀 / 裸路径 / 互换前缀 四种键都试。
        """
        cands = [rel_path, f'@{base_idx}/{rel_path}']
        if rel_path.startswith('@') and '/' in rel_path:
            bare = rel_path.split('/', 1)[1]
            cands += [bare, f'@{base_idx}/{bare}']
        for k in cands:
            v = guaxiao_data.get(k)
            if v:
                return v
        return {}

    records = []
    for base_idx, base in enumerate(allowed):
        abs_base = os.path.abspath(base)
        if not os.path.isdir(abs_base):
            continue
        
        # 使用 universal scanner 扫描目录树
        for root, dirs, files in os.walk(abs_base):
            # 跳过隐藏目录
            dirs[:] = [d for d in dirs if not d.startswith('.')]
            
            for f in files:
                # 跳过隐藏文件和非视频文件
                if f.startswith('.') or not f.lower().endswith(VIDEO_EXTS):
                    continue
                
                full_path = os.path.join(root, f)
                
                # 使用 universal scanner 提取元数据（包含 type_specific_meta）
                prefix = f'@{base_idx}/' if len(allowed) > 1 else ''
                # rel_path 必须是正斜杠形式：guaxiao 元数据键（guaxiao_videos）、
                # guaxiao scanner（tree_search）与历史迁移数据全部以 '/' 为准；
                # Windows 的 os.path.relpath 产出反斜杠会与它们分裂成两条记录
                # （同一文件在清单里出现两张卡片、元数据合并 miss 的根因）。
                rel_path = os.path.relpath(full_path, abs_base).replace('\\', '/')
                if len(allowed) > 1:
                    rel_path = prefix + rel_path
                
                record = universal_scan_file(full_path, abs_base)
                if not record:
                    continue
                
                # 合并 guaxiao 元数据（兼容带/不带 @<idx>/ 前缀两种键形态）
                gmeta = _gmeta_lookup(rel_path, base_idx)
                
                # 调用原有 _build_record 逻辑（保持海报/字幕/HLS 探测不变）
                try:
                    # probed：复用 universal_scan_file 刚刚 ffprobe 出的结果
                    # （duration/bitrate/codec/resolution），避免同一文件重复探测。
                    video_record = _build_record(
                        f, full_path, rel_path, base_idx, username, abs_base,
                        gmeta, hls_set, subtitle_manager,
                        probed=(record.get('type_specific_meta') or None))
                    
                    # 注入 universal scanner 提取的 type_specific_meta
                    if record.get('type_specific_meta'):
                        video_record['type_specific_meta'] = json.dumps(
                            record['type_specific_meta'], ensure_ascii=False)
                    else:
                        video_record['type_specific_meta'] = None
                    
                    records.append(video_record)
                except Exception:
                    continue

    # 全量重建：先清空旧索引，避免已删除/移动/改名的文件残留"不存在视频"记录
    guaxiao_store.clear_inventory(username)
    guaxiao_store.upsert_video_files(username, records)

    # 清理历史遗留：旧扫描以反斜杠写 rel_path，曾与正斜杠行分裂出重复卡片；
    # 本次重建已保证现存文件全部为正斜杠形式，残留反斜杠行可安全清除
    try:
        from backend.core.base.storage import unified_inventory as ui
        purged = ui.purge_backslash_rel_paths(username, 'video')
        if purged:
            import logging
            logging.getLogger(__name__).info(
                '统一库存清理反斜杠残留行 user=%s count=%d', username, purged)
    except Exception:
        pass

    # 记录新鲜度标记
    cur = _get_roots_mtime(allowed)
    guaxiao_store.set_inventory_meta(username, 'roots_mtime', str(cur))
    guaxiao_store.set_inventory_meta(username, 'allowed_sig', _get_allowed_sig(allowed))
    guaxiao_store.set_inventory_meta(username, 'last_mtime_check', str(time.time()))
    guaxiao_store.set_inventory_meta(username, 'video_count', str(len(records)))
    # 分隔符形态标记：历史库为反斜杠（缺失该标记），触发一次全量重建以自愈
    guaxiao_store.set_inventory_meta(username, 'path_sep_form', '/')
    # 缩略图解析器版本标记：与常量不一致（含旧库缺失）时触发一次全量重建以自愈
    guaxiao_store.set_inventory_meta(
        username, 'thumb_resolver_v', THUMB_RESOLVER_VERSION)
    return len(records)


def maybe_reindex(username, user, subtitle_manager=None, hls_cache_dir=None, force=False):
    """按需重建索引：索引为空、或目录 mtime 变更、或 force=True 时触发扫描。

    带 per-user 锁，并发请求只会有一个真正执行扫描；其余直接返回（不重复扫）。
    """
    lock = _scan_locks.setdefault(username, threading.Lock())
    if not lock.acquire(blocking=False):
        return False  # 已有扫描在进行
    try:
        need = bool(force)
        if not need:
            count = guaxiao_store.count_inventory(username)
            if count == 0:
                need = True
            else:
                last = guaxiao_store.get_inventory_meta(username, 'roots_mtime') or ''
                if _get_roots_mtime(_get_user_allowed_paths(user)) != last:
                    need = True
                # allowed 根变更（含历史首次补 backfill：旧库无 allowed_sig）→ 强制重建，
                # 避免残留已不属于该用户授权目录的条目（跨用户互现来源）
                last_allowed = guaxiao_store.get_inventory_meta(username, 'allowed_sig') or ''
                if _get_allowed_sig(_get_user_allowed_paths(user)) != last_allowed:
                    need = True
                # 历史库 rel_path 为反斜杠（无分隔符形态标记）→ 触发一次全量重建，
                # 以正斜杠统一并清除重复残留（修复"同一视频两张卡片"）
                sep_form = guaxiao_store.get_inventory_meta(username, 'path_sep_form') or ''
                if sep_form != '/':
                    need = True
                # 缩略图解析器版本落后（旧库无该标记）→ 触发一次全量重建，
                # 刷新已落库的 thumbnail_url（此前的解析缺陷把部分视频指向了
                # 旧缩略图/默认图，与刮削管理显示的海报不一致）
                thumb_v = guaxiao_store.get_inventory_meta(username, 'thumb_resolver_v') or ''
                if thumb_v != THUMB_RESOLVER_VERSION:
                    need = True
        if need:
            scan_user_videos(username, user, subtitle_manager, hls_cache_dir)
        return need
    finally:
        lock.release()


# ===== 新鲜度检查节流 + 文件检索兜底（列表/搜索接口优化） =====

# 新鲜度检查（roots_mtime 会 os.walk 整棵树）成本高；列表接口每隔该秒数最多检查一次
REINDEX_TTL = 300.0
_reindex_checked = {}          # username -> 上次检查时间戳
_reindex_checked_lock = threading.Lock()

# 兜底文件检索节流：同一关键词在 TTL 内不重复走磁盘；同一用户两次磁盘检索最短间隔
DEEP_SEARCH_TTL = 600.0
DEEP_SEARCH_MIN_INTERVAL = 20.0
_deep_search_cache = {}        # (username, keyword) -> 上次检索时间戳
_deep_search_last = {}         # username -> 上次磁盘检索时间戳
_deep_search_lock = threading.Lock()


def maybe_reindex_throttled(username, user, subtitle_manager=None, hls_cache_dir=None,
                            ttl=REINDEX_TTL, force=False):
    """带 TTL 的按需重建：避免每次列表请求都触发全树签名遍历（os.walk 整个 allowed 根）。

    索引为空时仍必须立即同步重建（首建，保证首次进入有数据）；其余情况按 TTL 节流。
    """
    try:
        if guaxiao_store.count_inventory(username) == 0:
            return maybe_reindex(username, user, subtitle_manager, hls_cache_dir)
    except Exception:
        pass
    now = time.time()
    with _reindex_checked_lock:
        if not force and now - _reindex_checked.get(username, 0.0) < ttl:
            return False
        _reindex_checked[username] = now
    return maybe_reindex(username, user, subtitle_manager, hls_cache_dir, force=force)


def deep_search_unindexed(username, user, keyword, limit=120, timeout=3.0):
    """索引无命中时的兜底检索：用集成文件检索模块（tree_search）在 allowed 根下找文件。

    场景：视频页搜索的是索引里没有的文件（新加文件/索引未重建/关键词只匹配文件名）。
    找到的**新文件**会登记进统一索引（后续搜索秒回），返回新登记条数。
    - 遍历委托 src.core.file.tree_search.search_tree（scandir DFS + 正则剪枝 + 线程池 + 超时）
    - 双重节流：同一关键词 TTL 内不重复扫；同一用户两次磁盘检索有最小间隔
    """
    kw = (keyword or '').strip()
    if len(kw) < 2:
        return 0
    allowed = _get_user_allowed_paths(user) if user else []
    if not allowed:
        return 0

    now = time.time()
    ck = (username, kw)
    with _deep_search_lock:
        if now - _deep_search_cache.get(ck, 0.0) < DEEP_SEARCH_TTL:
            return 0
        if now - _deep_search_last.get(username, 0.0) < DEEP_SEARCH_MIN_INTERVAL:
            return 0
        _deep_search_cache[ck] = now
        _deep_search_last[username] = now

    from src.core.file.tree_search import search_tree

    multi = len(allowed) > 1
    bases = []
    for i, p in enumerate(allowed):
        ab = os.path.abspath(p)
        if os.path.isdir(ab):
            bases.append((ab, (f'@{i}/' if multi else '')))
    if not bases:
        return 0

    try:
        items = search_tree(bases, kw, exts=VIDEO_EXTS, dirs=False,
                            timeout=timeout, max_results=limit)
    except Exception:
        return 0

    # 只登记索引里还没有的路径（避免 INSERT OR REPLACE 覆盖已有元数据）
    try:
        legacy_keys = set((guaxiao_store.load_all(username).get('videos') or {}).keys())
    except Exception:
        legacy_keys = set()
    new_records = []
    for it in items or []:
        if it.get('type') != 'file':
            continue
        rel = it.get('path') or ''
        if not rel:
            continue
        if ui_query_rel_path(username, rel):
            continue          # 已在统一索引中，保留其元数据不动
        if rel in legacy_keys or rel.split('/', 1)[-1] in legacy_keys:
            continue          # 旧清单已有该文件（避免覆盖元数据）
        new_records.append({
            'rel_path': rel,
            'name': it.get('name') or os.path.basename(rel),
            'size': int(it.get('size') or 0),
            'mtime': float(it.get('modified') or 0),
            'root': '',
        })

    if new_records:
        try:
            guaxiao_store.upsert_video_files(username, new_records)
        except Exception:
            return 0
    return len(new_records)


def ui_query_rel_path(username, rel_path):
    """精确判断某相对路径是否已在统一索引中（走 idx_uf_domain_relpath 索引）。"""
    from backend.core.base.storage import unified_inventory as ui
    try:
        rows = ui.query_unified(username=username, domain='video',
                                filters={'rel_path': rel_path}, limit=1, offset=0)
        return rows or []
    except Exception:
        return []
