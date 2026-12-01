"""download 领域：Gopeed 下载 + Cili 旧版兼容 + 种子管理 + 流式播放。

4 个独立 Blueprint（url_prefix 各异）：
- gopeed_bp          '/api/gopeed'   Gopeed 下载器（任务/配置/服务/种子解析）
- cili_bp            '/api/cili'     旧版磁力下载兼容
- torrent_bp         ''              种子文件管理（路由自带 /api/torrent/ 前缀）
- download_stream_bp '/api/dl_stream' 下载流式播放（边下边播）

路由层: routes/{gopeed,cili,torrent,stream}.py
服务层: services/{gopeed_service,torrent_service,stream_service}.py

FR-8 合规：routes 禁 subprocess/sqlite3/open('w')；services 禁 Flask。
"""
