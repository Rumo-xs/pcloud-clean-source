"""视频信息查询路由：按路径查/按ID查/海报/详细视频信息。

FR-8 合规：routes 层禁 subprocess/ffmpeg/ffprobe/sqlite3/open('w'/'a')。
"""
from src.base.paths import JOIN_USER_DATA_DIR, find_metadata_asset
import os
import logging
from urllib.parse import unquote

from flask import request, session, jsonify, send_from_directory

from src.control.security.decorators import require_login

from backend.api.guaxiao.routes.status import guaxiao_bp
from backend.api.guaxiao.services.config import _get_guaxiao_config
from backend.api.guaxiao.services.scanner import _get_video_info_extractor
from backend.api.guaxiao.routes._helpers import _find_video_path
from backend.core.core.media.metadata import get_video_metadata, _split_actors
from backend.core.core.file.name_clean import extract_date_from_name

logger = logging.getLogger('guaxiao')


def _refresh_technical_fields(v, path):
    """用实时 ffprobe（带 mtime/size 缓存）刷新刮削记录的技术字段。

    刮削数据区显示的格式/编码/码率/帧率来自 guaxiao.json 的静态记录，
    源文件被转码/替换后这些字段会过时。这里只覆盖技术字段
    （format/vcodec/bitrate/fps/resolution/duration/size），
    标题/海报/主演/标签等刮削内容保持不动；文件不存在或探测失败时原样返回。

    另：年份（year）为空时按【文件名】识别一次只作回显（YYYY.M.D），
    让工作台打开即看到可编辑的识别结果；用户清空保存即视为"未知"。
    """
    # 年份识别不依赖源文件是否存在，故放在文件探测之前
    if not str(v.get('year') or '').strip():
        _date = extract_date_from_name(v.get('name') or path or '')
        if _date:
            v['year'] = _date
    try:
        real = _find_video_path(path)
        if not real or not os.path.isfile(real):
            return
        meta = get_video_metadata(real)
        if not meta:
            return
        ext = os.path.splitext(real)[1].lstrip('.').upper()
        if ext:
            v['format'] = ext
        codec = meta.get('codec')
        if codec:
            v['vcodec'] = codec
        w = meta.get('width') or 0
        h = meta.get('height') or 0
        if w and h:
            v['resolution'] = f'{w}x{h}'
        br = meta.get('bitrate') or 0
        if br:
            v['bitrate'] = f'{br / 1000000:.2f} Mbps' if br >= 1000000 else f'{br / 1000:.0f} kbps'
        fps = meta.get('fps')
        if fps:
            v['fps'] = f'{fps:.2f} fps'
        dur = meta.get('duration') or 0
        if dur > 0:
            secs = int(dur)
            hh, mm, ss = secs // 3600, (secs % 3600) // 60, secs % 60
            v['duration'] = f'{hh}:{mm:02d}:{ss:02d}' if hh > 0 else f'{mm:02d}:{ss:02d}'
        try:
            sz = os.path.getsize(real)
            v['size'] = f'{sz / 1073741824:.2f} GB' if sz >= 1073741824 else f'{sz / 1048576:.1f} MB'
        except OSError:
            pass
    except Exception as e:
        logger.warning(f"刷新刮削技术字段失败 {path}: {e}")


@guaxiao_bp.route('/api/guaxiao/get', methods=['GET'])
@require_login
def get_video_by_path():
    video_path = request.args.get('path', '')
    if not video_path:
        return jsonify({'success': False, 'error': '缺少视频路径'})

    video_path = unquote(video_path)
    guaxiao = _get_guaxiao_config()
    videos = guaxiao.get('videos', {})

    if video_path in videos:
        # 拷贝后刷新技术字段，避免把探测结果写回全局（只影响本次响应）
        v = dict(videos[video_path])
        _refresh_technical_fields(v, video_path)
        return jsonify({'success': True, 'video': v})

    return jsonify({'success': False, 'error': '未找到刮削数据'})


@guaxiao_bp.route('/api/guaxiao/video/<path:vid_id>', methods=['GET'])
@require_login
def get_video_info(vid_id):
    vid_id = unquote(vid_id)
    logger.info('get_video_info: vid_id=%s', vid_id)
    guaxiao = _get_guaxiao_config()
    videos = guaxiao.get('videos', {})

    if vid_id in videos:
        logger.info('get_video_info: found in guaxiao config')
        return jsonify({'success': True, 'video': videos[vid_id]})

    video_path = _find_video_path(vid_id)
    if video_path and os.path.isfile(video_path):
        extractor = _get_video_info_extractor()
        logger.info('get_video_info: ffmpeg=%s, ffprobe=%s', extractor.ffmpeg, extractor.ffprobe)
        info = extractor.get_video_info(video_path)
        logger.info('get_video_info: info=%s', info is not None)

        max_index = 0
        for v in videos.values():
            try:
                idx = int(v.get('index', 0) or 0)
                if idx > max_index:
                    max_index = idx
            except (ValueError, TypeError):
                continue
        next_index = max_index + 1

        result = {
            'id': vid_id,
            'name': os.path.basename(video_path),
            'title': '',
            'poster': '',
            'author': '',
            'actors': '',
            'actor_images': [],
            'tags': [],
            'description': '',
            'duration': '',
            'size': '',
            'fps': '',
            'format': '',
            'resolution': '',
            'bitrate': '',
            'index': str(next_index)
        }

        if info:
            result['duration'] = info.get('duration_str', '')
            result['size'] = info.get('file_size_str', '')
            result['fps'] = str(info.get('fps', '')) + ' fps' if info.get('fps') else ''
            result['format'] = info.get('format', '').upper()
            result['resolution'] = info.get('resolution', '')
            result['bitrate'] = info.get('bit_rate_str', '')

        return jsonify({'success': True, 'video': result})

    logger.warning('get_video_info: video not found for vid_id=%s', vid_id)
    return jsonify({'success': False, 'error': '视频不存在'})


@guaxiao_bp.route('/api/guaxiao/poster/<path:vid_id>', methods=['GET'])
@require_login
def get_poster(vid_id):
    vid_id = unquote(vid_id)

    # 优先从 video_Metadata 目录直接查找海报（不依赖视频文件是否存在）。
    # ⚠ 必须走候选目录探测：视频名超 50 字符时，历史上存在「未截断全名」与
    # 「截断+哈希」两套 video_Metadata 目录（实测 195 组并存），只查截断式会
    # 让存在旧目录里的海报 404（用户报的正是这种）。
    video_base_name = os.path.splitext(os.path.basename(vid_id))[0]
    username = session.get('username', 'user')

    poster_path = find_metadata_asset(
        username, video_base_name, '_poster.', ('.jpg', '.jpeg', '.png', '.webp'))

    if poster_path:
        logger.info('get_poster: 命中 video_Metadata 海报 %s', poster_path)
        resp = send_from_directory(os.path.dirname(poster_path),
                                   os.path.basename(poster_path))
        resp.headers['Cache-Control'] = 'public, max-age=86400'
        return resp

    logger.info('get_poster: video_Metadata 无海报 vid_id=%s (base=%s)', vid_id, video_base_name)

    # video_Metadata 未找到，回退到视频文件路径查找
    video_path = _find_video_path(vid_id)
    if not video_path or not os.path.isfile(video_path):
        logger.warning('get_poster: video not found for vid_id=%s', vid_id)
        return jsonify({'success': False, 'error': '视频不存在'}), 404

    extractor = _get_video_info_extractor()
    poster_path = extractor.get_poster_path(video_path)
    logger.info('get_poster: fallback poster_path=%s | exists=%s', poster_path, os.path.exists(poster_path))
    if os.path.exists(poster_path):
        resp = send_from_directory(
            os.path.dirname(poster_path),
            os.path.basename(poster_path),
            mimetype='image/jpeg'
        )
        resp.headers['Cache-Control'] = 'public, max-age=86400'
        return resp

    # 最后一级：视频存在但一张海报都没有 → 懒生成（40 秒规则，见 video 域 thumbnail 服务）。
    # 生成后落 video_Metadata/{base}/{base}_poster.jpg，下次请求即在上面的分支命中；
    # 损坏/不可解码的文件由该服务自身的失败记忆拦下，不会反复空跑 ffmpeg。
    try:
        from backend.api.video.services.thumbnail import ensure_auto_poster
        url = ensure_auto_poster(video_path, username, rel_path=vid_id)
        if url:
            generated = find_metadata_asset(
                username, video_base_name, '_poster.', ('.jpg', '.jpeg', '.png', '.webp'))
            if generated:
                logger.info('get_poster: 懒生成海报成功 %s', generated)
                resp = send_from_directory(os.path.dirname(generated),
                                           os.path.basename(generated))
                resp.headers['Cache-Control'] = 'public, max-age=86400'
                return resp
    except Exception as e:
        logger.warning('get_poster: 懒生成海报失败 %s: %s', vid_id, e)

    return jsonify({'success': False, 'error': '海报未生成'}), 404


@guaxiao_bp.route('/api/guaxiao/video_info/<path:vid_id>', methods=['GET'])
@require_login
def get_detailed_video_info(vid_id):
    vid_id = unquote(vid_id)
    video_path = _find_video_path(vid_id)
    if not video_path or not os.path.isfile(video_path):
        return jsonify({'success': False, 'error': '视频不存在'})

    extractor = _get_video_info_extractor()
    info = extractor.get_video_info(video_path)

    if info:
        return jsonify({'success': True, 'info': info})

    return jsonify({'success': False, 'error': '获取视频信息失败'})


# 占位值：元数据里主演缺失时的填充，不参与同主演匹配
# （实测 861 条记录中有 317 条 actors='未知'，不过滤会让它们互相"同主演"）
_ACTOR_PLACEHOLDERS = {'', '未知', 'unknown', 'n/a', 'none', '-'}


def _split_actor_names(value):
    """把元数据里的 actors 字段规范化成演员名集合。

    切分规则复用 metadata._split_actors（全站唯一来源，实测已覆盖
    逗号/顿号两种实际出现的分隔符），此处只额外剔除占位值。
    """
    return {p for p in (str(x).strip() for x in _split_actors(value))
            if p and p.lower() not in _ACTOR_PLACEHOLDERS}


@guaxiao_bp.route('/api/guaxiao/same_actor', methods=['GET'])
@require_login
def get_same_actor_videos():
    """返回与指定视频有共同主演的其他视频，按「重合演员数 → 最近更新」排序。

    数据源为刮削库（load_all，含内存缓存），只读，不做任何磁盘写入。
    无主演信息时返回空列表，由前端回退到默认列表。
    """
    video_path = unquote(request.args.get('path', '') or '')
    if not video_path:
        return jsonify({'success': False, 'error': '缺少视频路径'}), 400
    try:
        limit = max(1, min(500, int(request.args.get('limit', '60'))))
    except (TypeError, ValueError):
        limit = 60

    videos = (_get_guaxiao_config() or {}).get('videos', {}) or {}
    current = videos.get(video_path)
    if not isinstance(current, dict):
        return jsonify({'success': True, 'actors': [], 'videos': [], 'total': 0})

    cur_actors = _split_actor_names(current.get('actors'))
    if not cur_actors:
        return jsonify({'success': True, 'actors': [], 'videos': [], 'total': 0})

    scored = []
    for path, rec in videos.items():
        if path == video_path or not isinstance(rec, dict):
            continue
        overlap = cur_actors & _split_actor_names(rec.get('actors'))
        if not overlap:
            continue
        # updated_at 缺失时退化为 0，保证排序键类型一致
        try:
            ts = float(rec.get('updated_at') or 0)
        except (TypeError, ValueError):
            ts = 0.0
        scored.append((len(overlap), ts, path, rec, overlap))

    scored.sort(key=lambda x: (-x[0], -x[1]))
    items = [{
        'path': path,
        'name': rec.get('name') or '',
        'title': rec.get('title') or '',
        'poster': rec.get('poster') or '',
        'actors': rec.get('actors') or '',
        'matched_actors': sorted(overlap),
    } for _, _, path, rec, overlap in scored[:limit]]

    return jsonify({
        'success': True,
        'actors': sorted(cur_actors),
        'videos': items,
        'total': len(scored),
    })
