"""video 领域路由聚合：所有子路由文件共用同一 video_bp 实例。

video_bp 在 playback.py 中定义，其他子路由文件 import 同一实例。
此 __init__.py 导入所有子路由模块以触发路由注册，并导出 bp 供 discover_blueprints 使用。

别名 bp = video_bp，用于 discover_blueprints() 统一发现。
"""
from backend.api.video.routes.playback import video_bp  # noqa: F401

# 导入子路由模块以触发 @video_bp.route 装饰器注册（顺序无要求，因 video_bp 已创建）
from backend.api.video.routes import list as _list_mod  # noqa: F401
from backend.api.video.routes import subtitle as _subtitle_mod  # noqa: F401
from backend.api.video.routes import series as _series_mod  # noqa: F401
from backend.api.video.routes import metadata as _metadata_mod  # noqa: F401
from backend.api.video.routes import filter as _filter_mod  # noqa: F401
from backend.api.video.routes import tag as _tag_mod  # noqa: F401
from backend.api.video.routes import playlist as _playlist_mod  # noqa: F401
from backend.api.video.routes import queue as _queue_mod  # noqa: F401
from backend.api.video.routes import history as _history_mod  # noqa: F401
from backend.api.video.routes import bookmark as _bookmark_mod  # noqa: F401
from backend.api.video.routes import watch_later as _watch_later_mod  # noqa: F401
from backend.api.video.routes import webrtc_test as _webrtc_test_mod  # noqa: F401
from backend.api.video.routes import unified as _unified_mod  # noqa: F401

# discover_blueprints() 统一别名
bp = video_bp
bp_url_prefix = '/api/video'

__all__ = ['video_bp', 'bp', 'bp_url_prefix']
