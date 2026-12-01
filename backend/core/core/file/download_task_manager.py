import os
import re
import time
import uuid
import threading
import requests
import json
from concurrent.futures import ThreadPoolExecutor, as_completed
from src.base.storage.user_data import UserDataManager

logger = __import__('logging').getLogger('download_task')


class DownloadTaskManager:
    def __init__(self):
        self._tasks = {}
        self._executor = ThreadPoolExecutor(max_workers=3)
        self._lock = threading.Lock()
        self._user_data = UserDataManager()
        self._session = requests.Session()
        self._session.headers.update({
            'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36'
        })
        self._running = True
        self._progress_thread = threading.Thread(target=self._update_progress_loop, daemon=True)
        self._progress_thread.start()

    def _update_progress_loop(self):
        while self._running:
            time.sleep(1)
            with self._lock:
                for task_id, task in list(self._tasks.items()):
                    if task['status'] == 'downloading':
                        self._update_task_progress(task_id)

    def _update_task_progress(self, task_id):
        task = self._tasks.get(task_id)
        if not task:
            return

        try:
            if os.path.exists(task['temp_path']):
                downloaded = os.path.getsize(task['temp_path'])
                task['downloaded_size'] = downloaded

                if task['total_size'] > 0:
                    task['progress'] = round((downloaded / task['total_size']) * 100, 2)

                now = time.time()
                if task.get('_last_speed_time'):
                    dt = now - task['_last_speed_time']
                    if dt > 0:
                        ds = downloaded - task.get('_last_speed_size', 0)
                        task['speed'] = ds / dt
                task['_last_speed_time'] = now
                task['_last_speed_size'] = downloaded

            self._save_task_to_user_data(task)
        except Exception:
            pass

    def _save_task_to_user_data(self, task):
        username = task.get('username')
        if not username:
            return

        try:
            data = self._user_data._read_json(username, 'downloads.json', {'tasks': []})
            existing = data.get('tasks', [])
            found = False
            for i, t in enumerate(existing):
                if t.get('id') == task['id']:
                    existing[i] = self._clean_task_for_save(task)
                    found = True
                    break
            if not found:
                existing.append(self._clean_task_for_save(task))
            data['tasks'] = existing
            self._user_data._write_json(username, 'downloads.json', data)
        except Exception as e:
            logger.error(f"保存任务失败: {e}")

    def _clean_task_for_save(self, task):
        return {
            'id': task['id'],
            'url': task['url'],
            'save_path': task['save_path'],
            'filename': task['filename'],
            'status': task['status'],
            'progress': task.get('progress', 0),
            'downloaded_size': task.get('downloaded_size', 0),
            'total_size': task.get('total_size', 0),
            'speed': task.get('speed', 0),
            'started_at': task.get('started_at'),
            'completed_at': task.get('completed_at'),
            'error': task.get('error', '')
        }

    def _extract_filename(self, url, headers):
        if 'Content-Disposition' in headers:
            cd = headers['Content-Disposition']
            match = re.search(r'filename[^;=\n]*=(([""]).*?\2|[^;\n]*)', cd)
            if match:
                return match.group(1).strip('"\'')

        return os.path.basename(url.split('?')[0])

    def add_task(self, username, url, save_path, filename=None):
        task_id = str(uuid.uuid4())

        if not os.path.isabs(save_path):
            raise ValueError('保存路径必须是绝对路径')

        if not os.path.exists(save_path):
            os.makedirs(save_path, exist_ok=True)

        if not filename:
            try:
                resp = self._session.head(url, allow_redirects=True, timeout=10)
                filename = self._extract_filename(url, resp.headers)
            except Exception:
                filename = os.path.basename(url.split('?')[0])

        safe_filename = re.sub(r'[<>:"/\\|?*]', '_', filename)
        if not safe_filename:
            safe_filename = f'download_{int(time.time())}'

        full_save_path = os.path.abspath(os.path.join(save_path, safe_filename))
        
        if not full_save_path.startswith(os.path.abspath(save_path) + os.sep) and full_save_path != os.path.abspath(save_path):
            raise ValueError('无效的保存路径')

        temp_path = full_save_path + '.downloading'

        task = {
            'id': task_id,
            'username': username,
            'url': url,
            'save_path': save_path,
            'filename': safe_filename,
            'full_path': full_save_path,
            'temp_path': temp_path,
            'status': 'pending',
            'progress': 0,
            'downloaded_size': 0,
            'total_size': 0,
            'speed': 0,
            'started_at': int(time.time()),
            'completed_at': None,
            'error': '',
            '_last_speed_time': None,
            '_last_speed_size': 0,
            '_paused': False
        }

        with self._lock:
            self._tasks[task_id] = task

        self._save_task_to_user_data(task)
        self._execute_task(task_id)

        return task_id

    def _execute_task(self, task_id):
        self._executor.submit(self._download, task_id)

    def _download(self, task_id):
        max_retries = 3
        retry_delay = 5

        for attempt in range(max_retries):
            with self._lock:
                task = self._tasks.get(task_id)
                if not task:
                    return
                if task['status'] != 'pending' and task['status'] != 'downloading':
                    return
                if attempt == 0:
                    task['status'] = 'downloading'
                task['_attempt'] = attempt + 1
                self._save_task_to_user_data(task)

            try:
                headers = {}
                downloaded_bytes = 0

                if os.path.exists(task['temp_path']):
                    downloaded_bytes = os.path.getsize(task['temp_path'])
                    headers['Range'] = f'bytes={downloaded_bytes}-'

                with self._session.get(task['url'], headers=headers, stream=True, timeout=30) as resp:
                    resp.raise_for_status()

                    content_range = resp.headers.get('Content-Range')
                    if content_range:
                        match = re.search(r'/(\d+)', content_range)
                        if match:
                            total_size = int(match.group(1))
                    else:
                        total_size = int(resp.headers.get('Content-Length', 0))

                    with self._lock:
                        task['total_size'] = total_size
                        task['downloaded_size'] = downloaded_bytes

                    chunk_size = 8192
                    mode = 'ab' if downloaded_bytes > 0 else 'wb'

                    with open(task['temp_path'], mode) as f:
                        for chunk in resp.iter_content(chunk_size=chunk_size):
                            if not chunk:
                                continue

                            with self._lock:
                                if task.get('_paused'):
                                    task['status'] = 'paused'
                                    self._save_task_to_user_data(task)
                                    return

                            f.write(chunk)
                            f.flush()

                with self._lock:
                    if os.path.exists(task['temp_path']):
                        os.rename(task['temp_path'], task['full_path'])
                    task['status'] = 'completed'
                    task['progress'] = 100
                    task['downloaded_size'] = task['total_size']
                    task['completed_at'] = int(time.time())
                    task['speed'] = 0
                    self._save_task_to_user_data(task)

                self._notify_download_complete(task)
                return

            except requests.exceptions.RequestException as e:
                logger.warning(f"下载失败 (尝试 {attempt + 1}/{max_retries}): {task_id}, 错误: {e}")
                if attempt < max_retries - 1:
                    time.sleep(retry_delay * (attempt + 1))
                else:
                    with self._lock:
                        task['status'] = 'failed'
                        task['error'] = str(e)
                        self._save_task_to_user_data(task)
            except Exception as e:
                logger.error(f"下载异常: {task_id}, 错误: {e}")
                with self._lock:
                    task['status'] = 'failed'
                    task['error'] = str(e)
                    self._save_task_to_user_data(task)
                return

    def _notify_download_complete(self, task):
        try:
            from flask import current_app
            try:
                if hasattr(current_app, 'config'):
                    pass
            except RuntimeError:
                pass
        except Exception:
            pass

    def pause_task(self, task_id):
        with self._lock:
            task = self._tasks.get(task_id)
            if not task:
                return False
            if task['status'] == 'downloading':
                task['_paused'] = True
                task['status'] = 'paused'
                self._save_task_to_user_data(task)
                return True
        return False

    def resume_task(self, task_id):
        with self._lock:
            task = self._tasks.get(task_id)
            if not task:
                return False
            if task['status'] == 'paused':
                task['_paused'] = False
                task['status'] = 'pending'
                self._save_task_to_user_data(task)
                self._execute_task(task_id)
                return True
        return False

    def cancel_task(self, task_id):
        with self._lock:
            task = self._tasks.get(task_id)
            if not task:
                return False
            task['_paused'] = True
            task['status'] = 'cancelled'
            self._save_task_to_user_data(task)

            if os.path.exists(task.get('temp_path')):
                try:
                    os.remove(task['temp_path'])
                except Exception:
                    pass

            return True

    def remove_task(self, username, task_id):
        with self._lock:
            task = self._tasks.get(task_id)
            if task and task.get('username') == username:
                del self._tasks[task_id]

        data = self._user_data._read_json(username, 'downloads.json', {'tasks': []})
        data['tasks'] = [t for t in data.get('tasks', []) if t.get('id') != task_id]
        self._user_data._write_json(username, 'downloads.json', data)

        return True

    def get_tasks(self, username):
        with self._lock:
            user_tasks = [self._clean_task_for_save(t) for t in self._tasks.values()
                          if t.get('username') == username]

        saved = self._user_data._read_json(username, 'downloads.json', {'tasks': []})
        saved_tasks = saved.get('tasks', [])

        task_map = {}
        for t in saved_tasks:
            task_map[t['id']] = t
        for t in user_tasks:
            task_map[t['id']] = t

        return sorted(task_map.values(), key=lambda x: x.get('started_at', 0), reverse=True)

    def get_task(self, username, task_id):
        tasks = self.get_tasks(username)
        for t in tasks:
            if t['id'] == task_id:
                return t
        return None

    def shutdown(self):
        self._running = False
        self._executor.shutdown(wait=True)


_download_manager = None


def get_download_task_manager():
    global _download_manager
    if _download_manager is None:
        _download_manager = DownloadTaskManager()
    return _download_manager