"""transcode 领域路由聚合：所有子路由文件共用同一 transcode_bp 实例。

transcode_bp 在 task.py 中定义（url_prefix='/api/transcode'），config.py import 同一实例。
此 __init__.py 导入所有子路由模块以触发路由注册，并导出 bp 供 discover_blueprints 使用。

别名 bp = transcode_bp，用于 discover_blueprints() 统一发现。
"""
from backend.api.transcode.routes.task import transcode_bp  # noqa: F401

# 导入子路由模块以触发 @transcode_bp.route 装饰器注册
from backend.api.transcode.routes import config as _config_mod  # noqa: F401

# discover_blueprints() 统一别名
bp = transcode_bp
bp_url_prefix = '/api/transcode'

__all__ = ['transcode_bp', 'bp', 'bp_url_prefix']
