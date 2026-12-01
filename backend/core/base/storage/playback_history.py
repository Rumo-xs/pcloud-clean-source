from src.base.paths import JOIN_DIR
import os
import json
import time
import threading
import logging

logger = logging.getLogger(__name__)

class PlaybackHistory:
    def __init__(self, base_dir=JOIN_DIR):
        self.base_dir = base_dir
        self.history_dir = os.path.join(base_dir, 'playback_history')
        os.makedirs(self.history_dir, exist_ok=True)
        self._lock = threading.Lock()
    
    def _get_user_file(self, username):
        return os.path.join(self.history_dir, f'{username}.json')
    
    def _load(self, username):
        path = self._get_user_file(username)
        if os.path.exists(path):
            try:
                with open(path, 'r', encoding='utf-8') as f:
                    return json.load(f)
            except (json.JSONDecodeError, OSError) as e:
                logger.warning("加载播放历史失败: %s", e)
                return []
        return []
    
    def _save(self, username, history):
        # 只保留最近 100 条
        history = history[:100]
        path = self._get_user_file(username)
        with open(path, 'w', encoding='utf-8') as f:
            json.dump(history, f, ensure_ascii=False, indent=2)
    
    def record(self, username, video_path, video_name, progress=0, duration=0):
        with self._lock:
            history = self._load(username)
            # 更新已有记录或添加新记录
            for item in history:
                if item['video_path'] == video_path:
                    item['last_played'] = time.strftime('%Y-%m-%d %H:%M:%S')
                    item['progress'] = progress
                    item['duration'] = duration
                    item['continue_watch'] = progress > 10 and progress < duration * 0.95
                    history.remove(item)
                    history.insert(0, item)
                    self._save(username, history)
                    return
            history.insert(0, {
                'video_path': video_path,
                'video_name': video_name,
                'progress': progress,
                'duration': duration,
                'last_played': time.strftime('%Y-%m-%d %H:%M:%S'),
                'continue_watch': progress > 10 and progress < duration * 0.95
            })
            self._save(username, history)
    
    def get_history(self, username, limit=20):
        history = self._load(username)
        return history[:limit]
    
    def clear_history(self, username):
        with self._lock:
            self._save(username, [])
    
    def delete_record(self, username, video_path):
        with self._lock:
            history = self._load(username)
            history = [h for h in history if h['video_path'] != video_path]
            self._save(username, history)
