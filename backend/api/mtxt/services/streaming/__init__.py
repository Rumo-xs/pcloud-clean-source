"""流式识别子包。

职责：提供音频流式识别能力，与现有批量识别任务并存。
架构：
- engine_base：流式引擎抽象接口
- funasr_stream_adapter：FunASR 伪流式适配（VAD 切分 + 逐段推送）
- stream_session：会话状态机管理
- stream_service：业务编排（音频切分、引擎调用、事件推送）
"""
