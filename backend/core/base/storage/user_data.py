"""
统一用户数据管理器
所有用户级别的数据（滤镜预设、音效设置、播放列表、播放计数、播放进度等）
统一存储在 join/user_data/{username}/ 下，每个分类一个 JSON 文件
"""
from src.base.paths import JOIN_DIR
import os
import json
import time
import threading
import copy


class UserDataManager:
    def __init__(self, base_dir=JOIN_DIR):
        self.base_dir = os.path.join(base_dir, 'user_data')
        os.makedirs(self.base_dir, exist_ok=True)
        self._locks = {}   # 每个用户一把锁
        self._global_lock = threading.Lock()

    def _get_user_dir(self, username):
        d = os.path.join(self.base_dir, username)
        os.makedirs(d, exist_ok=True)
        return d

    def _get_lock(self, username):
        with self._global_lock:
            if username not in self._locks:
                self._locks[username] = threading.Lock()
            return self._locks[username]

    # ===== 通用读写 =====
    def _read_json(self, username, filename, default=None):
        path = os.path.join(self._get_user_dir(username), filename)
        if os.path.exists(path):
            try:
                with open(path, 'r', encoding='utf-8') as f:
                    return json.load(f)
            except Exception:
                pass
        return copy.deepcopy(default) if default else {}

    def _write_json(self, username, filename, data):
        path = os.path.join(self._get_user_dir(username), filename)
        tmp = path + '.tmp'
        last_err = None
        # Windows 下杀软/索引器会短暂独占 JSON 文件（Errno 13），短退避重试吸收瞬态锁
        for attempt in range(3):
            try:
                with open(tmp, 'w', encoding='utf-8') as f:
                    json.dump(data, f, ensure_ascii=False, indent=2)
                os.replace(tmp, path)
                return
            except PermissionError as e:
                last_err = e
                time.sleep(0.05 * (attempt + 1))
        raise last_err

    # ===== 滤镜设置 =====
    def get_filter_settings(self, username):
        return self._read_json(username, 'filter_settings.json', {
            'enabled': False,
            'brightness': 100,
            'contrast': 100,
            'saturate': 100,
            'hue-rotate': 0,
            'blur': 0,
            'grayscale': 0,
            'sepia': 0,
            'invert': 0
        })

    def save_filter_settings(self, username, settings):
        lock = self._get_lock(username)
        with lock:
            self._write_json(username, 'filter_settings.json', settings)

    def get_filter_custom_presets(self, username):
        return self._read_json(username, 'filter_custom_presets.json', [])

    def save_filter_custom_presets(self, username, presets):
        lock = self._get_lock(username)
        with lock:
            self._write_json(username, 'filter_custom_presets.json', presets)

    # ===== 超分设置（PC 端 ESPCN 推流） =====
    def get_superres_settings(self, username):
        return self._read_json(username, 'superres_settings.json', {
            'model_id': '',
            'scale': 2,
            'device': 'cuda',
            'backend': 'auto',
            'fps': 30,
            'max_width': 0,
            'default_source': '',
            'port': 8080,
        })

    def save_superres_settings(self, username, settings):
        lock = self._get_lock(username)
        with lock:
            self._write_json(username, 'superres_settings.json', settings)

    # ===== 音效设置 =====
    def get_audio_fx(self, username, key='default'):
        """key 区分不同页面的音效配置，如 'pc', 'mobile', 'music'"""
        return self._read_json(username, f'audio_fx_{key}.json', {})

    def save_audio_fx(self, username, key, settings):
        lock = self._get_lock(username)
        with lock:
            self._write_json(username, f'audio_fx_{key}.json', settings)

    # ===== 有声小说阅读器外观设置（跨设备同步） =====
    _DEFAULT_MTXT_READER_SETTINGS = {
        'theme': 'white',
        'custom_bg': '#ffffff',
        'custom_text': '#333333',
        'font_family': 'Microsoft YaHei,PingFang SC,sans-serif',
        'font_size': 18,
        'line_height': 1.8,
        'para_spacing': 24,
        'padding_h': 32,
        'indent': True,
    }

    def get_mtxt_reader_settings(self, username):
        merged = dict(self._DEFAULT_MTXT_READER_SETTINGS)
        saved = self._read_json(username, 'mtxt_reader_settings.json', {})
        if isinstance(saved, dict):
            merged.update(saved)
        return merged

    def save_mtxt_reader_settings(self, username, settings):
        lock = self._get_lock(username)
        with lock:
            self._write_json(username, 'mtxt_reader_settings.json', settings)

    # ===== 有声小说音效设置（跨设备同步） =====
    _DEFAULT_MTXT_AUDIO_FX = {
        'enabled': False,
        'channels': 'stereo',
        'preset': 'standard',
        'gain': 100,
    }

    def get_mtxt_audio_fx(self, username):
        merged = dict(self._DEFAULT_MTXT_AUDIO_FX)
        saved = self._read_json(username, 'mtxt_audio_fx.json', {})
        if isinstance(saved, dict):
            merged.update(saved)
        return merged

    def save_mtxt_audio_fx(self, username, settings):
        lock = self._get_lock(username)
        with lock:
            self._write_json(username, 'mtxt_audio_fx.json', settings)

    # ===== 外部影视源设置（跨设备同步） =====
    # allow_adult：内容分级为 adult 的外部源默认**不加载**（协议规范 §7），
    # 必须由用户在本机显式开启；开关按用户存服务端，前端不得用 query 参数绕过。
    _DEFAULT_SOURCE_SETTINGS = {
        'allow_adult': False,
    }

    def get_source_settings(self, username):
        merged = dict(self._DEFAULT_SOURCE_SETTINGS)
        saved = self._read_json(username, 'source_settings.json', {})
        if isinstance(saved, dict):
            merged.update(saved)
        return merged

    def save_source_settings(self, username, settings):
        lock = self._get_lock(username)
        with lock:
            self._write_json(username, 'source_settings.json', settings)

    # ===== 播放列表 =====
    def get_playlists(self, username):
        return self._read_json(username, 'playlists.json', {})

    def save_playlists(self, username, playlists):
        lock = self._get_lock(username)
        with lock:
            self._write_json(username, 'playlists.json', playlists)

    def create_playlist(self, username, name):
        lock = self._get_lock(username)
        with lock:
            playlists = self._read_json(username, 'playlists.json', {})
            pl_id = 'pl_' + str(int(time.time() * 1000))
            playlists[pl_id] = {
                'name': name,
                'videos': [],
                'created_at': int(time.time()),
                'updated_at': int(time.time())
            }
            self._write_json(username, 'playlists.json', playlists)
            return pl_id, playlists[pl_id]

    def delete_playlist(self, username, pl_id):
        lock = self._get_lock(username)
        with lock:
            playlists = self._read_json(username, 'playlists.json', {})
            if pl_id in playlists:
                del playlists[pl_id]
                self._write_json(username, 'playlists.json', playlists)
                return True
            return False

    def add_video_to_playlist(self, username, pl_id, video_path, video_name):
        lock = self._get_lock(username)
        with lock:
            playlists = self._read_json(username, 'playlists.json', {})
            if pl_id not in playlists:
                return False
            videos = playlists[pl_id]['videos']
            for v in videos:
                if v.get('path') == video_path:
                    return True  # 已存在
            videos.append({'path': video_path, 'name': video_name})
            playlists[pl_id]['updated_at'] = int(time.time())
            self._write_json(username, 'playlists.json', playlists)
            return True

    def remove_video_from_playlist(self, username, pl_id, video_path):
        lock = self._get_lock(username)
        with lock:
            playlists = self._read_json(username, 'playlists.json', {})
            if pl_id not in playlists:
                return False
            playlists[pl_id]['videos'] = [
                v for v in playlists[pl_id]['videos'] if v.get('path') != video_path
            ]
            playlists[pl_id]['updated_at'] = int(time.time())
            self._write_json(username, 'playlists.json', playlists)
            return True

    def update_playlist(self, username, pl_id, data):
        lock = self._get_lock(username)
        with lock:
            playlists = self._read_json(username, 'playlists.json', {})
            if pl_id not in playlists:
                return False
            if 'name' in data:
                playlists[pl_id]['name'] = str(data['name']).strip()[:50]
            if 'videos' in data:
                playlists[pl_id]['videos'] = data['videos']
            playlists[pl_id]['updated_at'] = int(time.time())
            self._write_json(username, 'playlists.json', playlists)
            return True

    # ===== 播放计数（按用户） =====
    def get_play_counts(self, username):
        return self._read_json(username, 'play_counts.json', {})

    def increment_play_count(self, username, video_path):
        lock = self._get_lock(username)
        with lock:
            counts = self._read_json(username, 'play_counts.json', {})
            counts[video_path] = counts.get(video_path, 0) + 1
            self._write_json(username, 'play_counts.json', counts)
            return counts[video_path]

    def batch_get_play_counts(self, username, video_paths):
        counts = self.get_play_counts(username)
        return {p: counts.get(p, 0) for p in video_paths}

    # ===== 不支持编码标记（按用户） =====
    def mark_unsupported_codec(self, username, video_path, codec):
        """标记某视频为浏览器不支持的编码，便于前端引导转码。

        存储结构：join/user_data/{username}/unsupported_codecs.json
            {video_path: {'codec': 'hevc', 'marked_at': '2026-08-06 19:38:44'}}
        重复标记会刷新 marked_at，用于排序展示。
        """
        lock = self._get_lock(username)
        with lock:
            data = self._read_json(username, 'unsupported_codecs.json', {})
            data[video_path] = {
                'codec': codec,
                'marked_at': time.strftime('%Y-%m-%d %H:%M:%S')
            }
            self._write_json(username, 'unsupported_codecs.json', data)

    def get_unsupported_codecs(self, username):
        """返回该用户所有被标记为不支持编码的视频字典。"""
        return self._read_json(username, 'unsupported_codecs.json', {})

    def clear_unsupported_codec(self, username, video_path):
        """清除某个视频的不支持编码标记（转码完成后调用）。"""
        lock = self._get_lock(username)
        with lock:
            data = self._read_json(username, 'unsupported_codecs.json', {})
            if video_path in data:
                del data[video_path]
                self._write_json(username, 'unsupported_codecs.json', data)
                return True
            return False

    # ===== 路径键迁移（文件移动/复制后调用） =====
    def relocate_paths(self, username, old_rel, new_rel, is_dir=False, copy=False):
        """把按路径存储的用户数据平移到新路径（播放进度/次数、收藏、最近、播放列表…）。

        这些 JSON 全部以「前端相对路径」（`@<idx>/子目录/文件名` 或裸相对路径）
        作为键。文件移动后不同步 → 进度归零、收藏失效、播放列表空条，
        且不会有任何报错。历史数据两种键形态都出现过，故两种都匹配。

        Args:
            is_dir: True 时按目录前缀迁移（目录内文件一并平移）
            copy: True 时保留旧键并复制一份（复制文件场景）

        Returns:
            {文件名: 迁移条数}
        """
        from backend.core.base.storage.path_keys import path_key_pairs, shift_any

        pairs = path_key_pairs(old_rel, new_rel)
        stats = {}
        lock = self._get_lock(username)
        with lock:
            # ---- dict 型：键就是路径 ----
            for fn in ('play_progress.json', 'play_counts.json', 'unsupported_codecs.json'):
                data = self._read_json(username, fn, {})
                if not isinstance(data, dict) or not data:
                    continue
                out = {}
                changed = 0
                for k, v in data.items():
                    hit, nk = shift_any(k, pairs, is_dir)
                    if hit is not None and nk != k:
                        if copy:
                            out[nk] = copy.deepcopy(v) if isinstance(v, (dict, list)) else v
                            out[k] = v
                        else:
                            out[nk] = v
                        changed += 1
                    else:
                        out[k] = v
                if changed:
                    self._write_json(username, fn, out)
                    stats[fn] = changed

            # ---- 列表型：recent.json 每条含 path ----
            recent = self._read_json(username, 'recent.json', [])
            if isinstance(recent, list) and recent:
                out = []
                changed = 0
                for item in recent:
                    if isinstance(item, dict):
                        hit, np = shift_any(item.get('path') or '', pairs, is_dir)
                        if hit is not None and np != item.get('path'):
                            moved = dict(item)
                            moved['path'] = np
                            changed += 1
                            if copy:
                                out.append(item)   # 复制语义：原条目保留
                            out.append(moved)
                            continue
                    out.append(item)
                if changed:
                    self._write_json(username, 'recent.json', out)
                    stats['recent.json'] = changed

            # ---- 收藏：{type: [{path, title, ...}]} ----
            favs = self._read_json(username, 'favorites.json', {})
            if isinstance(favs, dict) and favs:
                changed = 0
                new_favs = {}
                for ftype, items in favs.items():
                    if not isinstance(items, list):
                        new_favs[ftype] = items
                        continue
                    new_items = []
                    for item in items:
                        if not isinstance(item, dict):
                            new_items.append(item)
                            continue
                        hit, np = shift_any(item.get('path') or '', pairs, is_dir)
                        if hit is not None and np != item.get('path'):
                            moved = dict(item)
                            moved['path'] = np
                            changed += 1
                            if copy:
                                new_items.append(item)
                            new_items.append(moved)
                        else:
                            new_items.append(item)
                    new_favs[ftype] = new_items
                if changed:
                    self._write_json(username, 'favorites.json', new_favs)
                    stats['favorites.json'] = changed

            # ---- 播放列表：{pl_id: {videos: [{path, name}]}} ----
            playlists = self._read_json(username, 'playlists.json', {})
            if isinstance(playlists, dict) and playlists:
                changed = 0
                new_pls = {}
                for pl_id, pl in playlists.items():
                    if not isinstance(pl, dict):
                        new_pls[pl_id] = pl
                        continue
                    videos = pl.get('videos')
                    if not isinstance(videos, list):
                        new_pls[pl_id] = pl
                        continue
                    new_videos = []
                    for v in videos:
                        if not isinstance(v, dict):
                            new_videos.append(v)
                            continue
                        hit, np = shift_any(v.get('path') or '', pairs, is_dir)
                        if hit is not None and np != v.get('path'):
                            moved = dict(v)
                            moved['path'] = np
                            changed += 1
                            if copy:
                                new_videos.append(v)
                            new_videos.append(moved)
                        else:
                            new_videos.append(v)
                    if videos != new_videos:
                        pl = dict(pl)
                        pl['videos'] = new_videos
                    new_pls[pl_id] = pl
                if changed:
                    self._write_json(username, 'playlists.json', new_pls)
                    stats['playlists.json'] = changed
        return stats

    # ===== 播放进度（按用户） =====
    def get_all_progress(self, username):
        return self._read_json(username, 'play_progress.json', {})

    def record_progress(self, username, video_path, video_name, progress, duration):
        lock = self._get_lock(username)
        with lock:
            data = self._read_json(username, 'play_progress.json', {})
            existing = data.get(video_path, {})
            # 新进度为0时不覆盖已有有效进度（防止开始播放时重置进度）
            if progress <= 0 and existing.get('progress', 0) > 0:
                return
            continue_watch = progress > 10 and duration > 0 and progress < duration * 0.95
            data[video_path] = {
                'video_name': video_name,
                'progress': progress,
                'duration': duration,
                'continue_watch': continue_watch,
                'last_played': time.strftime('%Y-%m-%d %H:%M:%S')
            }
            self._write_json(username, 'play_progress.json', data)

    def batch_get_progress(self, username, video_paths):
        data = self._read_json(username, 'play_progress.json', {})
        result = {}
        for p in video_paths:
            if p in data:
                result[p] = data[p]
        return result

    def get_single_progress(self, username, video_path):
        data = self._read_json(username, 'play_progress.json', {})
        return data.get(video_path, None)

    # ===== 最近访问（视频/图书/漫画/音乐/文件统一记录） =====
    _RECENT_MAX = 200

    def get_recent(self, username):
        """最近访问列表，recent.json 存数组，记录时新条目置顶"""
        data = self._read_json(username, 'recent.json', [])
        return data if isinstance(data, list) else []

    def record_recent(self, username, item_type, path, title='', thumbnail='', position=0, duration=0):
        """记录/更新一次访问；同 type+path 去重置顶并刷新 last_access_at"""
        def _num(v):
            try:
                return float(v or 0)
            except (TypeError, ValueError):
                return 0.0
        lock = self._get_lock(username)
        with lock:
            items = [i for i in self.get_recent(username)
                     if not (i.get('type') == item_type and i.get('path') == path)]
            items.insert(0, {
                'type': item_type,
                'path': path,
                'title': title,
                'thumbnail': thumbnail,
                'position': _num(position),
                'duration': _num(duration),
                'last_access_at': time.time()
            })
            self._write_json(username, 'recent.json', items[:self._RECENT_MAX])

    def remove_recent(self, username, item_type, path):
        lock = self._get_lock(username)
        with lock:
            items = [i for i in self.get_recent(username)
                     if not (i.get('type') == item_type and i.get('path') == path)]
            self._write_json(username, 'recent.json', items)
            return True

    def clear_recent(self, username):
        lock = self._get_lock(username)
        with lock:
            self._write_json(username, 'recent.json', [])
            return True

    # ===== 收藏夹 =====
    def get_favorites(self, username):
        """获取用户收藏夹，按类型分组 {video: [...], book: [...], ...}"""
        return self._read_json(username, 'favorites.json', {})

    def add_favorite(self, username, item_type, path, title='', thumbnail=''):
        """添加收藏"""
        lock = self._get_lock(username)
        with lock:
            data = self._read_json(username, 'favorites.json', {})
            if item_type not in data:
                data[item_type] = []
            # 去重：同 type+path 视为已存在
            for item in data[item_type]:
                if item.get('path') == path:
                    return True
            data[item_type].append({
                'path': path,
                'title': title,
                'thumbnail': thumbnail,
                'added_at': time.time()
            })
            self._write_json(username, 'favorites.json', data)
            return True

    def remove_favorite(self, username, item_type, path):
        """移除收藏"""
        lock = self._get_lock(username)
        with lock:
            data = self._read_json(username, 'favorites.json', {})
            if item_type not in data:
                return False
            before = len(data[item_type])
            data[item_type] = [item for item in data[item_type] if item.get('path') != path]
            if len(data[item_type]) == before:
                return False
            if not data[item_type]:
                del data[item_type]
            self._write_json(username, 'favorites.json', data)
            return True

    def check_favorite(self, username, item_type, path):
        """检查是否已收藏"""
        data = self._read_json(username, 'favorites.json', {})
        items = data.get(item_type, [])
        for item in items:
            if item.get('path') == path:
                return True
        return False

    def clear_favorites(self, username):
        """清空收藏夹"""
        lock = self._get_lock(username)
        with lock:
            self._write_json(username, 'favorites.json', {})
            return True

    # ===== 全量数据读取（前端初始化时一次性拉取） =====
    def get_all_user_data(self, username):
        return {
            'filter_settings': self.get_filter_settings(username),
            'filter_custom_presets': self.get_filter_custom_presets(username),
            'audio_fx': {
                'pc': self.get_audio_fx(username, 'pc'),
                'mobile': self.get_audio_fx(username, 'mobile'),
                'music': self.get_audio_fx(username, 'music'),
            },
            'mtxt_reader_settings': self.get_mtxt_reader_settings(username),
            'mtxt_audio_fx': self.get_mtxt_audio_fx(username),
            'playlists': self.get_playlists(username),
            'play_counts': self.get_play_counts(username),
            'play_progress': self.get_all_progress(username),
        }