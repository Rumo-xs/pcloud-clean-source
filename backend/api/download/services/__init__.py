"""download 服务层聚合包。

3 个服务模块（纯工具，0 Flask 导入）：
- gopeed_service: Gopeed 进程管理 + HTTP API + 监控线程 + Tracker 列表 + Cili 下载器进程管理
- torrent_service: bencode 解析 + SQLite 数据库查询 + 文件扫描 + 导出工具
- stream_service: FFmpeg HLS 转码会话 + 会话管理器 + 进度查询
"""
