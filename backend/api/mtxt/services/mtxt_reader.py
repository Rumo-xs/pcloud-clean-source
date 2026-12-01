"""mtxt reader：解析 .mtxt 文件，提供查询与阅读时的笔记写回。

单一职责：只负责读取与轻量写回，不导入 Flask。

文件物理形态（由文件头 mode 区分）：
- MODE_ZIP_SQLITE: 文件头(16B) + zip 容器，zip 内含 main.db + audio/chN.m4a
- MODE_SQLITE_BLOB: 文件头(16B) + SQLite 数据

zip 模式连接方式：跳过 16B 文件头后用 zipfile 打开，把 main.db 提取到临时文件再 connect。
blob 模式连接方式：自定义文件头会破坏 SQLite 文件头，不能直接 connect 原文件；
  读入内存跳过前 16B，用 conn.deserialize 重建（3.11+），否则回退到临时文件。
"""
from __future__ import annotations

import logging
import os
import sqlite3
import tempfile
import time
import zipfile

from backend.core.core.mtxt.mtxt_format import (
    HEADER_SIZE,
    MODE_SQLITE_BLOB,
    MODE_ZIP_SQLITE,
    init_schema,
    parse_header,
)

_log = logging.getLogger('mtxt_reader')


def _row_to_dict(row: sqlite3.Row, keys: list[str]) -> dict:
    return {k: row[i] for i, k in enumerate(keys)}


class MtxtReader:
    """读取 .mtxt 文件，提供结构化查询与笔记写回。"""

    def __init__(self, file_path: str):
        self.file_path = file_path
        with open(file_path, 'rb') as f:
            head = f.read(HEADER_SIZE)
        self.header = parse_header(head)
        self.mode = self.header['mode']
        self.channels = self.header['channels']
        # zip 模式下保留 ZipFile 句柄，供 get_audio_stream 提取音频用
        self._zip: zipfile.ZipFile | None = None
        # 临时文件路径，close 时清理
        self._tmp_paths: list[str] = []
        self._dirty = False  # 是否有写操作，close 时据此决定是否写回原文件
        self.conn = self._open_connection()
        self.conn.row_factory = sqlite3.Row
        # 幂等迁移：确保旧 v1 文件也具备 v2 表结构（proofreading_history 等）
        init_schema(self.conn)
        self._closed = False
        self._db_tmp_path = self._tmp_paths[-1] if self._tmp_paths else None  # 当前 db 临时文件

    # === 连接建立 ===

    def _open_connection(self) -> sqlite3.Connection:
        if self.mode == MODE_ZIP_SQLITE:
            return self._open_zip()
        if self.mode == MODE_SQLITE_BLOB:
            return self._open_blob()
        raise ValueError(f"不支持的 mode: {self.mode:#x}")

    def _open_zip(self) -> sqlite3.Connection:
        """zip 模式：跳过 16B 文件头，从 zip 中提取 main.db 到临时文件再连接。"""
        self._zip = zipfile.ZipFile(self.file_path, 'r')
        # main.db 优先；兼容旧文件可能叫 db.sqlite
        db_name = 'main.db'
        if db_name not in self._zip.namelist():
            candidates = [n for n in self._zip.namelist() if n.endswith('.db')]
            if not candidates:
                raise ValueError('zip 中未找到 main.db')
            db_name = candidates[0]
        tmp = tempfile.NamedTemporaryFile(suffix='.db', delete=False)
        tmp.close()
        with self._zip.open(db_name) as src, open(tmp.name, 'wb') as dst:
            dst.write(src.read())
        self._tmp_paths.append(tmp.name)
        return sqlite3.connect(tmp.name)

    def _open_blob(self) -> sqlite3.Connection:
        """blob 模式：读入内存，跳过 16B 文件头，写入临时文件再 connect。

        自定义文件头会破坏 SQLite 文件头（"SQLite format 3\\000"），
        所以不能直接 connect 原文件。

        统一使用临时文件方式（而非 :memory: + deserialize），
        确保 close 时 _flush_to_file 能把修改写回原文件。
        """
        with open(self.file_path, 'rb') as f:
            data = f.read()
        db_bytes = data[HEADER_SIZE:]
        tmp = tempfile.NamedTemporaryFile(suffix='.db', delete=False)
        tmp.write(db_bytes)
        tmp.close()
        self._tmp_paths.append(tmp.name)
        return sqlite3.connect(tmp.name)

    # === 元数据 ===

    def get_metadata(self) -> dict:
        return {row[0]: row[1] for row in self.conn.execute('SELECT key, value FROM metadata').fetchall()}

    # === 章节与句子 ===

    def get_chapters(self) -> list[dict]:
        keys = ['id', 'title', 'ord', 'start_ms']
        rows = self.conn.execute('SELECT id, title, ord, start_ms FROM chapters ORDER BY ord').fetchall()
        return [_row_to_dict(r, keys) for r in rows]

    def get_sentences(self, chapter_id: int) -> list[dict]:
        keys = ['id', 'chapter_id', 'paragraph_id', 'ord', 'text',
                'start_ms', 'end_ms', 'highlight', 'proofread', 'original_text']
        rows = self.conn.execute(
            'SELECT id, chapter_id, paragraph_id, ord, text, start_ms, end_ms, '
            'highlight, proofread, original_text '
            'FROM sentences WHERE chapter_id=? ORDER BY ord',
            (chapter_id,),
        ).fetchall()
        return [_row_to_dict(r, keys) for r in rows]

    def get_sentence_at_time(self, time_ms: int) -> dict | None:
        """二分查找当前时间所在的句子。利用 idx_sentences_time 索引。"""
        keys = ['id', 'chapter_id', 'paragraph_id', 'ord', 'text',
                'start_ms', 'end_ms', 'highlight', 'proofread', 'original_text']
        row = self.conn.execute(
            'SELECT id, chapter_id, paragraph_id, ord, text, start_ms, end_ms, '
            'highlight, proofread, original_text '
            'FROM sentences WHERE start_ms <= ? AND end_ms >= ? LIMIT 1',
            (time_ms, time_ms),
        ).fetchone()
        return _row_to_dict(row, keys) if row else None

    # === 段落（v2 新增） ===

    def get_paragraphs(self, chapter_id: int) -> list[dict]:
        """按章节列出段落。"""
        keys = ['id', 'chapter_id', 'ord', 'start_sentence_id',
                'end_sentence_id', 'created_at']
        rows = self.conn.execute(
            'SELECT id, chapter_id, ord, start_sentence_id, end_sentence_id, created_at '
            'FROM paragraphs WHERE chapter_id=? ORDER BY ord',
            (chapter_id,),
        ).fetchall()
        return [_row_to_dict(r, keys) for r in rows]

    def get_sentences_by_paragraph(self, paragraph_id: int) -> list[dict]:
        """按段落列出句子。"""
        keys = ['id', 'chapter_id', 'paragraph_id', 'ord', 'text',
                'start_ms', 'end_ms', 'highlight', 'proofread', 'original_text']
        rows = self.conn.execute(
            'SELECT id, chapter_id, paragraph_id, ord, text, start_ms, end_ms, '
            'highlight, proofread, original_text '
            'FROM sentences WHERE paragraph_id=? ORDER BY ord',
            (paragraph_id,),
        ).fetchall()
        return [_row_to_dict(r, keys) for r in rows]

    def get_paragraph_with_sentences(self, paragraph_id: int) -> dict | None:
        """获取段落及其句子（用于校对面板渲染）。"""
        keys = ['id', 'chapter_id', 'ord', 'start_sentence_id',
                'end_sentence_id', 'created_at']
        row = self.conn.execute(
            'SELECT id, chapter_id, ord, start_sentence_id, end_sentence_id, created_at '
            'FROM paragraphs WHERE id=?',
            (paragraph_id,),
        ).fetchone()
        if not row:
            return None
        para = _row_to_dict(row, keys)
        para['sentences'] = self.get_sentences_by_paragraph(paragraph_id)
        return para

    def get_all_paragraphs_with_sentences(self, chapter_id: int) -> list[dict]:
        """获取章节下所有段落及其句子（一次拉满，供校对面板渲染）。"""
        paras = self.get_paragraphs(chapter_id)
        if not paras:
            # 兼容 v1 无段落：把所有句子合成一个虚拟段落
            sents = self.get_sentences(chapter_id)
            return [{
                'id': None,
                'chapter_id': chapter_id,
                'ord': 0,
                'start_sentence_id': sents[0]['id'] if sents else None,
                'end_sentence_id': sents[-1]['id'] if sents else None,
                'created_at': 0,
                'sentences': sents,
            }]
        # 批量拉句子再按 paragraph_id 分组，避免 N+1 查询
        all_sents = self.get_sentences(chapter_id)
        by_para: dict[int | None, list[dict]] = {}
        for s in all_sents:
            by_para.setdefault(s.get('paragraph_id'), []).append(s)
        for p in paras:
            p['sentences'] = by_para.get(p['id'], [])
        return paras

    def add_paragraph(self, chapter_id: int, ord: int = -1,
                      start_sentence_id: int | None = None,
                      end_sentence_id: int | None = None) -> int:
        """新增段落，返回 paragraph_id。"""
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
        self._dirty = True
        return cur.lastrowid

    def update_paragraph(self, paragraph_id: int,
                         ord: int | None = None,
                         start_sentence_id: int | None = None,
                         end_sentence_id: int | None = None) -> None:
        """更新段落字段，传 None 表示不改。"""
        sets, params = [], []
        if ord is not None:
            sets.append('ord=?')
            params.append(ord)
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
        self._dirty = True

    def delete_paragraph(self, paragraph_id: int) -> None:
        """删除段落（句子保留，paragraph_id 置空）。"""
        self.conn.execute(
            'UPDATE sentences SET paragraph_id=NULL WHERE paragraph_id=?',
            (paragraph_id,),
        )
        self.conn.execute('DELETE FROM paragraphs WHERE id=?', (paragraph_id,))
        self.conn.commit()
        self._dirty = True

    def set_sentence_paragraph(self, sentence_id: int, paragraph_id: int | None) -> None:
        """把句子归属到指定段落（None 解除归属）。"""
        self.conn.execute(
            'UPDATE sentences SET paragraph_id=? WHERE id=?',
            (paragraph_id, sentence_id),
        )
        self.conn.commit()
        self._dirty = True

    def renumber_paragraphs(self, chapter_id: int) -> None:
        """按当前 ord 顺序重新编号段落（删除/合并后调用）。"""
        rows = self.conn.execute(
            'SELECT id FROM paragraphs WHERE chapter_id=? ORDER BY ord, id',
            (chapter_id,),
        ).fetchall()
        for new_ord, row in enumerate(rows):
            self.conn.execute(
                'UPDATE paragraphs SET ord=? WHERE id=?',
                (new_ord, row[0]),
            )
        self.conn.commit()
        self._dirty = True

    # === 校对历史（v2 新增） ===

    def add_proofreading_history(self, sentence_id: int | None, action: str,
                                 original: str | None = None,
                                 replaced: str | None = None,
                                 detail: str | None = None,
                                 source: str = 'manual') -> int:
        """记录一条校对历史。source: manual=人工校对, ai=AI校对。"""
        cur = self.conn.execute(
            'INSERT INTO proofreading_history(sentence_id, action, original, replaced, detail, source, created_at) '
            'VALUES(?, ?, ?, ?, ?, ?, ?)',
            (sentence_id, action, original, replaced, detail, source, int(time.time())),
        )
        self.conn.commit()
        self._dirty = True
        return cur.lastrowid

    def list_proofreading_history(self, limit: int = 200,
                                  offset: int = 0) -> list[dict]:
        """列出校对历史，按时间倒序。"""
        keys = ['id', 'sentence_id', 'action', 'original', 'replaced',
                'detail', 'source', 'created_at']
        rows = self.conn.execute(
            'SELECT id, sentence_id, action, original, replaced, detail, source, created_at '
            'FROM proofreading_history ORDER BY created_at DESC, id DESC LIMIT ? OFFSET ?',
            (limit, offset),
        ).fetchall()
        return [_row_to_dict(r, keys) for r in rows]

    def count_proofreading_history(self) -> int:
        """统计校对历史总数。"""
        row = self.conn.execute(
            'SELECT COUNT(*) FROM proofreading_history'
        ).fetchone()
        return row[0] if row else 0

    # === 句子校对状态（v2 新增） ===

    def set_sentence_proofread(self, sentence_id: int, text: str,
                               original_text: str | None = None) -> None:
        """更新句子文本并标记为已校对。

        - text: 校对后的新文本
        - original_text: 校对前原文，传 None 时若 original_text 已存在则保留，否则自动取当前 text
        """
        # 取当前原文（若调用方未传）
        if original_text is None:
            row = self.conn.execute(
                'SELECT original_text, text FROM sentences WHERE id=?',
                (sentence_id,),
            ).fetchone()
            if row and not row[0]:
                original_text = row[1]  # 用当前文本作为原文（首次校对）
            elif row:
                original_text = row[0]  # 保留已有原文
        self.conn.execute(
            'UPDATE sentences SET text=?, original_text=?, proofread=1 WHERE id=?',
            (text, original_text, sentence_id),
        )
        self.conn.commit()
        self._dirty = True

    # === 音轨与音频 ===

    def get_tracks(self) -> list[dict]:
        keys = ['id', 'name', 'channel_count', 'sample_rate', 'duration_ms', 'is_primary']
        rows = self.conn.execute(
            'SELECT id, name, channel_count, sample_rate, duration_ms, is_primary FROM tracks ORDER BY id'
        ).fetchall()
        return [_row_to_dict(r, keys) for r in rows]

    def get_audio_stream(self, track_id: int, channel_index: int) -> bytes | str:
        """返回音频字节（blob 模式）或 zip 内路径（zip 模式，调用方再自行提取）。"""
        row = self.conn.execute(
            'SELECT file_path, audio_blob FROM audio_files WHERE track_id=? AND channel_index=?',
            (track_id, channel_index),
        ).fetchone()
        if row is None:
            raise KeyError(f'未找到音频: track_id={track_id}, channel_index={channel_index}')
        if self.mode == MODE_SQLITE_BLOB:
            blob = row[1]
            if blob is None:
                raise ValueError(f'音频 BLOB 为空: track_id={track_id}, channel_index={channel_index}')
            return bytes(blob)
        # zip 模式：返回 zip 内路径，由调用方用 zipfile 提取，避免大文件读入内存
        path = row[0]
        if path is None:
            raise ValueError(f'音频路径为空: track_id={track_id}, channel_index={channel_index}')
        return path

    def get_audio_bytes(self, track_id: int, channel_index: int) -> bytes:
        """便捷方法：无论哪种模式都返回音频字节。zip 模式会从 zip 提取并读入内存。"""
        result = self.get_audio_stream(track_id, channel_index)
        if isinstance(result, bytes):
            return result
        if self._zip is None:
            raise RuntimeError('zip 未打开')
        with self._zip.open(result) as f:
            return f.read()

    # === 书签 / 片段 / 批注 ===

    def get_bookmarks(self) -> list[dict]:
        keys = ['id', 'time_ms', 'label', 'color', 'created_at']
        rows = self.conn.execute(
            'SELECT id, time_ms, label, color, created_at FROM bookmarks ORDER BY time_ms'
        ).fetchall()
        return [_row_to_dict(r, keys) for r in rows]

    def get_clips(self) -> list[dict]:
        keys = ['id', 'track_id', 'start_ms', 'end_ms', 'label', 'note', 'created_at']
        rows = self.conn.execute(
            'SELECT id, track_id, start_ms, end_ms, label, note, created_at FROM clips ORDER BY start_ms'
        ).fetchall()
        return [_row_to_dict(r, keys) for r in rows]

    def get_annotations(self, sentence_id: int) -> list[dict]:
        keys = ['id', 'sentence_id', 'content', 'created_at']
        rows = self.conn.execute(
            'SELECT id, sentence_id, content, created_at FROM annotations WHERE sentence_id=? ORDER BY id',
            (sentence_id,),
        ).fetchall()
        return [_row_to_dict(r, keys) for r in rows]

    # === 阅读时写回（笔记 / 校对） ===
    # 所有写方法设置 _dirty=True，close 时据此把临时 db 写回原文件。

    def add_bookmark(self, time_ms: int, label: str, color: str = '#FFD700') -> int:
        cur = self.conn.execute(
            'INSERT INTO bookmarks(time_ms, label, color, created_at) VALUES(?, ?, ?, ?)',
            (time_ms, label, color, int(time.time())),
        )
        self.conn.commit()
        self._dirty = True
        return cur.lastrowid

    def delete_bookmark(self, bm_id: int) -> None:
        self.conn.execute('DELETE FROM bookmarks WHERE id=?', (bm_id,))
        self.conn.commit()
        self._dirty = True

    def add_clip(self, track_id: int, start_ms: int, end_ms: int,
                 label: str = '', note: str = '') -> int:
        cur = self.conn.execute(
            'INSERT INTO clips(track_id, start_ms, end_ms, label, note, created_at) '
            'VALUES(?, ?, ?, ?, ?, ?)',
            (track_id, start_ms, end_ms, label, note, int(time.time())),
        )
        self.conn.commit()
        self._dirty = True
        return cur.lastrowid

    def delete_clip(self, clip_id: int) -> None:
        self.conn.execute('DELETE FROM clips WHERE id=?', (clip_id,))
        self.conn.commit()
        self._dirty = True

    def update_sentence(self, sentence_id: int, text: str | None = None,
                        highlight: int | None = None) -> None:
        """更新句子文本和/或高亮状态。传 None 表示不改该字段。"""
        sets = []
        params = []
        if text is not None:
            sets.append('text=?')
            params.append(text)
        if highlight is not None:
            sets.append('highlight=?')
            params.append(int(highlight))
        if not sets:
            return
        params.append(sentence_id)
        self.conn.execute(f'UPDATE sentences SET {", ".join(sets)} WHERE id=?', params)
        self.conn.commit()
        self._dirty = True

    def toggle_highlight(self, sentence_id: int) -> int:
        """切换高亮，返回新状态（0 或 1）。"""
        row = self.conn.execute(
            'SELECT highlight FROM sentences WHERE id=?', (sentence_id,)
        ).fetchone()
        new_state = 0 if (row and row[0]) else 1
        self.update_sentence(sentence_id, highlight=new_state)
        return new_state

    def update_sentence_text(self, sentence_id: int, text: str) -> None:
        """兼容旧接口。"""
        self.update_sentence(sentence_id, text=text)

    def add_annotation(self, sentence_id: int, content: str) -> int:
        cur = self.conn.execute(
            'INSERT INTO annotations(sentence_id, content, created_at) VALUES(?, ?, ?)',
            (sentence_id, content, int(time.time())),
        )
        self.conn.commit()
        self._dirty = True
        return cur.lastrowid

    # === 关闭与写回 ===

    def _flush_to_file(self) -> None:
        """把修改后的 db 写回原 .mtxt 文件。"""
        if self._db_tmp_path is None:
            _log.error('_flush_to_file: _db_tmp_path is None, 无法写回! mode=%s', hex(self.mode))
            return
        # 先提交并 checkpoint，确保所有数据落盘到临时 db 文件
        try:
            self.conn.commit()
            self.conn.execute('PRAGMA wal_checkpoint(TRUNCATE)')
        except Exception as e:
            _log.warning('_flush_to_file: commit/checkpoint 失败: %s', e)

        # 关闭 db 连接，避免 Windows 下文件被占用
        try:
            self.conn.close()
        except Exception:
            pass

        # 关闭原 zip 句柄，否则 Windows 下 os.replace 会报 WinError 5
        if self._zip is not None:
            try:
                self._zip.close()
            except Exception:
                pass
            self._zip = None

        _log.info('_flush_to_file: 开始写回 mode=%s tmp=%s file=%s',
                  hex(self.mode), self._db_tmp_path, self.file_path)

        if self.mode == MODE_ZIP_SQLITE:
            # 重新打包 zip：main.db（用修改后的临时文件）+ 原有音频文件
            # 需重新打开 zip 读取音频（原句柄已关闭）
            tmp_out = self.file_path + '.tmp_flush'
            with zipfile.ZipFile(tmp_out, 'w', zipfile.ZIP_DEFLATED) as zout:
                zout.write(self._db_tmp_path, 'main.db')
                # 重新打开原文件读音频：此时文件头还没被替换，仍是原 zip
                with zipfile.ZipFile(self.file_path, 'r') as zin:
                    for name in zin.namelist():
                        if name == 'main.db' or name.endswith('.db'):
                            continue
                        zout.writestr(name, zin.read(name))
            # 拼文件头 + 新 zip
            with open(self.file_path, 'rb') as f:
                head = f.read(HEADER_SIZE)
            with open(self.file_path + '.tmp_final', 'wb') as f:
                f.write(head)
                with open(tmp_out, 'rb') as z:
                    f.write(z.read())
            os.replace(self.file_path + '.tmp_final', self.file_path)
            try:
                os.remove(tmp_out)
            except OSError:
                pass
            _log.info('_flush_to_file: zip 模式写回成功')
        elif self.mode == MODE_SQLITE_BLOB:
            # 读临时 db 字节，拼文件头写回
            with open(self._db_tmp_path, 'rb') as f:
                db_bytes = f.read()
            with open(self.file_path, 'rb') as f:
                head = f.read(HEADER_SIZE)
            with open(self.file_path + '.tmp_final', 'wb') as f:
                f.write(head)
                f.write(db_bytes)
            os.replace(self.file_path + '.tmp_final', self.file_path)
            _log.info('_flush_to_file: blob 模式写回成功, db_size=%d', len(db_bytes))
        else:
            _log.error('_flush_to_file: 未知 mode=%s', hex(self.mode))

    def close(self) -> None:
        """关闭连接与 zip，清理临时文件。有写操作时写回原文件。重复调用安全。"""
        if self._closed:
            return
        self._closed = True
        if self._dirty:
            try:
                self._flush_to_file()
            except Exception as e:
                _log.exception('_flush_to_file 写回失败: %s', e)
        try:
            self.conn.close()
        except Exception:
            pass
        if self._zip is not None:
            try:
                self._zip.close()
            except Exception:
                pass
            self._zip = None
        for path in self._tmp_paths:
            try:
                os.unlink(path)
            except OSError:
                pass
        self._tmp_paths.clear()

    def __enter__(self) -> 'MtxtReader':
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()
