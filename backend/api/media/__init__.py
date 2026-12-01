"""media 领域入口：导出 3 个独立 bp + 主 bp 别名供 discover_blueprints 使用。"""
from backend.api.media.routes import (  # noqa: F401
    gallery_bp, comic_bp, music_bp,
    bp, bp_url_prefix, media_blueprints,
)

__all__ = [
    'gallery_bp', 'comic_bp', 'music_bp',
    'bp', 'bp_url_prefix', 'media_blueprints',
]
