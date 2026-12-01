"""transcode 领域入口：导出 bp + url_prefix 供 discover_blueprints 使用。"""
from backend.api.transcode.routes import transcode_bp, bp, bp_url_prefix  # noqa: F401

__all__ = ['transcode_bp', 'bp', 'bp_url_prefix']
