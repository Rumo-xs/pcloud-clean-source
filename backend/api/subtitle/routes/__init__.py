"""subtitle 领域路由聚合：所有子路由文件共用同一 subtitle_dl_bp 实例。

subtitle_dl_bp 在 download.py 中定义（url_prefix='/api/subtitle'），manage.py import 同一实例。
此 __init__.py 导入所有子路由模块以触发路由注册，并导出 bp 供 discover_blueprints 使用。

别名 bp = subtitle_dl_bp，用于 discover_blueprints() 统一发现。
"""
from backend.api.subtitle.routes.download import subtitle_dl_bp  # noqa: F401

# 导入子路由模块以触发 @subtitle_dl_bp.route 装饰器注册
from backend.api.subtitle.routes import manage as _manage_mod  # noqa: F401

# discover_blueprints() 统一别名
bp = subtitle_dl_bp
bp_url_prefix = '/api/subtitle'

__all__ = ['subtitle_dl_bp', 'bp', 'bp_url_prefix']
