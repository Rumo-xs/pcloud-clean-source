"""mtxt writer：把识别结果打包成 .mtxt 文件。

单一职责：只负责写入，不解析既有文件、不导入 Flask。
内部用 sqlite3 内存库累积数据，close() 时根据模式序列化：
- MODE_ZIP_SQLITE: zip 容器内含 main.db + audio/chN.m4a
- MODE_SQLITE_BLOB: 纯 SQLite，音频已在 BLOB 中

文件最终形态：build_header(16B) + 数据区。
"""
from __future__ import annotations

import os
import sqlite3
import tempfile
import time
import zipfile

from backend.core.core.mtxt.mtxt_format import (
    MODE_SQLITE_BLOB,
    MODE_ZIP_SQLITE,
    build_header,
    init_schema,
    set_metadata,
)


class MtxtWriter:
    """累积识别结果并打包为 .mtxt 文件。"""

    def __init__(self, output_path: str, mode: int = MODE_ZIP_SQLITE, channels: int = 1):
        if mode not in (MODE_ZIP_SQLITE, MODE_SQLITE_BLOB):
            raise ValueError(f'不支持的 mode: {mode:#x}')
        self.output_path = output_path
        self.mode = mode
        self.channels = channels
        # 内存库累积数据，close 时再序列化到磁盘
        self.conn = sqlite3.connect(':memory:')
        self.conn.execute('PRAGMA journal_mode=MEMORY')
        self.conn.execute('PRAGMA synchronous=OFF')
        init_schema(self.conn)
        # zip 模式下音频文件以 (zip内路径, 本地源路径) 形式暂存，避免把大音频读入内存
        self._audio_files: list[tuple[str, str]] = []
        self._sentence_ord = 0
        self._closed = False

    # === 章节与段落与句子 ===

    def add_chapter(self, title: str, start_ms: int = 0) -> int:
        """添加章节，返回 chapter_id。ord 由插入顺序自动推导。"""
        cur = self.conn.execute(
            'SELECT COALESCE(MAX(ord), -1) + 1 FROM chapters'
        )
        next_ord = cur.fetchone()[0]
        cur = self.conn.execute(
            'INSERT INTO chapters(title, ord, start_ms) VALUES(?, ?, ?)',
            (title, next_ord, start_ms),
        )
        self.conn.commit()
        return cur.lastrowid

    def add_paragraph(self, chapter_id: int, ord: int = -1,
                      start_ms: int = 0,
                      start_sentence_id: int | None = None,
                      end_sentence_id: int | None = None) -> int:
        """添加段落，返回 paragraph_id。

        ord=-1 时自动按插入顺序推导；start_sentence_id/end_sentence_id
        可在添加完句子后用 update_paragraph_bounds 补齐。
        """
        if ord < 0:
            cur = self.conn.execute(
                'SELECT COALESCE(MAX(ord), -1) + 1 FROM paragraphs WHERE chapter_id=?',
                (chapter_id,),
            )
            ord = cur.fetchone()[0]
        cur = self.conn.execute(
            'INSERT INTO paragraphs(chapter_id, ord, start_sentence_id, end_sentence_id, created_at) '
            'VALUES(?, ?, ?, ?, ?)',
            (chapter_id, ord, start_sentence_id, end_sentence_id, int(time.time())),
        )
        self.conn.commit()
        return cur.lastrowid

    def update_paragraph_bounds(self, paragraph_id: int,
                                start_sentence_id: int | None = None,
                                end_sentence_id: int | None = None) -> None:
        """更新段落的起止句子 id（添加完句子后补齐）。"""
        sets = []
        params = []
        if start_sentence_id is not None:
            sets.append('start_sentence_id=?')
            params.append(start_sentence_id)
        if end_sentence_id is not None:
            sets.append('end_sentence_id=?')
            params.append(end_sentence_id)
        if not sets:
            return
        params.append(paragraph_id)
        self.conn.execute(
            f'UPDATE paragraphs SET {", ".join(sets)} WHERE id=?', params
        )
        self.conn.commit()

    def add_sentence(self, chapter_id: int, text: str, start_ms: int, end_ms: int,
                     paragraph_id: int | None = None) -> int:
        """添加句子。为性能考虑，单条直接插入；批量请用 add_sentences。

        v2 新增 paragraph_id 参数，可空表示未分组。
        """
        cur = self.conn.execute(
            'INSERT INTO sentences(chapter_id, paragraph_id, ord, text, start_ms, end_ms, highlight, proofread, original_text) '
            'VALUES(?, ?, ?, ?, ?, ?, 0, 0, NULL)',
            (chapter_id, paragraph_id, self._sentence_ord, text, start_ms, end_ms),
        )
        sid = cur.lastrowid
        self._sentence_ord += 1
        self.conn.commit()
        return sid

    def add_sentences(self, rows: list[tuple]) -> None:
        """批量添加句子，rows 元素为 (chapter_id, text, start_ms, end_ms)
        或 (chapter_id, paragraph_id, text, start_ms, end_ms)。

        用 executemany 提升大批量写入性能；ord 在内部按顺序赋值。
        """
        if not rows:
            return
        # 兼容 4 元组（v1）与 5 元组（v2 带 paragraph_id）
        if len(rows[0]) == 4:
            params = [
                (chapter_id, None, self._sentence_ord + i, text, start_ms, end_ms, 0, 0, None)
                for i, (chapter_id, text, start_ms, end_ms) in enumerate(rows)
            ]
        else:
            params = [
                (chapter_id, paragraph_id, self._sentence_ord + i, text, start_ms, end_ms, 0, 0, None)
                for i, (chapter_id, paragraph_id, text, start_ms, end_ms) in enumerate(rows)
            ]
        self._sentence_ord += len(rows)
        self.conn.executemany(
            'INSERT INTO sentences(chapter_id, paragraph_id, ord, text, start_ms, end_ms, highlight, proofread, original_text) '
            'VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?)',
            params,
        )
        self.conn.commit()

    # === 音轨与音频 ===

    def add_track(self, name: str, channel_count: int, sample_rate: int,
                  duration_ms: int, is_primary: bool = True) -> int:
        cur = self.conn.execute(
            'INSERT INTO tracks(name, channel_count, sample_rate, duration_ms, is_primary) '
            'VALUES(?, ?, ?, ?, ?)',
            (name, channel_count, sample_rate, duration_ms, 1 if is_primary else 0),
        )
        self.conn.commit()
        return cur.lastrowid

    def add_audio_file(self, track_id: int, channel_index: int,
                       audio_path_or_bytes, format: str = 'm4a') -> None:
        """添加音频文件。

        - MODE_ZIP_SQLITE: 仅记录 zip 内路径与本地源路径，close 时一起打包，
          file_path 形如 audio/trackN_chM.m4a，audio_blob 留空。
        - MODE_SQLITE_BLOB: 直接把字节写入 audio_blob，file_path 留空。
        """
        if self.mode == MODE_SQLITE_BLOB:
            if isinstance(audio_path_or_bytes, (bytes, bytearray)):
                blob = bytes(audio_path_or_bytes)
            else:
                with open(audio_path_or_bytes, 'rb') as f:
                    blob = f.read()
            size = len(blob)
            self.conn.execute(
                'INSERT INTO audio_files(track_id, channel_index, file_path, audio_blob, format, size_bytes) '
                'VALUES(?, ?, NULL, ?, ?, ?)',
                (track_id, channel_index, blob, format, size),
            )
            self.conn.commit()
            return

        # zip 模式：audio_path_or_bytes 必须是本地路径
        if isinstance(audio_path_or_bytes, (bytes, bytearray)):
            # 字节输入也支持：先落临时文件再打包
            tmp_path = self.output_path + f'.tmp_audio_{track_id}_{channel_index}.bin'
            with open(tmp_path, 'wb') as f:
                f.write(audio_path_or_bytes)
            src_path = tmp_path
        else:
            src_path = audio_path_or_bytes

        size = os.path.getsize(src_path)
        zip_path = f'audio/track{track_id}_ch{channel_index}.{format}'
        self.conn.execute(
            'INSERT INTO audio_files(track_id, channel_index, file_path, audio_blob, format, size_bytes) '
            'VALUES(?, ?, ?, NULL, ?, ?)',
            (track_id, channel_index, zip_path, format, size),
        )
        self.conn.commit()
        self._audio_files.append((zip_path, src_path))

    # === 书签 / 片段 / 批注 ===

    def add_bookmark(self, time_ms: int, label: str, color: str = '#FFD700') -> int:
        cur = self.conn.execute(
            'INSERT INTO bookmarks(time_ms, label, color, created_at) VALUES(?, ?, ?, ?)',
            (time_ms, label, color, int(time.time())),
        )
        self.conn.commit()
        return cur.lastrowid

    def add_clip(self, track_id: int, start_ms: int, end_ms: int,
                 label: str, note: str) -> int:
        cur = self.conn.execute(
            'INSERT INTO clips(track_id, start_ms, end_ms, label, note, created_at) '
            'VALUES(?, ?, ?, ?, ?, ?)',
            (track_id, start_ms, end_ms, label, note, int(time.time())),
        )
        self.conn.commit()
        return cur.lastrowid

    def add_annotation(self, sentence_id: int, content: str) -> int:
        cur = self.conn.execute(
            'INSERT INTO annotations(sentence_id, content, created_at) VALUES(?, ?, ?)',
            (sentence_id, content, int(time.time())),
        )
        self.conn.commit()
        return cur.lastrowid

    # === 元数据 ===

    def set_metadata(self, key: str, value: str) -> None:
        set_metadata(self.conn, key, value)

    # === 序列化 ===

    def _dump_db_bytes(self) -> bytes:
        """把内存库 dump 成 SQLite 文件字节序列。"""
        # 优先用 Python 3.11+ 的 serialize，否则回退到 backup 到临时文件再读取
        serialize = getattr(self.conn, 'serialize', None)
        if serialize is not None:
            return serialize()
        with tempfile.NamedTemporaryFile(suffix='.db', delete=False) as tf:
            tmp_path = tf.name
        try:
            dst = sqlite3.connect(tmp_path)
            try:
                with dst:
                    self.conn.backup(dst)
            finally:
                dst.close()
            with open(tmp_path, 'rb') as f:
                return f.read()
        finally:
            os.unlink(tmp_path)

    def _write_zip_sqlite(self, header: bytes, db_bytes: bytes) -> None:
        """zip 模式：把 main.db 与音频文件写入 zip，前面拼文件头。"""
        with open(self.output_path, 'wb') as out:
            out.write(header)
            with zipfile.ZipFile(out, 'w', zipfile.ZIP_DEFLATED) as zf:
                zf.writestr('main.db', db_bytes)
                for zip_path, src_path in self._audio_files:
                    zf.write(src_path, zip_path)

    def _write_sqlite_blob(self, header: bytes, db_bytes: bytes) -> None:
        """blob 模式：文件头 + SQLite 数据。"""
        with open(self.output_path, 'wb') as out:
            out.write(header)
            out.write(db_bytes)

    def close(self) -> None:
        """写入文件头 + 数据区，关闭连接。重复调用安全。"""
        if self._closed:
            return
        self._closed = True
        # 默认元数据兜底（调用方未设置时给个合理值）
        existing = {row[0] for row in self.conn.execute('SELECT key FROM metadata').fetchall()}
        if 'created_at' not in existing:
            set_metadata(self.conn, 'created_at', str(int(time.time())))

        header = build_header(self.mode, self.channels)
        db_bytes = self._dump_db_bytes()

        if self.mode == MODE_ZIP_SQLITE:
            self._write_zip_sqlite(header, db_bytes)
        else:
            self._write_sqlite_blob(header, db_bytes)

        self.conn.close()

    def __enter__(self) -> 'MtxtWriter':
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()
