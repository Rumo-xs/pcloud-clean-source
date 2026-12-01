"""有声书集整书转写服务：目录扫描识别 → 逐集提交任务队列 → 全部完成后合并为单本大书。

设计原则（遵守任务队列规则）：
1. 每集 = 一个独立的 MtxtTask 子任务，统一提交到现有 MtxtTaskQueue —— 由队列按配置的
   并发数调度，本模块不自行并发/排队，不绕过 worker。
2. 单集失败 = 该子任务进入 error，不影响其它集继续转写（队列天然隔离）。
3. 全部子任务进入终态后（done/error/canceled），由会话 watcher 自动触发 merge：
   只合并成功(done)的集，失败的集记入 missing 清单并在结果报告中提示，可单独重试后再次合并。
4. 合并为可重复操作（幂等）：新一次 merge 以当前全部 done 集重新生成目标大书，
   失败集重试成功后再次 merge 即补齐，无需重转整书。

FR-8 合规：本模块属 services 层，不 import Flask；无 db 写操作的 schema 管理。
"""
from __future__ import annotations

import json
import logging
import os
import re
import shutil
import subprocess
import threading
import time
import uuid

from src.base.paths import (
    ARS_BOOKS_FILE,
    BIN_DIR,
    HUANCHUN_MTXT_WORK_DIR,
    user_mtxt_dir,
)
from backend.core.core.task.mtxt_task import (
    get_task_queue,
    STATUS_DONE,
    STATUS_ERROR,
    STATUS_CANCELED,
)

_log = logging.getLogger('mtxt_arsm_book')

# ===== 音频/垃圾文件识别 =====
AUDIO_EXTS = {
    '.mp3', '.m4a', '.wav', '.flac', '.aac', '.ogg', '.opus',
    '.wma', '.ape', '.amr', '.aiff', '.aif',
}
# 无条件忽略的文件扩展名（网盘包常见垃圾）
JUNK_EXTS = {
    '.exe', '.url', '.lnk', '.htm', '.html', '.nfo', '.ini',
    '.jpg', '.jpeg', '.png', '.gif', '.bmp', '.webp', '.ico',
    '.db', '.torrent', '.zip', '.rar', '.7z', '.doc', '.docx', '.xls',
}
# 文件名含这些字样的音频/文件一律视为广告垃圾（大小写不敏感）
JUNK_NAME_MARKS = (
    '寻找老大', '最新网址', '永久网址', '网址发布', '防丢失', '敬请收藏',
    '广告', '推广', '必读', '使用说明', '下载说明', '如何下载', '有声小说下载',
)
# 有声书目录常见的与"集"无关的说明类文本（非音频非垃圾 ext 之外的辅助文件）
AUX_EXTS = {'.txt', '.pdf', '.epub', '.mobi'}

# 顶层目录名中描述"来源/格式/介质"的记号（用于剥离书名/演播者）
DIR_NOISE_TOKENS = {
    'MP3', 'Mp3', 'mp3', 'WAV', 'FLAC', 'M4A', 'AAC', '有声读物', '有声小说',
    '高清', '完整版', '全本', '多人', '单播', '广播剧', '下载',
}
# 顶层目录名里形如 1-30 / 001-225 的"集范围"段
_RANGE_TOKEN = re.compile(r'^\d{1,4}\s*[-~至]\s*\d{1,4}$')
# 集号提取：优先文件名（书名前缀后的数字），兼容 001 / 121 / 12 / 第12集 / 第1回
_FILE_NO_RE = re.compile(r'(\d{1,4})')
_CN_EP_RE = re.compile(r'第\s*(\d{1,4})\s*[集回章节话]')
# 顶层目录名噪音后缀（卷目录常以这些结尾）
_DIR_SUFFIX_MARKS = ('MP3_有声读物', 'MP3有声读物', '有声小说', '有声读物')


def _is_audio_file(name: str) -> bool:
    """音频文件判定：扩展名大小写不敏感，且文件名不含广告字样。"""
    base = os.path.basename(name)
    low = base.lower()
    if any(m in low for m in JUNK_NAME_MARKS):
        return False
    return os.path.splitext(base)[1].lower() in AUDIO_EXTS


def _extract_episode_no(fname: str) -> int | None:
    """从文件名提取集号。返回 int 或 None。"""
    m = _CN_EP_RE.search(fname)
    if m:
        return int(m.group(1))
    stem = os.path.splitext(os.path.basename(fname))[0]
    nums = _FILE_NO_RE.findall(stem)
    if not nums:
        return None
    # 取最后一个数字段（有声书命名几乎总把集号放末尾），长度≤4 且 ≤4 位
    for tok in reversed(nums):
        v = int(tok)
        if v <= 9999:
            return v
    return None


def _split_book_dir_name(dir_name: str) -> tuple[str, str]:
    """从顶层卷目录名解析 (书名, 演播者)。返回空串表示无法确定。

    例：金鳞岂是池中物_1-30_叶倩彤_MP3_有声读物 → ('金鳞岂是池中物', '叶倩彤')
    例：凡人修仙传_天蚕土豆_MP3有声小说 → ('凡人修仙传', '天蚕土豆')
    例：某书_001-225_演播者 → ('某书', '演播者')
    """
    name = dir_name.strip()
    # 去掉常见后缀标记
    for mk in _DIR_SUFFIX_MARKS:
        if name.endswith(mk):
            name = name[: -len(mk)]
            break
    name = name.replace('（', '_').replace('）', '_').replace('(', '_').replace(')', '_')
    tokens = [t.strip(' _-') for t in name.split('_')]
    tokens = [t for t in tokens if t]
    if not tokens:
        return '', ''
    kept: list[str] = []
    for t in tokens:
        if not t:
            continue
        if t in DIR_NOISE_TOKENS:
            continue
        if _RANGE_TOKEN.match(t):
            continue
        if re.fullmatch(r'\d{1,4}', t):  # 纯数字段（如 123）
            continue
        kept.append(t)
    if not kept:
        return tokens[0], ''
    book = kept[0]
    narrator = kept[1] if len(kept) >= 2 else ''
    return book, narrator


def scan_directory(root_dir: str) -> dict:
    """递归扫描有声书集目录，返回结构化清单（只读，不落盘）。

    返回:
    {
      root_dir, book_name, narrator,
      episodes: [{no, number, title, audio_path, file_name, dir_name}...]  # 按集号升序
      count, total_duration_min(估算,0=未知),
      warnings: [str],   # 缺失集/重复集/无法解析序号等提示
      ignored: [{path, reason}]  # 被过滤的垃圾/辅助文件
    }
    """
    if not os.path.isdir(root_dir):
        return {'error': '目录不存在: ' + str(root_dir)}

    audio_files: list[tuple[str, str]] = []   # (abs_path, top_dir_name)
    ignored: list[dict] = []
    top_name = os.path.basename(os.path.normpath(root_dir))
    # 顶层目录名也可能直接给出书名（单层无卷目录的情况）
    top_book, top_narrator = _split_book_dir_name(top_name)

    for dp, dn, fn in os.walk(root_dir):
        # 跳过广告命名的子目录
        dn[:] = [d for d in dn if not any(m in d.lower() for m in JUNK_NAME_MARKS)]
        for f in sorted(fn):
            full = os.path.join(dp, f)
            if _is_audio_file(f):
                rel = os.path.relpath(dp, root_dir)
                first_dir = rel.split(os.sep)[0] if rel != '.' else top_name
                audio_files.append((full, first_dir))
            elif os.path.splitext(f)[1].lower() in JUNK_EXTS or any(
                    m in f.lower() for m in JUNK_NAME_MARKS):
                ignored.append({'path': os.path.relpath(full, root_dir), 'reason': '广告/垃圾文件'})
            elif os.path.splitext(f)[1].lower() in AUX_EXTS:
                ignored.append({'path': os.path.relpath(full, root_dir), 'reason': '说明/文本等辅助文件'})

    # 书名/演播者：优先取首个音频文件名的书名前缀；否则顶层目录名解析
    book_name = ''
    narrator = ''
    episodes: list[dict] = []
    warnings: list[str] = []
    used_nos: dict[int, str] = {}
    auto_no = 1
    for abs_path, first_dir in sorted(audio_files, key=lambda x: x[0].lower()):
        fname = os.path.basename(abs_path)
        no = _extract_episode_no(fname)
        if no is None:
            # 无法解析 → 自然顺序推定编号（标 warning，合并顺序仍以扫描顺序为准）
            no = auto_no
            auto_no += 1
            warnings.append(f'{fname}: 未识别到集号，按目录顺序编号 {no}')
        if no in used_nos:
            warnings.append(f'集号 {no} 重复: {used_nos[no]} 与 {fname}，后者忽略')
            ignored.append({'path': os.path.relpath(abs_path, root_dir), 'reason': '集号重复'})
            continue
        used_nos[no] = fname
        # 书名前缀：从文件名剥掉集号部分后取剩余最长中文前缀
        stem = os.path.splitext(fname)[0]
        m = re.search(r'(\d{1,4})\s*$', stem)
        prefix = stem[: m.start()] if m else stem
        prefix = prefix.strip(' _-·、.')
        if prefix and (not book_name):
            book_name = prefix
        if not book_name and (not top_book == ''):
            pass
        episodes.append({
            'no': no,
            'number': no,
            'title': stem,
            'file_name': fname,
            'audio_path': abs_path,
            'dir_name': first_dir,
        })

    episodes.sort(key=lambda e: e['no'])
    if not book_name:
        book_name = top_book or top_name
    if not narrator and top_narrator:
        narrator = top_narrator

    # 完整性：期望区间 1..max（若集号稀疏但 max 合理）给出缺失报告
    if episodes:
        nums = [e['no'] for e in episodes]
        lo, hi = min(nums), max(nums)
        if hi - lo + 1 > len(nums):
            miss = [i for i in range(lo, hi + 1) if i not in set(nums)]
            if len(miss) <= 400:
                warnings.append(f'检测到缺失集号 {len(miss)} 个: {miss[:20]}' + ('...' if len(miss) > 20 else ''))
        if len(set(nums)) < len(nums):
            warnings.append('存在重复集号，请检查源目录')

    return {
        'root_dir': root_dir,
        'book_name': book_name or top_name,
        'narrator': narrator,
        'episodes': episodes,
        'count': len(episodes),
        'warnings': warnings,
        'ignored': ignored,
    }


# ===== 书集会话存储 =====

class ArsmBookStore:
    """书集会话存储与编排（线程安全，持久化到 ARS_BOOKS_FILE）。"""

    def __init__(self):
        self._lock = threading.Lock()
        self._books: dict[str, dict] = {}
        self._watchers: dict[str, threading.Thread] = {}
        self._load()
        # 启动补跑：加载所有子任务已终态但未合并（或转写中）的会话
        self._ensure_auto_watchers()

    # ---- 存储 ----
    def _load(self):
        if not os.path.exists(ARS_BOOKS_FILE):
            return
        try:
            with open(ARS_BOOKS_FILE, 'r', encoding='utf-8') as f:
                data = json.load(f)
            for b in data.get('books', []):
                if isinstance(b, dict) and b.get('book_id'):
                    self._books[b['book_id']] = b
        except Exception as e:
            _log.warning('加载书集会话失败: %s', e)

    def _save(self):
        try:
            data = {'books': list(self._books.values())}
            tmp = ARS_BOOKS_FILE + '.tmp'
            with open(tmp, 'w', encoding='utf-8') as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
            os.replace(tmp, ARS_BOOKS_FILE)
        except Exception as e:
            _log.warning('保存书集会话失败: %s', e)

    def _touch(self, book: dict):
        book['updated_at'] = int(time.time())
        with self._lock:
            self._save()

    # ---- 查询 ----
    def get(self, book_id: str) -> dict | None:
        with self._lock:
            b = self._books.get(book_id)
            return dict(b) if b else None

    def list_for(self, username: str) -> list[dict]:
        with self._lock:
            return [dict(b) for b in self._books.values() if b.get('username') == username]

    def _recount(self, book: dict) -> None:
        eps = book.get('episodes', [])
        done = sum(1 for e in eps if e.get('status') == 'done')
        err = sum(1 for e in eps if e.get('status') in ('error', 'canceled'))
        pending = sum(1 for e in eps if e.get('status') in ('pending', 'running'))
        not_started = sum(1 for e in eps if e.get('status') == 'not_started')
        book['done_episodes'] = done
        book['error_episodes'] = err
        book['pending_episodes'] = pending
        book['total_episodes'] = len(eps)
        book['submitted_episodes'] = len(eps) - not_started

    # ---- 创建与提交 ----
    def create(self, username: str, scan: dict, *, engine: str = 'auto',
               language: str = 'auto', mode: int = 1, auto_t2s: bool = False,
               output_dir: str = '', concurrency: int = 0,
               limit_first_n: int = 0) -> dict:
        """按扫描清单创建书集会话，并把每一集作为一个 MtxtTask 提交到任务队列。

        concurrency>0 时在提交前设置队列并发数（可选）。
        limit_first_n>0 时只提交前 N 集（试点），其余集保留为 not_started，不排队。
        单集 submit 抛错只记该集 error，不中断整体入队。
        """
        episodes_in = scan.get('episodes', [])
        if not episodes_in:
            raise ValueError('扫描结果为空，没有可转写的音频')
        episodes_in = sorted(episodes_in, key=lambda e: e['no'])
        if limit_first_n and limit_first_n > 0:
            selected = episodes_in[:int(limit_first_n)]
        else:
            selected = list(episodes_in)
        if not selected:
            raise ValueError('试点集数为空')

        book_id = uuid.uuid4().hex[:12]
        book = {
            'book_id': book_id,
            'username': username,
            'root_dir': scan.get('root_dir', ''),
            'book_name': scan.get('book_name', '') or os.path.basename(scan.get('root_dir', '')),
            'narrator': scan.get('narrator', ''),
            'engine': engine,
            'language': language,
            'mode': int(mode),
            'auto_t2s': bool(auto_t2s),
            'status': 'queuing',
            'merged': False,
            'merged_at': 0,
            'final_output': '',
            'created_at': int(time.time()),
            'updated_at': int(time.time()),
            'warnings': scan.get('warnings', []),
            'ignored_count': len(scan.get('ignored', [])),
            'missing_episodes': [],
            'episodes': [],
        }
        self._books[book_id] = book
        self._save()

        q = get_task_queue()
        if concurrency > 0:
            try:
                q.set_concurrency(concurrency)
            except Exception as e:
                _log.warning('书集设置并发失败: %s', e)

        if not output_dir:
            output_dir = user_mtxt_dir(username)
        # 书集成品 = 目录书（_mtxt_书名/NNNN.mtxt + book.json 索引），子任务直接输出到书目录
        safe_book = book['book_name'].strip()
        safe_book = ''.join(c for c in safe_book if c not in r'\/:*?"<>|') or 'book'
        book_dir = os.path.join(output_dir, '_mtxt_' + safe_book)
        try:
            os.makedirs(book_dir, exist_ok=True)
        except OSError as e:
            _log.warning('创建书目录失败 %s: %s', book_dir, e)
        book['book_dir'] = book_dir
        book['book_rel'] = '_mtxt_' + safe_book   # 相对用户 mtxt 目录的展示/阅读路径
        os.makedirs(output_dir, exist_ok=True)

        for ep in episodes_in:
            ep_id = f'{book_id}-ep{ep["no"]:04d}'
            ep_out = os.path.join(book_dir, f'{ep["no"]:04d}.mtxt')
            if ep not in selected:
                book['episodes'].append({
                    'ep_id': ep_id,
                    'no': ep['no'],
                    'title': ep['title'],
                    'audio_path': ep['audio_path'],
                    'output_path': ep_out,
                    'task_id': '',
                    'status': 'not_started',
                    'error': '',
                })
                continue
            try:
                task_id = q.submit(
                    audio_path=ep['audio_path'],
                    output_path=ep_out,
                    title=ep['title'],
                    engine=engine,
                    mode=book['mode'],
                    language=language,
                    auto_t2s=auto_t2s,
                    username=username,
                    book_id=book_id,
                    episode_no=ep['no'],
                )
                book['episodes'].append({
                    'ep_id': ep_id,
                    'no': ep['no'],
                    'title': ep['title'],
                    'audio_path': ep['audio_path'],
                    'output_path': ep_out,
                    'task_id': task_id,
                    'status': 'pending',
                    'error': '',
                })
            except Exception as e:
                _log.warning('书集[%s] 第%s集 入队失败: %s', book_id, ep['no'], e)
                book['episodes'].append({
                    'ep_id': ep_id,
                    'no': ep['no'],
                    'title': ep['title'],
                    'audio_path': ep['audio_path'],
                    'output_path': ep_out,
                    'task_id': '',
                    'status': 'error',
                    'error': '入队失败: %s' % e,
                })

        book['status'] = 'transcribing'
        self._recount(book)
        self._save()
        
        # === 统一库存双写：有声小说书籍注册 ===
        try:
            from backend.core.base.storage import unified_inventory as ui
            
            # 计算总音频文件大小
            total_audio_size = sum(
                os.path.getsize(ep['audio_path']) 
                for ep in episodes_in 
                if os.path.exists(ep['audio_path'])
            )
            
            ui.batch_upsert_unified(
                username=username,
                domain='audio',
                records=[{
                    'rel_path': book_dir,  # 书籍目录作为相对路径
                    'name': book['book_name'],
                    'title': book['book_name'],
                    'author': book.get('narrator', ''),
                    'size': total_audio_size,
                    'mtime': int(time.time()),
                    'format': 'mtxt',
                    'type_specific_meta': {
                        'episode_count': len(episodes_in),
                        'selected_episodes': len(selected),
                        'engine': engine,
                        'language': language,
                        'mode': mode,
                        'auto_t2s': auto_t2s,
                        'created_at': int(time.time()),
                    },
                }]
            )
            _log.info(f"📚 有声小说已记录到统一库存: {book['book_name']} ({len(episodes_in)} 集)")
        except Exception as e:
            _log.warning(f"⚠️ 统一库存双写失败: {e}")
        
        _log.info('书集[%s] 创建完成: %s, 提交 %d/%d 集(试点 %d)，并发由队列控制',
                  book_id, book['book_name'], sum(1 for e in book['episodes'] if e.get('status') in ('pending',)),
                  len(book['episodes']), limit_first_n)
        self._start_watcher(book_id)
        return self.get(book_id)

    # ---- 会话 watcher ----
    def _start_watcher(self, book_id: str):
        with self._lock:
            if self._watchers.get(book_id) and self._watchers[book_id].is_alive():
                return
            t = threading.Thread(target=self._watch_loop, args=(book_id,),
                                 name=f'arsm-watch-{book_id}', daemon=True)
            self._watchers[book_id] = t
            t.start()

    def _ensure_auto_watchers(self):
        for book_id in list(self._books.keys()):
            b = self._books[book_id]
            if b.get('merged'):
                continue
            if b.get('status') in ('transcribing', 'merging', 'queuing'):
                self._start_watcher(book_id)

    def _watch_loop(self, book_id: str):
        """轮询子任务状态；全部终态后生成目录书（_mtxt_书名 + book.json），完成后退出。"""
        while True:
            with self._lock:
                book = self._books.get(book_id)
                if not book:
                    return
                if book.get('merged') or book.get('finalized'):
                    return
            self._sync_from_queue(book)
            eps = book.get('episodes', [])
            active = [e for e in eps if e.get('status') != 'not_started']
            if active and all(e.get('status') in ('done', 'error', 'canceled') for e in active):
                # 已提交的子任务全部终态 → 若有成功集则生成目录书，否则标记失败收尾
                if not any(e.get('status') == 'done' for e in active):
                    book['status'] = 'failed'
                    book['missing_episodes'] = [e['no'] for e in active
                                                if e.get('status') in ('error', 'canceled')]
                    book['merged_episodes'] = 0
                    self._touch(book)
                    _log.warning('书集[%s] 无成功转写集，标记失败（可重试失败集）', book_id)
                else:
                    try:
                        self._finalize_book_dir(book_id)
                    except Exception:
                        _log.exception('书集[%s] 目录书生成失败', book_id)
                return
            time.sleep(3.0)

    def _sync_from_queue(self, book: dict):
        """把队列中各子任务的最新状态同步回会话（队列是权威源）。

        支持双向同步：任务在队列被手动重试后（error→pending/running）也会回写，
        保证书集视图与「任务列表」逐条重试保持一致。
        """
        q = get_task_queue()
        changed = False
        for e in book.get('episodes', []):
            tid = e.get('task_id')
            if not tid:
                continue
            cur = e.get('status')
            if cur == 'not_started':
                continue  # 试点未提交集不参与
            task = q.get_task(tid)
            if task is None:
                # 任务记录被删除（或重启后丢失）→ 仅未终态的任务视为终止
                if cur in ('pending', 'running'):
                    e['status'] = 'error'
                    e['error'] = '任务记录不存在（可能被删除）'
                    changed = True
                continue
            if task.status == STATUS_DONE:
                if cur != 'done':
                    # 书集已合并后又出现新完成的子任务（如手动重试补跑完成）→ 标记落后，需重新合并补齐
                    if book.get('merged'):
                        book['merge_outdated'] = True
                    e['status'] = 'done'
                    e['error'] = ''
                    e['output_path'] = task.output_path
                    changed = True
            elif task.status == STATUS_ERROR:
                if cur != 'error':
                    e['status'] = 'error'
                    e['error'] = (task.error or '识别失败')[:500]
                    changed = True
            elif task.status == STATUS_CANCELED:
                if cur != 'canceled':
                    e['status'] = 'canceled'
                    e['error'] = '已取消'
                    changed = True
            else:  # running/pending（含手动重试后回到排队/运行）
                if cur in ('error', 'canceled') or cur != task.status:
                    e['status'] = task.status
                    e['error'] = ''
                    changed = True
        if changed:
            self._recount(book)
            self._touch(book)

    def retry_failed(self, book_id: str) -> dict:
        """把书集中 error/canceled 的子任务重新入队（走队列 retry_task 规则）。"""
        book = self._books.get(book_id)
        if not book:
            raise KeyError('书集不存在')
        q = get_task_queue()
        n = 0
        for e in book.get('episodes', []):
            if e.get('status') in ('error', 'canceled') and e.get('task_id'):
                try:
                    if q.retry_task(e['task_id']):
                        e['status'] = 'pending'
                        e['error'] = ''
                        n += 1
                except Exception as ex:
                    _log.warning('书集[%s] 重试任务 %s 失败: %s', book_id, e.get('task_id'), ex)
        if n:
            book['status'] = 'transcribing'
            book['merged'] = False
            self._recount(book)
            self._save()
            self._start_watcher(book_id)
        return self.get(book_id)

    # ---- 合并 ----
    def merge_now(self, book_id: str) -> dict:
        """手动收尾（幂等）：
        - 目录书(final_type='dir')：重新扫描 done 集并刷新 book.json（补齐缺集）；
        - 旧单文件合并：合并为单一 .mtxt（兼容遗留）。
        """
        with self._lock:
            book = self._books.get(book_id)
            if not book:
                raise KeyError('书集不存在')
        self._sync_from_queue(book)
        if book.get('final_type') == 'dir':
            try:
                self._finalize_book_dir(book_id)
            except Exception as e:
                _log.exception('书集[%s] 刷新目录书失败', book_id)
                raise
            return self.get(book_id)
        try:
            self._run_merge(book_id)
        except Exception as e:
            _log.exception('书集[%s] 手动合并失败', book_id)
            book.pop('merging', None)   # 防止 merging 标志残留卡死后续合并
            book['status'] = 'merge_error'
            book['merge_error'] = str(e)[:500]
            self._touch(book)
            raise
        return self.get(book_id)

    # ---- 目录书（_mtxt_书名 + book.json 索引，替代慢合并）----
    def finalize_book_dir(self, book_id: str) -> dict:
        """手动/自动生成目录书：扫描 done 集，写 book.json 索引。幂等可反复执行。"""
        self._sync_from_queue(self._books.get(book_id) or {})
        self._finalize_book_dir(book_id)
        return self.get(book_id)

    def _finalize_book_dir(self, book_id: str):
        """把全部 done 的子任务成品整理为目录书：每集文件已落在 _mtxt_书名/ 下，
        本方法汇总元数据并写入 book.json（目录索引）。失败/取消集记入 missing，重试成功后重跑本方法即可补齐。"""
        from backend.api.mtxt.services.mtxt_reader import MtxtReader
        with self._lock:
            book = self._books.get(book_id)
            if not book:
                return
            book['merging'] = True   # 复用防重入锁
            book['status'] = 'finalizing'
            self._save()
        try:
            done_eps = [e for e in book.get('episodes', [])
                        if e.get('status') == 'done' and e.get('output_path')
                        and os.path.isfile(e['output_path'])]
            done_eps.sort(key=lambda e: e['no'])
            missing = sorted(e['no'] for e in book.get('episodes', [])
                             if e.get('status') in ('error', 'canceled'))
            book_dir = book.get('book_dir') or os.path.join(
                user_mtxt_dir(book['username']), book.get('book_rel') or '')
            if not os.path.isdir(book_dir):
                os.makedirs(book_dir, exist_ok=True)

            episodes_meta = []
            for e in done_eps:
                meta = {'duration_ms': 0, 'chapter_count': 1, 'engine': '',
                        'sentence_count': 0, 'created_at': book.get('created_at', 0)}
                try:
                    r = MtxtReader(e['output_path'])
                    try:
                        m = r.get_metadata()
                        meta['duration_ms'] = int(m.get('duration_ms') or 0)
                        meta['engine'] = m.get('engine') or ''
                        meta['created_at'] = int(m.get('created_at') or 0)
                        meta['chapter_count'] = len(r.get_chapters())
                        meta['sentence_count'] = (r.conn.execute(
                            'SELECT COUNT(*) FROM sentences').fetchone() or (0,))[0]
                    finally:
                        r.close()
                except Exception as ex:
                    _log.warning('书集[%s] 读取第%s集元数据失败: %s', book_id, e['no'], ex)
                episodes_meta.append({
                    'no': e['no'],
                    'title': e.get('title') or f'第{e["no"]}集',
                    'file': os.path.basename(e['output_path']),
                    'duration_ms': meta['duration_ms'],
                    'sentence_count': meta['sentence_count'],
                    'chapter_count': meta['chapter_count'],
                    'engine': meta['engine'],
                    'created_at': meta['created_at'],
                })

            payload = {
                'type': 'mtxt-book',
                'format_version': 1,
                'book_name': book.get('book_name', ''),
                'narrator': book.get('narrator', ''),
                'engine': book.get('engine', ''),
                'language': book.get('language', 'auto'),
                'created_at': book.get('created_at', int(time.time())),
                'finalized_at': int(time.time()),
                'episodes': episodes_meta,
                'missing': missing,
            }
            index_path = os.path.join(book_dir, 'book.json')
            try:
                tmp = index_path + '.tmp'
                with open(tmp, 'w', encoding='utf-8') as f:
                    json.dump(payload, f, ensure_ascii=False, indent=2)
                if os.path.exists(index_path):
                    try:
                        os.remove(index_path)
                    except OSError:
                        pass
                os.replace(tmp, index_path)
            except Exception as e:
                _log.warning('书集[%s] 写 book.json 失败: %s', book_id, e)

            # 会话收尾（字段沿用 merged 表示“已成书”；final_type 区分目录书）
            book['status'] = 'done'
            book['merged'] = True
            book['merged_at'] = int(time.time())
            book['final_type'] = 'dir'
            book['book_rel'] = book.get('book_rel') or os.path.basename(book_dir)
            book['final_output'] = book['book_rel']      # 目录书：库内相对路径 _mtxt_书名
            book['final_rel'] = book['book_rel']
            book['missing_episodes'] = missing
            book['merged_episodes'] = len(done_eps)
            book.pop('merging', None)
            self._touch(book)
            _log.info('书集[%s] 目录书就绪: %s, %d 集 -> %s (缺 %s)',
                      book_id, book['book_name'], len(done_eps), book_dir,
                      missing if missing else '无')
        except Exception as e:
            _log.exception('书集[%s] 目录书生成异常', book_id)
            book.pop('merging', None)
            book['status'] = 'finalize_error'
            book['merge_error'] = str(e)[:500]
            self._touch(book)
            raise

    def _run_merge(self, book_id: str):
        """执行合并：把 done 的局部 .mtxt 装配为单本大书。在 watcher/调用线程中运行。"""
        with self._lock:
            book = self._books.get(book_id)
            if not book:
                return
            if book.get('merging'):
                return  # 防重入
            book['merging'] = True
            book['status'] = 'merging'
            book.pop('merge_error', None)
            self._save()

        work_root = os.path.join(HUANCHUN_MTXT_WORK_DIR, f'arsm_{book_id}')
        try:
            shutil.rmtree(work_root, ignore_errors=True)
        except Exception:
            pass
        os.makedirs(work_root, exist_ok=True)
        final_path = os.path.join(user_mtxt_dir(book['username']),
                                  f"{book['book_name']}.mtxt")
        tmp_path = final_path + '.tmp'
        done_eps = [e for e in book.get('episodes', []) if e.get('status') == 'done'
                    and e.get('output_path') and os.path.isfile(e['output_path'])]
        done_eps.sort(key=lambda e: e['no'])
        missing = [e['no'] for e in book.get('episodes', [])
                   if e.get('status') in ('error', 'canceled')]
        try:
            if not done_eps:
                raise RuntimeError('没有可合并的成功集（请先重试失败集）')

            from backend.core.core.mtxt.mtxt_writer import MtxtWriter
            from backend.api.mtxt.services.mtxt_reader import MtxtReader

            # 1) 逐集抽取音频并统一拼接音轨
            seg_dir = os.path.join(work_root, 'seg')
            os.makedirs(seg_dir, exist_ok=True)
            audio_parts: list[str] = []
            total_duration_ms = 0
            first_sr = None
            all_same = True
            for e in done_eps:
                reader = MtxtReader(e['output_path'])
                try:
                    tracks = reader.get_tracks()
                    tr = next((t for t in tracks if t.get('is_primary')), tracks[0]) if tracks else None
                    if not tr:
                        raise RuntimeError(f'第{e["no"]}集局部文件无音轨')
                    data = reader.get_audio_bytes(tr['id'], 0)
                    part = os.path.join(seg_dir, f'ep{e["no"]:04d}.bin')
                    with open(part, 'wb') as f:
                        f.write(data)
                    audio_parts.append(part)
                    sr = tr.get('sample_rate') or 0
                    total_duration_ms += tr.get('duration_ms') or 0
                    if first_sr is None:
                        first_sr = sr
                    elif sr and sr != first_sr:
                        all_same = False
                finally:
                    reader.close()

            # 2) 拼接（同参数 → concat 免重编码；异参数 → 先统一转 m4a）
            joined = os.path.join(work_root, 'joined.m4a')
            joined_fmt = 'm4a'
            if all_same:
                # 各集音频与源一致（通常为 mp3 字节）：以 mp3 容器直接 copy 拼接
                joined = os.path.join(work_root, 'joined.mp3')
                joined_fmt = 'mp3'
                self._concat_copy(audio_parts, joined)
            else:
                norm_parts: list[str] = []
                for i, p in enumerate(audio_parts):
                    np_ = os.path.join(seg_dir, f'norm{i}.m4a')
                    self._transcode(p, np_, sr_target=24000)
                    norm_parts.append(np_)
                self._concat_copy(norm_parts, joined)
            j_dur = self._probe_duration_ms(joined)
            j_sr = self._probe_sample_rate(joined)

            # 3) 写目标容器
            writer = MtxtWriter(tmp_path, mode=1, channels=1)
            writer.set_metadata('title', book['book_name'])
            writer.set_metadata('book_name', book['book_name'])
            if book.get('narrator'):
                writer.set_metadata('narrator', book['narrator'])
            writer.set_metadata('engine', book.get('engine', ''))
            writer.set_metadata('language', book.get('language', 'auto'))
            writer.set_metadata('episodes_total', str(book.get('total_episodes', 0)))
            writer.set_metadata('episodes_merged', str(len(done_eps)))
            writer.set_metadata('episodes_missing', ','.join(str(n) for n in missing))
            writer.set_metadata('source_root', book.get('root_dir', ''))
            writer.set_metadata('created_at', str(int(time.time())))
            track_id = writer.add_track('主音轨', 1, sample_rate=j_sr or 24000,
                                        duration_ms=j_dur or total_duration_ms, is_primary=True)
            writer.add_audio_file(track_id, 0, joined, format=joined_fmt)

            # 逐集内容搬运：句子时间戳 + 章节全局偏移
            offset_ms = 0
            global_ord = 0
            for e in done_eps:
                reader = MtxtReader(e['output_path'])
                try:
                    chapters = reader.get_chapters()
                    # 每集通常单章；多章时也全部搬入
                    for ch in chapters:
                        ch_title = f"第{e['no']:03d}集"
                        if e.get('title') and e['title'] != ch.get('title'):
                            ch_title += ' ' + e['title']
                        ch_new_id = self._add_chapter_sql(writer, ch_title, offset_ms, ch.get('ord', 0))
                        paras = reader.get_paragraphs(ch['id'])
                        covered_ids: set[int] = set()
                        if paras:
                            for lp in paras:
                                pid_new = self._add_paragraph_sql(writer, ch_new_id, lp.get('ord', 0))
                                sents = reader.get_sentences_by_paragraph(lp['id'])
                                sids = []
                                for s in sents:
                                    sid = self._add_sentence_sql(
                                        writer, ch_new_id, pid_new, global_ord,
                                        s['text'], (s.get('start_ms') or 0) + offset_ms,
                                        (s.get('end_ms') or 0) + offset_ms,
                                        s.get('highlight', 0), s.get('proofread', 0),
                                        s.get('original_text'))
                                    global_ord += 1
                                    sids.append(sid)
                                    covered_ids.add(s['id'])
                                if sids:
                                    self._update_paragraph_bounds(writer, pid_new, sids[0], sids[-1])
                        # 段落之外的游离句子（异常数据兜底）：按时间序补为无段落句子，避免丢句
                        all_sents = reader.get_sentences(ch['id'])
                        orphans = [s for s in all_sents if s['id'] not in covered_ids]
                        if orphans:
                            orphans.sort(key=lambda s: (s.get('start_ms') or 0))
                            for s in orphans:
                                self._add_sentence_sql(
                                    writer, ch_new_id, None, global_ord,
                                    s['text'], (s.get('start_ms') or 0) + offset_ms,
                                    (s.get('end_ms') or 0) + offset_ms,
                                    s.get('highlight', 0), s.get('proofread', 0),
                                    s.get('original_text'))
                                global_ord += 1
                        else:
                            # 旧文件无段落 → 整章句子平铺
                            sents = reader.get_sentences(ch['id'])
                            for s in sents:
                                self._add_sentence_sql(
                                    writer, ch_new_id, None, global_ord,
                                    s['text'], (s.get('start_ms') or 0) + offset_ms,
                                    (s.get('end_ms') or 0) + offset_ms,
                                    s.get('highlight', 0), s.get('proofread', 0),
                                    s.get('original_text'))
                                global_ord += 1
                        # 更新本章覆盖时长：max(end_ms)
                        ch_end = self._chapter_max_end(reader, ch['id'])
                        offset_ms += ch_end
                finally:
                    reader.close()

            writer.close()
            if os.path.exists(tmp_path):
                os.replace(tmp_path, final_path)
            else:
                raise RuntimeError('合并产物未生成')

            # 4) 会话收尾
            book['status'] = 'done'
            book['merged'] = True
            book['merged_at'] = int(time.time())
            book['merge_outdated'] = False
            book['final_output'] = final_path
            book['missing_episodes'] = missing
            book['merged_episodes'] = len(done_eps)
            book.pop('merging', None)
            self._touch(book)
            _log.info('书集[%s] 合并完成: %s, %d 集 -> %s (缺失 %s)',
                      book_id, book['book_name'], len(done_eps), final_path, missing or '无')
        except Exception as e:
            _log.exception('书集[%s] 合并失败', book_id)
            book.pop('merging', None)
            book['status'] = 'merge_error'
            book['merge_error'] = str(e)[:500]
            self._touch(book)
            raise
        finally:
            try:
                shutil.rmtree(work_root, ignore_errors=True)
                if os.path.exists(tmp_path):
                    os.remove(tmp_path)
            except Exception:
                pass
    # ---- writer 底层直插（merge 专用，保留校对字段） ----
    @staticmethod
    def _add_chapter_sql(writer, title: str, start_ms: int, ord_: int = 0) -> int:
        cur = writer.conn.execute(
            'INSERT INTO chapters(title, ord, start_ms) VALUES(?, ?, ?)',
            (title, ord_, start_ms))
        writer.conn.commit()
        return cur.lastrowid

    @staticmethod
    def _add_paragraph_sql(writer, chapter_id: int, ord_: int = 0) -> int:
        cur = writer.conn.execute(
            'INSERT INTO paragraphs(chapter_id, ord, start_sentence_id, end_sentence_id, created_at) '
            'VALUES(?, ?, 0, 0, ?)', (chapter_id, ord_, int(time.time())))
        writer.conn.commit()
        return cur.lastrowid

    @staticmethod
    def _add_sentence_sql(writer, chapter_id: int, paragraph_id: int | None, ord_: int,
                          text: str, start_ms: int, end_ms: int,
                          highlight: int = 0, proofread: int = 0,
                          original_text: str | None = None) -> int:
        cur = writer.conn.execute(
            'INSERT INTO sentences(chapter_id, paragraph_id, ord, text, start_ms, end_ms, '
            'highlight, proofread, original_text) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?)',
            (chapter_id, paragraph_id, ord_, text, int(start_ms), int(end_ms),
             int(highlight or 0), int(proofread or 0), original_text))
        writer.conn.commit()
        return cur.lastrowid

    @staticmethod
    def _update_paragraph_bounds(writer, paragraph_id: int, start_sid: int, end_sid: int):
        writer.conn.execute(
            'UPDATE paragraphs SET start_sentence_id=?, end_sentence_id=? WHERE id=?',
            (start_sid, end_sid, paragraph_id))
        writer.conn.commit()

    @staticmethod
    def _chapter_max_end(reader, chapter_id: int) -> int:
        try:
            row = reader.conn.execute(
                'SELECT COALESCE(MAX(end_ms),0) FROM sentences WHERE chapter_id=?',
                (chapter_id,)).fetchone()
            return int(row[0]) if row else 0
        except Exception:
            return 0

    # ---- ffmpeg 工具 ----
    @staticmethod
    def _ffmpeg() -> str:
        p = os.path.join(BIN_DIR, 'ffmpeg.exe')
        if not os.path.isfile(p):
            raise RuntimeError('未找到 ffmpeg: ' + p)
        return p

    @classmethod
    def _probe_duration_ms(cls, path: str) -> int:
        p = os.path.join(BIN_DIR, 'ffprobe.exe')
        if not os.path.isfile(p):
            return 0
        try:
            out = subprocess.run(
                [p, '-v', 'error', '-show_entries', 'format=duration',
                 '-of', 'default=noprint_wrappers=1:nokey=1', path],
                capture_output=True, timeout=60, errors='replace')
            return int(float(out.stdout.strip()) * 1000)
        except Exception:
            return 0

    @classmethod
    def _probe_sample_rate(cls, path: str) -> int:
        p = os.path.join(BIN_DIR, 'ffprobe.exe')
        if not os.path.isfile(p):
            return 0
        try:
            out = subprocess.run(
                [p, '-v', 'error', '-select_streams', 'a:0',
                 '-show_entries', 'stream=sample_rate',
                 '-of', 'default=noprint_wrappers=1:nokey=1', path],
                capture_output=True, timeout=60, errors='replace')
            return int(out.stdout.strip())
        except Exception:
            return 0

    @classmethod
    def _concat_copy(cls, parts: list[str], out_path: str):
        """ffmpeg concat demuxer 免重编码拼接（要求各段编码参数一致）。"""
        try:
            if os.path.exists(out_path):
                os.remove(out_path)
        except OSError:
            pass
        list_file = out_path + '.txt'
        try:
            with open(list_file, 'w', encoding='utf-8') as f:
                for p in parts:
                    f.write("file '%s'\n" % p.replace("'", "'\\''"))
            r = subprocess.run(
                [cls._ffmpeg(), '-y', '-f', 'concat', '-safe', '0',
                 '-i', list_file, '-c', 'copy', out_path],
                capture_output=True, timeout=3600, errors='replace')
            if r.returncode != 0 or not os.path.exists(out_path):
                raise RuntimeError('concat 失败: %s' % (r.stderr[-400:] if r.stderr else ''))
        finally:
            try:
                os.remove(list_file)
            except OSError:
                pass

    @classmethod
    def _transcode(cls, in_path: str, out_path: str, sr_target: int = 24000):
        """统一转码为 m4a(AAC 单声道)，保证 concat 参数一致。

        旧输出文件删除失败不致命（ffmpeg -y 会覆盖写入）。
        """
        try:
            if os.path.exists(out_path):
                os.remove(out_path)
        except OSError:
            pass
        r = subprocess.run(
            [cls._ffmpeg(), '-y', '-i', in_path, '-vn', '-ac', '1',
             '-ar', str(sr_target), '-c:a', 'aac', '-b:a', '48k', out_path],
            capture_output=True, timeout=3600, errors='replace')
        if r.returncode != 0 or not os.path.exists(out_path):
            raise RuntimeError('转码失败: %s' % (r.stderr[-400:] if r.stderr else ''))


# ===== 单例 =====
_store: ArsmBookStore | None = None
_store_lock = threading.Lock()


def get_book_store() -> ArsmBookStore:
    """获取书集会话存储单例。"""
    global _store
    if _store is None:
        with _store_lock:
            if _store is None:
                _store = ArsmBookStore()
    return _store
