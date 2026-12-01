"""分词工具服务：封装 book_segmenter 引擎。

FR-8 合规：services 层 0 Flask 导入。
仅转发 src.core.engine.book_segmenter 的两个能力，供 routes/metadata.py 调用。
"""
from src.core.engine.book_segmenter import is_backend_available, extract_top_words

__all__ = ['is_backend_available', 'extract_top_words']
