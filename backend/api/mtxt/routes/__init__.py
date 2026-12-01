"""mtxt routes 聚合：导入子路由触发注册，导出 bp 供 discover_blueprints 使用。

FR-8 合规：routes 层禁 subprocess/ffmpeg/sqlite3 写操作（已下沉 services）。
"""
from backend.api.mtxt.routes.workshop import mtxt_bp  # noqa: F401
from backend.api.mtxt.routes import recognize as _r  # noqa: F401
from backend.api.mtxt.routes import reader as _rd  # noqa: F401
from backend.api.mtxt.routes import note as _n  # noqa: F401
from backend.api.mtxt.routes import proofread as _p  # noqa: F401  v2 校对/记忆/繁简/段落
from backend.api.mtxt.routes import hotword as _hw  # noqa: F401  热词管理
from backend.api.mtxt.routes import knowledge_base as _kb  # noqa: F401  知识库管理
from backend.api.mtxt.routes import ai_proofread as _aip  # noqa: F401  AI 校对
from backend.api.mtxt.routes import arsm as _arsm  # noqa: F401  有声书集整书转写

bp = mtxt_bp
bp_url_prefix = ''  # 路由本身已带 /api/mtxt 前缀

__all__ = ['mtxt_bp', 'bp', 'bp_url_prefix']
