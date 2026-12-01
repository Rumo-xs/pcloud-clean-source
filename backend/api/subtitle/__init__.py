"""subtitle 领域入口：导出 bp + url_prefix 供 discover_blueprints 使用。"""
from backend.api.subtitle.routes import subtitle_dl_bp, bp, bp_url_prefix  # noqa: F401

__all__ = ['subtitle_dl_bp', 'bp', 'bp_url_prefix']
