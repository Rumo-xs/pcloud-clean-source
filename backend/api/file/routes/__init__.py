"""file 领域路由聚合：所有子路由文件共用同一 file_bp 实例。

file_bp 在 ops.py 中定义，其他子路由文件 import 同一实例。
此 __init__.py 导入所有子路由模块以触发路由注册，并导出 bp 供 discover_blueprints 使用。

别名 bp = file_bp，用于 discover_blueprints() 统一发现。

FR-8 合规：routes 层禁 subprocess/sqlite3/open('w')（写入已下沉 services/file_service.py）。
"""
from backend.api.file.routes.ops import file_bp  # noqa: F401

# 导入子路由模块以触发 @file_bp.route 装饰器注册（顺序无要求，因 file_bp 已创建）
from backend.api.file.routes import list as _list_mod  # noqa: F401
from backend.api.file.routes import upload as _upload_mod  # noqa: F401
from backend.api.file.routes import download as _download_mod  # noqa: F401
from backend.api.file.routes import archive as _archive_mod  # noqa: F401
from backend.api.file.routes import move as _move_mod  # noqa: F401

# discover_blueprints() 统一别名
bp = file_bp
bp_url_prefix = '/api/file'

__all__ = ['file_bp', 'bp', 'bp_url_prefix']
