import re
import os
import threading
import time

# 🔴 不要在模块顶层 import `src.core.file.aria2_manager` / `emule_manager`：
# 本模块是 `backend/core/core/file/__init__.py` 的导入项，而 `src` 包用
# `__path__ = [backend/core]` 指回同一目录 —— 顶层导入会让包初始化重新进入
# `__init__.py`，此时 DownloadManager 等尚未定义 ⇒ ImportError。
# 源码模式偶发能过（导入顺序不同），Cython 打包产物（pyd）里必炸。
# 这两个管理器只在 __init__ 里实例化，延迟导入零代价。


class DownloadManager:
    def __init__(self, log_callback=None):
        from backend.core.core.file.aria2_manager import Aria2Manager
        try:
            from backend.core.core.file.emule_manager import EmuleManager
        except ImportError:
            EmuleManager = None

        self.aria2 = Aria2Manager()
        self.emule = EmuleManager()
        self.log = log_callback or (lambda msg: None)
        self._lock = threading.Lock()
        self._emule_auto_managed = False
        self._last_aria2_restart_time = 0

    def _detect_uri_type(self, uri):
        """检测 URI 类型"""
        if uri.startswith('magnet:'):
            return 'magnet'
        if uri.startswith('ed2k://'):
            return 'ed2k'
        if uri.startswith('http://') or uri.startswith('https://'):
            return 'http'
        if uri.startswith('ftp://') or uri.startswith('sftp://'):
            return 'ftp'
        if uri.endswith('.torrent') or os.path.isfile(uri):
            return 'torrent'
        return 'unknown'

    def start_all(self):
        """启动所有下载引擎"""
        try:
            self.aria2.start()
            self.log("Aria2 已启动")
        except Exception as e:
            self.log(f"Aria2 启动失败: {e}")

        # eMule 按需启动，不自动启动

    def stop_all(self):
        """停止所有下载引擎"""
        self.aria2.stop()
        try:
            self.emule.stop()
        except Exception:
            pass
        self._emule_auto_managed = False

    def _ensure_aria2_running(self):
        """确保 Aria2 正在运行，否则尝试重启（防抖：两次重启间隔至少 30 秒）"""
        if self.aria2.is_running():
            return True
        now = time.time()
        if now - self._last_aria2_restart_time < 30:
            return False
        self._last_aria2_restart_time = now
        self.log("Aria2 未运行，尝试重启...")
        try:
            self.aria2.stop()
        except Exception:
            pass
        try:
            self.aria2.start()
            self.log("Aria2 已重启")
            return True
        except Exception as e:
            self.log(f"Aria2 重启失败: {e}")
            return False

    def _ensure_emule_running(self):
        """确保 eMule 运行，用于自动管理"""
        if self.emule.is_running():
            with self._lock:
                self._emule_auto_managed = True
            return True, ''
        success, msg = self.emule.start()
        if success:
            with self._lock:
                self._emule_auto_managed = True
            self.log("eMule 已自动启动")
            time.sleep(3)
            return True, ''
        return False, msg

    def _check_auto_stop_emule(self):
        """检查是否所有 ed2k 任务已完成或暂停，自动关闭 emule"""
        with self._lock:
            if not self._emule_auto_managed:
                return
        if not self.emule.is_running():
            with self._lock:
                self._emule_auto_managed = False
            return
        try:
            tasks = self.emule.list_downloads()
        except Exception:
            return
        if not tasks:
            with self._lock:
                self._emule_auto_managed = False
            self.emule.stop()
            self.log("eMule 已自动关闭（所有任务已完成）")
            return
        active_keywords = ['下载中', '正在下载', 'Downloading', '等待中', '等待', 'Queued', '进行中']
        has_active = False
        for t in tasks:
            status = (t.get('status') or '').strip()
            for kw in active_keywords:
                if kw.lower() in status.lower():
                    has_active = True
                    break
            if has_active:
                break
        if not has_active:
            with self._lock:
                self._emule_auto_managed = False
            self.emule.stop()
            self.log("eMule 已自动关闭（所有任务已完成或暂停）")

    def add_download(self, uri, save_dir=None):
        """添加下载，自动路由"""
        uri_type = self._detect_uri_type(uri)

        if uri_type == 'ed2k':
            success, msg = self._ensure_emule_running()
            if not success:
                return {'success': False, 'error': f'eMule 启动失败: {msg}', 'type': 'ed2k'}
            success, msg = self.emule.add_ed2k(uri)
            if not success:
                return {'success': False, 'error': msg, 'type': 'ed2k'}
            return {'success': True, 'gid': f'ed2k:{uri[:30]}...', 'type': 'ed2k', 'message': msg}

        if uri_type == 'magnet' or uri_type == 'http' or uri_type == 'ftp' or uri_type == 'torrent':
            if not self._ensure_aria2_running():
                return {'success': False, 'error': 'Aria2 未启动'}
            try:
                if uri_type == 'torrent' and os.path.isfile(uri):
                    gid = self.aria2.add_torrent(uri, save_dir)
                else:
                    gid = self.aria2.add_uri(uri, save_dir)
                if not gid:
                    return {'success': False, 'error': 'Aria2 RPC 添加失败，请检查 Aria2 是否正常运行', 'type': uri_type}
                return {'success': True, 'gid': gid, 'type': uri_type}
            except Exception as e:
                return {'success': False, 'error': str(e), 'type': uri_type}

        return {'success': False, 'error': f'不支持的链接类型: {uri_type}', 'type': 'unknown'}

    def remove(self, gid, delete_files=False):
        if not self._ensure_aria2_running():
            return False
        return self.aria2.remove(gid, delete_files)

    def pause(self, gid):
        if not self._ensure_aria2_running():
            return False
        return self.aria2.pause(gid)

    def resume(self, gid):
        if not self._ensure_aria2_running():
            return False
        return self.aria2.resume(gid)

    def pause_all(self):
        if not self._ensure_aria2_running():
            return False
        return self.aria2.pause_all()

    def resume_all(self):
        if not self._ensure_aria2_running():
            return False
        return self.aria2.resume_all()

    def list_tasks(self):
        """获取所有下载任务"""
        tasks = {'aria2': [], 'emule': []}
        if self._ensure_aria2_running():
            try:
                tasks['aria2'] = self.aria2.list_tasks()
            except Exception:
                pass
        try:
            tasks['emule'] = self.emule.list_downloads()
        except Exception:
            pass
        self._check_auto_stop_emule()
        return tasks

    def get_global_stats(self):
        """获取全局统计"""
        stats = {'aria2': None, 'emule': None}
        if self._ensure_aria2_running():
            try:
                stats['aria2'] = self.aria2.get_global_stats()
            except Exception:
                pass
        try:
            stats['emule'] = self.emule.get_global_stats()
        except Exception:
            pass
        return stats

    def is_aria2_running(self):
        return self.aria2.is_running()

    def is_emule_running(self):
        return self.emule.is_running()
