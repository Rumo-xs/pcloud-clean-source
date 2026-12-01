"""视频海报服务：海报查找 + 自动截帧（40 秒规则）+ 清单索引。

自动海报规则（2026-09-15 业务约定）：
    视频未刮削出海报时，自动截取**第 40 秒**的一帧作为海报；总时长不足 40 秒
    则截取**第 1 秒**的画面。海报写入统一海报目录
        data/join/user_data/{username}/video_Metadata/{base}/{base}_poster.jpg
    并回写视频清单索引（unified_files / video_files 的 thumbnail_url），
    使后续列表请求直接命中，不再重复截帧。
    取代原「均匀截 40 帧拼成 8×5 网格」的联系表方案。

FR-8 合规：services 层禁 from flask import request/jsonify/session。
username 由 routes 层调用时作为参数传入（避免 services 直接访问 session）。
"""
import logging
import os
import threading
from concurrent.futures import ThreadPoolExecutor

from src.base.paths import (
    resolve_video_poster, sanitize_metadata_base,
    user_video_poster_path, user_video_poster_url,
)
from src.core.video.thumbnail_generator import generate_poster_frame

logger = logging.getLogger(__name__)

# ===== 异步海报生成线程池 =====
# 单帧截取（非 40 帧拼接）单任务成本低，4 路并发足够；串行会让整页卡片排队很久。
_thumb_executor = ThreadPoolExecutor(max_workers=4, thread_name_prefix='thumb_gen')

# 旧缩略图缓存目录（历史资产：扫描/列表曾把截帧写到这里）
LEGACY_THUMB_DIR = 'huanchun/thumbnails'

# 生成失败记忆：{video_path: (size, mtime)}。损坏/不可解码的文件（实测有 moov 缺失的
# 半截 mp4）每次进列表都会被前端请求一遍，若不加记忆会反复起 ffmpeg。按 size+mtime
# 记账，文件被替换后自动允许重试。
_poster_failed = {}


def _file_stamp(video_path):
    try:
        st = os.stat(video_path)
        return (st.st_size, int(st.st_mtime))
    except OSError:
        return None


def is_known_failure(video_path):
    """该文件按当前 size/mtime 已知无法生成海报（不必再试）。"""
    stamp = _file_stamp(video_path)
    return stamp is not None and _poster_failed.get(video_path) == stamp


def _mark_failure(video_path):
    stamp = _file_stamp(video_path)
    if stamp is not None:
        _poster_failed[video_path] = stamp


# ---------- 路径 ----------

def _base_name(video_path):
    return os.path.splitext(os.path.basename(video_path or ''))[0]


def poster_targets(video_path, username):
    """视频 → 海报落盘路径 + 可访问 URL（写入用；可能尚不存在）。

    目录名用 sanitize_metadata_base（截断+哈希）——与刮削海报（save.py / poster.py）
    及书签/strm 落盘规则一致。未截断的长名会让完整路径超 Windows 260 字符上限，
    ffmpeg 直接写不出文件（实测 21 个 2~5GB 长名视频全部失败）。
    """
    safe = sanitize_metadata_base(_base_name(video_path))
    if not safe:
        return '', ''
    return user_video_poster_path(username, safe), user_video_poster_url(username, safe)


def find_poster(video_path, username):
    """视频 → 已存在的海报（路径, URL）；不存在返回 ('', '')。

    探测截断式与旧的未截断式两种目录名，避免历史资产读不到。
    """
    base = _base_name(video_path)
    if not base:
        return '', ''
    _name, path, url = resolve_video_poster(username, base)
    if path and os.path.isfile(path):
        return path, url
    return '', ''


# ---------- 生成 ----------

def ensure_auto_poster(video_path, username, rel_path=None):
    """确保视频有本地海报；缺失则按 40 秒规则截帧并写清单索引。

    Returns:
        可访问的海报 URL；生成失败返回 ''。
    """
    exist_path, exist_url = find_poster(video_path, username)
    if exist_path:
        if rel_path:
            index_poster(username, rel_path, exist_url)
        return exist_url

    path, url = poster_targets(video_path, username)
    if not path:
        return ''
    if is_known_failure(video_path):
        return ''
    info = {}
    ok, _ = generate_poster_frame(video_path, path, info=info)
    if not ok or not os.path.isfile(path):
        _mark_failure(video_path)
        logger.warning('自动海报生成失败: %s（文件损坏/不可解码，或输出路径不可写）',
                       os.path.basename(video_path))
        return ''
    _poster_failed.pop(video_path, None)
    logger.info('自动海报已生成 %s（时长=%.0fs 取第 %s 帧）',
                os.path.basename(path), info.get('duration', 0),
                ('%.0fs' % info['seek']) if info.get('seek') is not None else '首帧(不可定位)')
    if rel_path:
        index_poster(username, rel_path, url)
    return url


def index_poster(username, rel_path, url):
    """把海报 URL 写入视频清单索引（失败不影响前端展示，仅告警）。

    video 域的海报索引主库是 unified_inventory.unified_files，video_files 为历史
    兼容表，两处都写以保证新旧读取路径一致。
    """
    if not (username and rel_path and url):
        return 0
    try:
        from backend.core.core.guaxiao import store as guaxiao_store
        return guaxiao_store.set_video_thumbnail(username, rel_path, url)
    except Exception as e:
        logger.warning('写入海报索引失败 rel=%s: %s', rel_path, e)
        return 0


# ---------- 读取（列表/系列/稍后看 等共用）----------

def get_or_create_thumbnail(video_path, username=None, lazy=False):
    """获取视频海报：海报目录（刮削海报或自动截帧海报）→ 旧缩略图缓存 → 自动生成。

    Args:
        video_path: 视频文件绝对路径。
        username: 当前用户名（由 routes 层从 session 提取传入）；为 None 时回退 'user'。
        lazy: True 时若海报不存在则**不在请求线程里同步 ffmpeg**，改为后台排队生成，
            并立即返回默认占位图 URL（供首页轮播/列表等批量场景避免卡首屏）。
    """
    username = username or 'user'
    poster_path, poster_url = find_poster(video_path, username)
    if poster_path:
        return poster_url

    # 旧缩略图缓存（历史资产，仅当自动海报尚未生成时兜底）
    base_name = _base_name(video_path)
    legacy_full = os.path.join(LEGACY_THUMB_DIR, f'{base_name}.jpg')
    if os.path.isfile(legacy_full):
        from urllib.parse import quote
        return f'/api/video/thumbnail/{quote(base_name + ".jpg")}'

    if lazy:
        _submit_thumb_gen(video_path, username)
        return '/static/default_video.jpg'
    return ensure_auto_poster(video_path, username) or '/static/default_video.jpg'


# ---------- 后台生成（并发去重）----------

_poster_pending = set()
_poster_lock = threading.Lock()


def _submit_thumb_gen(video_path, username=None):
    """后台生成海报（get_or_create_thumbnail 的 lazy 分支用）。"""
    _submit_poster_job(video_path, username or 'user')


def _submit_auto_poster(video_path, username, rel_path=None):
    """命中缓存 → 返回海报 URL；未命中 → 后台生成并返回 None（前端轮询）。

    返回值语义：
      - 非空字符串：海报已就绪（同时补写了清单索引）
      - None      ：已提交后台生成，前端应稍后重试
      - ''        ：确定无法生成（文件缺失/损坏），前端不应再重试

    前端的"无海报卡片"检测到占位图/死链后调用，因此这里同时承担"补索引"职责：
    海报文件已存在但索引仍是占位图时，直接回写索引并返回 URL。
    """
    if not video_path or not os.path.isfile(video_path):
        return ''
    found_path, found_url = find_poster(video_path, username)
    if found_path:
        if rel_path:
            index_poster(username, rel_path, found_url)
        return found_url
    if is_known_failure(video_path):
        return ''
    _submit_poster_job(video_path, username, rel_path)
    return None


def _submit_poster_job(video_path, username, rel_path=None):
    """后台生成海报；同一路径并发去重，完成后允许前端重试（轮询或下次进入页面）。"""
    with _poster_lock:
        if video_path in _poster_pending:
            return
        _poster_pending.add(video_path)

    def _gen():
        try:
            ensure_auto_poster(video_path, username, rel_path)
        except Exception as e:
            logger.warning('后台生成海报失败 %s: %s', video_path, e)
        finally:
            with _poster_lock:
                _poster_pending.discard(video_path)

    try:
        _thumb_executor.submit(_gen)
    except Exception:
        with _poster_lock:
            _poster_pending.discard(video_path)
