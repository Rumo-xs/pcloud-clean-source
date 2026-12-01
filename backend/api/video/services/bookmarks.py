"""视频书签（章节标记）存储服务：每视频 JSON（事实源）+ 用户库索引表。

## 存储约定（2026-09-14 改造）
- **事实源**：`<用户数据>/video_Metadata/<safe_base>/<safe_base>_bookmarks.json`
  与海报 `<safe_base>_poster.jpg`、strm `<safe_base>.strm` 同目录、同命名规则
  （`safe_base` 由 paths.sanitize_metadata_base 生成，保证三处一致）。
- **索引**：用户库 `unified_inventory.db` 的 `video_bookmarks` 表，供按视频/全库快速查询与统计；
  索引是派生数据，可随时由 JSON 重建（`rebuild_index`）。

## JSON 结构
```
{
  "version": 1,
  "video": "<视频路径/键>",
  "updated_at": 1757...,
  "bookmarks": [
    {"id": "...", "time": 0.0, "end": 820.5, "title": "...",
     "kind": "chapter", "created_at": 1757..., "updated_at": 1757...}
  ]
}
```
`kind`: `point`（点位书签，无 end）| `chapter`（区间/章节，带 end）。

## 外部书签（2026-09-15 新增）
支持识别**视频同级目录**里的 `<视频名>_bookmarks.json`（外部提供者投放，格式见
docs/外部书签格式.md）。播放时（GET /api/video/bookmarks）惰性扫描并幂等导入，
来源标记 `source='external'`，不覆盖用户自建书签。
**实现见 `bookmarks_external.py`**（本模块只提供存储原语与 `source` 常量）。

FR-8：services 层不 import flask；JSON 写入委托本域 storage.write_json_file。
"""
import os
import re
import json
import time
import uuid

from src.base.paths import JOIN_USER_DATA_DIR, sanitize_metadata_base

from backend.api.video.services.storage import write_json_file
# 与刮削保存（save.py 写 _poster.jpg / .strm）使用同一套文件名清理规则，保证目录一致

BOOKMARK_VERSION = 1
METADATA_SUBDIR = 'video_Metadata'

# 书签来源
SOURCE_MANUAL = 'manual'      # 用户在播放器里手动创建
SOURCE_EXTERNAL = 'external'  # 由视频同级目录的 <视频名>_bookmarks.json 导入
SOURCE_JOIN = 'join'          # 由 .join 章节文件导入


# ---------- 路径 ----------

def safe_base(video_path):
    """视频路径 → 元数据目录名（去扩展名 + 清理非法字符），与海报/strm 命名一致。"""
    base = os.path.splitext(os.path.basename(video_path or ''))[0]
    return sanitize_metadata_base(base) or 'unknown'


def metadata_dir(username, video_path):
    return os.path.join(JOIN_USER_DATA_DIR, username, METADATA_SUBDIR, safe_base(video_path))


def bookmarks_path(username, video_path):
    """书签 JSON 路径：<元数据目录>/<safe_base>_bookmarks.json"""
    sb = safe_base(video_path)
    return os.path.join(metadata_dir(username, video_path), f'{sb}_bookmarks.json')


# ---------- 索引表 ----------

_SCHEMA = """
CREATE TABLE IF NOT EXISTS video_bookmarks (
    id          TEXT PRIMARY KEY,
    rel_path    TEXT NOT NULL,
    time        REAL NOT NULL,
    end_time    REAL,
    title       TEXT,
    kind        TEXT,
    source      TEXT DEFAULT 'manual',
    created_at  REAL,
    updated_at  REAL
);
CREATE INDEX IF NOT EXISTS idx_vb_rel_path ON video_bookmarks(rel_path);
CREATE INDEX IF NOT EXISTS idx_vb_time ON video_bookmarks(rel_path, time);
"""


def _conn(username):
    from backend.core.base.storage import unified_inventory as ui
    conn = ui.get_conn(username)
    try:
        conn.executescript(_SCHEMA)   # 幂等，旧库首次使用自动补表
        # 旧库补列：早期建的表没有 source（ALTER 会因列已存在报错，忽略即可）
        try:
            cols = {r[1] for r in conn.execute('PRAGMA table_info(video_bookmarks)').fetchall()}
            if 'source' not in cols:
                conn.execute(
                    "ALTER TABLE video_bookmarks ADD COLUMN source TEXT DEFAULT 'manual'")
        except Exception:
            pass
        conn.commit()
    except Exception:
        pass
    return conn


def _index_key(username, video_path):
    """索引用的规范视频键：优先换成 '@<idx>/' 规范形态（失败则原样）。"""
    try:
        from backend.core.core.guaxiao import store as gstore
        return gstore.canonical_video_key(username, video_path)
    except Exception:
        return video_path


def _sync_index(username, video_path, items):
    """把某视频的书签全量写入索引（先删后插），保证与 JSON 一致。"""
    conn = _conn(username)
    rp = _index_key(username, video_path)
    try:
        conn.execute('DELETE FROM video_bookmarks WHERE rel_path = ?', (rp,))
        conn.executemany(
            'INSERT OR REPLACE INTO video_bookmarks'
            ' (id, rel_path, time, end_time, title, kind, source, created_at, updated_at)'
            ' VALUES (?,?,?,?,?,?,?,?,?)',
            [(it.get('id'), rp, float(it.get('time') or 0), it.get('end'),
              it.get('title') or '', it.get('kind') or 'point',
              it.get('source') or SOURCE_MANUAL,
              float(it.get('created_at') or 0), float(it.get('updated_at') or 0))
             for it in items],
        )
        conn.commit()
        return True
    except Exception:
        return False


# ---------- JSON 读写 ----------

def _empty_doc(video_path):
    return {'version': BOOKMARK_VERSION, 'video': video_path, 'updated_at': 0, 'bookmarks': []}


def load_doc(username, video_path):
    path = bookmarks_path(username, video_path)
    if os.path.exists(path):
        try:
            with open(path, 'r', encoding='utf-8') as f:
                doc = json.load(f)
            if isinstance(doc, dict) and isinstance(doc.get('bookmarks'), list):
                return doc
        except Exception:
            pass
    return _empty_doc(video_path)


def list_bookmarks(username, video_path):
    items = load_doc(username, video_path).get('bookmarks') or []
    # 历史数据可能没有 source（2026-09-15 前创建）→ 读出时补默认值，避免前端拿到 null
    for it in items:
        if not it.get('source'):
            it['source'] = SOURCE_MANUAL
    return sorted(items, key=lambda b: float(b.get('time') or 0))


def _save_doc(username, video_path, doc):
    doc['version'] = BOOKMARK_VERSION
    doc['video'] = video_path
    doc['updated_at'] = int(time.time())
    ok = write_json_file(bookmarks_path(username, video_path), doc)
    if ok:
        _sync_index(username, video_path, doc.get('bookmarks') or [])
    return ok


def _norm_item(time_s, title, end=None, kind=None, item_id=None, created_at=None,
               source=SOURCE_MANUAL):
    end_v = None
    if end is not None and end != '':
        try:
            end_v = float(end)
        except (TypeError, ValueError):
            end_v = None
    now = int(time.time())
    if end_v is not None and end_v <= float(time_s):
        end_v = None
    return {
        'id': item_id or str(uuid.uuid4()),
        'time': float(time_s),
        'end': end_v,
        'title': str(title or '').strip()[:100],
        'kind': kind or ('chapter' if end_v is not None else 'point'),
        'source': source or SOURCE_MANUAL,
        'created_at': int(created_at or now),
        'updated_at': now,
    }


# ---------- CRUD ----------

def add(username, video_path, time_s, title='', end=None):
    doc = load_doc(username, video_path)
    item = _norm_item(time_s, title, end)
    doc.setdefault('bookmarks', []).append(item)
    if not _save_doc(username, video_path, doc):
        return None
    return item


def find_by_id(username, bookmark_id):
    """按 id 定位（先查索引，兜底按 JSON 文件名反查）。返回 (rel_path|None, video_path|None)。"""
    conn = _conn(username)
    try:
        row = conn.execute('SELECT rel_path FROM video_bookmarks WHERE id = ?', (bookmark_id,)).fetchone()
    except Exception:
        row = None
    if row:
        rp = row[0] if not hasattr(row, 'keys') else row['rel_path']
        return rp, rp
    # 索引未命中：遍历该用户元数据目录找同名书签文件
    root = os.path.join(JOIN_USER_DATA_DIR, username, METADATA_SUBDIR)
    if os.path.isdir(root):
        for name in os.listdir(root):
            p = os.path.join(root, name, f'{name}_bookmarks.json')
            if not os.path.exists(p):
                continue
            try:
                with open(p, 'r', encoding='utf-8') as f:
                    doc = json.load(f)
            except Exception:
                continue
            for it in doc.get('bookmarks') or []:
                if it.get('id') == bookmark_id:
                    return None, doc.get('video') or name
    return None, None


def update(username, bookmark_id, video_path=None, time_s=None, title=None, end=None):
    _, vp = find_by_id(username, bookmark_id) if not video_path else (None, video_path)
    if not vp:
        return False, '书签不存在'
    doc = load_doc(username, vp)
    hit = None
    for it in doc.get('bookmarks') or []:
        if it.get('id') == bookmark_id:
            hit = it
            break
    if hit is None:
        return False, '书签不存在'
    if time_s is not None:
        try:
            hit['time'] = float(time_s)
        except (TypeError, ValueError):
            pass
    if title is not None:
        hit['title'] = str(title).strip()[:100]
    if end is not None:
        if end == '' or end is False:
            hit['end'] = None
            if hit.get('kind') == 'chapter':
                hit['kind'] = 'point'
        else:
            try:
                ev = float(end)
                hit['end'] = ev if ev > float(hit.get('time') or 0) else None
                hit['kind'] = 'chapter' if hit['end'] is not None else 'point'
            except (TypeError, ValueError):
                pass
    hit['updated_at'] = int(time.time())
    if not _save_doc(username, vp, doc):
        return False, '保存失败'
    return True, hit


def delete(username, bookmark_id, video_path=None):
    _, vp = find_by_id(username, bookmark_id) if not video_path else (None, video_path)
    if not vp:
        return False, '书签不存在'
    doc = load_doc(username, vp)
    before = len(doc.get('bookmarks') or [])
    doc['bookmarks'] = [it for it in (doc.get('bookmarks') or []) if it.get('id') != bookmark_id]
    if len(doc['bookmarks']) == before:
        return False, '书签不存在'
    if not _save_doc(username, vp, doc):
        return False, '删除失败'
    return True, None


# ---------- 维护 ----------

def rebuild_index(username):
    """按元数据目录里的 *_bookmarks.json 重建索引，返回 (扫描视频数, 书签数)。"""
    root = os.path.join(JOIN_USER_DATA_DIR, username, METADATA_SUBDIR)
    videos = 0
    total = 0
    conn = _conn(username)
    try:
        conn.execute('DELETE FROM video_bookmarks')
        conn.commit()
    except Exception:
        pass
    if os.path.isdir(root):
        for name in os.listdir(root):
            p = os.path.join(root, name, f'{name}_bookmarks.json')
            if not os.path.exists(p):
                continue
            try:
                with open(p, 'r', encoding='utf-8') as f:
                    doc = json.load(f)
            except Exception:
                continue
            items = doc.get('bookmarks') or []
            if not items:
                continue
            videos += 1
            total += len(items)
            _sync_index(username, doc.get('video') or name, items)
    return videos, total


def parse_join_text(text):
    """解析非规范 '.join' 章节文件。

    格式（每行一条，CRLF，UTF-8）：
        t:<子文件名>，T:<HH:MM:SS.mmm>-<HH:MM:SS.mmm>
    返回 [{'title', 'start', 'end'}]（秒）。
    """
    def _sec(t):
        m = re.match(r'^(\d+):(\d{2}):(\d{2})(?:\.(\d+))?$', (t or '').strip())
        if not m:
            return None
        h, mi, s, ms = m.group(1), m.group(2), m.group(3), m.group(4) or '0'
        return int(h) * 3600 + int(mi) * 60 + int(s) + float('0.' + ms.ljust(3, '0')[:3])

    out = []
    for line in (text or '').splitlines():
        line = line.strip()
        if not line or not line.startswith('t:'):
            continue
        m = re.match(r'^t:(.*?)[，,]\s*T:\s*([0-9:.]+)\s*-\s*([0-9:.]+)\s*$', line)
        if not m:
            continue
        start, end = _sec(m.group(2)), _sec(m.group(3))
        if start is None:
            continue
        out.append({'title': m.group(1).strip(), 'start': start, 'end': end})
    return out


def import_join_file(username, video_path, join_path):
    """把 '.join' 章节文件并入该视频书签（JSON + 索引）。返回 (新增条数, 总条数)。"""
    try:
        with open(join_path, 'r', encoding='utf-8', errors='replace') as f:
            text = f.read()
    except Exception:
        return 0, 0
    chapters = parse_join_text(text)
    if not chapters:
        return 0, 0
    doc = load_doc(username, video_path)
    items = doc.setdefault('bookmarks', [])
    existing = {(round(float(it.get('time') or 0), 3), (it.get('title') or '')) for it in items}
    added = 0
    for ch in chapters:
        key = (round(ch['start'], 3), ch['title'])
        if key in existing:
            continue
        items.append(_norm_item(ch['start'], ch['title'], ch['end'],
                                kind='chapter', source=SOURCE_JOIN))
        added += 1
    if added and not _save_doc(username, video_path, doc):
        return 0, len(doc.get('bookmarks') or [])
    return added, len(doc.get('bookmarks') or [])


def migrate_legacy_file(username, legacy_name='bookmarks.json', archive_suffix=None):
    """把旧的"单文件全局书签"迁移为每视频 JSON + 索引。

    旧结构：{ video_path: [ {id,time,title,created_at} ] }
    video_path 会按键规范形态（@<idx>/）归一，保证与新索引一致。
    迁移成功后旧文件改名归档（默认 *.migrated_<ts>），不删除数据。
    """
    legacy_path = os.path.join(JOIN_USER_DATA_DIR, username, legacy_name)
    report = {'videos': 0, 'bookmarks': 0, 'archived': '', 'exists': os.path.exists(legacy_path)}
    if not report['exists']:
        return report
    try:
        with open(legacy_path, 'r', encoding='utf-8') as f:
            data = json.load(f)
    except Exception:
        return report
    if not isinstance(data, dict):
        return report
    for raw_key, items in data.items():
        if not isinstance(items, list) or not items:
            continue
        vp = _index_key(username, raw_key)
        doc = load_doc(username, vp)
        exist_ids = {it.get('id') for it in (doc.get('bookmarks') or [])}
        for it in items:
            if not isinstance(it, dict):
                continue
            if it.get('id') in exist_ids:
                continue
            doc.setdefault('bookmarks', []).append(_norm_item(
                it.get('time') or 0, it.get('title') or '',
                it.get('end'), it.get('kind'), it.get('id'), it.get('created_at'),
                source=it.get('source') or SOURCE_MANUAL))
            report['bookmarks'] += 1
        if _save_doc(username, vp, doc):
            report['videos'] += 1
    suffix = archive_suffix or time.strftime('migrated_%Y%m%d_%H%M%S')
    try:
        os.replace(legacy_path, legacy_path + '.' + suffix)
        report['archived'] = legacy_path + '.' + suffix
    except OSError:
        pass
    return report
