"""
全局资源调度器 (Global Resource Scheduler)

职责：
1. 统一管理 CPU / GPU / 内存 / 磁盘 I/O 四类资源配额
2. 所有耗时任务（转码、字幕、翻译、模型下载）必须先申请资源令牌
3. 支持任务优先级、抢占、超时释放
4. 资源使用历史采样，供性能分析

使用示例：
    from src.control.monitor.resource_scheduler import resource_scheduler

    # 申请资源
    token = resource_scheduler.acquire(
        task_type='subtitle',
        priority=2,
        cpu_percent=30,
        gpu_vram_mb=1024,
        memory_mb=2048,
        timeout_sec=300
    )
    if token:
        try:
            # 执行业务逻辑
            pass
        finally:
            resource_scheduler.release(token)
    else:
        # 资源不足，排队或拒绝
        pass
"""

import os
import json
import time
import uuid
import logging
import threading
from dataclasses import dataclass, field, asdict
from enum import Enum
from typing import Optional, Dict, List, Callable
from src.control.hardware.hardware_info import hw_detector

_log = logging.getLogger('resource_scheduler')

from src.base.paths import LOG_RESOURCE_HISTORY_DIR as HISTORY_DIR
os.makedirs(HISTORY_DIR, exist_ok=True)


class TaskPriority(Enum):
    """任务优先级，数字越小优先级越高"""
    CRITICAL = 0      # 关键任务：系统维护、紧急转码
    HIGH = 1          # 高优先级：用户主动触发的转码
    NORMAL = 2        # 普通优先级：自动字幕生成
    LOW = 3           # 低优先级：模型下载、媒体扫描
    BACKGROUND = 4    # 后台任务：缩略图生成、索引更新


class TaskType(Enum):
    """任务类型"""
    HLS_TRANSCODE = 'hls_transcode'
    SUBTITLE = 'subtitle'
    TRANSLATE = 'translate'
    MODEL_DOWNLOAD = 'model_download'
    MEDIA_SCAN = 'media_scan'
    FILE_UPLOAD = 'file_upload'
    THUMBNAIL = 'thumbnail'
    INDEX_BUILD = 'index_build'


@dataclass
class ResourceToken:
    """资源令牌，持有即表示获准使用资源"""
    token_id: str
    task_type: str
    priority: int
    # 申请的资源配额
    cpu_percent: float = 0.0       # 期望CPU占用上限(%)
    gpu_vram_mb: int = 0           # 期望GPU显存(MB)
    memory_mb: int = 0             # 期望内存(MB)
    disk_io_mbps: float = 0.0      # 期望磁盘IO(MB/s)
    # 时间信息
    acquired_at: float = 0.0
    expires_at: float = 0.0        # 超时自动释放时间戳
    # 状态
    released: bool = False


@dataclass
class ResourceSnapshot:
    """某一时刻的资源快照"""
    timestamp: float
    cpu_total_percent: float       # 所有活跃任务申请的CPU之和
    gpu_vram_total_mb: int
    memory_total_mb: int
    disk_io_total_mbps: float
    active_tasks: int
    queued_tasks: int


class ResourceScheduler:
    """
    全局资源调度器（单例）

    设计原则：
    - 软限制：不强制杀死进程，通过配额指导业务模块自我调节
    - 硬上限：当系统负载超过安全阈值时，拒绝新任务申请
    - 优先级抢占：高优先级任务可以要求低优先级任务释放资源
    """

    _instance = None
    _lock = threading.Lock()

    # 默认资源上限（可通过配置文件覆盖）
    DEFAULT_LIMITS = {
        'cpu_percent_max': 85.0,           # CPU总占用上限(%)
        'gpu_vram_percent_max': 90.0,      # GPU显存使用上限(%)
        'memory_percent_max': 85.0,        # 内存使用上限(%)
        'disk_io_mbps_max': 500.0,         # 磁盘IO上限(MB/s)
        'max_concurrent_tasks': 8,         # 最大并发任务数
        'task_timeout_sec': 600,           # 默认任务超时(秒)
    }

    # 各任务类型的默认资源需求（可作为申请时的默认值参考）
    DEFAULT_REQUIREMENTS = {
        TaskType.HLS_TRANSCODE.value:     {'cpu_percent': 50, 'gpu_vram_mb': 512,  'memory_mb': 1024},
        TaskType.SUBTITLE.value:          {'cpu_percent': 40, 'gpu_vram_mb': 1024, 'memory_mb': 2048},
        TaskType.TRANSLATE.value:         {'cpu_percent': 30, 'gpu_vram_mb': 512,  'memory_mb': 1024},
        TaskType.MODEL_DOWNLOAD.value:    {'cpu_percent': 10, 'gpu_vram_mb': 0,    'memory_mb': 512},
        TaskType.MEDIA_SCAN.value:        {'cpu_percent': 20, 'gpu_vram_mb': 0,    'memory_mb': 512},
        TaskType.FILE_UPLOAD.value:       {'cpu_percent': 15, 'gpu_vram_mb': 0,    'memory_mb': 256},
        TaskType.THUMBNAIL.value:         {'cpu_percent': 10, 'gpu_vram_mb': 0,    'memory_mb': 256},
        TaskType.INDEX_BUILD.value:       {'cpu_percent': 15, 'gpu_vram_mb': 0,    'memory_mb': 512},
    }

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

        # 活跃任务表: token_id -> ResourceToken
        self._active_tokens: Dict[str, ResourceToken] = {}
        # 等待队列: 按优先级排序的 ResourceToken 列表
        self._queue: List[ResourceToken] = []
        # 锁
        self._task_lock = threading.Lock()
        # 配置
        self._limits = dict(self.DEFAULT_LIMITS)
        # 历史采样
        self._history: List[ResourceSnapshot] = []
        self._history_lock = threading.Lock()
        # 后台采样线程
        self._sampler_thread = threading.Thread(target=self._sampler_loop, daemon=True)
        self._sampler_thread.start()
        # 超时检查线程
        self._cleanup_thread = threading.Thread(target=self._cleanup_loop, daemon=True)
        self._cleanup_thread.start()

        _log.info("[ResourceScheduler] 初始化完成，限制: %s", self._limits)

    # ========== 公共API ==========

    def acquire(self,
                task_type: str,
                priority: int = TaskPriority.NORMAL.value,
                cpu_percent: float = 0,
                gpu_vram_mb: int = 0,
                memory_mb: int = 0,
                disk_io_mbps: float = 0,
                timeout_sec: Optional[int] = None,
                wait: bool = False) -> Optional[ResourceToken]:
        """
        申请资源令牌。

        Args:
            task_type: 任务类型，见 TaskType
            priority: 优先级数字，越小越优先
            cpu_percent: 期望CPU占用上限(%)
            gpu_vram_mb: 期望GPU显存(MB)
            memory_mb: 期望内存(MB)
            disk_io_mbps: 期望磁盘IO(MB/s)
            timeout_sec: 任务超时自动释放时间，None表示使用默认值
            wait: 如果资源不足，是否排队等待（而非立即返回None）

        Returns:
            ResourceToken 或 None（资源不足且wait=False时）
        """
        # 如果未指定资源需求，使用任务类型的默认值
        defaults = self.DEFAULT_REQUIREMENTS.get(task_type, {})
        cpu_percent = cpu_percent or defaults.get('cpu_percent', 0)
        gpu_vram_mb = gpu_vram_mb or defaults.get('gpu_vram_mb', 0)
        memory_mb = memory_mb or defaults.get('memory_mb', 0)

        token = ResourceToken(
            token_id=f"{task_type}_{uuid.uuid4().hex[:8]}",
            task_type=task_type,
            priority=priority,
            cpu_percent=cpu_percent,
            gpu_vram_mb=gpu_vram_mb,
            memory_mb=memory_mb,
            disk_io_mbps=disk_io_mbps,
            acquired_at=time.time(),
            expires_at=time.time() + (timeout_sec or self._limits['task_timeout_sec']),
        )

        with self._task_lock:
            # 检查是否能立即分配
            if self._can_allocate(token):
                self._active_tokens[token.token_id] = token
                _log.info("[ResourceScheduler] 资源分配: %s (cpu=%.0f%% gpu=%dMB mem=%dMB)",
                          token.token_id, cpu_percent, gpu_vram_mb, memory_mb)
                return token

            if wait:
                # 加入等待队列，按优先级排序
                self._queue.append(token)
                self._queue.sort(key=lambda t: t.priority)
                _log.info("[ResourceScheduler] 任务排队: %s (优先级=%d, 队列长度=%d)",
                          token.token_id, priority, len(self._queue))
                return token  # 返回token，但业务方需要检查是否已激活

            _log.warning("[ResourceScheduler] 资源不足，拒绝: %s (cpu=%.0f%% gpu=%dMB mem=%dMB)",
                         task_type, cpu_percent, gpu_vram_mb, memory_mb)
            return None

    def release(self, token: ResourceToken):
        """释放资源令牌"""
        if token is None:
            return
        with self._task_lock:
            token.released = True
            if token.token_id in self._active_tokens:
                del self._active_tokens[token.token_id]
                _log.info("[ResourceScheduler] 资源释放: %s", token.token_id)
            elif token in self._queue:
                self._queue.remove(token)

            # 尝试从队列中唤醒等待任务
            self._try_wake_queued()

    def is_active(self, token: ResourceToken) -> bool:
        """检查令牌是否已获得资源（而非在排队中）"""
        if token is None:
            return False
        with self._task_lock:
            return token.token_id in self._active_tokens and not token.released

    def wait_for_active(self, token: ResourceToken, poll_interval: float = 1.0,
                        max_wait_sec: float = 60.0) -> bool:
        """
        阻塞等待令牌变为活跃状态（从排队转为执行）。
        适用于 wait=True 时申请后需要等待资源可用。
        """
        deadline = time.time() + max_wait_sec
        while time.time() < deadline:
            if self.is_active(token):
                return True
            if token.released:
                return False
            time.sleep(poll_interval)
        return False

    def get_status(self) -> dict:
        """获取当前资源使用状态"""
        with self._task_lock:
            static = hw_detector.get_static_info()
            dynamic = hw_detector.get_dynamic_load()

            cpu_sum = sum(t.cpu_percent for t in self._active_tokens.values())
            gpu_sum = sum(t.gpu_vram_mb for t in self._active_tokens.values())
            mem_sum = sum(t.memory_mb for t in self._active_tokens.values())
            io_sum = sum(t.disk_io_mbps for t in self._active_tokens.values())

            return {
                'active_tasks': len(self._active_tokens),
                'queued_tasks': len(self._queue),
                'cpu': {
                    'allocated_percent': round(cpu_sum, 1),
                    'system_usage_percent': dynamic.cpu.usage_percent if dynamic.cpu else 0,
                    'cores': static.cpu.cores_physical if static.cpu else 0,
                },
                'gpu': {
                    'allocated_vram_mb': gpu_sum,
                    'system_vram_total_mb': static.gpu.vram_total_mb if static.gpu else 0,
                    'system_vram_used_mb': static.gpu.vram_used_mb if static.gpu else 0,
                    'name': static.gpu.name if static.gpu else '',
                },
                'memory': {
                    'allocated_mb': mem_sum,
                    'system_total_mb': static.memory.total_mb if static.memory else 0,
                    'system_usage_percent': dynamic.memory.usage_percent if dynamic.memory else 0,
                },
                'limits': self._limits,
                'active_task_details': [
                    {'token_id': t.token_id, 'type': t.task_type, 'priority': t.priority,
                     'cpu': t.cpu_percent, 'gpu': t.gpu_vram_mb, 'mem': t.memory_mb}
                    for t in self._active_tokens.values()
                ],
            }

    def get_history(self, last_n: int = 60) -> List[dict]:
        """获取最近N条资源使用历史记录"""
        with self._history_lock:
            return [asdict(s) for s in self._history[-last_n:]]

    def update_limits(self, **kwargs):
        """动态更新资源限制"""
        with self._task_lock:
            for k, v in kwargs.items():
                if k in self._limits:
                    self._limits[k] = v
            _log.info("[ResourceScheduler] 限制更新: %s", self._limits)

    # ========== 内部方法 ==========

    def _can_allocate(self, token: ResourceToken) -> bool:
        """判断当前是否可以分配资源给该任务"""
        # 1. 并发数检查
        if len(self._active_tokens) >= self._limits['max_concurrent_tasks']:
            return False

        # 2. 系统负载检查
        dynamic = hw_detector.get_dynamic_load()
        static = hw_detector.get_static_info()

        # CPU：已分配 + 当前系统负载
        current_cpu_allocated = sum(t.cpu_percent for t in self._active_tokens.values())
        if current_cpu_allocated + token.cpu_percent > self._limits['cpu_percent_max']:
            return False
        if dynamic.cpu and dynamic.cpu.usage_percent + token.cpu_percent > self._limits['cpu_percent_max']:
            return False

        # GPU显存
        if static.gpu and static.gpu.vram_total_mb > 0:
            current_gpu = sum(t.gpu_vram_mb for t in self._active_tokens.values())
            vram_used = static.gpu.vram_used_mb
            vram_total = static.gpu.vram_total_mb
            if vram_used + current_gpu + token.gpu_vram_mb > vram_total * self._limits['gpu_vram_percent_max'] / 100:
                return False

        # 内存
        if static.memory and static.memory.total_mb > 0:
            current_mem = sum(t.memory_mb for t in self._active_tokens.values())
            mem_total = static.memory.total_mb
            mem_used = static.memory.used_mb
            if mem_used + current_mem + token.memory_mb > mem_total * self._limits['memory_percent_max'] / 100:
                return False

        return True

    def _try_wake_queued(self):
        """尝试唤醒等待队列中的任务"""
        to_remove = []
        for token in self._queue:
            if self._can_allocate(token):
                self._active_tokens[token.token_id] = token
                token.acquired_at = time.time()
                to_remove.append(token)
                _log.info("[ResourceScheduler] 队列任务唤醒: %s", token.token_id)
            else:
                break  # 队列按优先级排序，当前不能则后面的也不能
        for t in to_remove:
            self._queue.remove(t)

    def _cleanup_loop(self):
        """后台线程：定期检查超时任务并释放"""
        while True:
            time.sleep(30)
            now = time.time()
            expired = []
            with self._task_lock:
                for token in list(self._active_tokens.values()):
                    if now > token.expires_at:
                        expired.append(token)
                for token in expired:
                    token.released = True
                    del self._active_tokens[token.token_id]
                    _log.warning("[ResourceScheduler] 任务超时强制释放: %s", token.token_id)
                if expired:
                    self._try_wake_queued()

    def _sampler_loop(self):
        """后台线程：每5秒采样一次资源使用状态"""
        while True:
            time.sleep(5)
            try:
                with self._task_lock:
                    snapshot = ResourceSnapshot(
                        timestamp=time.time(),
                        cpu_total_percent=round(sum(t.cpu_percent for t in self._active_tokens.values()), 1),
                        gpu_vram_total_mb=sum(t.gpu_vram_mb for t in self._active_tokens.values()),
                        memory_total_mb=sum(t.memory_mb for t in self._active_tokens.values()),
                        disk_io_total_mbps=round(sum(t.disk_io_mbps for t in self._active_tokens.values()), 1),
                        active_tasks=len(self._active_tokens),
                        queued_tasks=len(self._queue),
                    )
                with self._history_lock:
                    self._history.append(snapshot)
                    # 只保留最近1000条（约83分钟）
                    if len(self._history) > 1000:
                        self._history = self._history[-1000:]
                # 每小时持久化到磁盘
                if int(time.time()) % 3600 < 6:
                    self._persist_history()
            except Exception as e:
                _log.error("[ResourceScheduler] 采样异常: %s", e)

    def _persist_history(self):
        """将历史记录持久化到磁盘"""
        try:
            filename = os.path.join(HISTORY_DIR, f"history_{time.strftime('%Y%m%d')}.jsonl")
            with self._history_lock:
                lines = [json.dumps(asdict(s), ensure_ascii=False) for s in self._history]
            with open(filename, 'a', encoding='utf-8') as f:
                f.write('\n'.join(lines) + '\n')
            _log.debug("[ResourceScheduler] 历史记录已持久化: %s", filename)
        except Exception as e:
            _log.error("[ResourceScheduler] 历史持久化失败: %s", e)


# 全局单例
resource_scheduler = ResourceScheduler()
