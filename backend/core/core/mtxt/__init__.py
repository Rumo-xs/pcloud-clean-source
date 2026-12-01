"""mtxt 纯算法层：音频处理 / VAD / 识别 / 繁简转换 / 文本后处理 / 段落切分 / mtxt 格式读写。

单一职责：只放零 Flask 依赖的算法与格式读写；由 backend/core/core/task/mtxt_task.py
与 backend/api/mtxt/* 共同复用，故必须位于引擎层（core），不得放回 api。
"""
