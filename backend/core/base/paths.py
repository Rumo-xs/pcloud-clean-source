"""全局路径定义模块。

所有数据目录基于 pcloud 根目录统一管理，避免各模块自行用 __file__ 计算路径
导致数据分散在 backend/{entry,core,compat,core/core,...} 等多个位置。

设计原则：
1. 所有数据统一到 data/{log,huanchun,join} 下
2. 各模块通过 from src.base.paths import XXX 导入路径常量
3. 禁止各模块自行用 __file__ 计算 APP_DIR 再拼接数据目录
"""
import os

# pcloud 项目根目录
# paths.py 位于 backend/core/base/paths.py，4 层 dirname 回到 pcloud/
# 打包态（Smedia）由 runtime/boot.py 设 SMEDIA_HOME=<dist>，此时
# "4 层 dirname" 会算成 <dist>/app（代码根而非数据根），故统一走 runtime.app_root()。
try:
    from backend.core.base.runtime import app_root as _app_root
    PROJECT_ROOT = _app_root()
except Exception:  # 极端情况（backend 不可 import）回落原算法
    PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

# 数据根目录
DATA_DIR = os.path.join(PROJECT_ROOT, 'data')

# ===== 日志目录 =====
LOG_DIR = os.path.join(DATA_DIR, 'log')
LOG_ACCESS_DIR = os.path.join(LOG_DIR, 'access')
LOG_RESOURCE_HISTORY_DIR = os.path.join(LOG_DIR, 'resource_history')
LOG_SEGMENTER_DIR = os.path.join(LOG_DIR, 'segmenter')

# 日志文件
LOG_APP_FILE = os.path.join(LOG_DIR, 'app.log')
LOG_APP_JSON_FILE = os.path.join(LOG_DIR, 'app.jsonl')

# ===== huanchun 目录 =====
HUANCHUN_DIR = os.path.join(DATA_DIR, 'huanchun')
HUANCHUN_HLS_DIR = os.path.join(HUANCHUN_DIR, 'hls')
HUANCHUN_UPLOADS_DIR = os.path.join(HUANCHUN_DIR, 'uploads')
HUANCHUN_SUBTITLES_DIR = os.path.join(HUANCHUN_DIR, 'subtitles')
HUANCHUN_THUMBNAILS_DIR = os.path.join(HUANCHUN_DIR, 'thumbnails')
HUANCHUN_QUARANTINE_DIR = os.path.join(HUANCHUN_DIR, 'quarantine')
HUANCHUN_USERS_DIR = os.path.join(HUANCHUN_DIR, 'users')
HUANCHUN_TRANSCODE_PROGRESS_DIR = os.path.join(HUANCHUN_DIR, 'transcode_progress')
HUANCHUN_DL_STREAM_DIR = os.path.join(HUANCHUN_DIR, 'dl_stream')
HUANCHUN_VIDEO_INDEX_DIR = os.path.join(HUANCHUN_DIR, 'video_index')
HUANCHUN_MTXT_WORK_DIR = os.path.join(HUANCHUN_DIR, 'mtxt_work')  # mtxt 识别临时工作目录

# ===== join 目录 =====
JOIN_DIR = os.path.join(DATA_DIR, 'join')
JOIN_CX_DIR = os.path.join(JOIN_DIR, 'cx_join')
JOIN_USER_DIR = os.path.join(JOIN_DIR, 'user_join')
JOIN_SESSIONS_DIR = os.path.join(JOIN_DIR, 'sessions')
JOIN_USER_DATA_DIR = os.path.join(JOIN_DIR, 'user_data')
JOIN_PLAYBACK_HISTORY_DIR = os.path.join(JOIN_DIR, 'playback_history')

# join 关键文件
SESSION_KEY_FILE = os.path.join(JOIN_DIR, 'session_key.json')
SHARES_FILE = os.path.join(JOIN_DIR, 'shares.json')
GUAXIAO_FILE = os.path.join(JOIN_DIR, 'guaxiao.json')
# 刮削元数据 SQLite 索引库（按用户隔离）：位于各用户视频元数据目录
# data/join/user_data/{username}/video_Metadata/video_metadata.db
# 由刮削存储层 store.py 读写（唯一事实源）；guaxiao.json 仅为旧版一次性迁移
# 来源与可选显式导出快照（export_legacy_json），不再被业务自动写回。
def user_video_metadata_db(username: str) -> str:
    """返回指定用户的刮削 SQLite 索引库路径。"""
    return os.path.join(JOIN_USER_DATA_DIR, username, 'video_Metadata', 'video_metadata.db')
TRANSCODE_JOBS_FILE = os.path.join(JOIN_DIR, 'transcode_jobs.json')
PLAYLISTS_FILE = os.path.join(JOIN_DIR, 'playlists.json')
VIDEO_TAGS_FILE = os.path.join(JOIN_DIR, 'video_tags.json')
PLAY_COUNTS_DIR = os.path.join(JOIN_DIR, 'play_counts')
ARIA2_SESSION_FILE = os.path.join(JOIN_DIR, 'aria2_session.txt')
SERVER_CONFIG_FILE = os.path.join(JOIN_CX_DIR, 'server_config.json')

# join 附加文件/目录（批量路径迁移时补充）
ADMIN_ACCOUNT_FILE = os.path.join(JOIN_CX_DIR, 'admin_account.json')
FILE_SECURITY_FILE = os.path.join(JOIN_CX_DIR, 'file_security.json')
FILENAME_MAPPING_FILE = os.path.join(JOIN_CX_DIR, 'filename_mapping.json')
CX_USERS_FILE = os.path.join(JOIN_CX_DIR, 'users.json')
CX_TEMP_DIR = os.path.join(JOIN_CX_DIR, 'temp')
USER_JOIN_USERS_FILE = os.path.join(JOIN_USER_DIR, 'users.json')
SCAN_STATUS_FILE = os.path.join(JOIN_DIR, 'scan_status.json')
USER_FILTER_PRESETS_DIR = os.path.join(JOIN_DIR, 'user_filter_presets')
USER_LUT_DIR = os.path.join(JOIN_DIR, 'user_luts')  # 用户导入的 .cube LUT 文件
ARIA2_DHT_FILE = os.path.join(JOIN_DIR, 'dht.dat')
MTXT_TASKS_FILE = os.path.join(JOIN_DIR, 'mtxt_tasks.json')  # mtxt 识别任务状态
ARS_BOOKS_FILE = os.path.join(JOIN_DIR, 'arsm_books.json')  # 有声书集（整书批量转写会话）状态
# 校对记忆：按用户全局共享的词级替换映射，跨书复用
# 存储路径 data/join/user_data/{username}/mtxt_proofreading_memory.json
def user_mtxt_proofreading_memory_file(username: str) -> str:
    """返回指定用户的校对记忆文件路径。"""
    return os.path.join(JOIN_USER_DATA_DIR, username, 'mtxt_proofreading_memory.json')


def user_mtxt_dir(username: str) -> str:
    """返回指定用户的 mtxt 成品输出目录。"""
    return os.path.join(JOIN_USER_DATA_DIR, username, 'mtxt')


def user_video_metadata_dir(username: str, safe_base: str) -> str:
    """返回指定用户视频元数据目录 (video_Metadata/{safe_base})。"""
    return os.path.join(JOIN_USER_DATA_DIR, username, 'video_Metadata', safe_base)


# 视频元数据目录名（= 海报 / strm / 字幕的目录）。规则必须与写入侧
# （save.py / poster.py / bookmarks.py / _helpers.py 的 _sanitize_filename）完全一致，
# 否则海报会"存了但找不到"。
#
# 为什么必须截断：Windows 传统路径上限 260 字符。海报路径 =
#   {项目}/data/join/user_data/{user}/video_Metadata/{base}/{base}_poster.jpg
# 实测本例有 312/914 个视频名超 50 字符，未截断时完整路径可达 278 字符 → ffmpeg
# 写文件直接失败（表现为"自动海报生成失败"，但源文件其实完全正常）。
_METADATA_ILLEGAL_CHARS = ('\\', '/', ':', '*', '?', '"', '<', '>', '|')
_METADATA_BASE_MAX = 50      # 超过则截断
_METADATA_BASE_KEEP = 40     # 截断保留前缀长度
_METADATA_BASE_HASH = 8      # 截断时追加的哈希长度


def _replace_illegal(name: str) -> str:
    for ch in _METADATA_ILLEGAL_CHARS:
        name = name.replace(ch, '_')
    return name.strip()


def sanitize_metadata_base(name: str) -> str:
    """视频文件名（不含扩展名）→ video_Metadata 子目录名（写入侧单一事实源）。

    非法字符替换；超过 50 字符时截断为「前 40 字符 + '_' + md5 前 8 位」，
    以规避 Windows 260 字符路径上限（截断后仍可稳定反查、避免同名冲突）。
    """
    if not name:
        return ''
    cleaned = _replace_illegal(name)
    if len(cleaned) <= _METADATA_BASE_MAX:
        return cleaned
    import hashlib
    short_hash = hashlib.md5(cleaned.encode('utf-8')).hexdigest()[:_METADATA_BASE_HASH]
    return cleaned[:_METADATA_BASE_KEEP] + '_' + short_hash


def metadata_base_candidates(name: str) -> list:
    """读取侧候选目录名，按优先级返回。

    历史原因存在两种形态（新写法截断、旧写法未截断），读取时必须两种都探，
    否则老资产会读不到。写入侧一律用 sanitize_metadata_base()（列表首项）。
    """
    out = []
    canonical = sanitize_metadata_base(name)
    if canonical:
        out.append(canonical)
    legacy = _replace_illegal(name or '')
    if legacy and legacy not in out:
        out.append(legacy)
    return out


def iter_metadata_dirs(username: str, base: str):
    """【读取侧统一入口】按候选顺序产出「已存在」的元数据目录 (目录名, 绝对路径)。

    为什么需要：早年写入侧不截断、现在截断，于是同一视频可能同时存在两个
    video_Metadata 子目录（实测 195 组并存）。只用截断式查找会让旧资产读不到，
    表现为「海报/动态图明明在盘上却 404」。

    ⚠ 旧目录里的资源文件名也按【旧目录名】命名的，所以调用方拼资源名时必须用
    产出的「目录名」，不要用自己算的 safe_base。写入侧仍只用
    sanitize_metadata_base()（即首个候选）。
    """
    seen = set()
    for cand in metadata_base_candidates(base):
        if not cand or cand in seen:
            continue
        seen.add(cand)
        path = user_video_metadata_dir(username, cand)
        if os.path.isdir(path):
            yield cand, path


def find_metadata_asset(username: str, base: str, marker: str, exts=None):
    """在候选元数据目录里查找 `{目录名}{marker}*` 资源，返回首个存在的绝对路径。

    marker 是「目录名之后、扩展名之前」的标识，含分隔点更精确，例如：
      '_poster.'            → xxx_poster.jpg / xxx_poster.png
      '_dynamic.'           → xxx_dynamic.webp（不含 xxx_dynamic_2.webp）
      '_Starring_张三.'      → 演员图
    exts 为扩展名白名单（小写比较），None 表示不校验。
    """
    for cand, mdir in iter_metadata_dirs(username, base):
        prefix = f'{cand}{marker}'
        try:
            names = os.listdir(mdir)
        except OSError:
            continue
        for fn in names:
            if not fn.startswith(prefix):
                continue
            if exts and not fn.lower().endswith(tuple(exts)):
                continue
            path = os.path.join(mdir, fn)
            if os.path.isfile(path):
                return path
    return ''


def user_video_poster_path(username: str, safe_base: str) -> str:
    """返回海报落盘路径 (video_Metadata/{safe_base}/{safe_base}_poster.jpg)。"""
    return os.path.join(user_video_metadata_dir(username, safe_base),
                        f'{safe_base}_poster.jpg')


def user_video_poster_url(username: str, safe_base: str) -> str:
    """返回海报的可访问 URL（对应 video 域 serve_metadata_poster 路由）。"""
    from urllib.parse import quote
    return (f'/api/video/metadata_poster/{quote(username)}/{quote(safe_base)}/'
            f'{quote(safe_base + "_poster.jpg")}')


def resolve_video_poster(username: str, base: str):
    """读取侧解析海报位置，返回 (源目录名, 存在的海报路径, URL)。

    按候选目录名依次探测（截断式优先、旧未截断式兜底）；都不存在时返回
    (首个候选名, '', 对应 URL)，供写入侧直接使用。
    """
    candidates = metadata_base_candidates(base)
    if not candidates:
        return '', '', ''
    path = find_metadata_asset(username, base, '_poster.',
                               ('.jpg', '.jpeg', '.png', '.webp'))
    if path:
        cand = os.path.basename(os.path.dirname(path))
        return cand, path, user_video_poster_url(username, cand)
    first = candidates[0]
    return first, '', user_video_poster_url(username, first)


def user_video_metadata_subtitle_dir(username: str, safe_base: str) -> str:
    """返回指定用户视频的字幕目录 (video_Metadata/{safe_base}/subtitles)。"""
    return os.path.join(user_video_metadata_dir(username, safe_base), 'subtitles')


# 热词库：按用户全局共享，存储用户级热词（人名/地名/术语/语气词等）
# 存储路径 data/join/user_data/{username}/mtxt_hotwords.db
def user_mtxt_hotwords_db(username: str) -> str:
    """返回指定用户的热词库 SQLite 路径。"""
    return os.path.join(JOIN_USER_DATA_DIR, username, 'mtxt_hotwords.db')


# 知识库：按用户全局共享，存储校对历史的替换对统计
# 存储路径 data/join/user_data/{username}/mtxt_knowledge.db
def user_mtxt_knowledge_db(username: str) -> str:
    """返回指定用户的知识库 SQLite 路径。"""
    return os.path.join(JOIN_USER_DATA_DIR, username, 'mtxt_knowledge.db')


# 统一文件库存数据库（合并视频/书籍/种子/外站书）
# 存储路径 data/join/user_data/{username}/unified_inventory/unified_inventory.db
def user_unified_inventory_db(username: str) -> str:
    """返回指定用户的统一文件库存 SQLite 路径。"""
    db_dir = os.path.join(JOIN_USER_DATA_DIR, username, 'unified_inventory')
    os.makedirs(db_dir, exist_ok=True)
    return os.path.join(db_dir, 'unified_inventory.db')


# ===== 其他目录 =====
# 注意：以下目录指向真实物理路径，不依赖 JUNCTION
WEB_DIR = os.path.join(PROJECT_ROOT, 'frontend', 'web')
MODS_DIR = os.path.join(PROJECT_ROOT, 'mods')
BIN_DIR = os.path.join(PROJECT_ROOT, 'external', 'bin')
META_DIR = os.path.join(DATA_DIR, 'meta')

# 兼容旧代码：APP_DIR 指向 pcloud 根（部分模块仍用 APP_DIR 拼接其他路径）
APP_DIR = PROJECT_ROOT


def ensure_dirs():
    """确保所有数据目录存在，启动时调用一次。"""
    _dirs = [
        LOG_DIR, LOG_ACCESS_DIR, LOG_RESOURCE_HISTORY_DIR, LOG_SEGMENTER_DIR,
        HUANCHUN_DIR, HUANCHUN_HLS_DIR, HUANCHUN_UPLOADS_DIR, HUANCHUN_SUBTITLES_DIR,
        HUANCHUN_THUMBNAILS_DIR, HUANCHUN_QUARANTINE_DIR, HUANCHUN_USERS_DIR,
        HUANCHUN_TRANSCODE_PROGRESS_DIR, HUANCHUN_DL_STREAM_DIR, HUANCHUN_VIDEO_INDEX_DIR,
        HUANCHUN_MTXT_WORK_DIR,
        JOIN_DIR, JOIN_CX_DIR, JOIN_USER_DIR, JOIN_SESSIONS_DIR, JOIN_USER_DATA_DIR,
        JOIN_PLAYBACK_HISTORY_DIR, PLAY_COUNTS_DIR,
    ]
    for d in _dirs:
        os.makedirs(d, exist_ok=True)


__all__ = [
    'PROJECT_ROOT', 'DATA_DIR', 'APP_DIR',
    'LOG_DIR', 'LOG_ACCESS_DIR', 'LOG_RESOURCE_HISTORY_DIR', 'LOG_SEGMENTER_DIR',
    'LOG_APP_FILE', 'LOG_APP_JSON_FILE',
    'HUANCHUN_DIR', 'HUANCHUN_HLS_DIR', 'HUANCHUN_UPLOADS_DIR', 'HUANCHUN_SUBTITLES_DIR',
    'HUANCHUN_THUMBNAILS_DIR', 'HUANCHUN_QUARANTINE_DIR', 'HUANCHUN_USERS_DIR',
    'HUANCHUN_TRANSCODE_PROGRESS_DIR', 'HUANCHUN_DL_STREAM_DIR', 'HUANCHUN_VIDEO_INDEX_DIR',
    'HUANCHUN_MTXT_WORK_DIR',
    'JOIN_DIR', 'JOIN_CX_DIR', 'JOIN_USER_DIR', 'JOIN_SESSIONS_DIR',
    'JOIN_USER_DATA_DIR', 'JOIN_PLAYBACK_HISTORY_DIR',
    'SESSION_KEY_FILE', 'SHARES_FILE', 'GUAXIAO_FILE', 'user_video_metadata_db', 'TRANSCODE_JOBS_FILE',
    'PLAYLISTS_FILE', 'VIDEO_TAGS_FILE', 'PLAY_COUNTS_DIR', 'ARIA2_SESSION_FILE',
    'SERVER_CONFIG_FILE', 'ADMIN_ACCOUNT_FILE', 'FILE_SECURITY_FILE',
    'FILENAME_MAPPING_FILE', 'CX_USERS_FILE', 'CX_TEMP_DIR', 'USER_JOIN_USERS_FILE',
    'SCAN_STATUS_FILE', 'USER_FILTER_PRESETS_DIR', 'USER_LUT_DIR', 'ARIA2_DHT_FILE', 'MTXT_TASKS_FILE',
    'ARS_BOOKS_FILE',
    'user_mtxt_proofreading_memory_file', 'user_mtxt_dir',
    'user_mtxt_hotwords_db', 'user_mtxt_knowledge_db',
    'user_unified_inventory_db',
    'user_video_metadata_dir', 'user_video_metadata_subtitle_dir',
    'sanitize_metadata_base', 'metadata_base_candidates', 'iter_metadata_dirs',
    'find_metadata_asset', 'resolve_video_poster',
    'user_video_poster_path', 'user_video_poster_url',
    'WEB_DIR', 'MODS_DIR', 'BIN_DIR', 'META_DIR',
    'ensure_dirs',
]
