"""backend.api.aihub.routes 包：导出 aihub 蓝图（自带 /api/aihub 前缀）。"""
from .summary import bp
from .packs import bp as packs_bp

DOMAIN_BLUEPRINTS = [(bp, ''), (packs_bp, '')]

__all__ = ['bp', 'packs_bp', 'DOMAIN_BLUEPRINTS']
