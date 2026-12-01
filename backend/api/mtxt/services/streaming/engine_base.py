"""流式识别引擎抽象接口。

定义统一的流式引擎接口，具体实现由各适配器提供。
未来可插接 Whisper/SenseVoice 等原生流式引擎。
"""
from __future__ import annotations

import abc
from dataclasses import dataclass, field
from typing import Callable, Iterator, Optional


@dataclass
class StreamSegment:
    """单段识别结果。"""
    text: str                       # 识别文本
    start_ms: int                   # 段起始时间（毫秒）
    end_ms: int                     # 段结束时间（毫秒）
    is_final: bool = True           # 是否为最终结果（伪流式均为 True）
    segment_index: int = 0          # 段序号
    error: Optional[str] = None     # 错误信息（非 None 表示该段识别失败）


@dataclass
class StreamConfig:
    """流式识别配置。"""
    engine: str = 'funasr'          # 引擎名称
    language: str = 'zh'            # 语言代码
    sample_rate: int = 16000        # 采样率
    max_segment_ms: int = 30000     # 单段最大时长（毫秒）
    min_segment_ms: int = 500       # 单段最小时长（毫秒）
    extra: dict = field(default_factory=dict)  # 引擎特定参数


class StreamEngineBase(abc.ABC):
    """流式识别引擎抽象基类。

    子类需实现 recognize_stream 方法，逐段产出识别结果。
    伪流式引擎通过 VAD 预切分 + 逐段调用实现流式效果。
    """

    @property
    @abc.abstractmethod
    def name(self) -> str:
        """引擎名称。"""

    @abc.abstractmethod
    def recognize_stream(
        self,
        audio_path: str,
        start_ms: int,
        end_ms: int,
        config: StreamConfig,
        stop_check: Callable[[], bool] = lambda: False,
    ) -> Iterator[StreamSegment]:
        """流式识别音频区间，逐段产出结果。

        参数：
            audio_path: 音频文件路径
            start_ms: 起始时间（毫秒），0 表示从头
            end_ms: 结束时间（毫秒），-1 表示到末尾
            config: 流式配置
            stop_check: 停止检查回调，返回 True 时应尽快结束

        产出：StreamSegment 对象，每段识别完即 yield
        """
        raise NotImplementedError

    @abc.abstractmethod
    def is_available(self) -> bool:
        """引擎是否可用（模型已加载/依赖已安装）。"""
        return False


def get_engine(name: str) -> Optional[StreamEngineBase]:
    """按名称获取流式引擎实例。

    延迟导入，避免未安装依赖时主服务启动失败。
    """
    if name == 'funasr':
        from backend.api.mtxt.services.streaming.funasr_stream_adapter import FunasrStreamAdapter
        return FunasrStreamAdapter()
    # 未来可扩展其他引擎
    return None
