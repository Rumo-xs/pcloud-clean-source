"""批量清洗专用的数据访问层（books 表读写）。

单一职责：只做 SQL，不做规则解析、不做路径解析、不含 Flask。
复用 meta_service 的连接与锁，避免第二套 sqlite 配置。

约定：manual=1 表示该条元数据由「批量清洗规则」生成，
      manual=0 且 scraped=1 表示 AI 刮削或人工编辑过的结果（默认不覆盖）。
"""
import json
import time

from backend.api.books.services.meta_service import (
    _get_db_conn, _db_lock, _row_to_dict, _parse_tags,
)

# 预览一次最多取多少条，避免超大目录把内存和响应体撑爆
DEFAULT_PAGE_SIZE = 500   # 预览默认每页条数（仅作默认值，不再作为硬性上限）

_LIKE_ESCAPE = '\\'


def _escape_like(text):
    """转义 LIKE 通配符：路径里 _ 很常见，不转义会误匹配。"""
    out = text.replace(_LIKE_ESCAPE, _LIKE_ESCAPE * 2)
    out = out.replace('%', _LIKE_ESCAPE + '%')
    out = out.replace('_', _LIKE_ESCAPE + '_')
    return out


def _prefix_clause(prefix):
    """返回 (where 片段, 参数)。空前缀表示全库。"""
    if not prefix:
        return '1=1', []
    return "path LIKE ? ESCAPE '\\'", [_escape_like(prefix) + '%']


def count_books_under_prefix(username, prefix):
    """统计前缀下的书籍总数 / 已被保护（真刮削）数量。"""
    clause, params = _prefix_clause(prefix)
    conn = _get_db_conn(username)
    try:
        total = conn.execute(
            f'SELECT COUNT(*) AS c FROM books WHERE {clause} AND missing=0', params
        ).fetchone()['c']
        protected = conn.execute(
            f'SELECT COUNT(*) AS c FROM books WHERE {clause} AND missing=0 '
            f'AND scraped=1 AND COALESCE(manual,0)=0', params
        ).fetchone()['c']
    finally:
        conn.close()
    return {'total': total, 'protected': protected}


def list_books_under_prefix(username, prefix, include_protected=True, limit=DEFAULT_PAGE_SIZE, offset=0):
    """取出前缀下的候选书籍，供清洗预览。

    include_protected=False 时直接在 SQL 层排除「真刮削」记录。
    """
    clause, params = _prefix_clause(prefix)
    sql = (f'SELECT id, path, filename, size, format, scraped, COALESCE(manual,0) AS manual, '
           f'title, author, tags FROM books WHERE {clause} AND missing=0')
    if not include_protected:
        sql += ' AND NOT (scraped=1 AND COALESCE(manual,0)=0)'
    sql += ' ORDER BY "index" ASC LIMIT ? OFFSET ?'
    params = list(params) + [int(limit), int(offset)]

    conn = _get_db_conn(username)
    try:
        rows = conn.execute(sql, params).fetchall()
    finally:
        conn.close()

    items = []
    for row in rows:
        data = _row_to_dict(row)
        data['tags'] = _parse_tags(data.get('tags'))
        items.append(data)
    return items


def apply_clean_results(username, results, overwrite=False):
    """把清洗结果批量写回 books 表。

    results: [{id, title, author, tags: [...]}]
    overwrite=False 时跳过「真刮削」记录（scraped=1 且 manual=0）。
    返回 {updated, skipped, missing}
    """
    if not results:
        return {'updated': 0, 'skipped': 0, 'missing': 0}

    now = time.time()
    updated = skipped = missing = 0

    with _db_lock:
        conn = _get_db_conn(username)
        try:
            for item in results:
                bid = item.get('id')
                if bid is None:
                    missing += 1
                    continue
                row = conn.execute(
                    'SELECT scraped, COALESCE(manual,0) AS manual FROM books WHERE id=?', (bid,)
                ).fetchone()
                if not row:
                    missing += 1
                    continue
                if not overwrite and row['scraped'] == 1 and row['manual'] == 0:
                    skipped += 1
                    continue
                tags = item.get('tags') or []
                if not isinstance(tags, list):
                    tags = [str(tags)]
                conn.execute(
                    'UPDATE books SET title=?, author=?, tags=?, scraped=1, manual=1, updated_at=? WHERE id=?',
                    (
                        str(item.get('title') or '').strip(),
                        str(item.get('author') or '').strip(),
                        json.dumps(tags, ensure_ascii=False),
                        now,
                        bid,
                    )
                )
                updated += 1
            conn.commit()
        finally:
            conn.close()

    return {'updated': updated, 'skipped': skipped, 'missing': missing}


def reset_batch_results(username, prefix):
    """回滚：把前缀下由批量清洗生成的记录还原为未刮削（保留文件名等原始字段）。"""
    clause, params = _prefix_clause(prefix)
    with _db_lock:
        conn = _get_db_conn(username)
        try:
            cur = conn.execute(
                f"UPDATE books SET title='', author='', tags='[]', scraped=0, manual=0, updated_at=? "
                f'WHERE {clause} AND COALESCE(manual,0)=1',
                [time.time()] + list(params)
            )
            count = cur.rowcount
            conn.commit()
        finally:
            conn.close()
    return count
