"""backend.api.plugin.routes：插件管理 API 路由包。

插件专属路由（如外部书院的 `/api/plugin/<id>/*`）**不在这里静态注册**：
它们由插件自己的 `plugin_src/build_blueprint()` 提供，走
`backend/api/plugin/adapters.py` 动态注册 —— 插件目录不存在时这套 URL 直接不存在。
"""
from .manager import bp
from .tts import bp as tts_bp
from .assets import bp as assets_bp

# 本域多 bp 协议：各路由自带 /api/plugin 前缀，外层不再加
# assets_bp 例外：它挂在 /plugin-assets/<id>/...（插件自带前端资源，不是 API）
DOMAIN_BLUEPRINTS = [(bp, ''), (tts_bp, ''), (assets_bp, '')]

__all__ = ['bp', 'tts_bp', 'assets_bp', 'DOMAIN_BLUEPRINTS']
