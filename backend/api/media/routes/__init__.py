"""media 领域路由聚合：3 个独立 Blueprint（gallery_bp / comic_bp / music_bp）。

每个 bp 保持独立，分别由 web_main.py 以各自 url_prefix 注册：
  gallery_bp -> '/api/gallery'
  comic_bp   -> '/api'
  music_bp   -> '/api/music'

此 __init__.py 导入所有子路由模块以触发路由注册，并导出 bp 供 discover_blueprints 使用。
别名 bp = gallery_bp（主 bp），media_blueprints 列出全部 3 个 bp 供未来统一注册。
"""
from backend.api.media.routes.gallery import gallery_bp  # noqa: F401
from backend.api.media.routes.comic import comic_bp  # noqa: F401
from backend.api.media.routes.music import music_bp  # noqa: F401

# discover_blueprints() 统一别名（主 bp）
bp = gallery_bp
bp_url_prefix = '/api/gallery'

# 全部 bp 及其 url_prefix（供未来迁移到 discover_blueprints 统一注册）
media_blueprints = [
    (gallery_bp, '/api/gallery'),
    (comic_bp, '/api'),
    (music_bp, '/api/music'),
]

# 多 bp 领域统一导出（供 discover_blueprints() 自动发现）
DOMAIN_BLUEPRINTS = media_blueprints

__all__ = [
    'gallery_bp', 'comic_bp', 'music_bp',
    'bp', 'bp_url_prefix', 'media_blueprints', 'DOMAIN_BLUEPRINTS',
]
