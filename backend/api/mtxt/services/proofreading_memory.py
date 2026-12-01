"""校对记忆服务：按用户全局共享的词级替换映射，跨书复用。

存储结构（JSON 文件）:
{
  "version": 1,
  "entries": [
    {
      "id": "uuid",
      "original": "原词",              # 被校对的词/短语
      "replaced": "替换词",            # 校对后的目标词
      "count": 3,                       # 累计应用次数
      "first_used": 1700000000,         # 首次使用时间戳
      "last_used": 1700000000,          # 最近使用时间戳
      "context": "...",                 # 可选上下文示例
      "source_book": "书名"             # 来源书名
    }
  ]
}

匹配方式：包含匹配（原词作为子串出现在文本中即命中）
- 多个候选时按 count 降序排列
- 替换时记录使用次数，下次匹配时优先推荐高频项

单一职责：仅管理词级替换记忆的 CRUD 与匹配，不涉及 mtxt 文件结构。
"""
from __future__ import annotations

import json
import os
import threading
import time
import uuid
import logging
from dataclasses import dataclass, asdict
from typing import Optional

_log = logging.getLogger('mtxt_proof_memory')


@dataclass
class MemoryEntry:
    """单条校对记忆。"""
    id: str
    original: str
    replaced: str
    count: int = 1
    first_used: int = 0
    last_used: int = 0
    context: str = ''
    source_book: str = ''

    def to_dict(self) -> dict:
        return asdict(self)


class ProofreadingMemory:
    """用户级校对记忆单例。

    每个用户一个独立实例，对应一个 JSON 文件。
    通过 get_memory(username) 获取，避免重复加载。
    """

    _instances: dict[str, 'ProofreadingMemory'] = {}
    _instances_lock = threading.Lock()

    def __init__(self, file_path: str):
        self._file = file_path
        self._lock = threading.RLock()
        self._entries: list[MemoryEntry] = []
        # original 文本 -> entry id 列表，加速包含匹配
        # 注：包含匹配无法用哈希加速，仅用列表缓存 original 字符串避免每次重扫
        self._original_cache: list[str] = []
        self._load()

    @classmethod
    def get_memory(cls, username: str) -> 'ProofreadingMemory':
        """获取指定用户的校对记忆实例（单例）。"""
        from src.base.paths import user_mtxt_proofreading_memory_file
        path = user_mtxt_proofreading_memory_file(username)
        with cls._instances_lock:
            if username not in cls._instances:
                cls._instances[username] = ProofreadingMemory(path)
            return cls._instances[username]

    def _load(self):
        """从磁盘加载记忆。"""
        if not os.path.exists(self._file):
            return
        try:
            with open(self._file, 'r', encoding='utf-8') as f:
                data = json.load(f)
            self._entries = [
                MemoryEntry(
                    id=e.get('id', uuid.uuid4().hex[:12]),
                    original=e['original'],
                    replaced=e['replaced'],
                    count=int(e.get('count', 1)),
                    first_used=int(e.get('first_used', 0)),
                    last_used=int(e.get('last_used', 0)),
                    context=e.get('context', ''),
                    source_book=e.get('source_book', ''),
                )
                for e in data.get('entries', [])
                if e.get('original') and e.get('replaced')
            ]
            self._rebuild_cache()
            _log.info('校对记忆加载 %d 条: %s', len(self._entries), self._file)
        except Exception as e:
            _log.warning('加载校对记忆失败 %s: %s', self._file, e)

    def _save(self):
        """持久化到磁盘。"""
        try:
            os.makedirs(os.path.dirname(self._file), exist_ok=True)
            data = {
                'version': 1,
                'entries': [e.to_dict() for e in self._entries],
            }
            tmp = self._file + '.tmp'
            with open(tmp, 'w', encoding='utf-8') as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
            os.replace(tmp, self._file)
        except Exception as e:
            _log.warning('保存校对记忆失败 %s: %s', self._file, e)

    def _rebuild_cache(self):
        """重建 original 字符串缓存。"""
        self._original_cache = [e.original for e in self._entries]

    # === CRUD ===

    def add(self, original: str, replaced: str,
            context: str = '', source_book: str = '') -> MemoryEntry:
        """新增或更新一条校对记忆。

        若 original 已存在且 replaced 相同，count+1 并更新 last_used；
        若 original 已存在但 replaced 不同，新增一条（同一原词可有多候选）；
        若 original 不存在，新增一条。
        """
        original = original.strip()
        replaced = replaced.strip()
        if not original or not replaced or original == replaced:
            raise ValueError('original 与 replaced 不能为空且不能相同')
        now = int(time.time())
        with self._lock:
            # 查找已存在的同 original + 同 replaced
            for e in self._entries:
                if e.original == original and e.replaced == replaced:
                    e.count += 1
                    e.last_used = now
                    if context and not e.context:
                        e.context = context
                    if source_book and not e.source_book:
                        e.source_book = source_book
                    self._save()
                    return e
            # 新增
            entry = MemoryEntry(
                id=uuid.uuid4().hex[:12],
                original=original,
                replaced=replaced,
                count=1,
                first_used=now,
                last_used=now,
                context=context,
                source_book=source_book,
            )
            self._entries.append(entry)
            self._original_cache.append(original)
            self._save()
            return entry

    def update(self, entry_id: str, original: str = '',
               replaced: str = '') -> bool:
        """更新一条记忆的 original 或 replaced。"""
        with self._lock:
            for e in self._entries:
                if e.id == entry_id:
                    if original.strip():
                        e.original = original.strip()
                    if replaced.strip():
                        e.replaced = replaced.strip()
                    self._rebuild_cache()
                    self._save()
                    return True
            return False

    def delete(self, entry_id: str) -> bool:
        """删除一条记忆。"""
        with self._lock:
            for i, e in enumerate(self._entries):
                if e.id == entry_id:
                    del self._entries[i]
                    self._rebuild_cache()
                    self._save()
                    return True
            return False

    def list_all(self, keyword: str = '') -> list[dict]:
        """列出所有记忆，可选关键词过滤。"""
        with self._lock:
            kw = keyword.strip().lower()
            if not kw:
                return [e.to_dict() for e in self._entries]
            return [
                e.to_dict() for e in self._entries
                if kw in e.original.lower() or kw in e.replaced.lower()
            ]

    # === 匹配 ===

    def find_matches(self, text: str) -> list[dict]:
        """在文本中查找所有命中的校对记忆。

        返回结构：[
          {
            "original": "原词",
            "candidates": [{"id":..., "replaced":..., "count":...}, ...],  # 按 count 降序
            "positions": [start1, start2, ...]  # 在 text 中的所有出现位置
          }
        ]
        包含匹配：original 作为子串出现在 text 中即命中。
        """
        if not text:
            return []
        results: list[dict] = []
        with self._lock:
            # 同一 original 可能有多候选，先按 original 聚合
            original_map: dict[str, list[MemoryEntry]] = {}
            for e in self._entries:
                original_map.setdefault(e.original, []).append(e)

            for original, entries in original_map.items():
                if not original or original not in text:
                    continue
                # 收集所有出现位置
                positions: list[int] = []
                start = 0
                while True:
                    idx = text.find(original, start)
                    if idx < 0:
                        break
                    positions.append(idx)
                    start = idx + len(original)
                if not positions:
                    continue
                # 候选按 count 降序
                candidates = sorted(
                    [{'id': e.id, 'replaced': e.replaced, 'count': e.count,
                      'context': e.context, 'source_book': e.source_book}
                     for e in entries],
                    key=lambda c: c['count'], reverse=True
                )
                results.append({
                    'original': original,
                    'candidates': candidates,
                    'positions': positions,
                })
        return results

    def find_matches_batch(self, texts: list[str]) -> list[list[dict]]:
        """批量匹配多段文本。"""
        return [self.find_matches(t) for t in texts]

    def record_apply(self, original: str, replaced: str,
                     context: str = '', source_book: str = '') -> None:
        """记录一次校对应用（用户接受替换时调用）。"""
        try:
            self.add(original, replaced, context=context, source_book=source_book)
        except ValueError:
            pass
