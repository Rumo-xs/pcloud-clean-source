from src.base.paths import SCAN_STATUS_FILE
from src.core.file.tree_search import search_tree
import os
import threading
import time
import json
import logging
from datetime import datetime

logger = logging.getLogger('media_scanner')

SCAN_STATUS_FILE = SCAN_STATUS_FILE

VIDEO_EXTS = ('.mp4', '.mkv', '.avi', '.mov', '.flv', '.wmv', '.webm', '.m4v', '.ts')
IMAGE_EXTS = ('.jpg', '.jpeg', '.png', '.gif', '.bmp', '.webp', '.tif', '.tiff')
BOOK_EXTS = ('.txt', '.epub', '.mobi', '.pdf', '.cbr', '.cbz', '.zip')

class MediaScanner:
    def __init__(self, app=None):
        self.app = app
        self._thread = None
        self._stop_event = threading.Event()
        self._lock = threading.Lock()
        self._status = self._load_status()

    def start(self):
        if self._thread and self._thread.is_alive():
            logger.warning('MediaScanner already running')
            return
        self._stop_event.clear()
        self._thread = threading.Thread(target=self._run_loop, daemon=True, name='MediaScanner')
        self._thread.start()
        logger.info('MediaScanner started')

    def stop(self):
        self._stop_event.set()
        if self._thread:
            self._thread.join(timeout=5)
        logger.info('MediaScanner stopped')

    def scan_now(self):
        logger.info('Manual scan triggered')
        self._do_scan()

    def get_status(self):
        return self._status

    def _load_status(self):
        try:
            if os.path.exists(SCAN_STATUS_FILE):
                with open(SCAN_STATUS_FILE, 'r') as f:
                    return json.load(f)
        except Exception as e:
            logger.error(f'Failed to load scan status: {e}')
        return {
            'last_scan': None,
            'scanned_files': {},
            'stats': {
                'videos_scanned': 0,
                'images_scanned': 0,
                'books_scanned': 0,
                'videos_processed': 0
            }
        }

    def _save_status(self):
        try:
            os.makedirs(os.path.dirname(SCAN_STATUS_FILE), exist_ok=True)
            with open(SCAN_STATUS_FILE, 'w') as f:
                json.dump(self._status, f, indent=4)
        except Exception as e:
            logger.error(f'Failed to save scan status: {e}')

    def _get_config(self):
        if self.app:
            cfg_mgr = self.app.config.get('CONFIG_MANAGER')
            if cfg_mgr:
                return cfg_mgr.get_server_config()
        return {}

    def _run_loop(self):
        while not self._stop_event.is_set():
            config = self._get_config()
            if config.get('auto_scan_enabled', False):
                interval = config.get('auto_scan_interval_hours', 24)
                interval_seconds = interval * 3600
                self._do_scan()
                self._stop_event.wait(interval_seconds)
            else:
                self._stop_event.wait(60)

    def _do_scan(self):
        config = self._get_config()
        scan_dir = config.get('auto_scan_dir', '')
        if not scan_dir or not os.path.isdir(scan_dir):
            logger.warning(f'Scan directory not configured or not found: {scan_dir}')
            return
        recursive = config.get('auto_scan_recursive', True)
        scan_video = config.get('auto_scan_video_thumbnails', True)
        scan_gallery = config.get('auto_scan_gallery_index', True)

        stats = {'videos_scanned': 0, 'images_scanned': 0, 'books_scanned': 0, 'videos_processed': 0}

        try:
            if recursive:
                # 遍历统一委托 tree_search（条目已携带 mtime，避免二次 stat）
                items = search_tree([(scan_dir, '')], '', timeout=3600.0, max_results=10 ** 9)
                for it in items:
                    self._process_file(os.path.join(scan_dir, it['path'].replace('/', os.sep)),
                                       config, stats, it.get('modified', 0))
            else:
                for f in os.listdir(scan_dir):
                    full_path = os.path.join(scan_dir, f)
                    if os.path.isfile(full_path):
                        self._process_file(full_path, config, stats)
        except Exception as e:
            logger.error(f'Scan error: {e}')

        with self._lock:
            for key in stats:
                if key in self._status['stats']:
                    self._status['stats'][key] += stats[key]
            self._status['last_scan'] = time.time()
            self._save_status()

    def _process_file(self, filepath, config, stats, mtime=None):
        try:
            ext = os.path.splitext(filepath)[1].lower()
            if mtime is None:
                mtime = os.path.getmtime(filepath)

            with self._lock:
                scanned = self._status['scanned_files'].get(filepath)
                if scanned and scanned.get('mtime') == mtime:
                    return

            if ext in VIDEO_EXTS:
                stats['videos_scanned'] += 1
                stats['videos_processed'] += 1
                action = 'thumbnail_pending'
                with self._lock:
                    self._status['scanned_files'][filepath] = {
                        'mtime': mtime, 'type': 'video', 'action': action
                    }
            elif ext in IMAGE_EXTS:
                stats['images_scanned'] += 1
                action = 'indexed'
                with self._lock:
                    self._status['scanned_files'][filepath] = {
                        'mtime': mtime, 'type': 'image', 'action': action
                    }
            elif ext in BOOK_EXTS:
                stats['books_scanned'] += 1
                action = 'indexed'
                with self._lock:
                    self._status['scanned_files'][filepath] = {
                        'mtime': mtime, 'type': 'book', 'action': action
                    }
        except Exception as e:
            logger.error(f'Error processing {filepath}: {e}')
