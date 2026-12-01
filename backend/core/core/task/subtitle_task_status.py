"""SubtitleManager 任务状态查询逻辑"""
import os


class _TaskStatusMixin:
    """SubtitleManager 任务状态查询混入类"""

    def get_task_status(self, task_id):
        with self.lock:
            return self.tasks.get(task_id)

    def list_tasks(self, status_filter=None, limit=200):
        """列出所有字幕任务（按提交时间倒序）
        Args:
            status_filter: 可选状态过滤（queued/running/done/error/cancelled），None 表示全部
            limit: 返回最大数量
        Returns:
            [{id, video_path, video_name, status, progress, source_lang, target_lang,
              auto_translate, prompt_name, error, created_ts, current_time, total_duration,
              speed, device_used, logs}, ...]
        """
        with self.lock:
            items = list(self.tasks.values())
        # 过滤
        if status_filter:
            items = [t for t in items if t.status == status_filter]
        # 按创建时间倒序（id 为 time.time 字符串）
        items.sort(key=lambda t: float(t.id) if t.id else 0, reverse=True)
        if limit > 0:
            items = items[:limit]
        result = []
        for t in items:
            result.append({
                'id': t.id,
                'video_path': t.video_path,
                'video_name': os.path.splitext(os.path.basename(t.video_path))[0] if t.video_path else '',
                'status': t.status,
                'progress': t.progress,
                'source_lang': t.source_lang,
                'target_lang': t.target_lang,
                'auto_translate': t.auto_translate,
                'prompt_name': t.prompt_name,
                'task_modes': t.task_modes,
                'error': t.error,
                'created_ts': float(t.id) if t.id else 0,
                'current_time': t.current_time,
                'total_duration': t.total_duration,
                'speed': t.speed,
                'device_used': t.device_used,
                'logs': list(t.logs) if getattr(t, 'logs', None) else [],
            })
        return result

    def clear_finished_tasks(self, keep_errors=True):
        """清理已完成/已取消的任务记录
        Args:
            keep_errors: 是否保留错误状态的任务（便于排查）
        Returns:
            清理的任务数
        """
        removed = 0
        with self.lock:
            to_remove = []
            for tid, t in self.tasks.items():
                if t.status in ('done', 'cancelled'):
                    to_remove.append(tid)
                elif t.status == 'error' and keep_errors:
                    pass
                elif t.status == 'error' and not keep_errors:
                    to_remove.append(tid)
            for tid in to_remove:
                self.tasks.pop(tid, None)
                removed += 1
        return removed

    def has_task_for_video(self, video_path):
        """线程安全地检查是否已有相同视频的任务在排队或运行中"""
        with self.lock:
            return any(
                t.video_path == video_path and t.status in ('queued', 'running')
                for t in self.tasks.values()
            )
