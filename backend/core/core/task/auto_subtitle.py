import os
import time
import threading

from src.core.file.tree_search import search_tree

class AutoSubtitleMonitor:
    """后台自动为指定文件夹中没有字幕的视频生成字幕"""
    def __init__(self, subtitle_manager, log_callback=None):
        # 注意：这里不导入 SubtitleManager，直接使用传入的对象
        self.subtitle_manager = subtitle_manager
        self.log = log_callback or print
        self.running = False
        self.thread = None

    def start(self, watch_dir, recursive=True):
        self.watch_dir = watch_dir
        self.recursive = recursive
        self.running = True
        self.thread = threading.Thread(target=self._monitor_loop, daemon=True)
        self.thread.start()
        self.log(f"自动字幕监控已启动，监视目录: {watch_dir}")

    def stop(self):
        self.running = False
        if self.thread:
            self.thread.join(timeout=2)
        self.log("自动字幕监控已停止")

    def _monitor_loop(self):
        while self.running:
            if os.path.isdir(self.watch_dir):
                exts = ('.mp4','.mkv','.avi','.mov','.flv','.wmv')
                # 遍历统一委托 tree_search（recursive 控制是否下钻）
                items = search_tree([(self.watch_dir, '')], '', exts=exts, dirs=False,
                                    timeout=60.0, max_results=10 ** 9, recursive=self.recursive)
                for it in items:
                    video_path = os.path.join(self.watch_dir, it['path'].replace('/', os.sep))
                    subtitle_path = self.subtitle_manager.find_local_subtitle(video_path)
                    if subtitle_path is None:
                        # 去重：检查是否已有相同视频的任务在排队或运行中
                        already_queued = self.subtitle_manager.has_task_for_video(video_path)
                        if already_queued:
                            continue
                        self.log(f"自动提交字幕任务: {video_path}")
                        self.subtitle_manager.submit_task(video_path)
            time.sleep(60)