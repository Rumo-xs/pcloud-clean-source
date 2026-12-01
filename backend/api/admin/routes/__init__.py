"""admin 领域路由聚合：所有子路由文件共用同一 admin_bp 实例。

admin_bp 在 user.py 中定义，其他子路由文件 import 同一实例。
此 __init__.py 导入所有子路由模块以触发路由注册，并导出 bp 供 discover_blueprints 使用。

别名 bp = admin_bp，bp_url_prefix = '/api/admin'，用于 discover_blueprints() 统一发现。

FR-8 合规：routes 层禁 subprocess/ffmpeg/ffprobe/sqlite3/open('w'/'a')（已下沉 services）。
"""
from backend.api.admin.routes.user import admin_bp  # noqa: F401

# 导入子路由模块以触发 @admin_bp.route 装饰器注册（顺序无要求，因 admin_bp 已创建）
from backend.api.admin.routes import config as _config_mod  # noqa: F401
from backend.api.admin.routes import engine as _engine_mod  # noqa: F401
from backend.api.admin.routes import system as _system_mod  # noqa: F401
from backend.api.admin.routes import task as _task_mod  # noqa: F401
from backend.api.admin.routes import network as _network_mod  # noqa: F401
from backend.api.admin.routes import translate as _translate_mod  # noqa: F401

# discover_blueprints() 统一别名
bp = admin_bp
bp_url_prefix = '/api/admin'

__all__ = ['admin_bp', 'bp', 'bp_url_prefix']
