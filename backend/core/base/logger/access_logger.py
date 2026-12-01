"""
持久化访问日志系统

替代原有的内存列表 access_log，解决：
- 服务重启后访问记录丢失
- 无法审计历史操作
- 无法进行大数据分析

特性：
- JSON Lines 格式存储（每天一个文件）
- 自动轮转和清理（保留30天）
- 支持按用户/时间段/API路径查询
- 与链路追踪(trace_id)关联

使用方式：
    from src.base.logger.access_logger import access_logger

    access_logger.record(
        username='admin',
        action='保存配置',
        ip='192.168.1.1',
        extra={'config_changed': ['hls_enabled']}
    )
"""

import os
import json
import time
import glob
import queue
import logging
import threading
from datetime import datetime, timedelta
from typing import Optional, Dict, Any, List

from src.base.paths import LOG_ACCESS_DIR as ACCESS_LOG_DIR
os.makedirs(ACCESS_LOG_DIR, exist_ok=True)

_log = logging.getLogger('access_logger')


class AccessLogger:
    """
    持久化访问日志记录器

    存储格式：每行一个JSON对象（JSON Lines）
    文件名：access_YYYYMMDD.jsonl

    异步写（IO 优化 2026-08-30）：
    - record() 仅入内存队列立即返回，不阻塞请求线程
    - 后台守护线程每 _FLUSH_INTERVAL 秒批量 flush 一次（攒批写盘，减少 open/close 次数）
    - 队列有界（_QUEUE_MAX）防高并发下内存无限增长；满时降级为同步写（兜底不丢）
    - query/get_stats 读路径不变（同步读盘是审计查询，低频）
    """

    _instance = None
    _lock = threading.Lock()

    # 保留天数
    RETENTION_DAYS = 30
    # 异步写参数
    _FLUSH_INTERVAL = 1.0      # flush 周期（秒）
    _QUEUE_MAX = 5000          # 内存队列上限（防积压）

    def __new__(cls):
        with cls._lock:
            if cls._instance is None:
                cls._instance = super().__new__(cls)
                cls._instance._initialized = False
            return cls._instance

    def __init__(self):
        if self._initialized:
            return
        self._initialized = True

        self._write_lock = threading.Lock()
        self._today_file = self._get_today_file()

        # 异步写：有界队列 + 后台 flush 线程
        self._queue: queue.Queue = queue.Queue(maxsize=self._QUEUE_MAX)
        self._stop_event = threading.Event()
        self._flush_thread = threading.Thread(
            target=self._flush_loop, name='access-log-flush', daemon=True
        )
        self._flush_thread.start()

        # 启动时清理过期文件
        self._cleanup_old_files()

    def _get_today_file(self) -> str:
        """获取今天的日志文件路径"""
        return os.path.join(ACCESS_LOG_DIR, f"access_{time.strftime('%Y%m%d')}.jsonl")

    def _flush_loop(self):
        """后台线程：周期性把队列中的日志批量写入磁盘。"""
        while not self._stop_event.is_set():
            self._stop_event.wait(self._FLUSH_INTERVAL)
            self._drain()

    def _drain(self):
        """取出队列中全部条目，一次性写盘（攒批，减少 open/close）。"""
        entries = []
        while True:
            try:
                entries.append(self._queue.get_nowait())
            except queue.Empty:
                break
        if not entries:
            return
        with self._write_lock:
            # 跨天切换：以队列第一条的时间戳为准判断文件
            today_file = self._get_today_file()
            if today_file != self._today_file:
                self._today_file = today_file
                self._cleanup_old_files()
            try:
                with open(self._today_file, 'a', encoding='utf-8') as f:
                    for entry in entries:
                        f.write(json.dumps(entry, ensure_ascii=False) + '\n')
            except Exception as e:
                _log.error("[AccessLogger] 写入日志失败: %s", e)

    def flush(self):
        """立即落盘（进程退出前调用，保证审计日志不丢）。"""
        self._drain()

    def record(self,
               username: str,
               action: str,
               ip: str,
               status: str = 'success',
               extra: Optional[Dict[str, Any]] = None):
        """
        记录一条访问日志（异步：入队立即返回）

        Args:
            username: 操作用户名
            action: 操作描述（如"保存配置"、"上传文件"）
            ip: 客户端IP
            status: 操作结果 'success' | 'failed' | 'denied'
            extra: 额外字段（如变更的配置项、文件路径等）
        """
        entry = {
            'timestamp': datetime.now().isoformat(),
            'username': username,
            'action': action,
            'ip': ip,
            'status': status,
        }

        # 关联trace_id（如果当前请求有）
        from src.base.logger.structured_logger import get_trace_id
        trace_id = get_trace_id()
        if trace_id:
            entry['trace_id'] = trace_id

        if extra:
            entry['extra'] = extra

        try:
            self._queue.put_nowait(entry)
        except queue.Full:
            # 队列满（高并发峰值）：降级同步写，保证不丢审计日志
            with self._write_lock:
                try:
                    with open(self._today_file, 'a', encoding='utf-8') as f:
                        f.write(json.dumps(entry, ensure_ascii=False) + '\n')
                except Exception as e:
                    _log.error("[AccessLogger] 同步写日志失败: %s", e)

    def query(self,
              username: Optional[str] = None,
              start_date: Optional[str] = None,
              end_date: Optional[str] = None,
              action: Optional[str] = None,
              ip: Optional[str] = None,
              limit: int = 100,
              offset: int = 0) -> List[Dict[str, Any]]:
        """
        查询访问日志

        Args:
            username: 按用户名过滤
            start_date: 开始日期 'YYYY-MM-DD'
            end_date: 结束日期 'YYYY-MM-DD'
            action: 按操作描述过滤（支持模糊匹配）
            ip: 按IP过滤
            limit: 返回条数
            offset: 偏移量

        Returns:
            日志条目列表（按时间倒序）
        """
        results = []

        # 确定需要扫描的文件范围
        files = self._get_files_in_range(start_date, end_date)

        # 按日期倒序扫描（最新的优先）
        for filepath in reversed(files):
            try:
                with open(filepath, 'r', encoding='utf-8') as f:
                    for line in f:
                        line = line.strip()
                        if not line:
                            continue
                        try:
                            entry = json.loads(line)
                        except json.JSONDecodeError:
                            continue

                        # 过滤条件
                        if username and entry.get('username') != username:
                            continue
                        if action and action not in entry.get('action', ''):
                            continue
                        if ip and entry.get('ip') != ip:
                            continue

                        results.append(entry)

                        if len(results) >= limit + offset:
                            break
            except Exception as e:
                _log.warning("[AccessLogger] 读取文件失败 %s: %s", filepath, e)

            if len(results) >= limit + offset:
                break

        # 按时间倒序排序并切片
        results.sort(key=lambda x: x.get('timestamp', ''), reverse=True)
        return results[offset:offset + limit]

    def get_stats(self, days: int = 7) -> Dict[str, Any]:
        """
        获取访问统计信息

        Args:
            days: 统计最近N天

        Returns:
            统计结果，包含：
            - total_count: 总操作数
            - unique_users: 独立用户数
            - top_actions: 最常执行的操作
            - daily_counts: 每日操作数
        """
        end = datetime.now()
        start = end - timedelta(days=days)
        start_str = start.strftime('%Y-%m-%d')
        end_str = end.strftime('%Y-%m-%d')

        files = self._get_files_in_range(start_str, end_str)

        total_count = 0
        unique_users = set()
        action_counts = {}
        daily_counts = {}

        for filepath in files:
            try:
                with open(filepath, 'r', encoding='utf-8') as f:
                    for line in f:
                        line = line.strip()
                        if not line:
                            continue
                        try:
                            entry = json.loads(line)
                        except json.JSONDecodeError:
                            continue

                        total_count += 1
                        unique_users.add(entry.get('username', ''))

                        act = entry.get('action', 'unknown')
                        action_counts[act] = action_counts.get(act, 0) + 1

                        # 按天统计
                        ts = entry.get('timestamp', '')
                        if ts:
                            day = ts[:10]  # YYYY-MM-DD
                            daily_counts[day] = daily_counts.get(day, 0) + 1
            except Exception as e:
                _log.warning("[AccessLogger] 统计读取失败 %s: %s", filepath, e)

        top_actions = sorted(action_counts.items(), key=lambda x: x[1], reverse=True)[:10]

        return {
            'period_days': days,
            'total_count': total_count,
            'unique_users': len(unique_users),
            'top_actions': [{'action': a, 'count': c} for a, c in top_actions],
            'daily_counts': daily_counts,
        }

    def _get_files_in_range(self, start_date: Optional[str], end_date: Optional[str]) -> List[str]:
        """获取日期范围内的日志文件"""
        all_files = sorted(glob.glob(os.path.join(ACCESS_LOG_DIR, 'access_*.jsonl')))

        if not start_date and not end_date:
            return all_files

        filtered = []
        for f in all_files:
            basename = os.path.basename(f)  # access_YYYYMMDD.jsonl
            try:
                file_date = basename[7:15]  # YYYYMMDD
                file_date_str = f"{file_date[:4]}-{file_date[4:6]}-{file_date[6:8]}"

                if start_date and file_date_str < start_date:
                    continue
                if end_date and file_date_str > end_date:
                    continue
                filtered.append(f)
            except Exception:
                continue

        return filtered

    def _cleanup_old_files(self):
        """清理过期的日志文件"""
        cutoff = datetime.now() - timedelta(days=self.RETENTION_DAYS)
        cutoff_str = cutoff.strftime('%Y%m%d')

        for filepath in glob.glob(os.path.join(ACCESS_LOG_DIR, 'access_*.jsonl')):
            basename = os.path.basename(filepath)
            try:
                file_date = basename[7:15]
                if file_date < cutoff_str:
                    os.remove(filepath)
                    _log.info("[AccessLogger] 清理过期日志: %s", basename)
            except Exception:
                pass


# 全局单例
access_logger = AccessLogger()
