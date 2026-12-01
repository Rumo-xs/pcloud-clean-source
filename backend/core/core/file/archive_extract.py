"""归档解压逻辑 - extract 操作 + ArchiveManager 核心类"""
import os
import time
import zipfile
import tarfile
import shutil
import threading
import subprocess
import logging
from pathlib import Path
from typing import List, Dict, Optional

from src.base.paths import BIN_DIR
from .archive_create import ArchiveCreateMixin

logger = logging.getLogger('archive_manager')

SUPPORTED_ARCHIVE_EXTS = {
    '.7z', '.zip', '.rar', '.tar', '.gz', '.tgz', '.bz2', '.tbz2',
    '.xz', '.txz', '.zst', '.iso', '.001', '.zipx'
}


class ArchiveTask:
    def __init__(self, task_id: str, task_type: str, source: str, target: str,
                 password: str = '', options: Dict = None):
        self.task_id = task_id
        self.type = task_type
        self.source = source
        self.target = target
        self.password = password
        self.options = options or {}
        self.status = 'pending'
        self.progress = 0.0
        self.message = ''
        self.created_at = time.time()
        self.started_at = None
        self.finished_at = None
        self.error = None
        self._stop_flag = threading.Event()

    def to_dict(self) -> Dict:
        return {
            'id': self.task_id,
            'task_id': self.task_id,
            'task_type': self.type,
            'type': self.type,
            'source': self.source,
            'target': self.target,
            'status': self.status,
            'progress': self.progress,
            'message': self.message,
            'current_file': self.message,
            'error': self.error,
            'created_at': self.created_at,
            'started_at': self.started_at,
            'finished_at': self.finished_at,
        }

    def stop(self):
        self._stop_flag.set()


class ArchiveExtractMixin:
    """归档解压 Mixin

    提供解压功能（7z / zip / tar）。
    依赖组合类提供 self.has_7z() 和 self._7z_path。
    """

    def _do_extract(self, task):
        source = task.source
        target = task.target
        password = task.password

        if not os.path.exists(source):
            task.status = 'error'
            task.error = f'文件不存在: {source}'
            return

        os.makedirs(target, exist_ok=True)
        task.message = '正在准备解压...'
        task.progress = 1.0

        use_7z = self.has_7z()
        ext = Path(source).suffix.lower()

        if use_7z:
            self._extract_7z(task, source, target, password)
        else:
            if ext == '.zip':
                self._extract_zip(task, source, target, password)
            elif ext in ('.tar', '.gz', '.tgz', '.bz2', '.tbz2', '.xz', '.txz'):
                self._extract_tar(task, source, target)
            else:
                task.status = 'error'
                task.error = f'不支持的格式（需要安装7-Zip）: {ext}'
                return

    def _extract_7z(self, task, source: str, target: str, password: str):
        try:
            cmd = [self._7z_path, 'x', source, f'-o{target}', '-y', '-bsp1']
            if password:
                cmd.append(f'-p{password}')
            else:
                cmd.append('-p-')

            task.message = '正在解压...'

            process = subprocess.Popen(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                encoding='utf-8',
                errors='replace'
            )

            for line in process.stdout:
                if task._stop_flag.is_set():
                    process.terminate()
                    task.status = 'stopped'
                    return

                line = line.strip()
                if '%' in line:
                    import re
                    match = re.search(r'(\d+)%', line)
                    if match:
                        try:
                            pct = float(match.group(1))
                            task.progress = max(task.progress, min(pct, 99.0))
                        except ValueError:
                            pass

                if line:
                    task.message = line[-100:]

            process.wait()

            if process.returncode == 0:
                task.progress = 100.0
                task.message = '解压完成'
                task.status = 'completed'
            elif process.returncode == 2 and password:
                task.status = 'error'
                task.error = '密码错误或文件已损坏'
            else:
                task.status = 'error'
                task.error = f'解压失败，退出码: {process.returncode}'

        except Exception as e:
            task.status = 'error'
            task.error = f'解压失败: {str(e)}'
            logger.exception('7z解压失败')

    def _extract_zip(self, task, source: str, target: str, password: str):
        try:
            with zipfile.ZipFile(source, 'r') as zf:
                members = zf.namelist()
                total = len(members)
                for i, member in enumerate(members):
                    if task._stop_flag.is_set():
                        task.status = 'stopped'
                        return
                    try:
                        if password:
                            zf.extract(member, target, pwd=password.encode('utf-8'))
                        else:
                            zf.extract(member, target)
                    except RuntimeError as e:
                        if 'password' in str(e).lower():
                            task.status = 'error'
                            task.error = '需要密码或密码错误'
                            return
                        raise
                    task.progress = 1.0 + (i + 1) / total * 98.0
                    task.message = f'正在解压: {member.split("/")[-1]}'
            task.message = '解压完成'
        except zipfile.BadZipFile:
            task.status = 'error'
            task.error = '无效的ZIP文件'
        except Exception as e:
            task.status = 'error'
            task.error = f'解压失败: {str(e)}'

    def _extract_tar(self, task, source: str, target: str):
        try:
            mode = 'r:*'
            with tarfile.open(source, mode) as tf:
                members = tf.getmembers()
                total = len(members)
                for i, member in enumerate(members):
                    if task._stop_flag.is_set():
                        task.status = 'stopped'
                        return
                    tf.extract(member, target)
                    task.progress = 1.0 + (i + 1) / total * 98.0
                    task.message = f'正在解压: {member.name.split("/")[-1]}'
            task.message = '解压完成'
        except Exception as e:
            task.status = 'error'
            task.error = f'解压失败: {str(e)}'


class ArchiveManager(ArchiveExtractMixin, ArchiveCreateMixin):
    _instance = None
    _lock = threading.Lock()

    def __new__(cls):
        if cls._instance is None:
            with cls._lock:
                if cls._instance is None:
                    cls._instance = super().__new__(cls)
        return cls._instance

    def __init__(self):
        if hasattr(self, '_initialized'):
            return
        self._initialized = True
        self.tasks: Dict[str, ArchiveTask] = {}
        self._tasks_lock = threading.Lock()
        self._thread = None
        self._semaphore = threading.Semaphore(3)
        self._7z_path = self._find_7z()

    def _find_7z(self) -> Optional[str]:
        candidates = [
            os.path.join(BIN_DIR, '7z.exe'),
            os.path.join(BIN_DIR, '7za.exe'),
            os.path.join(BIN_DIR, '7z', '7z.exe'),
            os.path.join(BIN_DIR, '7z', '7za.exe'),
        ]
        for cand in candidates:
            if os.path.exists(cand):
                return cand
        return None

    def has_7z(self) -> bool:
        return self._7z_path is not None

    def get_7z_path(self) -> Optional[str]:
        return self._7z_path

    def get_supported_formats(self) -> Dict:
        formats = {
            'extract': ['.zip', '.tar', '.gz', '.tgz', '.bz2', '.tbz2', '.xz', '.txz'],
            'create': ['.zip', '.tar', '.tar.gz', '.tar.bz2', '.tar.xz'],
            'password_supported': ['.zip', '.7z', '.rar'],
        }
        if self.has_7z():
            formats['extract'] = ['.7z', '.zip', '.rar', '.tar', '.gz', '.tgz', '.bz2',
                                   '.tbz2', '.xz', '.txz', '.zst', '.iso', '.zipx', '.001']
            formats['create'] = ['.7z', '.zip', '.tar', '.tar.gz', '.tar.bz2', '.tar.xz']
            formats['password_supported'] = ['.7z', '.zip', '.rar']
            formats['encryption_methods'] = {
                '.7z': ['AES-256'],
                '.zip': ['ZipCrypto', 'AES-256'],
                '.rar': ['AES-128', 'AES-256']
            }
        return formats

    def is_archive_file(self, filepath: str) -> bool:
        ext = Path(filepath).suffix.lower()
        return ext in SUPPORTED_ARCHIVE_EXTS

    def create_task(self, task_type: str, source: str, target: str,
                    password: str = '', options: Dict = None) -> str:
        import uuid
        task_id = str(uuid.uuid4())[:8]
        task = ArchiveTask(task_id, task_type, source, target, password, options)
        with self._tasks_lock:
            self.tasks[task_id] = task
        self._start_worker(task)
        return task_id

    def _start_worker(self, task: ArchiveTask):
        t = threading.Thread(target=self._run_task, args=(task,), daemon=True)
        t.start()

    def _run_task(self, task: ArchiveTask):
        try:
            self._semaphore.acquire()
            task.status = 'running'
            task.started_at = time.time()

            if task.type == 'extract':
                self._do_extract(task)
            elif task.type == 'create':
                self._do_create(task)
            else:
                task.status = 'error'
                task.error = f'未知任务类型: {task.type}'
        except Exception as e:
            task.status = 'error'
            task.error = str(e)
            logger.exception('归档任务失败: %s', e)
        finally:
            task.finished_at = time.time()
            if task.status == 'running':
                task.status = 'completed'
                task.progress = 100.0
            self._semaphore.release()

    def get_task(self, task_id: str) -> Optional[ArchiveTask]:
        with self._tasks_lock:
            return self.tasks.get(task_id)

    def list_tasks(self) -> List[Dict]:
        with self._tasks_lock:
            return [t.to_dict() for t in self.tasks.values()]

    def stop_task(self, task_id: str) -> bool:
        task = self.get_task(task_id)
        if task and task.status == 'running':
            task.stop()
            return True
        return False

    def remove_task(self, task_id: str) -> bool:
        with self._tasks_lock:
            if task_id in self.tasks:
                del self.tasks[task_id]
                return True
        return False

    def clean_completed(self):
        with self._tasks_lock:
            to_remove = [tid for tid, t in self.tasks.items()
                         if t.status in ('completed', 'error', 'stopped')
                         and t.finished_at and time.time() - t.finished_at > 3600]
            for tid in to_remove:
                del self.tasks[tid]
