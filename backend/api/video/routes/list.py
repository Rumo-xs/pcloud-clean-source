"""视频列表、过滤选项、缩略图服务路由。

FR-8 合规：routes 层禁 os.walk/glob.glob（已下沉 services/scanner.py）；
禁 subprocess/ffmpeg（已下沉 services/thumbnail.py）。
"""
from src.base.paths import JOIN_USER_DATA_DIR
import os
import re
import math
import logging
from urllib.parse import quote, unquote

from flask import request, session, jsonify, send_file, current_app

from src.control.security.decorators import require_login, require_permission

from backend.api.video.routes.playback import video_bp
from backend.api.video.services.scanner import (
    _get_user_allowed_paths, _find_actual_file, _get_cached_scan,
)
from backend.api.video.services.thumbnail import (
    get_or_create_thumbnail, _submit_thumb_gen, _submit_auto_poster,
)
from backend.core.core.media.metadata import _split_actors, get_video_metadata
from backend.core.core.guaxiao import store as guaxiao_store
from backend.api.video.services import video_inventory
from src.core.file.file_manager import FileManager

logger = logging.getLogger(__name__)


def _resolve_series_rel_paths(username, series_id):
    """读取系列（视频包）成员的 rel_path 列表，供统一库存做 IN 筛选。

    系列数据由 series.py 落盘在 join/user_data/{username}/series_data/{id}/series.json，
    成员条目为 {path, title, order, added_at}。失效/缺失一律返回空列表。
    """
    import json
    series_file = os.path.join(
        JOIN_USER_DATA_DIR, username, 'series_data', series_id, 'series.json')
    if not os.path.isfile(series_file):
        return []
    try:
        with open(series_file, 'r', encoding='utf-8') as f:
            data = json.load(f)
    except Exception:
        return []
    paths = []
    for item in (data.get('videos') or []):
        p = (item.get('path') or '').strip() if isinstance(item, dict) else ''
        if p:
            paths.append(p)
    return paths


@video_bp.route('/list')
@require_login
@require_permission('video')
def video_list():
    um = current_app.config['USER_MANAGER']
    username = session.get('username', '')
    user = um.get_user_info(username) if username else None
    allowed = _get_user_allowed_paths(user) if user else []
    if not allowed:
        return jsonify({'videos': [], 'count': 0, 'page': 1, 'per_page': 50, 'total_pages': 0})

    # 读取前端传入的搜索与排序参数
    keyword = request.args.get('keyword', '').strip().lower()
    sort_by = request.args.get('sort_by', 'index')  # index | name | size | modified | title | rating | year | scraped | created
    sort_order = request.args.get('sort_order', 'asc')  # asc | desc
    page = max(1, int(request.args.get('page', '1')))
    per_page = max(1, min(200, int(request.args.get('per_page', '50'))))

    # 元数据筛选参数（tag/actor/studio/code/year 任一非空时，仅返回匹配的已刮削视频）
    filter_tag = request.args.get('tag', '').strip()
    filter_actor = request.args.get('actor', '').strip()
    filter_studio = request.args.get('studio', '').strip()
    filter_code = request.args.get('code', '').strip()
    filter_year = request.args.get('year', '').strip()
    min_size = request.args.get('min_size', type=int)
    max_size = request.args.get('max_size', type=int)
    # 容器格式筛选（扩展名，白名单化后交由索引 LIKE 匹配）
    filter_format = re.sub(r'[^a-z0-9]', '', (request.args.get('format', '') or '').strip().lower())
    # 视频编码筛选（h264/hevc/vp9/av1/mpeg4/other）；非空时对每个视频探测编码
    filter_codec = request.args.get('codec', '').strip().lower()

    # 时长分流筛选：long(>6min) / short(<6min)；时长未知(0/NULL)的记录在两种筛选中都排除
    LONG_MIN_SECONDS = 6 * 60
    duration_type = request.args.get('duration_type', '').strip().lower()
    min_duration = None
    max_duration = None
    if duration_type == 'long':
        min_duration = LONG_MIN_SECONDS + 1
    elif duration_type == 'short':
        max_duration = LONG_MIN_SECONDS

    # 系列（视频包）筛选：rel_paths 由前端从系列详情接口取成员路径后传入（| 分隔）
    series_id = request.args.get('series_id', '').strip()

    # === 接入统一库存 ===
    # 清单索引为空时同步重建（首建），否则后台线程检测新鲜度；随后直接查索引返回。
    # 文件系统的"是否存在"与 guaxiao 的"元数据"仍是事实源，本索引是其派生快照，可随时重建。
    hls_manager = current_app.config.get('HLS_MANAGER')
    hls_cache_dir = hls_manager.cache_dir if hls_manager else None
    subtitle_mgr = current_app.config.get('SUBTITLE_MANAGER')
    
    from backend.core.core.guaxiao import store as guaxiao_store
    # 索引为空 → 同步首建（保证首次进入有数据）；否则后台线程按 TTL 做新鲜度检查。
    # 新鲜度检查会 os.walk 整棵 allowed 树，放在请求线程里会让搜索偶发变慢（TTL 到期那次），
    # 因此一律异步；TTL 内不重复检查，避免每次请求都扫盘。
    if guaxiao_store.count_inventory(username) == 0:
        video_inventory.maybe_reindex(
            username, user, subtitle_manager=subtitle_mgr, hls_cache_dir=hls_cache_dir)
    else:
        import threading
        threading.Thread(
            target=video_inventory.maybe_reindex_throttled,
            kwargs={'username': username, 'user': user,
                    'subtitle_manager': subtitle_mgr, 'hls_cache_dir': hls_cache_dir},
            daemon=True,
        ).start()

    # 使用统一库存查询：筛选/排序/分页均在 SQL 层完成，复杂度为 O(一页)
    query_params = {
        'keyword': keyword,
        'sort_by': sort_by,
        'sort_order': sort_order,
        'page': page,
        'per_page': per_page,
        'tag': filter_tag,
        'actor': filter_actor,
        'studio': filter_studio,
        'code': filter_code,
        'year': filter_year,
        'format': filter_format,
        'min_size': min_size,
        'max_size': max_size,
        'min_duration': min_duration,
        'max_duration': max_duration,
    }
    if series_id:
        paths = _resolve_series_rel_paths(username, series_id)
        # 系列不存在或为空时，返回空结果（而非退化成全量），避免筛选语义失真
        if not paths:
            return jsonify({'videos': [], 'count': 0, 'page': page,
                            'per_page': per_page, 'total_pages': 0})
        query_params['rel_paths'] = paths

    videos, total = guaxiao_store.query_inventory_unified(username, query_params)

    # 索引无命中时的兜底：用集成文件检索模块（tree_search）扫磁盘找文件并登记进索引，
    # 再查一次索引返回（新加文件/索引未重建时也能搜到；双重节流防拖慢请求）
    if total == 0 and keyword:
        found = video_inventory.deep_search_unindexed(username, user, keyword)
        if found:
            videos, total = guaxiao_store.query_inventory_unified(username, query_params)

    # 编码筛选：索引未存 codec（扫描时为保速度不探测），对当前页逐本 ffprobe 过滤
    if filter_codec:
        filtered = []
        for v in videos:
            real = _find_actual_file(user, v['path']) if user else None
            vc = ''
            if real:
                try:
                    vc = (get_video_metadata(real) or {}).get('codec', '').lower()
                except Exception:
                    vc = ''
            if filter_codec == 'other':
                if vc not in ('h264', 'hevc', 'vp9', 'av1', 'mpeg4', 'mpeg2video', 'vp8'):
                    filtered.append(v)
            elif vc == filter_codec:
                filtered.append(v)
        videos = filtered

    # 批量获取播放次数和用户播放进度（从 UserDataManager）
    video_paths = [v['path'] for v in videos]
    udm = current_app.config.get('USER_DATA_MANAGER')
    play_counts = {}
    progress_map = {}
    if udm and username:
        play_counts = udm.batch_get_play_counts(username, video_paths)
        progress_map = udm.batch_get_progress(username, video_paths)

    # 注入播放次数和进度到视频数据
    for v in videos:
        v['play_count'] = play_counts.get(v['path'], 0)
        prog = progress_map.get(v['path'])
        if prog:
            v['watch_progress'] = prog.get('progress', 0)
            v['watch_duration'] = prog.get('duration', 0)
            v['continue_watch'] = prog.get('continue_watch', False)
            v['last_played'] = prog.get('last_played', '')
        else:
            v['watch_progress'] = 0
            v['watch_duration'] = 0
            v['continue_watch'] = False
            v['last_played'] = ''

    total_pages = math.ceil(total / per_page) if total > 0 else 0
    return jsonify({
        'videos': videos,
        'count': total,
        'page': page,
        'per_page': per_page,
        'total_pages': total_pages
    })


@video_bp.route('/thumbnail/<path:filename>')
def serve_thumbnail(filename):
    file_path = os.path.join('huanchun/thumbnails', unquote(filename))
    if os.path.isfile(file_path):
        return send_file(os.path.abspath(file_path), conditional=True)
    return 'Not found', 404


@video_bp.route('/frames_thumbnail', methods=['POST'])
@require_login
@require_permission('video')
def frames_thumbnail():
    """为无海报视频自动截取单帧作为海报（第 40 秒；时长不足 40 秒取第 1 秒）。

    前端独立脚本在视频库页检测到占位图/死链后调用本接口。海报写入海报目录
    （video_Metadata/{base}/{base}_poster.jpg）并回写清单索引，因此第二次进入页面
    时列表已直接返回海报 URL，不再触发本接口（取代原「40 帧拼接联系表」方案）。
    已存在海报时直接返回 URL 并补索引，不重复截帧。
    """
    data = request.get_json(silent=True) or {}
    video_path = data.get('video_path') or request.form.get('video_path')
    if not video_path:
        return jsonify({'success': False, 'error': '缺少 video_path 参数'}), 400

    um = current_app.config.get('USER_MANAGER')
    username = session.get('username', '')
    user = um.get_user_info(username) if (um and username) else None
    real_path = _find_actual_file(user, video_path) if user else None
    if not real_path or not os.path.isfile(real_path):
        return jsonify({'success': False, 'error': '视频不存在'}), 404

    url = _submit_auto_poster(real_path, username, rel_path=video_path)
    if url:
        return jsonify({'success': True, 'url': url})
    if url == '':
        # 文件不可解码（实测有 moov 缺失的半截 mp4）→ 明确告知前端不必轮询
        return jsonify({'success': True, 'url': '', 'pending': False,
                        'unavailable': True})
    # 未命中缓存：后台异步生成（并发去重），立即返回 pending，前端轮询直至拿到 URL
    return jsonify({'success': True, 'url': '', 'pending': True}), 200


@video_bp.route('/metadata_poster/<username>/<path:filename>')
def serve_metadata_poster(username, filename):
    """提供 video_Metadata 目录下的海报图片，路径格式: {子目录名}/{海报文件名}"""
    decoded = unquote(filename)
    safe_username = re.sub(r'[^a-zA-Z0-9_]', '', username)
    metadata_root = os.path.join(JOIN_USER_DATA_DIR, safe_username, 'video_Metadata')
    file_path = os.path.join(metadata_root, decoded)
    if os.path.isfile(file_path):
        return send_file(os.path.abspath(file_path), conditional=True)
    return 'Not found', 404


@video_bp.route('/filter_options')
@require_login
def get_filter_options():
    """聚合已刮削视频的标签/演员/厂商/年份去重列表，按出现频率降序返回（改查统一库存）"""
    username = session.get('username', '')
    from backend.core.core.guaxiao import store as guaxiao_store
    items, _ = guaxiao_store.query_inventory_unified(
        username, {'scraped_only': True, 'page': 1, 'per_page': 100000, 'sort_by': 'name'})

    tag_count = {}
    actor_count = {}
    studio_count = {}
    year_count = {}

    for v in items:
        for t in (v.get('tags') or []):
            t = str(t).strip()
            if t:
                tag_count[t] = tag_count.get(t, 0) + 1
        for a in _split_actors(v.get('actors') or ''):
            if a and a != '未知':
                actor_count[a] = actor_count.get(a, 0) + 1
        author = str(v.get('author') or '').strip()
        if author and author != '未知':
            studio_count[author] = studio_count.get(author, 0) + 1
        year = str(v.get('year') or '').strip()
        if year:
            year_count[year] = year_count.get(year, 0) + 1

    def _sorted_keys(counter):
        return [k for k, _ in sorted(counter.items(), key=lambda x: (-x[1], x[0]))]

    return jsonify({
        'success': True,
        'tags': _sorted_keys(tag_count),
        'actors': _sorted_keys(actor_count),
        'studios': _sorted_keys(studio_count),
        'years': _sorted_keys(year_count)
    })


@video_bp.route('/reindex', methods=['POST'])
@require_login
def reindex_videos():
    """手动触发视频清单索引重建（后台执行，不阻塞请求）。"""
    username = session.get('username', '')
    um = current_app.config['USER_MANAGER']
    user = um.get_user_info(username) if username else None
    hls_manager = current_app.config.get('HLS_MANAGER')
    hls_cache_dir = hls_manager.cache_dir if hls_manager else None
    subtitle_mgr = current_app.config.get('SUBTITLE_MANAGER')
    import threading
    threading.Thread(
        target=video_inventory.maybe_reindex,
        kwargs={'username': username, 'user': user, 'force': True,
                'subtitle_manager': subtitle_mgr, 'hls_cache_dir': hls_cache_dir},
        daemon=True,
    ).start()
    return jsonify({'success': True, 'message': '视频索引重建已在后台启动'})


@video_bp.route('/source_check')
@require_login
@require_permission('video')
def video_source_check():
    """检查单个视频的物理文件是否存在（供前端点击时决定是否提示清理元数据）。

    exists=null 表示无法判定（配置的存储根离线），调用方必须放弃清理。
    """
    um = current_app.config['USER_MANAGER']
    username = session.get('username', '')
    user = um.get_user_info(username) if username else None
    if not user:
        return jsonify({'success': False, 'error': '未登录'}), 401
    rel_path = unquote(request.args.get('path') or '').strip()
    if not rel_path:
        return jsonify({'success': False, 'error': '缺少视频路径'}), 400
    if not FileManager.root_accessible(user, rel_path):
        return jsonify({'success': True, 'exists': None, 'root_ok': False})
    return jsonify({
        'success': True,
        'exists': bool(_find_actual_file(user, rel_path)),
        'root_ok': True,
    })


@video_bp.route('/purge_missing', methods=['POST'])
@require_login
@require_permission('video')
def video_purge_missing():
    """用户确认后清理「物理文件已缺失」视频的元数据（不删磁盘文件）。

    服务端二次校验：存储根可访问且文件确实不存在时才执行删除，
    防止前端误报、并发恢复文件等场景造成误删。
    """
    um = current_app.config['USER_MANAGER']
    username = session.get('username', '')
    user = um.get_user_info(username) if username else None
    if not user:
        return jsonify({'success': False, 'error': '未登录'}), 401
    data = request.get_json(silent=True) or {}
    rel_path = (data.get('path') or '').strip()
    if not rel_path:
        return jsonify({'success': False, 'error': '缺少视频路径'}), 400
    if not FileManager.root_accessible(user, rel_path):
        return jsonify({'success': False, 'error': '存储目录当前不可访问，已取消清理'}), 409
    if _find_actual_file(user, rel_path):
        return jsonify({'success': False, 'error': '文件仍存在，已取消清理'}), 409
    try:
        guaxiao_store.delete_video_record(username, rel_path)
        guaxiao_store.delete_video_file(username, rel_path)
    except Exception as e:
        logger.error('视频元数据清理失败 %s: %s', rel_path, e)
        return jsonify({'success': False, 'error': '清理失败，请稍后重试'}), 500
    logger.info('[视频清理] 用户=%s 路径=%s 文件缺失，已删除元数据', username, rel_path)
    return jsonify({'success': True, 'message': '已清理该视频的元数据'})


def _get_recent_scraped_videos(limit, username=''):
    """用户无播放记录时的回退：从统一库存读取最近刮削的视频，
    按 index 降序取前 limit 个，补充文件信息。"""
    try:
        from backend.core.core.guaxiao import store as guaxiao_store
        gdata = guaxiao_store.load_all_unified(username)
    except Exception:
        return jsonify({'success': True, 'videos': []})

    # 仅保留已刮削且 index 可解析的视频，按 index 降序取前 limit 个
    scraped_entries = []
    for vid_path, meta in gdata.get('videos', {}).items():
        if not meta.get('scraped', False):
            continue
        try:
            idx = int(meta.get('index', ''))
        except (ValueError, TypeError):
            continue
        scraped_entries.append((idx, vid_path, meta))
    scraped_entries.sort(key=lambda x: x[0], reverse=True)
    scraped_entries = scraped_entries[:limit]

    um = current_app.config.get('USER_MANAGER')
    username = session.get('username', '')
    user = um.get_user_info(username) if um and username else None

    result = []
    for idx, vid_path, meta in scraped_entries:
        real_path = _find_actual_file(user, vid_path) if user else None
        if not real_path or not os.path.isfile(real_path):
            continue
        try:
            size = os.path.getsize(real_path)
            mtime = int(os.path.getmtime(real_path))
            name = os.path.basename(vid_path)
            thumbnail = get_or_create_thumbnail(real_path, username, lazy=True)
            video_meta = get_video_metadata(real_path)
            duration = 0
            if video_meta and video_meta.get('duration'):
                duration = int(video_meta['duration'])
            result.append({
                'name': name,
                'path': vid_path,
                'thumbnail': thumbnail,
                'poster': meta.get('poster', ''),
                'dynamic': meta.get('dynamic', ''),
                'dynamics': meta.get('dynamics', []),
                'size': size,
                'modified': mtime,
                'play_count': 0,
                'duration': duration,
                'metadata': video_meta,
                'title': meta.get('title') or name,
                'code': meta.get('code', ''),
                'actors': meta.get('actors', ''),
                'author': meta.get('author', ''),
                'year': meta.get('year', ''),
                'rating': meta.get('rating', 0),
                'tags': meta.get('tags', []),
                'index': meta.get('index', ''),
                'scraped': True
            })
        except Exception:
            continue

    return jsonify({'success': True, 'videos': result})


@video_bp.route('/top_videos')
@require_login
def get_top_videos():
    """获取播放次数最高的视频列表（用于轮播展示）"""
    limit = int(request.args.get('limit', 4))
    username = session.get('username', '')

    udm = current_app.config.get('USER_DATA_MANAGER')
    if not udm or not username:
        return jsonify({'success': True, 'videos': []})

    # 获取所有播放次数
    play_counts = udm.get_play_counts(username)
    if not play_counts:
        # 回退：用户无播放记录时，返回该用户最近刮削的视频（按 index 降序）
        return _get_recent_scraped_videos(limit, username)

    # 按播放次数排序，取前N个
    sorted_videos = sorted(play_counts.items(), key=lambda x: x[1], reverse=True)[:limit]

    # 获取视频详情
    um = current_app.config.get('USER_MANAGER')
    user = um.get_user_info(username) if um else None

    # 读取该用户刮削数据以补充 poster 和元数据（统一库存，按用户隔离）
    guaxiao_data = {}
    try:
        from backend.core.core.guaxiao import store as guaxiao_store
        guaxiao_data = guaxiao_store.load_all_unified(username).get('videos', {})
    except Exception:
        pass

    result = []
    for video_path, play_count in sorted_videos:
        try:
            real_path = _find_actual_file(user, video_path) if user else None
            if not real_path or not os.path.isfile(real_path):
                continue

            size = os.path.getsize(real_path)
            mtime = int(os.path.getmtime(real_path))
            name = os.path.basename(video_path)

            # 获取海报
            thumbnail = get_or_create_thumbnail(real_path, username, lazy=True)

            # 获取元数据
            meta = get_video_metadata(real_path)

            # 获取视频时长（从元数据或缓存）
            duration = 0
            if meta and meta.get('duration'):
                duration = int(meta['duration'])

            # 刮削数据
            gmeta = guaxiao_data.get(video_path, {})
            # 兼容：当 video_path 不含 @i/ 前缀时，尝试用带前缀的 key 查找
            if not gmeta and not video_path.startswith('@'):
                # 尝试所有可能的 @i/ 前缀
                for i in range(10):
                    candidate = f'@{i}/{video_path}'
                    if candidate in guaxiao_data:
                        gmeta = guaxiao_data[candidate]
                        break

            result.append({
                'name': name,
                'path': video_path,
                'thumbnail': thumbnail,
                'poster': gmeta.get('poster', ''),
                'dynamic': gmeta.get('dynamic', ''),
                'dynamics': gmeta.get('dynamics', []),
                'size': size,
                'modified': mtime,
                'play_count': play_count,
                'duration': duration,
                'metadata': meta,
                'title': gmeta.get('title') or name,
                'actors': gmeta.get('actors', ''),
                'year': gmeta.get('year', ''),
                'rating': gmeta.get('rating', 0),
                'tags': gmeta.get('tags', []),
                'code': gmeta.get('code', ''),
                'index': gmeta.get('index', ''),
                'scraped': bool(gmeta.get('scraped', False))
            })
        except Exception:
            continue
    return jsonify({'success': True, 'videos': result})
