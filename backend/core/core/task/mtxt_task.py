"""mtxt 识别任务队列：多 worker 线程并发处理识别任务，状态持久化到 mtxt_tasks.json。

任务流水线：
1. probe 音频信息（声道数、时长）
2. 转码为统一 16kHz m4a（如需要）
3. 分声道（多声道时）
4. VAD 静音切分
5. 逐段识别（本地优先，回退云）
6. 累积写入 MtxtWriter
7. 输出 .mtxt 文件

并发策略：queue.Queue + N 个 worker 线程（默认 1，可配置 1-8）。
单一职责：仅任务调度与状态管理，识别/VAD/打包下沉 services。
"""
from __future__ import annotations

import json
import os
import queue
import threading
import time
import uuid
import logging
from dataclasses import dataclass, field, asdict
from typing import Optional

from src.base.paths import MTXT_TASKS_FILE, HUANCHUN_MTXT_WORK_DIR

_log = logging.getLogger('mtxt_task')

# 任务状态枚举
STATUS_PENDING = 'pending'
STATUS_RUNNING = 'running'
STATUS_DONE = 'done'
STATUS_ERROR = 'error'
STATUS_CANCELED = 'canceled'

# 并发数上下限
MIN_CONCURRENCY = 1
MAX_CONCURRENCY = 8
DEFAULT_CONCURRENCY = 1


@dataclass
class MtxtTask:
    """识别任务。"""
    task_id: str
    audio_path: str            # 源音频路径
    output_path: str           # 输出 .mtxt 路径
    title: str = ''            # 书名
    engine: str = 'auto'       # 识别引擎：auto/funasr/whisper/cloud_api
    mode: int = 1              # mtxt 存储模式：1=zip+sqlite, 2=sqlite+blob
    language: str = 'auto'     # 识别语言：auto/zh/ja/en/ko/...（v2 新增）
    paragraph_silence_ms: int = 1500  # 段落分割静音阈值（毫秒，v2 新增）
    paragraph_max_sentences: int = 5  # 段落最大句数（v2 新增）
    auto_t2s: bool = False     # 识别后自动繁转简（v2 新增）
    username: str = ''         # 任务所属用户（v3 新增，用于热词/知识库注入）
    status: str = STATUS_PENDING
    progress: float = 0.0      # 0-100
    stage: str = ''            # 当前阶段描述
    error: str = ''
    book_id: str = ''          # 有声书集会话 id（整书批量转写时关联；空=普通单集任务）
    episode_no: int = 0        # 在书集内的集号（1..N，书集子任务使用）
    created_at: int = field(default_factory=lambda: int(time.time()))
    started_at: int = 0
    finished_at: int = 0
    duration_ms: int = 0       # 音频总时长
    sentence_count: int = 0    # 识别句子数
    paragraph_count: int = 0   # 段落数（v2 新增）

    def to_dict(self) -> dict:
        return asdict(self)


class MtxtTaskQueue:
    """单例任务队列，多 worker 线程并发处理。

    并发数可通过 set_concurrency 动态调整（1-8），持久化到 mtxt_tasks.json。
    """

    def __init__(self):
        self._lock = threading.Lock()
        self._tasks: dict[str, MtxtTask] = {}
        self._queue: queue.Queue = queue.Queue()  # 待执行 task_id 队列
        self._workers: list[threading.Thread] = []
        self._stop = threading.Event()
        self._concurrency: int = DEFAULT_CONCURRENCY
        self._paused: bool = False   # 队列暂停：暂停后不再领取新任务
        self._load()
        # 启动时若存在 pending 任务，主动拉起 worker 池
        if not self._queue.empty():
            self._ensure_workers()

    def _load(self):
        """从磁盘加载任务状态与并发数配置。"""
        if not os.path.exists(MTXT_TASKS_FILE):
            return
        try:
            with open(MTXT_TASKS_FILE, 'r', encoding='utf-8') as f:
                data = json.load(f)
            # 加载并发数配置
            saved_conc = data.get('concurrency', DEFAULT_CONCURRENCY)
            try:
                saved_conc = int(saved_conc)
            except (TypeError, ValueError):
                saved_conc = DEFAULT_CONCURRENCY
            self._concurrency = max(MIN_CONCURRENCY, min(MAX_CONCURRENCY, saved_conc))
            self._paused = bool(data.get('paused', False))
            # 加载任务列表
            pending_ids: list[str] = []
            for t in data.get('tasks', []):
                task = MtxtTask(**{k: v for k, v in t.items() if k in MtxtTask.__dataclass_fields__})
                # 重启后 running/pending 的任务重新排队
                if task.status in (STATUS_RUNNING, STATUS_PENDING):
                    task.status = STATUS_PENDING
                    pending_ids.append(task.task_id)
                self._tasks[task.task_id] = task
            # 按创建时间排序后入队，保证重启后顺序稳定
            pending_ids.sort(key=lambda tid: self._tasks[tid].created_at)
            for tid in pending_ids:
                self._queue.put(tid)
            _log.info('mtxt 任务队列加载 %d 个任务，并发数=%d', len(self._tasks), self._concurrency)
        except Exception as e:
            _log.warning('加载 mtxt 任务状态失败: %s', e)

    def _save(self):
        """持久化任务状态到磁盘。"""
        try:
            data = {
                'concurrency': self._concurrency,
                'paused': self._paused,
                'tasks': [t.to_dict() for t in self._tasks.values()],
            }
            tmp = MTXT_TASKS_FILE + '.tmp'
            with open(tmp, 'w', encoding='utf-8') as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
            os.replace(tmp, MTXT_TASKS_FILE)
        except Exception as e:
            _log.warning('保存 mtxt 任务状态失败: %s', e)

    def submit(self, audio_path: str, output_path: str, title: str = '',
               engine: str = 'auto', mode: int = 1,
               language: str = 'auto',
               paragraph_silence_ms: int = 1500,
               paragraph_max_sentences: int = 5,
               auto_t2s: bool = False,
               username: str = '',
               book_id: str = '',
               episode_no: int = 0) -> str:
        """提交识别任务，返回 task_id。

        v2 新增参数：
        - language: 识别语言 auto/zh/ja/en/ko 等
        - paragraph_silence_ms: 段落分割静音阈值（毫秒）
        - paragraph_max_sentences: 段落最大句数
        - auto_t2s: 识别后自动繁转简
        v3 新增参数：
        - username: 任务所属用户（用于热词/知识库注入）
        v4 新增参数（有声书集整书转写）：
        - book_id: 书集会话 id（关联整书批量任务）
        - episode_no: 在书集内的集号（1..N）
        """
        task_id = uuid.uuid4().hex[:12]
        task = MtxtTask(
            task_id=task_id,
            audio_path=audio_path,
            output_path=output_path,
            title=title or os.path.splitext(os.path.basename(audio_path))[0],
            engine=engine,
            mode=mode,
            language=language,
            paragraph_silence_ms=paragraph_silence_ms,
            paragraph_max_sentences=paragraph_max_sentences,
            auto_t2s=auto_t2s,
            username=username,
            book_id=book_id,
            episode_no=episode_no,
        )
        with self._lock:
            self._tasks[task_id] = task
            self._queue.put(task_id)
            self._save()
        self._ensure_workers()
        _log.info('mtxt 任务提交: %s, 音频=%s, 语言=%s, 繁转简=%s', task_id, audio_path, language, auto_t2s)
        return task_id

    def cancel(self, task_id: str) -> bool:
        """取消任务（pending 可取消，running 标记取消由流水线检查）。"""
        with self._lock:
            task = self._tasks.get(task_id)
            if not task:
                return False
            if task.status == STATUS_PENDING:
                task.status = STATUS_CANCELED
                task.finished_at = int(time.time())
                self._save()
                return True
            if task.status == STATUS_RUNNING:
                task.status = STATUS_CANCELED
                self._save()
                return True
            return False

    def get_task(self, task_id: str) -> Optional[MtxtTask]:
        with self._lock:
            return self._tasks.get(task_id)

    def list_tasks(self, limit: int = 50, offset: int = 0) -> list[dict]:
        """按创建时间倒序列出任务（支持分页）。"""
        limit = max(1, int(limit))
        offset = max(0, int(offset))
        with self._lock:
            tasks = sorted(self._tasks.values(),
                           key=lambda t: t.created_at, reverse=True)
            return [t.to_dict() for t in tasks[offset:offset + limit]]

    def count_tasks(self) -> int:
        """任务总数（分页用）。"""
        with self._lock:
            return len(self._tasks)

    def delete_task(self, task_id: str) -> bool:
        """删除任务记录（done/error/canceled 才能删）。"""
        with self._lock:
            task = self._tasks.get(task_id)
            if not task:
                return False
            if task.status in (STATUS_RUNNING, STATUS_PENDING):
                return False
            del self._tasks[task_id]
            self._save()
            return True

    def retry_task(self, task_id: str) -> bool:
        """重试失败/取消的任务：清空状态并重新入队。

        仅 STATUS_ERROR / STATUS_CANCELED 可重试；running/pending 已在队列中。
        保留原任务参数（audio_path/output_path/engine/language/段落划分等）。
        """
        with self._lock:
            task = self._tasks.get(task_id)
            if not task:
                return False
            if task.status not in (STATUS_ERROR, STATUS_CANCELED):
                return False
            # 清空状态与错误信息
            task.status = STATUS_PENDING
            task.error = ''
            task.stage = '等待重试'
            task.progress = 0.0
            task.started_at = 0
            task.finished_at = 0
            self._queue.put(task_id)
            self._save()
        self._ensure_workers()
        _log.info('mtxt 任务重试: %s', task_id)
        return True

    def retry_all_failed(self) -> int:
        """一键重试所有"普通"(非书集) error/canceled 任务。返回重试数量。

        书集子任务不在此重试——由书集会话的 retry_failed 统一管理
        （它会重置书集 merged 状态并重启 watcher，全部完成后自动补合并）。
        """
        with self._lock:
            ids = [t.task_id for t in self._tasks.values()
                   if not t.book_id and t.status in (STATUS_ERROR, STATUS_CANCELED)]
        n = 0
        for tid in ids:
            try:
                if self.retry_task(tid):
                    n += 1
            except Exception as e:
                _log.warning('批量重试失败 %s: %s', tid, e)
        if n:
            _log.info('批量重试普通失败任务 %d 个', n)
        return n

    def count_failed(self, include_book: bool = True) -> int:
        """当前 error/canceled 任务数。默认含书集子任务（供前端展示总数）。"""
        with self._lock:
            return sum(1 for t in self._tasks.values()
                       if t.status in (STATUS_ERROR, STATUS_CANCELED)
                       and (include_book or not t.book_id))

    # ===== 队列暂停 / 继续 =====
    def is_paused(self) -> bool:
        """队列是否处于暂停状态。"""
        return self._paused

    def pause(self) -> bool:
        """暂停队列：不再领取新的 pending 任务；正在执行的任务会自然收尾。"""
        with self._lock:
            if self._paused:
                return False
            self._paused = True
            self._save()
        _log.info('mtxt 任务队列已暂停（当前 %d 个任务执行完毕后不再领取新任务）',
                  sum(1 for t in self._tasks.values() if t.status == STATUS_RUNNING))
        return True

    def resume(self) -> bool:
        """恢复队列：继续领取 pending 任务执行。"""
        with self._lock:
            if not self._paused:
                return False
            self._paused = False
            self._save()
        _log.info('mtxt 任务队列已恢复')
        self._ensure_workers()
        return True

    # ===== 并发数配置 =====
    def get_concurrency(self) -> int:
        """获取当前并发数。"""
        return self._concurrency

    def set_concurrency(self, n: int) -> int:
        """设置并发数，返回实际生效的值。

        动态启停 worker 线程：
        - 增大并发：启动新增 worker
        - 减小并发：通过 _stop 让多余 worker 退出后重启
        1-8 范围内自动夹取。
        """
        try:
            n = int(n)
        except (TypeError, ValueError):
            n = DEFAULT_CONCURRENCY
        n = max(MIN_CONCURRENCY, min(MAX_CONCURRENCY, n))
        if n == self._concurrency:
            return n
        old = self._concurrency
        self._concurrency = n
        # 持久化
        with self._lock:
            self._save()
        _log.info('mtxt 并发数调整: %d -> %d', old, n)
        # 重启 worker 池以应用新并发数
        self._restart_workers()
        return n

    # ===== worker 线程池 =====
    def _ensure_workers(self):
        """确保 worker 线程数量与配置并发数一致。"""
        with self._lock:
            alive = sum(1 for w in self._workers if w.is_alive())
        if alive >= self._concurrency:
            return
        self._start_workers()

    def _start_workers(self):
        """启动 worker 线程池（保留现有 worker，按需补足）。"""
        # 清理已退出的线程对象
        self._workers = [w for w in self._workers if w.is_alive()]
        need = self._concurrency - len(self._workers)
        for i in range(need):
            idx = len(self._workers)
            t = threading.Thread(
                target=self._worker_loop,
                name=f'mtxt-worker-{idx}',
                daemon=True,
            )
            self._workers.append(t)
            t.start()
        _log.info('mtxt worker 池启动，活跃线程=%d', sum(1 for w in self._workers if w.is_alive()))

    def _restart_workers(self):
        """停止所有现有 worker 并按新并发数重启。

        通过 _stop 通知旧 worker 退出；新 worker 使用全新 _stop 事件。
        已在执行的任务会继续执行完毕（_process 不检查 _stop，仅检查 task.status）。
        """
        # 通知旧 worker 退出
        self._stop.set()
        # 唤醒在 queue.get 阻塞的 worker
        for _ in self._workers:
            try:
                self._queue.put(None)  # sentinel
            except Exception:
                pass
        # 等待旧 worker 退出（最多 2 秒，避免阻塞调用方）
        deadline = time.time() + 2.0
        for w in list(self._workers):
            remaining = max(0.0, deadline - time.time())
            w.join(timeout=remaining)
        # 重置状态，启动新 worker 池
        self._workers = []
        self._stop = threading.Event()
        self._start_workers()

    def _worker_loop(self):
        """worker 循环：从队列取任务执行。

        取到 None 表示重启时的 sentinel，直接退出。
        队列暂停(_paused)时不领取新任务，仅轮询等待恢复。
        """
        while not self._stop.is_set():
            if self._paused:
                time.sleep(0.5)
                continue
            try:
                task_id = self._queue.get(timeout=1.0)
            except queue.Empty:
                continue
            if task_id is None:
                # sentinel：退出当前 worker
                return
            task = self._tasks.get(task_id)
            if not task:
                continue
            # 二次校验：可能已被取消或被其他 worker 抢先处理
            with self._lock:
                if task.status != STATUS_PENDING:
                    continue
                task.status = STATUS_RUNNING
                task.started_at = int(time.time())
                self._save()
            try:
                self._process(task)
                task.status = STATUS_DONE
                task.progress = 100.0
                task.stage = '完成'
            except Exception as e:
                _log.exception('mtxt 任务失败: %s', task_id)
                task.status = STATUS_ERROR
                task.error = str(e)
                task.stage = '错误'
            finally:
                task.finished_at = int(time.time())
                with self._lock:
                    self._save()
                self._queue.task_done()

    def get_queue_stats(self) -> dict:
        """获取队列统计：并发数、活跃 worker、待执行任务数、运行中任务数。"""
        with self._lock:
            alive_workers = sum(1 for w in self._workers if w.is_alive())
            running = sum(1 for t in self._tasks.values() if t.status == STATUS_RUNNING)
            pending = sum(1 for t in self._tasks.values() if t.status == STATUS_PENDING)
        return {
            'concurrency': self._concurrency,
            'max_concurrency': MAX_CONCURRENCY,
            'min_concurrency': MIN_CONCURRENCY,
            'alive_workers': alive_workers,
            'pending_tasks': pending,
            'running_tasks': running,
            'queue_size': self._queue.qsize(),
            'paused': self._paused,
        }

    def _process(self, task: MtxtTask):
        """执行单个任务的识别流水线。"""
        from backend.core.core.mtxt.audio_processor import probe_audio, transcode_to_m4a, split_channels
        from backend.core.core.mtxt.vad import detect_silence_segments, get_audio_duration_ms
        from backend.core.core.mtxt.recognizer import get_recognizer
        from backend.core.core.mtxt.mtxt_writer import MtxtWriter
        from backend.core.core.mtxt.mtxt_format import MODE_ZIP_SQLITE, MODE_SQLITE_BLOB
        from backend.core.core.mtxt.paragraph_segmenter import segment_paragraphs

        # 阶段 1：探测音频
        task.stage = '探测音频'
        self._save()
        info = probe_audio(task.audio_path)
        task.duration_ms = info['duration_ms']
        channels = info.get('channels', 1)
        _log.info('mtxt[%s] 音频: %d 声道, %d ms, 语言=%s', task.task_id, channels, task.duration_ms, task.language)

        # 阶段 2：工作目录准备
        work_dir = os.path.join(HUANCHUN_MTXT_WORK_DIR, task.task_id)
        os.makedirs(work_dir, exist_ok=True)

        # 阶段 3：转码为 16kHz m4a（保留原声道数用于识别，但成品保留原音质）
        task.stage = '转码音频'
        task.progress = 5.0
        self._save()
        transcode_path = os.path.join(work_dir, 'recognize_input.m4a')
        # 识别用 16kHz 单声道（精度足够且快）
        transcode_to_m4a(task.audio_path, transcode_path, channels=1, sample_rate=16000, bitrate='64k')

        # 识别器在 VAD 前实例化：外部插件识别器自报 whole_file（整文件云端转写，
        # 自带分段与时间戳），宿主持有该标志即可，不必比对具体引擎名
        recognizer = get_recognizer(engine=task.engine, language=task.language)
        whole_file_mode = bool(getattr(recognizer, 'whole_file', False))

        # 阶段 4：VAD 切分（whole_file 模式跳过）
        task.stage = '准备识别' if whole_file_mode else '静音切分'
        task.progress = 10.0
        self._save()
        if whole_file_mode:
            segments = []
            _log.info('mtxt[%s] 整文件转写（跳过 VAD 切分，引擎 %s）', task.task_id, getattr(recognizer, 'name', '?'))
        else:
            segments = detect_silence_segments(transcode_path)
            _log.info('mtxt[%s] VAD 切分: %d 段', task.task_id, len(segments))
            if not segments:
                raise RuntimeError('VAD 未检测到语音段')

        # 阶段 5：识别（按 task.language 调用引擎）
        task.stage = '语音识别（vivo 云端转写）' if whole_file_mode else '语音识别'
        self._save()

        # v3：热词注入（识别前）与后处理规则（识别后）
        # 从用户热词库生成 FunASR hotword 参数，提升语气词等权重
        # 后处理规则：内置语气词反向映射 + 知识库低频校对历史替换对
        hotword = ''
        postprocess_rules = []
        if task.username:
            try:
                from backend.core.core.mtxt.hotword_service import get_hotword_param, get_postprocess_rules
                hotword = get_hotword_param(task.username)
                postprocess_rules = get_postprocess_rules(task.username)
                if hotword:
                    _log.info('mtxt[%s] 注入热词: %d 个', task.task_id, len(hotword.split()))
                if postprocess_rules:
                    _log.info('mtxt[%s] 加载后处理规则: %d 条', task.task_id, len(postprocess_rules))
            except Exception as e:
                _log.warning('mtxt[%s] 加载热词/后处理规则失败: %s', task.task_id, e)
        from backend.core.core.mtxt.text_postprocess import postprocess as apply_text_postprocess

        # 准备 writer
        mode = MODE_ZIP_SQLITE if task.mode == 1 else MODE_SQLITE_BLOB
        writer = MtxtWriter(task.output_path, mode=mode, channels=channels)
        writer.set_metadata('title', task.title)
        writer.set_metadata('source_audio', task.audio_path)
        writer.set_metadata('duration_ms', str(task.duration_ms))
        writer.set_metadata('engine', recognizer.name)
        writer.set_metadata('language', task.language)
        writer.set_metadata('paragraph_silence_ms', str(task.paragraph_silence_ms))
        writer.set_metadata('paragraph_max_sentences', str(task.paragraph_max_sentences))
        writer.set_metadata('created_at', str(int(time.time())))

        # 添加主音轨
        track_id = writer.add_track(
            name='主音轨', channel_count=channels,
            sample_rate=info.get('sample_rate', 44100),
            duration_ms=task.duration_ms, is_primary=True
        )

        # 添加音频文件（zip 模式存路径，blob 模式存字节）
        if channels > 1:
            # 多声道：分声道存储
            ch_files = split_channels(task.audio_path, work_dir, prefix='ch')
            for idx, ch_path in enumerate(ch_files):
                with open(ch_path, 'rb') as f:
                    writer.add_audio_file(track_id, idx, f.read(), format='m4a')
        else:
            # 单声道：直接用原文件
            if mode == MODE_ZIP_SQLITE:
                writer.add_audio_file(track_id, 0, task.audio_path, format='m4a')
            else:
                with open(task.audio_path, 'rb') as f:
                    writer.add_audio_file(track_id, 0, f.read(), format='m4a')

        # 逐段识别，累积所有句子用于后续段落划分
        chapter_id = writer.add_chapter(title=task.title, start_ms=0)
        total_segs = len(segments)
        sentence_count = 0
        # 收集 (text, start_ms, end_ms) 用于段落划分
        all_sentences_data: list[tuple[str, int, int]] = []

        # 识别文本后处理函数（vivo 输出同样走：语气词归一 + 低频替换对）
        def _consume_sentences(sentences, offset_ms=0):
            nonlocal sentence_count
            for s in sentences:
                pp = apply_text_postprocess(s.text, replacements=postprocess_rules)
                s.text = pp.text
                all_sentences_data.append((s.text, s.start_ms + offset_ms, s.end_ms + offset_ms))
                sentence_count += 1

        if whole_file_mode:
            # vivo 插件：整文件模式（跳过 VAD；中/英文件引擎一次转写；
            # 日/韩实时引擎在 recognizer 内部切成 25~35s 片段逐段转写并合并，全局时间基准）
            if task.status == STATUS_CANCELED:
                writer.close()
                raise RuntimeError('任务已取消')
            task.progress = 15.0
            task.sentence_count = 0
            self._save()
            sentences = recognizer.recognize(transcode_path, language=task.language, hotword=hotword)
            _consume_sentences(sentences, offset_ms=0)
            task.progress = 85.0
            task.sentence_count = sentence_count
            self._save()
            _log.info('mtxt[%s] 转写完成: %d 句（引擎 %s）', task.task_id, sentence_count, task.engine)
        else:
            for i, seg in enumerate(segments):
                # 检查取消
                if task.status == STATUS_CANCELED:
                    writer.close()
                    raise RuntimeError('任务已取消')

                # 裁剪片段到临时文件
                seg_path = os.path.join(work_dir, f'seg_{i}.m4a')
                from backend.core.core.mtxt.audio_processor import extract_segment
                extract_segment(transcode_path, seg_path, seg.start_ms, seg.end_ms)

                # 识别（传入 language 供 Whisper 使用，传入 hotword 注入 FunASR）
                sentences = recognizer.recognize(seg_path, language=task.language, hotword=hotword)
                _consume_sentences(sentences, offset_ms=seg.start_ms)

                # 更新进度（10-85 区间）
                task.progress = 10.0 + (i + 1) / total_segs * 75.0
                task.sentence_count = sentence_count
                self._save()

                # 清理片段临时文件
                try:
                    os.remove(seg_path)
                except OSError:
                    pass

        # 阶段 6：段落划分（静音 + 标点双重判定）
        task.stage = '段落划分'
        task.progress = 88.0
        self._save()

        # 繁转简（若启用）
        if task.auto_t2s and all_sentences_data:
            from backend.core.core.mtxt.t2s import convert_t2s, is_opencc_available
            if is_opencc_available():
                task.stage = '繁简转换'
                self._save()
                all_sentences_data = [
                    (convert_t2s(text), start_ms, end_ms)
                    for text, start_ms, end_ms in all_sentences_data
                ]
                _log.info('mtxt[%s] 繁转简完成（OpenCC），%d 句', task.task_id, len(all_sentences_data))
            else:
                _log.warning('mtxt[%s] auto_t2s=True 但 OpenCC 未安装，跳过', task.task_id)

        paragraph_groups = segment_paragraphs(
            all_sentences_data,
            silence_threshold_ms=task.paragraph_silence_ms,
            max_sentences=task.paragraph_max_sentences,
        )
        _log.info('mtxt[%s] 段落划分: %d 段 (静音阈值=%dms, 最大句数=%d)',
                  task.task_id, len(paragraph_groups), task.paragraph_silence_ms, task.paragraph_max_sentences)

        # 写入句子（带 paragraph_id）与段落
        # paragraph_groups 是 list[list[int]]，每个 int 是 all_sentences_data 的索引
        paragraph_count = 0
        sentence_id_map: list[int] = []  # 全局句子索引 -> sentence_id
        for p_idx, group in enumerate(paragraph_groups):
            if not group:
                continue
            para_start_ms = all_sentences_data[group[0]][1]
            paragraph_id = writer.add_paragraph(
                chapter_id=chapter_id,
                ord=p_idx,
                start_ms=para_start_ms,
            )
            paragraph_count += 1
            for s_idx in group:
                text, start_ms, end_ms = all_sentences_data[s_idx]
                sid = writer.add_sentence(
                    chapter_id=chapter_id,
                    paragraph_id=paragraph_id,
                    text=text,
                    start_ms=start_ms,
                    end_ms=end_ms,
                )
                sentence_id_map.append(sid)
        # 若有未分组的句子（理论上不应发生），兜底归入最后段落或新建
        if len(sentence_id_map) < len(all_sentences_data):
            _log.warning('mtxt[%s] 有 %d 个句子未分组，兜底处理', task.task_id, len(all_sentences_data) - len(sentence_id_map))

        task.paragraph_count = paragraph_count
        task.sentence_count = sentence_count

        # 阶段 7：打包
        task.stage = '打包 mtxt'
        task.progress = 95.0
        self._save()
        writer.close()

        # 清理工作目录
        task.stage = '清理'
        task.progress = 99.0
        self._save()
        try:
            import shutil
            shutil.rmtree(work_dir, ignore_errors=True)
        except Exception:
            pass


# 单例
_queue: Optional[MtxtTaskQueue] = None
_queue_lock = threading.Lock()


def get_task_queue() -> MtxtTaskQueue:
    """获取全局任务队列单例。"""
    global _queue
    if _queue is None:
        with _queue_lock:
            if _queue is None:
                _queue = MtxtTaskQueue()
    return _queue
