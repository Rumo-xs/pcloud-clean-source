"""backend.api.source.routes —— 外部影视源（协议 v1）HTTP 门面。

各 bp 自带 `/api/source` 前缀语义，外层 prefix 统一给 `/api/source`：

  ── P1 骨架 ──────────────────────────────────────────────
  GET  /api/source/installed     已启用源 + 能力集（UI 由能力驱动生成 / 入口显隐依据）
  GET  /api/source/search        检索（kw 非空）/ 浏览（kw 空）
  GET  /api/source/filters       动态筛选表单 schema
  GET  /api/source/settings      内容分级等偏好
  POST /api/source/settings      写偏好（需 CSRF）
  ── P2 检索 ──────────────────────────────────────────────
  GET  /api/source/detail        详情 + 剧集树（?u=src://plugin/item）
  GET  /api/source/preview       预览素材（海报/截图/试看片段）
  GET  /api/source/image         封面代理（签名引用 + 磁盘 LRU，剥 Referer）
  ── P3 播放与入库 ────────────────────────────────────────
  POST /api/source/resolve       签发宿主播放地址（远端 URL 不出网）
  GET  /api/source/play          播放/Range/播放列表代理（HLS 分片改写为同源）
  GET  /api/source/library       片库（侧载）列表
  POST /api/source/library       加入片库（需 CSRF）
  POST /api/source/library/remove 移出片库（需 CSRF）
  ── 用户侧状态（落 SQL，带 owner=external 归属声明）────────
  GET/POST/DELETE /api/source/bookmarks   外部源书签（本地是 video_bookmarks，两表互不可见）
  GET/POST        /api/source/progress    播放进度（含 continue_watch）
  GET             /api/source/progress/list  最近在看的
  GET/POST        /api/source/meta        宿主侧元数据（对该外部条目的注释/自定义字段）
  GET             /api/source/state/audit 按 owner 汇总，归属声明的可审计入口

⚠ 本域**只做 HTTP**，协议适配全部在 `backend/core/core/source_host`（无 flask）。
  `/play` 与 `/image` 会被高频调用（一集短剧几十个分片），响应带 `X-Log-Quiet: 1`。
"""
from .detail import bp as detail_bp
from .filters import bp as filters_bp
from .installed import bp as installed_bp
from .library import bp as library_bp
from .media import bp as media_bp
from .playback_state import bp as state_bp
from .resolve import bp as resolve_bp
from .search import bp as search_bp
from .settings import bp as settings_bp

DOMAIN_BLUEPRINTS = [
    (installed_bp, '/api/source'),
    (search_bp, '/api/source'),
    (filters_bp, '/api/source'),
    (settings_bp, '/api/source'),
    (detail_bp, '/api/source'),
    (media_bp, '/api/source'),
    (resolve_bp, '/api/source'),
    (library_bp, '/api/source'),
    (state_bp, '/api/source'),
]

__all__ = [
    'DOMAIN_BLUEPRINTS',
    'installed_bp', 'search_bp', 'filters_bp', 'settings_bp',
    'detail_bp', 'media_bp', 'resolve_bp', 'library_bp', 'state_bp',
]
