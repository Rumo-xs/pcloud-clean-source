"""媒体扫描服务：图片/漫画/音乐 共享工具（路径解析、归档读取、缩略图、元数据读写）。

FR-8 合规：services 层 0 Flask 导入，不使用 current_app/request/session。
所有 user_info / 路径通过参数传入；文件写入仅限缓存和元数据 JSON。
"""
from src.base.paths import JOIN_DIR, JOIN_USER_DATA_DIR
import os
import re
import io
import json
import uuid
import time
import hashlib
import zipfile
import tarfile
import urllib.parse
import logging
import threading
from collections import OrderedDict

logger = logging.getLogger(__name__)

from PIL import Image
from PIL.ExifTags import TAGS, GPSTAGS

from src.core.file.file_manager import FileManager

try:
    import rarfile
    HAS_RARFILE = True
except ImportError:
    HAS_RARFILE = False
try:
    import py7zr
    HAS_7Z = True
except ImportError:
    HAS_7Z = False

# ===== 共享常量 =====
IMAGE_EXTS = ('jpg', 'jpeg', 'png', 'gif', 'bmp', 'webp', 'tif', 'tiff')
COMIC_EXTENSIONS = ('.cbz', '.cbr', '.cbt', '.cb7', '.zip', '.rar', '.tar', '.7z')
COMIC_IMAGE_EXTENSIONS = ('.jpg', '.jpeg', '.png', '.gif', '.bmp', '.webp')
AUDIO_MIME = {
    '.mp3': 'audio/mpeg',
    '.flac': 'audio/flac',
    '.wav': 'audio/wav',
    '.ogg': 'audio/ogg',
    '.m4a': 'audio/mp4',
    '.aac': 'audio/aac',
    '.wma': 'audio/x-ms-wma',
    '.opus': 'audio/ogg',
    '.ape': 'audio/ape',
    '.aiff': 'audio/aiff',
}

DEFAULT_COMIC_CATEGORIES = ['未读', '在读', '已读']


# ===== 共享：用户路径解析 =====

def get_allowed_paths(user_info):
    """返回用户所有允许目录（gallery/comic/music 共用）。"""
    return FileManager._get_allowed_paths(user_info)


def resolve_prefixed_path(user_info, rel_path):
    """解析带 @<idx>/ 前缀的相对路径为绝对路径（comic/music 共用）。"""
    allowed = get_allowed_paths(user_info)
    if not allowed:
        return None
    if rel_path.startswith('@'):
        parts = rel_path.split('/', 1)
        try:
            idx = int(parts[0][1:])
            if 0 <= idx < len(allowed):
                return os.path.join(allowed[idx], parts[1] if len(parts) > 1 else '')
        except ValueError:
            pass
    else:
        return os.path.join(allowed[0], rel_path)
    return None


def resolve_music_dir(user_info, dir_param):
    """将前端传来的 dir 参数解析为 (base_path, real_subdir, prefix)。"""
    allowed = get_allowed_paths(user_info)
    if not allowed:
        return None, '', ''

    selected_base = allowed[0]
    real_subdir = dir_param or ''
    prefix = ''

    if dir_param and dir_param.startswith('@'):
        parts = dir_param.split('/', 1)
        try:
            idx = int(parts[0][1:])
            if 0 <= idx < len(allowed):
                selected_base = allowed[idx]
                prefix = f'@{idx}/' if len(allowed) > 1 else ''
            real_subdir = parts[1] if len(parts) > 1 else ''
        except ValueError:
            real_subdir = dir_param

    return selected_base, real_subdir, prefix


# ===== Gallery：EXIF + 缩略图缓存 =====

def encode_path(p):
    """URL encode 路径（手动编码，兼容旧调用）。"""
    try:
        return urllib.parse.quote(p.encode('utf-8'))
    except Exception:
        return p


def get_exif_data(image_path):
    """读取图片 EXIF 信息，返回 {'exif': {...}, 'gps': {...}} 或 None。"""
    try:
        img = Image.open(image_path)
        info = img._getexif()
        if not info:
            return None
        exif_data = {}
        gps_data = {}
        for tag_id, value in info.items():
            tag_name = TAGS.get(tag_id, tag_id)
            if tag_name == 'GPSInfo':
                for gps_id in value:
                    gps_tag = GPSTAGS.get(gps_id, gps_id)
                    gps_data[gps_tag] = value[gps_id]
            else:
                if isinstance(value, bytes):
                    try:
                        value = value.decode('utf-8', errors='ignore').strip()
                    except Exception:
                        value = str(value)
                if isinstance(value, tuple):
                    value = list(value)
                exif_data[tag_name] = value

        result = {'exif': exif_data}
        if gps_data:
            result['gps'] = gps_data
        return result
    except Exception:
        return None


def dms_to_decimal(dms, ref=None):
    """将 DMS (度分秒) 转换为十进制小数。"""
    try:
        degrees = float(dms[0])
        minutes = float(dms[1])
        seconds = float(dms[2])
        decimal = degrees + minutes / 60.0 + seconds / 3600.0
        if ref and ref in ('S', 'W'):
            decimal = -decimal
        return decimal
    except Exception:
        return None


def write_thumbnail_cache(cache_path, data):
    """将缩略图数据写入缓存文件（best-effort，失败静默）。"""
    try:
        with open(cache_path, 'wb') as f:
            f.write(data)
    except Exception:
        pass


# ===== Comic：归档读取 + 缩略图 =====

# ===== 漫画页列表：归档 + 目录统一（含缓存） =====
# extract_image_data 每读一页都会要一次页列表；目录型若每次 os.walk 整棵树会慢到不可用，
# 故缓存，OrderedDict 实现 LRU，上限 48 部漫画。
# 失效策略分两类：
#   · 归档：键含 (mtime,size)，文件一改必失效（完备，重建也便宜）→ 无 TTL
#   · 目录：键只能取顶层目录自身 mtime，**「往已有章节文件夹里补图」不改顶层 mtime**
#           ⇒ 追加 TTL 自愈，避免用户补图后页数一直不变；TTL 内复用，避免每页都走一遍 os.walk
_FILES_CACHE = OrderedDict()          # key -> files
_FILES_CACHE_TS = {}                  # key -> 写入时间
_FILES_CACHE_LOCK = threading.Lock()
_FILES_CACHE_MAX = 48
_FILES_CACHE_TTL_DIR = 20.0           # 仅目录型生效（秒）


def _cache_key(path):
    """返回 (key, ttl_seconds)。ttl 非 None 表示该键会随时间自愈。
    路径不可 stat 时返回 (None, None)。"""
    try:
        if os.path.isdir(path):
            return (path, os.path.getmtime(path), None), _FILES_CACHE_TTL_DIR
        st = os.stat(path)
        return (path, st.st_mtime, st.st_size), None
    except OSError:
        return None, None


def _natural_key(text):
    """数字感知排序键：第10话 必须排在 第9话 之后（纯字典序会反过来）。
    数字段转 int、其它转小写；用 (0/1, 值) 包一层避免 int 与 str 直接比较抛 TypeError。"""
    return [(1, int(p)) if p.isdigit() else (0, p)
            for p in re.split(r'(\d+)', (text or '').lower())]


def _page_sort_key(rel):
    """页排序：先章节目录、再文件名。
    根层散图的目录键是空列表（空 list < 任何非空 list）⇒ 天然排最前，成为「散页」章。"""
    d = os.path.dirname(rel).replace('\\', '/')
    return (_natural_key(d) if d else [], _natural_key(os.path.basename(rel)))


def _list_dir_images(root_dir):
    """收集目录型漫画的图片，返回相对 root_dir 的正斜杠路径（与压缩包内名同一语义）。"""
    out = []
    for dirpath, dirnames, filenames in os.walk(root_dir):
        dirnames.sort(key=_natural_key)
        for fn in filenames:
            if os.path.splitext(fn)[1].lower() in COMIC_IMAGE_EXTENSIONS:
                out.append(os.path.relpath(os.path.join(dirpath, fn), root_dir).replace(os.sep, '/'))
    return out


def get_archive_files(archive_path):
    """列出漫画的图片（智能排序），索引即页号。

    两类载体统一为「正斜杠相对路径」：
    - 归档 .zip/.cbz/.rar/.cbr/.tar/.cbt/.7z/.cb7 内的图片名（可能带 '第01话/' 目录）
    - 目录 漫画名/章节名/图片 的纯文件夹结构（递归收集）

    排序 = 章节目录自然序 → 章内文件名自然序。旧实现只取 basename 里的数字，
    会把 第01话/10.jpg 排到 第02话/1.jpg 之后，跨目录顺序是错的。
    """
    _key, _ttl = _cache_key(archive_path)
    if _key is not None:
        with _FILES_CACHE_LOCK:
            hit = _FILES_CACHE.get(_key)
            if hit is not None:
                ts = _FILES_CACHE_TS.get(_key)
                if _ttl is None or ts is None or (time.time() - ts) <= _ttl:
                    _FILES_CACHE.move_to_end(_key)
                    return hit
                _FILES_CACHE.pop(_key, None)      # TTL 到 → 丢弃，重建
                _FILES_CACHE_TS.pop(_key, None)

    ext = os.path.splitext(archive_path)[1].lower()
    files = []
    try:
        if os.path.isdir(archive_path):
            files = _list_dir_images(archive_path)
        elif ext in ('.zip', '.cbz'):
            with zipfile.ZipFile(archive_path, 'r') as zf:
                files = [f for f in zf.namelist() if f.lower().endswith(COMIC_IMAGE_EXTENSIONS)]
        elif ext in ('.rar', '.cbr'):
            if not HAS_RARFILE:
                raise RuntimeError('rarfile 模块未安装，不支持 RAR 格式')
            with rarfile.RarFile(archive_path, 'r') as rf:
                files = [f for f in rf.namelist() if f.lower().endswith(COMIC_IMAGE_EXTENSIONS)]
        elif ext in ('.tar', '.cbt'):
            with tarfile.open(archive_path, 'r:*') as tf:
                files = [m.name for m in tf.getmembers() if m.isfile() and m.name.lower().endswith(COMIC_IMAGE_EXTENSIONS)]
        elif ext in ('.7z', '.cb7'):
            if not HAS_7Z:
                raise RuntimeError('py7zr 模块未安装，不支持 7z 格式')
            with py7zr.SevenZipFile(archive_path, 'r') as sf:
                files = [f for f in sf.getnames() if f.lower().endswith(COMIC_IMAGE_EXTENSIONS)]
    except Exception as e:
        logger.error("Error reading archive: %s", e)

    files = sorted(files, key=_page_sort_key)
    if _key is not None:
        with _FILES_CACHE_LOCK:
            _FILES_CACHE[_key] = files
            _FILES_CACHE_TS[_key] = time.time()
            _FILES_CACHE.move_to_end(_key)
            while len(_FILES_CACHE) > _FILES_CACHE_MAX:
                old, _ = _FILES_CACHE.popitem(last=False)
                _FILES_CACHE_TS.pop(old, None)
    return files


def extract_image_data(archive_path, file_index):
    """从归档中读取指定索引的图片，返回 (data_bytes, mime) 或 (None, None)。"""
    files = get_archive_files(archive_path)
    if file_index < 0 or file_index >= len(files):
        return None, None

    target = files[file_index]
    ext = os.path.splitext(target)[1].lower()
    mime = f'image/{ext[1:]}' if ext in ('.png', '.gif', '.webp') else 'image/jpeg'

    try:
        if os.path.isdir(archive_path):
            # 目录型：target 是正斜杠相对路径，落到本地文件
            fp = os.path.join(archive_path, target.replace('/', os.sep))
            if not os.path.isfile(fp):
                return None, None
            with open(fp, 'rb') as fh:
                return fh.read(), mime

        arc_ext = os.path.splitext(archive_path)[1].lower()

        if arc_ext in ('.zip', '.cbz'):
            with zipfile.ZipFile(archive_path, 'r') as zf:
                return zf.read(target), mime
        elif arc_ext in ('.rar', '.cbr'):
            if not HAS_RARFILE:
                raise RuntimeError('rarfile 模块未安装，不支持 RAR 格式')
            with rarfile.RarFile(archive_path, 'r') as rf:
                return rf.read(target), mime
        elif arc_ext in ('.tar', '.cbt'):
            with tarfile.open(archive_path, 'r:*') as tf:
                member = tf.getmember(target)
                return tf.extractfile(member).read(), mime
        elif arc_ext in ('.7z', '.cb7'):
            if not HAS_7Z:
                raise RuntimeError('py7zr 模块未安装，不支持 7z 格式')
            with py7zr.SevenZipFile(archive_path, 'r') as sf:
                return sf.read(target).get(target), mime
    except Exception as e:
        logger.error("Error extracting: %s", e)
    return None, None


def get_comic_chapters(files, comic_name=''):
    """把扁平页列表切成章节（连续区间），返回 [{'name','dir','start','count'}]。

    章节 = 该页所在的目录。get_archive_files 已按 (目录, 文件名) 排序，
    同目录必然连续，因此顺序扫一遍即可，无需再排序。
    - 整个漫画无子目录 → 只有一章，章名用漫画名
    - 有子目录且根层还有散图 → 根层那章叫「散页」，其余章名取目录名
    """
    chapters = []
    cur_dir = None
    for i, rel in enumerate(files):
        d = os.path.dirname(rel).replace('\\', '/')
        if not chapters or d != cur_dir:
            cur_dir = d
            chapters.append({
                'name': d.split('/')[-1] if d else (comic_name or '全部'),
                'dir': d,
                'start': i,
                'count': 1,
            })
        else:
            chapters[-1]['count'] += 1

    if len(chapters) == 1 and not chapters[0]['dir']:
        chapters[0]['name'] = comic_name or '全部'
    elif len(chapters) > 1 and not chapters[0]['dir']:
        chapters[0]['name'] = '散页'
    return chapters


# ===== 漫画发现：归档文件 + 漫画目录 =====

def _has_direct_images(abs_dir):
    """目录里是否**直接**（不递归）含图片。"""
    try:
        with os.scandir(abs_dir) as it:
            for e in it:
                if e.is_file(follow_symlinks=False) and \
                        e.name.lower().endswith(COMIC_IMAGE_EXTENSIONS):
                    return True
    except (OSError, PermissionError):
        pass
    return False


def is_comic_dir(abs_dir):
    """判定一个目录本身是否就是一部漫画。

    (a) 直接含图片 → 是（漫画名/图片，或 漫画名/{封面.jpg, 第01话/}）
    (b) 不含直接图片，但每个直接子目录都直接含图片 → 是（漫画名/章节名/图片）
    两者都不满足 ⇒ 不是（例如「少年漫画/」这类分类目录），由调用方继续下钻。
    """
    if _has_direct_images(abs_dir):
        return True
    try:
        with os.scandir(abs_dir) as it:
            subs = [e.path for e in it if e.is_dir(follow_symlinks=False)]
    except (OSError, PermissionError):
        return False
    if not subs:
        return False
    return all(_has_direct_images(s) for s in subs)


def find_comic_entries(base_dir, prefix, search='', timeout=60.0, max_results=10 ** 9):
    """递归发现漫画：归档文件 + 漫画目录（判定见 is_comic_dir）。

    命中漫画目录后**不再下钻**其子目录 —— 子目录是章节，不是独立漫画。
    返回 schema 与 tree_search.search_tree 对齐：{'name','path','type','size','modified'}，
    path 含 base_prefix、正斜杠分隔。
    """
    kw = (search or '').lower()
    prefix = prefix or ''
    results = []
    deadline = time.time() + timeout

    def _walk(cur):
        if len(results) >= max_results or time.time() > deadline:
            return
        try:
            entries = list(os.scandir(cur))
        except (OSError, PermissionError):
            return
        subdirs = []
        for e in entries:
            if len(results) >= max_results or time.time() > deadline:
                return
            try:
                if e.is_file(follow_symlinks=False):
                    if e.name.lower().endswith(COMIC_EXTENSIONS):
                        if kw and kw not in e.name.lower():
                            continue
                        st = e.stat()
                        results.append({
                            'name': e.name,
                            'path': prefix + os.path.relpath(e.path, base_dir).replace(os.sep, '/'),
                            'type': 'file', 'size': st.st_size, 'modified': st.st_mtime,
                        })
                elif e.is_dir(follow_symlinks=False):
                    subdirs.append(e)
            except OSError:
                continue

        for d in subdirs:
            if len(results) >= max_results or time.time() > deadline:
                return
            if is_comic_dir(d.path):
                if kw and kw not in d.name.lower():
                    continue
                try:
                    st = d.stat()
                except OSError:
                    continue
                results.append({
                    'name': d.name,
                    'path': prefix + os.path.relpath(d.path, base_dir).replace(os.sep, '/'),
                    'type': 'dir', 'size': 0, 'modified': st.st_mtime,
                })
                # 命中漫画目录即止：其子目录是章节
            else:
                _walk(d.path)

    _walk(base_dir)
    return results


def create_thumbnail(img_data, size=(150, 220)):
    """从图片字节数据生成缩略图，返回 JPEG 字节数据或 None。"""
    try:
        img = Image.open(io.BytesIO(img_data))
        img.thumbnail(size, Image.LANCZOS)
        buf = io.BytesIO()
        img.save(buf, format='JPEG', quality=75)
        return buf.getvalue()
    except Exception:
        return None


# ===== Comic：书架管理 =====

def get_comic_shelf_path(username):
    """返回用户漫画书架 JSON 路径。"""
    return os.path.join(JOIN_USER_DATA_DIR, username, 'comic_shelf.json')


def load_comic_shelf(username):
    """加载用户漫画书架数据，失败返回 {'categories': []}。"""
    path = get_comic_shelf_path(username)
    if os.path.exists(path):
        try:
            with open(path, 'r', encoding='utf-8') as f:
                return json.load(f)
        except Exception:
            pass
    return {'categories': []}


def save_comic_shelf(username, shelf_data):
    """保存用户漫画书架数据（open 'w' 已下沉 services）。"""
    path = get_comic_shelf_path(username)
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, 'w', encoding='utf-8') as f:
            json.dump(shelf_data, f, ensure_ascii=False, indent=2)
        return True
    except Exception:
        return False


def ensure_default_comic_categories(shelf_data):
    """确保书架包含默认分类（未读/在读/已读），原地修改并返回。"""
    categories = shelf_data.setdefault('categories', [])
    existing_names = {cat['name'] for cat in categories}
    for name in DEFAULT_COMIC_CATEGORIES:
        if name not in existing_names:
            categories.append({
                'id': str(uuid.uuid4()),
                'name': name,
                'comics': []
            })
    return shelf_data


def extract_comic_title(filepath):
    """从文件路径提取漫画标题（去扩展名的文件名）。"""
    return os.path.splitext(os.path.basename(filepath))[0]


# ===== Comic：元数据管理 =====

def get_comic_metadata_dir():
    """返回漫画元数据存储目录。"""
    return os.path.join(JOIN_DIR, 'metadata')


def generate_comic_id(path):
    """根据漫画路径生成稳定 ID（md5）。"""
    return hashlib.md5(path.encode('utf-8')).hexdigest()


def get_comic_metadata_path(path):
    """返回漫画元数据文件路径。"""
    comic_id = generate_comic_id(path)
    return os.path.join(get_comic_metadata_dir(), f'{comic_id}.json')


def normalize_comic_metadata(data):
    """规范化漫画元数据字段，补全缺失字段。"""
    now = int(time.time())
    return {
        'path': data.get('path', ''),
        'title': data.get('title', ''),
        'author': data.get('author', ''),
        'publisher': data.get('publisher', ''),
        'year': data.get('year') or 0,
        'description': data.get('description', ''),
        'tags': data.get('tags', []),
        'created_at': data.get('created_at', now),
        'updated_at': data.get('updated_at', now)
    }


def load_comic_metadata(path):
    """加载漫画元数据，不存在返回 None。"""
    metadata_path = get_comic_metadata_path(path)
    if os.path.exists(metadata_path):
        try:
            with open(metadata_path, 'r', encoding='utf-8') as f:
                data = json.load(f)
            return normalize_comic_metadata(data)
        except Exception:
            pass
    return None


def save_comic_metadata(path, data):
    """保存漫画元数据（open 'w' 已下沉 services）。"""
    try:
        os.makedirs(get_comic_metadata_dir(), exist_ok=True)
        metadata_path = get_comic_metadata_path(path)
        now = int(time.time())
        if data.get('created_at') is None:
            data['created_at'] = now
        data['updated_at'] = now
        data = normalize_comic_metadata(data)
        with open(metadata_path, 'w', encoding='utf-8') as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        return True
    except Exception:
        return False


def delete_comic_metadata(path):
    """删除漫画元数据文件。"""
    try:
        metadata_path = get_comic_metadata_path(path)
        if os.path.exists(metadata_path):
            os.remove(metadata_path)
        return True
    except Exception:
        return False


__all__ = [
    # 常量
    'IMAGE_EXTS', 'COMIC_EXTENSIONS', 'COMIC_IMAGE_EXTENSIONS', 'AUDIO_MIME',
    'DEFAULT_COMIC_CATEGORIES', 'HAS_RARFILE', 'HAS_7Z',
    # 共享路径
    'get_allowed_paths', 'resolve_prefixed_path', 'resolve_music_dir',
    # Gallery
    'encode_path', 'get_exif_data', 'dms_to_decimal', 'write_thumbnail_cache',
    # Comic 归档
    'get_archive_files', 'extract_image_data', 'create_thumbnail',
    # Comic 书架
    'get_comic_shelf_path', 'load_comic_shelf', 'save_comic_shelf',
    'ensure_default_comic_categories', 'extract_comic_title',
    # Comic 元数据
    'get_comic_metadata_dir', 'generate_comic_id', 'get_comic_metadata_path',
    'normalize_comic_metadata', 'load_comic_metadata', 'save_comic_metadata',
    'delete_comic_metadata',
]
