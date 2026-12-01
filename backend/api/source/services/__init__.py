"""source 服务层聚合包。

6 个服务模块（纯工具，0 Flask 导入）：
- prefs:          外部影视源偏好（按用户，`source_settings.json`，默认 allow_adult=False）
- catalog:        源的可见性判定（内容分级）、条目描述、按 id 取用、后台预热
- cache:          方法级 TTL 内存缓存（协议 §8 的 TTL 表）
- invoke:         调用插件方法 + 缓存 + 错误归一（只读路由的唯一调用入口）
- image_cache:    封面代理的磁盘 LRU 与图片签名规整（JPEG SOI 修补 / 剥 Referer）
- external_media: `external_media` 表（侧载片库）
- source_store:   `source_bookmarks` / `source_progress` / `source_meta`（显式 owner=external）
- _db:            本域各存储模块共用的建表与锁底座（复用 unified_inventory 的连接）

FR 合规：本包内所有模块禁 Flask（current_app/session/request）。
协议适配（进程/帧/SSRF/签名）在 `backend/core/core/source_host`，同样无 flask。
"""
from . import (cache, catalog, external_media, image_cache, invoke, prefs,
               source_store)

__all__ = ['cache', 'catalog', 'external_media', 'image_cache', 'invoke',
           'prefs', 'source_store']
