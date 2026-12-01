"""mtxt 文件格式协议：文件头 + SQLite 表结构定义。

文件物理形态（由文件头 mode 标志区分）：
- MODE_ZIP_SQLITE (0x01): zip 容器，内含 main.db + audio/chN.m4a
- MODE_SQLITE_BLOB (0x02): 纯 SQLite，音频存 BLOB

文件头（16 字节，大端）:
  偏移 0-3:   magic 'MTXT'
  偏移 4:     版本号 (uint8)
  偏移 5:     模式标志 (uint8)
  偏移 6:     保留 (uint8, 0x00)
  偏移 7:     声道数 (uint8)
  偏移 8-15:  创建时间戳 (uint64, unix 秒)

版本历史:
- v1: 初始版本（句子级时间戳、章节、音轨、书签、片段、批注）
- v2: 新增 paragraphs 段落表、proofreading_history 校对历史表

单一职责：仅定义协议常量与表结构 DDL，不做 IO。
"""
from __future__ import annotations

import struct
import time

# === 文件头常量 ===
MAGIC = b'MTXT'
VERSION = 2
HEADER_SIZE = 16

MODE_ZIP_SQLITE = 0x01
MODE_SQLITE_BLOB = 0x02


def build_header(mode: int, channels: int = 1, timestamp: int | None = None) -> bytes:
    """构造 16 字节文件头。"""
    if timestamp is None:
        timestamp = int(time.time())
    # 前 12 字节：magic(4) + ver(1) + mode(1) + reserved(1) + channels(1) + pad(4)
    # 后 4 字节：timestamp（足够用到 2106 年）
    return MAGIC + bytes([VERSION, mode, 0x00, channels]) + b'\x00\x00\x00\x00' + struct.pack('>I', timestamp)


def parse_header(data: bytes) -> dict:
    """解析文件头，返回 {version, mode, channels, timestamp}。"""
    if len(data) < HEADER_SIZE:
        raise ValueError(f'文件头过短: {len(data)} < {HEADER_SIZE}')
    magic = data[:4]
    if magic != MAGIC:
        raise ValueError(f'无效的 magic: {magic!r}')
    version = data[4]
    mode = data[5]
    reserved = data[6]
    channels = data[7]
    timestamp = struct.unpack('>I', data[8:12])[0]
    return {'version': version, 'mode': mode, 'channels': channels, 'timestamp': timestamp}


# === SQLite 表结构 DDL ===
SCHEMA_SQL = """
-- 元数据：单行表
CREATE TABLE IF NOT EXISTS metadata (
    key TEXT PRIMARY KEY,
    value TEXT
);

-- 章节
CREATE TABLE IF NOT EXISTS chapters (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    title TEXT NOT NULL,
    ord INTEGER NOT NULL DEFAULT 0,
    start_ms INTEGER DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_chapters_ord ON chapters(ord);

-- 段落：v2 新增，组织句子的视觉分组
-- 一个段落包含连续多个句子；段落由静音+标点双重判定生成，可手动合并/拆分
CREATE TABLE IF NOT EXISTS paragraphs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    chapter_id INTEGER NOT NULL,
    ord INTEGER NOT NULL DEFAULT 0,           -- 段落顺序
    start_sentence_id INTEGER,                -- 起始句子 id（冗余，便于快速渲染）
    end_sentence_id INTEGER,                  -- 结束句子 id
    created_at INTEGER NOT NULL,
    FOREIGN KEY (chapter_id) REFERENCES chapters(id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_paragraphs_chapter ON paragraphs(chapter_id, ord);

-- 句子（时间戳粒度：句子级）
-- paragraph_id 指向所属段落；v1 文件无此列，由 init_schema 兼容性迁移补齐
CREATE TABLE IF NOT EXISTS sentences (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    chapter_id INTEGER NOT NULL,
    paragraph_id INTEGER,                     -- 所属段落（v2 新增，可空=未分组）
    ord INTEGER NOT NULL DEFAULT 0,
    text TEXT NOT NULL,
    start_ms INTEGER NOT NULL,
    end_ms INTEGER NOT NULL,
    highlight INTEGER DEFAULT 0,              -- 0=普通, 1=高亮划线
    proofread INTEGER DEFAULT 0,              -- 0=未校对, 1=已校对（v2 新增）
    original_text TEXT,                       -- 校对前的原文（v2 新增，用于 diff 对比）
    FOREIGN KEY (chapter_id) REFERENCES chapters(id) ON DELETE CASCADE,
    FOREIGN KEY (paragraph_id) REFERENCES paragraphs(id) ON DELETE SET NULL
);
CREATE INDEX IF NOT EXISTS idx_sentences_chapter ON sentences(chapter_id, ord);
CREATE INDEX IF NOT EXISTS idx_sentences_paragraph ON sentences(paragraph_id, ord);
CREATE INDEX IF NOT EXISTS idx_sentences_time ON sentences(start_ms);

-- 音轨（多声道）
CREATE TABLE IF NOT EXISTS tracks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,           -- 音轨名（如 '主音轨'、'背景音乐'）
    channel_count INTEGER NOT NULL DEFAULT 1,  -- 1=单声道, 2=立体声, >2=全景声
    sample_rate INTEGER DEFAULT 44100,
    duration_ms INTEGER DEFAULT 0,
    is_primary INTEGER DEFAULT 0  -- 1=主朗读轨
);

-- 音频文件（分声道存储）
CREATE TABLE IF NOT EXISTS audio_files (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    track_id INTEGER NOT NULL,
    channel_index INTEGER NOT NULL DEFAULT 0,  -- 声道序号
    file_path TEXT,              -- MODE_ZIP_SQLITE 模式下的 zip 内路径
    audio_blob BLOB,             -- MODE_SQLITE_BLOB 模式下的二进制数据
    format TEXT DEFAULT 'm4a',   -- 音频编码格式
    size_bytes INTEGER DEFAULT 0,
    FOREIGN KEY (track_id) REFERENCES tracks(id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_audio_track ON audio_files(track_id);

-- 时间点书签
CREATE TABLE IF NOT EXISTS bookmarks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    time_ms INTEGER NOT NULL,
    label TEXT,
    color TEXT DEFAULT '#FFD700',
    created_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_bookmarks_time ON bookmarks(time_ms);

-- 音频片段收藏
CREATE TABLE IF NOT EXISTS clips (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    track_id INTEGER,
    start_ms INTEGER NOT NULL,
    end_ms INTEGER NOT NULL,
    label TEXT,
    note TEXT,
    created_at INTEGER NOT NULL,
    FOREIGN KEY (track_id) REFERENCES tracks(id) ON DELETE SET NULL
);
CREATE INDEX IF NOT EXISTS idx_clips_time ON clips(start_ms);

-- 句子批注
CREATE TABLE IF NOT EXISTS annotations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    sentence_id INTEGER NOT NULL,
    content TEXT NOT NULL,
    created_at INTEGER NOT NULL,
    FOREIGN KEY (sentence_id) REFERENCES sentences(id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_annotations_sentence ON annotations(sentence_id);

-- 校对历史：v2 新增，记录每次校对的词级改动
CREATE TABLE IF NOT EXISTS proofreading_history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    sentence_id INTEGER,                      -- 被校对的句子（可空=全局操作）
    action TEXT NOT NULL,                     -- edit/merge/split/replace/t2s/ai_apply/ai_undo
    original TEXT,                            -- 原文片段
    replaced TEXT,                            -- 替换后文本
    detail TEXT,                              -- 附加详情（JSON 字符串）
    source TEXT DEFAULT 'manual',             -- 来源：manual=人工校对, ai=AI校对
    created_at INTEGER NOT NULL,
    FOREIGN KEY (sentence_id) REFERENCES sentences(id) ON DELETE SET NULL
);
CREATE INDEX IF NOT EXISTS idx_proofread_time ON proofreading_history(created_at);
"""

# v1 升级到 v2 的迁移 SQL（对旧文件执行，幂等）
MIGRATION_V1_TO_V2_SQL = [
    "ALTER TABLE sentences ADD COLUMN paragraph_id INTEGER",
    "ALTER TABLE sentences ADD COLUMN proofread INTEGER DEFAULT 0",
    "ALTER TABLE sentences ADD COLUMN original_text TEXT",
]


def init_schema(conn):
    """在已连接的 SQLite 上初始化表结构（含 v1→v2 兼容迁移）。"""
    conn.executescript(SCHEMA_SQL)
    # 兼容旧 v1 文件：sentences 缺 paragraph_id/proofread/original_text 列时补齐
    cols = {row[1] for row in conn.execute('PRAGMA table_info(sentences)').fetchall()}
    if 'paragraph_id' not in cols:
        conn.execute('ALTER TABLE sentences ADD COLUMN paragraph_id INTEGER')
    if 'proofread' not in cols:
        conn.execute('ALTER TABLE sentences ADD COLUMN proofread INTEGER DEFAULT 0')
    if 'original_text' not in cols:
        conn.execute('ALTER TABLE sentences ADD COLUMN original_text TEXT')
    # 兼容旧 v2 文件：proofreading_history 缺 source 列时补齐
    ph_cols = {row[1] for row in conn.execute('PRAGMA table_info(proofreading_history)').fetchall()}
    if 'source' not in ph_cols:
        conn.execute("ALTER TABLE proofreading_history ADD COLUMN source TEXT DEFAULT 'manual'")
    conn.commit()


def set_metadata(conn, key: str, value: str):
    """写入元数据键值对。"""
    conn.execute(
        'INSERT INTO metadata(key, value) VALUES(?, ?) '
        'ON CONFLICT(key) DO UPDATE SET value=excluded.value',
        (key, value)
    )
    conn.commit()


def get_metadata(conn, key: str, default=None):
    """读取元数据键值对。"""
    row = conn.execute('SELECT value FROM metadata WHERE key=?', (key,)).fetchone()
    return row[0] if row else default


def get_all_metadata(conn) -> dict:
    """读取所有元数据。"""
    return {row[0]: row[1] for row in conn.execute('SELECT key, value FROM metadata').fetchall()}
