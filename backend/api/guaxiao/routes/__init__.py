"""guaxiao 领域路由聚合：所有子路由文件共用同一 guaxiao_bp 实例。

guaxiao_bp 在 status.py 中定义，其他子路由文件 import 同一实例。
此 __init__.py 导入所有子路由模块以触发路由注册，并导出 bp 供 discover_blueprints 使用。

别名 bp = guaxiao_bp，用于 discover_blueprints() 统一发现。

FR-8 合规：routes 层禁 subprocess/Popen/ffmpeg/ffprobe/sqlite3/open('w'/'a')（已下沉 services）。
"""
from backend.api.guaxiao.routes.status import guaxiao_bp  # noqa: F401

# 导入子路由模块以触发 @guaxiao_bp.route 装饰器注册（顺序无要求，因 guaxiao_bp 已创建）
from backend.api.guaxiao.routes import video as _video_mod  # noqa: F401
from backend.api.guaxiao.routes import actor as _actor_mod  # noqa: F401
from backend.api.guaxiao.routes import poster as _poster_mod  # noqa: F401
from backend.api.guaxiao.routes import dynamic as _dynamic_mod  # noqa: F401
from backend.api.guaxiao.routes import save as _save_mod  # noqa: F401
from backend.api.guaxiao.routes import name as _name_mod  # noqa: F401
from backend.api.guaxiao.routes import site as _site_mod  # noqa: F401
from backend.api.guaxiao.routes import scrape as _scrape_mod  # noqa: F401
from backend.api.guaxiao.routes import export as _export_mod  # noqa: F401
from backend.api.guaxiao.routes import table as _table_mod  # noqa: F401
from backend.api.guaxiao.routes import prompt as _prompt_mod  # noqa: F401
from backend.api.guaxiao.routes import smart_scraper as _smart_scraper_mod  # noqa: F401
from backend.api.guaxiao.routes import meta_enhancer as _meta_enhancer_mod  # noqa: F401

# discover_blueprints() 统一别名
bp = guaxiao_bp
bp_url_prefix = ''  # guaxiao 路由本身已带 /api/guaxiao 前缀，外层不再加

__all__ = ['guaxiao_bp', 'bp', 'bp_url_prefix']
