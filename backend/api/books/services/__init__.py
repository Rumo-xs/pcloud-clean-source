"""books 服务层聚合包。

3 个服务模块（纯工具，0 Flask 导入）：
- book_service:     书籍读取/EPUB缓存/阅读进度/书架 JSON 工具
- meta_service:     SQLite 主索引+JSON 元数据+扫描入库+高级 DB 操作
- segmenter_service: 分词引擎转发（is_backend_available / extract_top_words）

FR-8 合规：本包内所有模块禁 Flask（current_app/session/request）。
routes 层禁 subprocess/sqlite3/open('w')，通过本包完成底层 IO。
"""
