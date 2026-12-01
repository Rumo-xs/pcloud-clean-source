"""视频系列/合集 CRUD + 海报 + 目录扫描路由。

含系列相关辅助函数（路径/文件 I/O/海报生成/目录扫描）。
"""
from src.base.paths import JOIN_USER_DATA_DIR
import os
import re
import json
import time
import uuid
import shutil
import traceback
from urllib.parse import unquote

from PIL import Image, ImageDraw
from flask import request, session, jsonify, send_file, current_app

from src.control.security.decorators import require_login, require_permission
from src.core.file.file_manager import FileManager
from src.core.file.tree_search import search_tree

from backend.api.video.routes.playback import video_bp
from backend.api.video.services.scanner import _find_actual_file, _get_user_allowed_paths
from backend.api.video.services.thumbnail import get_or_create_thumbnail
from backend.core.core.media.metadata import _split_actors
from backend.api.video.services.storage import save_series_meta


VIDEO_EXTS = tuple(ext.lower() for ext in ['.mp4', '.mkv', '.avi', '.mov', '.flv', '.wmv', '.webm', '.m4v', '.ts', '.mpeg', '.mpg', '.3gp', '.f4v', '.m2ts', '.mts'])


def _get_series_base_dir(username=None):
    """获取用户系列数据根目录: join/user_data/{username}/series_data"""
    if username is None:
        username = session.get('username', 'user')
    return os.path.join(JOIN_USER_DATA_DIR, username, 'series_data')


def _get_series_dir(series_id, username=None):
    """获取某个系列的文件夹路径"""
    return os.path.join(_get_series_base_dir(username), series_id)


def _get_series_file(series_id, username=None):
    """获取系列元数据文件路径"""
    return os.path.join(_get_series_dir(series_id, username), 'series.json')


def _get_series_poster_file(series_id, username=None):
    """获取系列海报文件路径"""
    return os.path.join(_get_series_dir(series_id, username), 'poster.jpg')


def _load_series(series_id, username=None):
    """加载系列元数据"""
    path = _get_series_file(series_id, username)
    if os.path.exists(path):
        try:
            with open(path, 'r', encoding='utf-8') as f:
                return json.load(f)
        except Exception:
            pass
    return None


def _save_series(series, username=None):
    """保存系列元数据"""
    try:
        series_dir = _get_series_dir(series['id'], username)
        return save_series_meta(series_dir, series)
    except Exception:
        return False


def _list_series_ids(username=None):
    """列出所有系列ID（文件夹名）"""
    series_dir = _get_series_base_dir(username)
    if not os.path.isdir(series_dir):
        return []
    try:
        return [d for d in os.listdir(series_dir) if os.path.isdir(os.path.join(series_dir, d))]
    except Exception:
        return []


def _build_video_info(video_item, username):
    """构建视频信息，包含缩略图URL"""
    result = {
        'path': video_item['path'],
        'title': video_item.get('title', ''),
        'order': video_item.get('order', 0),
        'added_at': video_item.get('added_at', 0),
    }
    if not result['title']:
        result['title'] = os.path.splitext(os.path.basename(video_item['path']))[0]
    try:
        um = current_app.config.get('USER_MANAGER')
        if um:
            user = um.get_user_info(username)
            real_path = _find_actual_file(user, video_item['path'])
            if real_path and os.path.isfile(real_path):
                result['thumbnail'] = get_or_create_thumbnail(real_path, username)
            else:
                result['thumbnail'] = '/static/default_video.jpg'
    except Exception:
        result['thumbnail'] = '/static/default_video.jpg'
    return result


def _get_first_video_thumbnail(series, username):
    """获取系列中第一个有效视频的缩略图URL"""
    videos = sorted(series.get('videos', []), key=lambda v: v.get('order', 0))
    um = current_app.config.get('USER_MANAGER')
    user = um.get_user_info(username) if um else None
    for v in videos:
        try:
            real_path = _find_actual_file(user, v['path']) if user else None
            if real_path and os.path.isfile(real_path):
                return get_or_create_thumbnail(real_path, username)
        except Exception:
            continue
    return '/static/default_video.jpg'


def _get_video_real_thumbnail_path(video_path, username):
    """获取视频缩略图的本地文件路径（用于合成海报）"""
    um = current_app.config.get('USER_MANAGER')
    user = um.get_user_info(username) if um else None
    real_path = _find_actual_file(user, video_path) if user else None
    if not real_path or not os.path.isfile(real_path):
        return None
    thumb = get_or_create_thumbnail(real_path, username)
    if not thumb or thumb == '/static/default_video.jpg':
        return None
    # 将URL转换为本地路径
    try:
        if thumb.startswith('/api/video/metadata_poster/'):
            parts = thumb.split('/')
            if len(parts) >= 6:
                u_name = parts[4]
                s_name = unquote(parts[5])
                f_name = unquote(parts[6]) if len(parts) > 6 else f'{s_name}_poster.jpg'
                return os.path.join(JOIN_USER_DATA_DIR, u_name, 'video_Metadata', s_name, f_name)
        elif thumb.startswith('/api/video/thumbnail/'):
            f_name = unquote(thumb.split('/')[-1])
            return os.path.join('huanchun', 'thumbnails', f_name)
    except Exception:
        pass
    return None


def _generate_fan_poster(series_id, username):
    """生成扇子状海报：取前三张视频缩略图呈扇形排列"""
    series = _load_series(series_id, username)
    if not series:
        return False
    videos = sorted(series.get('videos', []), key=lambda v: v.get('order', 0))
    thumb_paths = []
    for v in videos[:3]:
        tp = _get_video_real_thumbnail_path(v['path'], username)
        if tp and os.path.isfile(tp):
            thumb_paths.append(tp)
        if len(thumb_paths) >= 3:
            break

    poster_path = _get_series_poster_file(series_id, username)
    os.makedirs(os.path.dirname(poster_path), exist_ok=True)

    try:
        canvas_w, canvas_h = 640, 360
        canvas = Image.new('RGB', (canvas_w, canvas_h), (22, 27, 40))

        # 打开并统一缩略图尺寸
        images = []
        for tp in thumb_paths:
            try:
                im = Image.open(tp).convert('RGB')
                im = im.resize((260, 146), Image.Resampling.LANCZOS)
                images.append(im)
            except Exception:
                continue

        if not images:
            # 无有效缩略图时创建文字海报
            draw = ImageDraw.Draw(canvas)
            name = series.get('name', '')
            draw.text((320, 180), name[:30], fill=(255, 255, 255), anchor='mm')
            canvas.save(poster_path, 'JPEG', quality=90)
            return True

        # 扇子状排列参数
        def place_card(im, cx, cy, angle):
            """以(cx,cy)为中心放置一张带旋转的卡片"""
            card = im.rotate(angle, expand=True, fillcolor=(22, 27, 40))
            x = cx - card.width // 2
            y = cy - card.height // 2
            if card.mode == 'RGBA':
                canvas.paste(card, (x, y), card)
            else:
                canvas.paste(card, (x, y))
            return card

        if len(images) == 1:
            # 单张：居中并轻微倾斜，模拟扇形中的一页
            place_card(images[0], 320, 180, -4)
        elif len(images) == 2:
            # 两张：左右扇形展开
            place_card(images[0], 230, 180, -10)
            place_card(images[1], 410, 180, 10)
        else:
            # 三张：标准扇子排列
            place_card(images[0], 200, 190, -14)
            place_card(images[1], 320, 170, 0)
            place_card(images[2], 440, 190, 14)

        canvas.save(poster_path, 'JPEG', quality=90)
        return True
    except Exception:
        traceback.print_exc()
        return False


def _scan_directory_videos(abs_dir, dir_path='', keyword=None, recursive=False, search_type='name', guaxiao_data=None):
    """扫描目录下的视频文件，返回视频列表（用于创建系列时选择）

    支持递归扫描子目录，以及按文件名/主演/标签进行搜索。
    遍历统一委托 tree_search.search_tree（recursive 控制是否下钻子目录）。
    """
    videos = []
    if not os.path.isdir(abs_dir):
        return videos
    keyword = (keyword or '').strip().lower()
    dir_path = (dir_path or '').strip().replace('\\', '/').rstrip('/')
    try:
        # search_type=name 时关键词交给引擎做文件名剪枝；actor/tag 搜索后置处理
        engine_kw = keyword if search_type not in ('actor', 'tag') else ''
        items = search_tree([(abs_dir, '')], engine_kw, exts=VIDEO_EXTS, dirs=False,
                            timeout=60.0, max_results=10 ** 9, recursive=recursive)
        for it in items:
            rel_path = (dir_path + '/' + it['path']) if dir_path else it['path']
            videos.append({
                'name': it['name'],
                'path': rel_path,
                'size': it.get('size', 0),
                'modified': it.get('modified', 0)
            })
        # 按文件名排序
        videos.sort(key=lambda v: v['name'].lower())
    except Exception:
        pass

    # 按关键字过滤
    if keyword:
        if search_type in ('actor', 'tag'):
            filtered = []
            for v in videos:
                gmeta = (guaxiao_data or {}).get(v['path'], {}) if guaxiao_data else {}
                actors = _split_actors(gmeta.get('actors', ''))
                tags = gmeta.get('tags', []) or []
                if search_type == 'actor':
                    actors_str = ' '.join(actors).lower()
                    if keyword in actors_str:
                        v['actors'] = actors
                        v['tags'] = tags
                        filtered.append(v)
                elif search_type == 'tag':
                    if any(keyword in str(t).lower() for t in tags):
                        v['actors'] = actors
                        v['tags'] = tags
                        filtered.append(v)
            videos = filtered
        else:
            videos = [v for v in videos if keyword in v['name'].lower()]

    # 补充元数据字段供前端展示
    if search_type not in ('actor', 'tag'):
        for v in videos:
            gmeta = (guaxiao_data or {}).get(v['path'], {}) if guaxiao_data else {}
            v['actors'] = _split_actors(gmeta.get('actors', ''))
            v['tags'] = gmeta.get('tags', []) or []

    return videos


def _resolve_directory_path(dir_path, username):
    """解析前端传入的目录路径，返回 (prefix, abs_path)"""
    um = current_app.config.get('USER_MANAGER')
    user = um.get_user_info(username) if um else None
    allowed = _get_user_allowed_paths(user) if user else []
    if not allowed:
        return None, None

    dir_path = (dir_path or '').strip()
    if not dir_path:
        # 默认返回第一个允许目录
        return ('', allowed[0])

    # 先尝试作为相对路径解析
    try:
        real_path = FileManager.resolve_path(user, dir_path)
        if real_path and os.path.isdir(real_path):
            return ('', real_path)
    except Exception:
        pass

    # 处理 @i/前缀
    if dir_path.startswith('@'):
        try:
            idx = int(dir_path.split('/', 1)[0][1:])
            if 0 <= idx < len(allowed):
                base = allowed[idx]
                rest = dir_path.split('/', 1)[1] if '/' in dir_path else ''
                target = os.path.join(base, rest)
                if os.path.isdir(target):
                    prefix = f'@{idx}/'
                    return (prefix, target)
        except Exception:
            pass

    return None, None


@video_bp.route('/series', methods=['POST'])
@require_login
@require_permission('video')
def create_series():
    """创建系列：接收名称、描述、视频路径数组"""
    data = request.get_json(silent=True) or {}
    username = session.get('username', 'user')
    name = (data.get('name') or '').strip()
    video_paths = data.get('video_paths', [])

    if not name:
        return jsonify({'error': '系列名称不能为空'}), 400
    if not isinstance(video_paths, list) or not video_paths:
        return jsonify({'error': '至少选择一个视频'}), 400

    series_id = str(uuid.uuid4())[:8]
    now = int(time.time())

    # 构建 videos 数组
    videos = []
    um = current_app.config.get('USER_MANAGER')
    user = um.get_user_info(username) if um else None

    for i, vp in enumerate(video_paths):
        vp = (vp or '').strip()
        if not vp:
            continue
        title = os.path.splitext(os.path.basename(vp))[0]
        videos.append({
            'path': vp,
            'title': title[:200],
            'order': i,
            'added_at': now
        })
        # 预生成缩略图
        try:
            real_path = _find_actual_file(user, vp) if user else None
            if real_path and os.path.isfile(real_path):
                get_or_create_thumbnail(real_path, username)
        except Exception:
            pass

    if not videos:
        return jsonify({'error': '没有有效的视频路径'}), 400

    new_series = {
        'id': series_id,
        'name': name[:100],
        'description': (data.get('description') or '').strip()[:500],
        'videos': videos,
        'created_at': now,
        'updated_at': now
    }

    if _save_series(new_series, username):
        # 异步生成海报
        try:
            _generate_fan_poster(series_id, username)
        except Exception:
            pass
        return jsonify({'success': True, 'id': series_id})
    return jsonify({'error': '保存失败'}), 500


@video_bp.route('/series', methods=['GET'])
@require_login
@require_permission('video')
def get_all_series():
    """获取系列列表，支持分页和搜索"""
    username = session.get('username', 'user')
    page = max(1, int(request.args.get('page', '1')))
    per_page = max(1, min(500, int(request.args.get('per_page', '20'))))
    keyword = request.args.get('keyword', '').strip().lower()

    series_ids = _list_series_ids(username)
    all_series = []

    for sid in series_ids:
        series = _load_series(sid, username)
        if not series:
            continue
        videos = sorted(series.get('videos', []), key=lambda v: v.get('order', 0))
        video_count = len(videos)
        if keyword and keyword not in series.get('name', '').lower() and keyword not in series.get('description', '').lower():
            continue
        all_series.append({
            'id': series['id'],
            'name': series.get('name', ''),
            'description': series.get('description', ''),
            'video_count': video_count,
            'created_at': series.get('created_at', 0),
            'updated_at': series.get('updated_at', 0)
        })

    all_series.sort(key=lambda x: x.get('updated_at', x.get('created_at', 0)), reverse=True)

    total = len(all_series)
    total_pages = (total + per_page - 1) // per_page if total > 0 else 1
    start = (page - 1) * per_page
    end = start + per_page
    page_items = all_series[start:end]

    # 补充 poster_url
    for item in page_items:
        poster_path = _get_series_poster_file(item['id'], username)
        if os.path.isfile(poster_path):
            item['poster_url'] = f'/api/video/series_poster/{item["id"]}?t={int(os.path.getmtime(poster_path))}'
        else:
            series = _load_series(item['id'], username)
            item['poster_url'] = _get_first_video_thumbnail(series, username) if series else '/static/default_video.jpg'

    return jsonify({
        'success': True,
        'series': page_items,
        'total': total,
        'page': page,
        'per_page': per_page,
        'total_pages': total_pages
    })


@video_bp.route('/series/<series_id>', methods=['GET'])
@require_login
@require_permission('video')
def get_series_detail(series_id):
    """获取系列详情及视频列表"""
    username = session.get('username', 'user')
    series = _load_series(series_id, username)

    if not series:
        return jsonify({'error': '系列不存在'}), 404

    videos = sorted(series.get('videos', []), key=lambda v: v.get('order', 0))
    video_info_list = [_build_video_info(v, username) for v in videos]

    poster_path = _get_series_poster_file(series_id, username)
    if os.path.isfile(poster_path):
        poster_url = f'/api/video/series_poster/{series_id}?t={int(os.path.getmtime(poster_path))}'
    else:
        poster_url = _get_first_video_thumbnail(series, username)

    return jsonify({
        'success': True,
        'series': {
            'id': series['id'],
            'name': series.get('name', ''),
            'description': series.get('description', ''),
            'poster_url': poster_url,
            'videos': video_info_list,
            'created_at': series.get('created_at', 0),
            'updated_at': series.get('updated_at', 0)
        }
    })


@video_bp.route('/series/<series_id>', methods=['PUT'])
@require_login
@require_permission('video')
def update_series(series_id):
    """更新系列元数据"""
    data = request.get_json(silent=True) or {}
    username = session.get('username', 'user')
    series = _load_series(series_id, username)

    if not series:
        return jsonify({'error': '系列不存在'}), 404

    if 'name' in data:
        name = (data['name'] or '').strip()
        if not name:
            return jsonify({'error': '系列名称不能为空'}), 400
        series['name'] = name[:100]
    if 'description' in data:
        series['description'] = (data['description'] or '').strip()[:500]
    series['updated_at'] = int(time.time())

    if _save_series(series, username):
        return jsonify({'success': True})
    return jsonify({'error': '保存失败'}), 500


@video_bp.route('/series/<series_id>', methods=['DELETE'])
@require_login
@require_permission('video')
def delete_series(series_id):
    """删除系列及其文件夹"""
    username = session.get('username', 'user')
    series = _load_series(series_id, username)

    if not series:
        return jsonify({'error': '系列不存在'}), 404

    try:
        series_dir = _get_series_dir(series_id, username)
        if os.path.isdir(series_dir):
            shutil.rmtree(series_dir)
        else:
            # 兼容旧数据
            f = _get_series_file(series_id, username)
            if os.path.isfile(f):
                os.remove(f)
        return jsonify({'success': True})
    except Exception:
        return jsonify({'error': '删除失败'}), 500


@video_bp.route('/series/<series_id>/add', methods=['POST'])
@require_login
@require_permission('video')
def add_video_to_series(series_id):
    """向系列中添加单个视频"""
    data = request.get_json(silent=True) or {}
    video_path = data.get('path')
    order = data.get('order')
    username = session.get('username', 'user')

    if not video_path:
        return jsonify({'error': '缺少视频路径'}), 400

    video_path = unquote(video_path)
    series = _load_series(series_id, username)

    if not series:
        return jsonify({'error': '系列不存在'}), 404

    videos = series.get('videos', [])
    for v in videos:
        if v.get('path') == video_path:
            return jsonify({'success': True, 'message': '视频已在系列中'})

    title = os.path.splitext(os.path.basename(video_path))[0]
    try:
        um = current_app.config.get('USER_MANAGER')
        if um:
            user = um.get_user_info(username)
            real_path = _find_actual_file(user, video_path)
            if real_path and os.path.isfile(real_path):
                get_or_create_thumbnail(real_path, username)
    except Exception:
        pass

    if order is None:
        max_order = max(v.get('order', 0) for v in videos) if videos else 0
        order = max_order + 1

    new_video = {
        'path': video_path,
        'title': title[:200],
        'order': order,
        'added_at': int(time.time())
    }
    videos.append(new_video)
    series['videos'] = videos
    series['updated_at'] = int(time.time())

    if _save_series(series, username):
        # 重新生成海报
        try:
            _generate_fan_poster(series_id, username)
        except Exception:
            pass
        return jsonify({'success': True})
    return jsonify({'error': '保存失败'}), 500


@video_bp.route('/series/<series_id>/remove', methods=['DELETE'])
@require_login
@require_permission('video')
def remove_video_from_series(series_id):
    """从系列中移除视频"""
    data = request.get_json(silent=True) or {}
    video_path = data.get('path')
    username = session.get('username', 'user')

    if not video_path:
        return jsonify({'error': '缺少视频路径'}), 400

    video_path = unquote(video_path)
    series = _load_series(series_id, username)

    if not series:
        return jsonify({'error': '系列不存在'}), 404

    videos = series.get('videos', [])
    original_len = len(videos)
    videos[:] = [v for v in videos if v.get('path') != video_path]

    if len(videos) == original_len:
        return jsonify({'error': '视频不在系列中'}), 404

    for i, v in enumerate(videos):
        v['order'] = i

    series['videos'] = videos
    series['updated_at'] = int(time.time())

    if _save_series(series, username):
        # 重新生成海报
        try:
            _generate_fan_poster(series_id, username)
        except Exception:
            pass
        return jsonify({'success': True})
    return jsonify({'error': '保存失败'}), 500


@video_bp.route('/series/<series_id>/reorder', methods=['POST'])
@require_login
@require_permission('video')
def reorder_series_videos(series_id):
    """重新排序系列视频"""
    data = request.get_json(silent=True) or {}
    indices = data.get('indices')
    username = session.get('username', 'user')

    if not isinstance(indices, list):
        return jsonify({'error': 'indices必须为数组'}), 400

    series = _load_series(series_id, username)

    if not series:
        return jsonify({'error': '系列不存在'}), 404

    videos = series.get('videos', [])

    try:
        valid_indices = [i for i in indices if 0 <= i < len(videos)]
        if len(valid_indices) != len(videos):
            return jsonify({'error': '索引数组无效'}), 400
        new_videos = [videos[i] for i in valid_indices]
    except (IndexError, TypeError):
        return jsonify({'error': '索引数组无效'}), 400

    for i, v in enumerate(new_videos):
        v['order'] = i

    series['videos'] = new_videos
    series['updated_at'] = int(time.time())

    if _save_series(series, username):
        # 重新生成海报
        try:
            _generate_fan_poster(series_id, username)
        except Exception:
            pass
        return jsonify({'success': True})
    return jsonify({'error': '保存失败'}), 500


@video_bp.route('/series_poster/<series_id>', methods=['GET'])
@require_login
@require_permission('video')
def get_series_poster(series_id):
    """获取系列海报图片"""
    username = session.get('username', 'user')
    poster_path = _get_series_poster_file(series_id, username)
    if not os.path.isfile(poster_path):
        return jsonify({'error': '海报不存在'}), 404
    return send_file(poster_path, mimetype='image/jpeg')


@video_bp.route('/directory_videos', methods=['GET'])
@require_login
@require_permission('video')
def get_directory_videos():
    """获取指定目录下的视频文件（用于创建系列时选择）"""
    username = session.get('username', 'user')
    dir_path = request.args.get('dir', '')
    keyword = request.args.get('keyword', '')
    recursive = request.args.get('recursive', 'false').lower() in ('1', 'true', 'yes')
    search_type = request.args.get('search_type', 'name').lower()
    if search_type not in ('name', 'actor', 'tag'):
        search_type = 'name'

    prefix, abs_path = _resolve_directory_path(dir_path, username)
    if abs_path is None:
        return jsonify({'success': False, 'error': '目录不存在或无权限'}), 403

    # 加载该用户刮削元数据供主演/标签搜索使用（SQLite 唯一事实源，按用户隔离）
    guaxiao_data = {}
    try:
        from backend.core.core.guaxiao import store as _gstore
        guaxiao_data = _gstore.load_all(username).get('videos', {})
    except Exception:
        pass

    videos = _scan_directory_videos(abs_path, dir_path, keyword, recursive, search_type, guaxiao_data)

    # 补充缩略图URL
    um = current_app.config.get('USER_MANAGER')
    user = um.get_user_info(username) if um else None
    for v in videos:
        try:
            real_path = _find_actual_file(user, v['path']) if user else None
            if real_path and os.path.isfile(real_path):
                v['thumbnail'] = get_or_create_thumbnail(real_path, username)
            else:
                v['thumbnail'] = '/static/default_video.jpg'
        except Exception:
            v['thumbnail'] = '/static/default_video.jpg'

    return jsonify({
        'success': True,
        'videos': videos,
        'dir': dir_path,
        'abs_dir': abs_path,
        'prefix': prefix,
        'recursive': recursive,
        'search_type': search_type
    })


@video_bp.route('/series_by_video', methods=['GET'])
@require_login
@require_permission('video')
def get_series_by_video():
    """返回包含指定视频的所有系列（每个系列附完整视频列表）。

    供播放页「本系列」播放列表数据源使用；无匹配系列时返回空数组。
    只做轻量字段（path/title），不生成缩略图，避免播放页额外开销。
    """
    username = session.get('username', 'user')
    target = request.args.get('path', '')
    if not target:
        return jsonify({'success': False, 'error': '缺少视频路径'}), 400

    matched = []
    for sid in _list_series_ids(username):
        series = _load_series(sid, username)
        if not series:
            continue
        ordered = sorted(series.get('videos', []), key=lambda v: v.get('order', 0))
        if not any(v.get('path') == target for v in ordered):
            continue
        items = []
        for v in ordered:
            path = v.get('path') or ''
            if not path:
                continue
            title = v.get('title') or os.path.splitext(os.path.basename(path))[0]
            items.append({'path': path, 'title': title, 'name': os.path.basename(path)})
        matched.append({
            'id': series.get('id') or sid,
            'name': series.get('name', '') or sid,
            'videos': items,
        })

    return jsonify({'success': True, 'series': matched})
