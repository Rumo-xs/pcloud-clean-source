"""download 领域路由聚合：4 个独立 Blueprint，各自 url_prefix 不变。

与 guaxiao/video 领域不同，download 领域包含 4 个独立 bp：
- gopeed_bp:          url_prefix='/api/gopeed'
- cili_bp:            url_prefix='/api/cili'
- torrent_bp:         url_prefix='' （路由自带 /api/torrent/ 前缀）
- download_stream_bp: url_prefix='/api/dl_stream'

web_main.py 仍通过 api_grop shim 导入并注册这 4 个 bp（保持旧 url_prefix）。
discover_blueprints() 暂不支持多 bp 领域，需手动注册。

FR-8 合规：routes 层禁 subprocess/sqlite3/open('w')（已下沉 services）。
"""
# 导入子路由模块以触发 @bp.route 装饰器注册
from backend.api.download.routes.gopeed import gopeed_bp  # noqa: F401
from backend.api.download.routes.cili import cili_bp  # noqa: F401
from backend.api.download.routes.torrent import torrent_bp  # noqa: F401
from backend.api.download.routes.stream import download_stream_bp  # noqa: F401

# 各 bp 对应的 url_prefix（与 web_main.py 旧注册保持一致）
BP_URL_PREFIXES = {
    'gopeed_bp': '/api/gopeed',
    'cili_bp': '/api/cili',
    'torrent_bp': '',
    'download_stream_bp': '/api/dl_stream',
}

# 多 bp 领域统一导出（供 discover_blueprints() 自动发现）
DOMAIN_BLUEPRINTS = [
    (gopeed_bp, '/api/gopeed'),
    (cili_bp, '/api/cili'),
    (torrent_bp, ''),
    (download_stream_bp, '/api/dl_stream'),
]

__all__ = [
    'gopeed_bp',
    'cili_bp',
    'torrent_bp',
    'download_stream_bp',
    'BP_URL_PREFIXES',
    'DOMAIN_BLUEPRINTS',
]
