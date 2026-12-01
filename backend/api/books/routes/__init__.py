"""books 领域路由聚合：3 个独立 Blueprint。

- books_bp:      url_prefix='/api/books'       （library.py，17 路由：列表/封面/资源/容器/章节/进度/书架）
- book_meta_bp:  url_prefix='/api/book_meta'   （metadata.py，10 路由：扫描/CRUD/列表/分词/AI/清理）
- book_clean_bp: url_prefix='/api/book_clean'  （batch_clean.py：清洗规则预设 + 批量预览/应用/回滚）

此 __init__.py 导入子路由模块以触发 @bp.route 装饰器注册，并导出 bp + url_prefix。

注意：books 领域有多个独立 bp（与 video/guaxiao 单 bp 不同），
统一通过 DOMAIN_BLUEPRINTS 供 discover_blueprints() 自动发现。
"""
from backend.api.books.routes.library import books_bp  # noqa: F401
from backend.api.books.routes.metadata import book_meta_bp  # noqa: F401
from backend.api.books.routes.batch_clean import book_clean_bp  # noqa: F401

books_bp_url_prefix = '/api/books'
book_meta_bp_url_prefix = '/api/book_meta'
book_clean_bp_url_prefix = '/api/book_clean'

# 多 bp 领域统一导出（供 discover_blueprints() 自动发现）
DOMAIN_BLUEPRINTS = [
    (books_bp, '/api/books'),
    (book_meta_bp, '/api/book_meta'),
    (book_clean_bp, '/api/book_clean'),
]

__all__ = [
    'books_bp', 'book_meta_bp', 'book_clean_bp',
    'books_bp_url_prefix', 'book_meta_bp_url_prefix', 'book_clean_bp_url_prefix',
    'DOMAIN_BLUEPRINTS',
]
