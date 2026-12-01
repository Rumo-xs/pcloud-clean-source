"""图片库路由：相册浏览 + 图片管理 + EXIF + 按日期归档。

定义唯一的 gallery_bp Blueprint 实例（url_prefix 由注册时指定 '/api/gallery'）。
FR-8 合规：routes 层禁 subprocess/ffmpeg/sqlite3/open('w')（已下沉 services/scan_service.py）。
"""
import os
import io
import shutil
import hashlib
import tempfile
from datetime import datetime

from flask import Blueprint, request, session, jsonify, send_from_directory, current_app, Response
from PIL import Image
from PIL.TiffTags import TAGS

from src.core.file.file_manager import FileManager

from src.core.file.tree_search import search_tree, strip_base_prefix
from backend.api.media.services.scan_service import (
    IMAGE_EXTS,
    get_allowed_paths,
    encode_path,
    get_exif_data,
    dms_to_decimal,
    write_thumbnail_cache,
)

# 缩略图缓存目录（模块级常量，import 时创建）
_THUMB_CACHE_DIR = os.path.join(tempfile.gettempdir(), 'pcloud_thumbnails')
os.makedirs(_THUMB_CACHE_DIR, exist_ok=True)

# ===== 唯一 gallery_bp 实例（url_prefix 由 web_main.py 注册时指定）=====
gallery_bp = Blueprint('gallery', __name__)


def _check_manage_or_modify(username):
    """检查用户是否有 manage(文件管理) 或 modify(修改) 权限（依赖 current_app，留在 routes）。"""
    um = current_app.config['USER_MANAGER']
    if um.check_permission(username, 'manage'):
        return True
    if um.check_permission(username, 'modify'):
        return True
    return False


@gallery_bp.route('/albums')
def list_albums():
    """按目录分组的相册列表 —— 每个目录对应一个相册"""
    if 'username' not in session:
        return jsonify({'error': '未登录'}), 401
    um = current_app.config['USER_MANAGER']
    if not um.check_permission(session['username'], 'gallery'):
        return jsonify({'error': '无权限'}), 403
    user = um.get_user_info(session['username'])
    bases = get_allowed_paths(user)
    if not bases:
        return jsonify({'albums': []})

    albums_map = {}
    total_images = 0

    try:
        for base_idx, base in enumerate(bases):
            abs_base = os.path.abspath(base)
            if not os.path.isdir(abs_base):
                continue
            prefix = f'@{base_idx}/' if len(bases) > 1 else ''
            base_name = os.path.basename(abs_base.rstrip(os.sep)) or abs_base
            # 遍历统一委托 tree_search（扁平文件收集），再按父目录分组实现相册语义
            items = search_tree([(abs_base, prefix)], '', exts=IMAGE_EXTS, dirs=False,
                                timeout=60.0, max_results=10 ** 9)
            by_dir = {}
            for it in items:
                by_dir.setdefault(os.path.dirname(it['path']), []).append(it)
            for rel_dir, imgs in by_dir.items():
                imgs.sort(key=lambda x: x['name'].lower())
                if rel_dir == '':
                    album_name = f'📂 {base_name} · 根目录图片' if len(bases) > 1 else '根目录图片'
                    rel_dir_key = prefix.rstrip('/')
                else:
                    album_name = f'📂 {base_name}' if len(bases) > 1 else ''
                    album_name = album_name + ' · ' + rel_dir if album_name else rel_dir
                    rel_dir_key = prefix + rel_dir

                count = len(imgs)
                total_images += count
                first_f = imgs[0]['name']
                first_rel = prefix + (rel_dir + '/' + first_f if rel_dir else first_f)
                preview_url = '/api/gallery/image?path=' + encode_path(first_rel)
                albums_map[rel_dir_key or '__root__'] = {
                    'name': album_name,
                    'path': rel_dir_key,
                    'count': count,
                    'preview': preview_url
                }
    except Exception as e:
        return jsonify({'error': str(e)}), 500

    albums = sorted(albums_map.values(), key=lambda a: (0 if a['path'] == '' else 1, a['name'].lower()))

    if len(albums) > 1:
        virtual = {
            'name': '✨ 全部图片',
            'path': '__all__',
            'count': total_images,
            'preview': albums[0]['preview'] if albums else None
        }
        albums.insert(0, virtual)

    date_album = {
        'name': '📅 按日期',
        'path': '__date__',
        'count': 0,
        'preview': None
    }
    albums.insert(0, date_album)

    return jsonify({'albums': albums, 'total': total_images})


@gallery_bp.route('/list')
def list_images():
    """向后兼容：平铺式图片列表"""
    if 'username' not in session:
        return jsonify({'error': '未登录'}), 401
    um = current_app.config['USER_MANAGER']
    if not um.check_permission(session['username'], 'gallery'):
        return jsonify({'error': '无权限'}), 403
    user = um.get_user_info(session['username'])
    bases = get_allowed_paths(user)
    if not bases:
        return jsonify([])
    images = []
    prefix_flag = len(bases) > 1
    for base_idx, base in enumerate(bases):
        abs_base = os.path.abspath(base)
        if not os.path.isdir(abs_base):
            continue
        prefix = f'@{base_idx}/' if prefix_flag else ''
        items = search_tree([(abs_base, prefix)], '', exts=IMAGE_EXTS, dirs=False,
                            timeout=60.0, max_results=10 ** 9)
        for it in items:
            images.append({
                'name': it['name'],
                'path': it['path'],
                'url': '/api/gallery/image?path=' + encode_path(it['path'])
            })
    return jsonify(images)


@gallery_bp.route('/album_images')
def album_images():
    """分页获取某个相册内的图片列表，默认每页 50 张"""
    if 'username' not in session:
        return jsonify({'error': '未登录'}), 401
    um = current_app.config['USER_MANAGER']
    if not um.check_permission(session['username'], 'gallery'):
        return jsonify({'error': '无权限'}), 403
    user = um.get_user_info(session['username'])
    bases = get_allowed_paths(user)
    if not bases:
        return jsonify({'images': [], 'total': 0, 'page': 1, 'size': 50, 'pages': 0})

    album_path = request.args.get('path', '') or ''
    page = max(1, int(request.args.get('page', 1)))
    size = max(1, min(500, int(request.args.get('size', 50))))
    keyword = (request.args.get('keyword') or '').strip().lower()

    prefix_flag = len(bases) > 1
    all_images = []

    for base_idx, base in enumerate(bases):
        abs_base = os.path.abspath(base)
        if not os.path.isdir(abs_base):
            continue
        prefix = f'@{base_idx}/' if prefix_flag else ''

        if album_path == '__all__':
            walk_dir = abs_base
        elif prefix_flag and album_path.startswith(f'@{base_idx}/'):
            sub_rel = album_path[len(prefix):]
            walk_dir = os.path.normpath(os.path.join(abs_base, sub_rel.replace('/', os.sep))) if sub_rel else abs_base
        elif not prefix_flag and album_path == prefix:
            walk_dir = abs_base
        elif not prefix_flag:
            walk_dir = os.path.normpath(os.path.join(abs_base, album_path.replace('/', os.sep))) if album_path else abs_base
        else:
            continue
        if not os.path.isdir(walk_dir):
            continue

        items = search_tree([(walk_dir, '')], keyword, exts=IMAGE_EXTS, dirs=False,
                        timeout=30.0, max_results=10 ** 9)
        album_rel = os.path.relpath(walk_dir, abs_base).replace('\\', '/')
        album_rel = '' if album_rel in ('.', '') else album_rel
        for it in items:
            rel_path = prefix + (album_rel + '/' + it['path'] if album_rel else it['path'])
            all_images.append({
                'name': it['name'],
                'path': rel_path,
                'url': '/api/gallery/image?path=' + encode_path(rel_path)
            })

    all_images.sort(key=lambda i: (os.path.dirname(i['path']), i['name'].lower()))
    total = len(all_images)
    pages = (total + size - 1) // size if total else 0
    start = (page - 1) * size
    end = start + size
    page_images = all_images[start:end] if start < total else []

    return jsonify({
        'images': page_images,
        'total': total,
        'page': page,
        'size': size,
        'pages': pages
    })


@gallery_bp.route('/image')
def serve_image():
    if 'username' not in session:
        return '未登录', 401
    um = current_app.config['USER_MANAGER']
    user = um.get_user_info(session['username'])
    path = request.args.get('path')
    if not path:
        return '缺少路径', 400
    real_path = FileManager.resolve_path(user, path)
    if not real_path or not os.path.isfile(real_path):
        return 'Not found', 404
    directory = os.path.dirname(real_path)
    filename = os.path.basename(real_path)
    return send_from_directory(directory, filename)


@gallery_bp.route('/thumbnail')
def serve_thumbnail():
    """生成并返回图片缩略图，使用文件系统缓存避免重复生成"""
    if 'username' not in session:
        return '未登录', 401
    um = current_app.config['USER_MANAGER']
    user = um.get_user_info(session['username'])
    path = request.args.get('path')
    if not path:
        return '缺少路径', 400
    real_path = FileManager.resolve_path(user, path)
    if not real_path or not os.path.isfile(real_path):
        return 'Not found', 404

    thumb_size = min(600, max(64, int(request.args.get('size', 300))))

    try:
        mtime = int(os.path.getmtime(real_path))
    except Exception:
        mtime = 0
    cache_key = hashlib.md5(f'{real_path}:{mtime}:{thumb_size}'.encode()).hexdigest()
    cache_path = os.path.join(_THUMB_CACHE_DIR, cache_key + '.webp')

    if os.path.isfile(cache_path):
        with open(cache_path, 'rb') as f:
            data = f.read()
        return Response(data, mimetype='image/webp',
                        headers={'Cache-Control': 'public, max-age=86400'})

    try:
        img = Image.open(real_path)
        img.thumbnail((thumb_size, thumb_size), Image.LANCZOS)
        if img.mode in ('RGBA', 'P'):
            img = img.convert('RGB')
        buf = io.BytesIO()
        img.save(buf, format='WEBP', quality=80)
        data = buf.getvalue()
        write_thumbnail_cache(cache_path, data)
        return Response(data, mimetype='image/webp',
                        headers={'Cache-Control': 'public, max-age=86400'})
    except Exception:
        directory = os.path.dirname(real_path)
        filename = os.path.basename(real_path)
        return send_from_directory(directory, filename)


# ============ 相册管理 ============

@gallery_bp.route('/album/create', methods=['POST'])
def create_album():
    """创建新相册（在指定目录下创建文件夹）"""
    if 'username' not in session:
        return jsonify({'error': '未登录'}), 401
    um = current_app.config['USER_MANAGER']
    if not _check_manage_or_modify(session['username']):
        return jsonify({'error': '无权限'}), 403
    data = request.get_json(silent=True) or {}
    parent_dir = data.get('parent', '') or ''
    name = (data.get('name') or '').strip()
    if not name:
        return jsonify({'error': '相册名不能为空'}), 400
    user = um.get_user_info(session['username'])
    bases = get_allowed_paths(user)
    if not bases:
        return jsonify({'error': '无可用目录'}), 403
    try:
        if parent_dir:
            real_parent = FileManager.resolve_path(user, parent_dir)
        else:
            real_parent = os.path.abspath(bases[0])
        if not real_parent or not os.path.isdir(real_parent):
            return jsonify({'error': '父目录不存在'}), 404
        if not um.check_path_allowed(session['username'], real_parent):
            return jsonify({'error': '无权操作此目录'}), 403
        safe_name = os.path.basename(name).replace('/', '_').replace('\\', '_').strip()
        if not safe_name:
            return jsonify({'error': '无效的相册名'}), 400
        target = os.path.join(real_parent, safe_name)
        if os.path.exists(target):
            return jsonify({'error': '相册已存在'}), 409
        os.makedirs(target, exist_ok=True)
        return jsonify({'success': True, 'name': safe_name})
    except Exception as e:
        return jsonify({'error': str(e)}), 500


@gallery_bp.route('/album/delete', methods=['POST'])
def delete_album():
    """删除相册（删除目录，包括其中的图片）—— 谨慎操作"""
    if 'username' not in session:
        return jsonify({'error': '未登录'}), 401
    um = current_app.config['USER_MANAGER']
    if not _check_manage_or_modify(session['username']):
        return jsonify({'error': '无权限'}), 403
    data = request.get_json(silent=True) or {}
    album_path = data.get('path', '')
    if not album_path:
        return jsonify({'error': '缺少相册路径'}), 400
    if album_path == '__all__':
        return jsonify({'error': '不能删除虚拟相册'}), 400
    user = um.get_user_info(session['username'])
    try:
        real_path = FileManager.resolve_path(user, album_path)
        if not real_path or not os.path.isdir(real_path):
            return jsonify({'error': '相册不存在'}), 404
        if not um.check_path_allowed(session['username'], real_path):
            return jsonify({'error': '无权操作此目录'}), 403
        shutil.rmtree(real_path)
        return jsonify({'success': True})
    except Exception as e:
        return jsonify({'error': str(e)}), 500


@gallery_bp.route('/image/move', methods=['POST'])
def move_image():
    """将一张或多张图片移动到另一个相册（目录）"""
    if 'username' not in session:
        return jsonify({'error': '未登录'}), 401
    um = current_app.config['USER_MANAGER']
    if not _check_manage_or_modify(session['username']):
        return jsonify({'error': '无权限'}), 403
    data = request.get_json(silent=True) or {}
    image_paths = data.get('images') or []
    target_album = data.get('target', '')
    if not image_paths or not target_album:
        return jsonify({'error': '参数不完整'}), 400
    if not isinstance(image_paths, list):
        return jsonify({'error': 'images 必须是数组'}), 400
    user = um.get_user_info(session['username'])
    try:
        target_dir = FileManager.resolve_path(user, target_album)
        if not target_dir or not os.path.isdir(target_dir):
            return jsonify({'error': '目标相册不存在'}), 404
        if not um.check_path_allowed(session['username'], target_dir):
            return jsonify({'error': '无权操作此相册'}), 403

        moved = 0
        failed = 0
        for img_path in image_paths:
            try:
                real_source = FileManager.resolve_path(user, img_path)
                if not real_source or not os.path.isfile(real_source):
                    failed += 1
                    continue
                if not um.check_path_allowed(session['username'], real_source):
                    failed += 1
                    continue
                if os.path.dirname(real_source) == target_dir:
                    continue
                fname = os.path.basename(real_source)
                dest = os.path.join(target_dir, fname)
                if os.path.exists(dest):
                    base, ext = os.path.splitext(fname)
                    counter = 1
                    while os.path.exists(os.path.join(target_dir, f'{base}_{counter}{ext}')):
                        counter += 1
                    dest = os.path.join(target_dir, f'{base}_{counter}{ext}')
                shutil.move(real_source, dest)
                moved += 1
            except Exception:
                failed += 1
        return jsonify({'success': True, 'moved': moved, 'failed': failed})
    except Exception as e:
        return jsonify({'error': str(e)}), 500


@gallery_bp.route('/image/delete', methods=['POST'])
def delete_image():
    """删除图片文件"""
    if 'username' not in session:
        return jsonify({'error': '未登录'}), 401
    um = current_app.config['USER_MANAGER']
    if not _check_manage_or_modify(session['username']):
        return jsonify({'error': '无权限'}), 403
    data = request.get_json(silent=True) or {}
    image_paths = data.get('images') or []
    if not image_paths:
        return jsonify({'error': '没有选择图片'}), 400
    user = um.get_user_info(session['username'])
    deleted = 0
    failed = 0
    for img_path in image_paths:
        try:
            real_path = FileManager.resolve_path(user, img_path)
            if not real_path or not os.path.isfile(real_path):
                failed += 1
                continue
            if not um.check_path_allowed(session['username'], real_path):
                failed += 1
                continue
            os.remove(real_path)
            deleted += 1
        except Exception:
            failed += 1
    return jsonify({'success': True, 'deleted': deleted, 'failed': failed})


# ============ 图片上传 ============

try:
    from werkzeug.utils import secure_filename
except Exception:
    def secure_filename(f): return f


@gallery_bp.route('/image/upload', methods=['POST'])
def upload_image():
    """上传图片到指定相册"""
    if 'username' not in session:
        return jsonify({'error': '未登录'}), 401
    um = current_app.config['USER_MANAGER']
    if not um.check_permission(session['username'], 'upload'):
        return jsonify({'error': '无上传权限'}), 403
    user = um.get_user_info(session['username'])
    target_dir_path = request.form.get('target', '') or ''
    file = request.files.get('file')
    if not file:
        return jsonify({'error': '没有文件'}), 400
    try:
        if target_dir_path:
            real_target = FileManager.resolve_path(user, target_dir_path)
        else:
            bases = get_allowed_paths(user)
            if not bases:
                return jsonify({'error': '无可用目录'}), 403
            real_target = os.path.abspath(bases[0])
        if not real_target or not os.path.isdir(real_target):
            return jsonify({'error': '目标目录不存在'}), 404
        if not um.check_path_allowed(session['username'], real_target):
            return jsonify({'error': '无权操作此目录'}), 403

        fname = secure_filename(os.path.basename(file.filename))
        if not fname:
            fname = 'upload_' + str(int(__import__('time').time())) + '.jpg'
        ext = os.path.splitext(fname)[1].lower().lstrip('.')
        if ext not in IMAGE_EXTS:
            return jsonify({'error': '不支持的图片格式'}), 400
        dest = os.path.join(real_target, fname)
        if os.path.exists(dest):
            base, ext_ = os.path.splitext(fname)
            counter = 1
            while os.path.exists(os.path.join(real_target, f'{base}_{counter}{ext_}')):
                counter += 1
            dest = os.path.join(real_target, f'{base}_{counter}{ext_}')
        file.save(dest)
        return jsonify({'success': True, 'filename': os.path.basename(dest)})
    except Exception as e:
        return jsonify({'error': str(e)}), 500


# ============ 图片信息 + 按日期归档 ============

@gallery_bp.route('/image/info')
def image_info():
    if 'username' not in session:
        return jsonify({'error': '未登录'}), 401
    um = current_app.config['USER_MANAGER']
    if not um.check_permission(session['username'], 'gallery'):
        return jsonify({'error': '无权限'}), 403
    path = request.args.get('path')
    if not path:
        return jsonify({'error': '缺少路径'}), 400
    user = um.get_user_info(session['username'])
    try:
        real_path = FileManager.resolve_path(user, path)
        if not real_path or not os.path.isfile(real_path):
            return jsonify({'error': '文件不存在'}), 404

        stat = os.stat(real_path)
        file_size = stat.st_size

        img = Image.open(real_path)
        width, height = img.size
        fmt = img.format
        img.close()

        exif_raw = get_exif_data(real_path)
        exif_dict = {}
        gps_dict = {}

        if exif_raw:
            exif_dict = exif_raw.get('exif', {})
            if 'gps' in exif_raw:
                gps_raw = exif_raw['gps']
                lat_dms = gps_raw.get('GPSLatitude')
                lon_dms = gps_raw.get('GPSLongitude')
                lat_ref = gps_raw.get('GPSLatitudeRef', 'N')
                lon_ref = gps_raw.get('GPSLongitudeRef', 'E')
                lat = dms_to_decimal(lat_dms, lat_ref) if lat_dms else None
                lon = dms_to_decimal(lon_dms, lon_ref) if lon_dms else None
                if lat is not None and lon is not None:
                    gps_dict = {
                        'lat': lat,
                        'lng': lon,
                        'lat_ref': lat_ref,
                        'lng_ref': lon_ref
                    }

        info = {
            'name': os.path.basename(real_path),
            'size': file_size,
            'width': width,
            'height': height,
            'format': fmt,
            'exif': exif_dict,
            'gps': gps_dict
        }
        return jsonify({'success': True, 'info': info})
    except Exception as e:
        return jsonify({'error': str(e)}), 500


@gallery_bp.route('/archive/by_date')
def archive_by_date():
    if 'username' not in session:
        return jsonify({'error': '未登录'}), 401
    um = current_app.config['USER_MANAGER']
    if not um.check_permission(session['username'], 'gallery'):
        return jsonify({'error': '无权限'}), 403
    user = um.get_user_info(session['username'])
    bases = get_allowed_paths(user)
    if not bases:
        return jsonify({'groups': []})

    dir_param = request.args.get('dir', '')
    target_bases = bases
    if dir_param:
        resolved = FileManager.resolve_path(user, dir_param)
        if resolved and os.path.isdir(resolved):
            target_bases = [resolved]

    date_groups = {}

    try:
        for base in target_bases:
            abs_base = os.path.abspath(base)
            if not os.path.isdir(abs_base):
                continue
            prefix = ''
            if len(bases) > 1:
                for base_idx, b in enumerate(bases):
                    if os.path.abspath(b) == abs_base:
                        prefix = f'@{base_idx}/'
                        break
            # 遍历统一委托 tree_search（EXIF 日期归类逻辑保留）
            items = search_tree([(abs_base, prefix)], '', exts=IMAGE_EXTS, dirs=False,
                                timeout=60.0, max_results=10 ** 9)
            for it in items:
                f = it['name']
                inner = strip_base_prefix(it['path'])
                file_path = os.path.join(abs_base, inner.replace('/', os.sep))
                date_str = None
                try:
                    img = Image.open(file_path)
                    exif_data = img._getexif()
                    if exif_data:
                        for tag_id, value in exif_data.items():
                            tag_name = TAGS.get(tag_id, tag_id)
                            if tag_name == 'DateTimeOriginal':
                                date_str = value
                                break
                    img.close()
                except Exception:
                    pass
                if not date_str:
                    try:
                        date_str = datetime.fromtimestamp(it.get('modified', 0)).strftime('%Y:%m:%d %H:%M:%S')
                    except Exception:
                        date_str = '0000:00:00 00:00:00'

                try:
                    date_key = datetime.strptime(date_str.split('.')[0], '%Y:%m:%d %H:%M:%S').strftime('%Y-%m-%d')
                except Exception:
                    date_key = '未知日期'

                rel_path = it['path']

                if date_key not in date_groups:
                    date_groups[date_key] = []
                date_groups[date_key].append({
                    'name': f,
                    'path': rel_path,
                    'url': '/api/gallery/image?path=' + encode_path(rel_path)
                })

        groups = [{'date': k, 'images': v} for k, v in sorted(date_groups.items(), key=lambda x: x[0], reverse=True)]
        return jsonify({'success': True, 'groups': groups})
    except Exception as e:
        return jsonify({'error': str(e)}), 500


__all__ = ['gallery_bp']
