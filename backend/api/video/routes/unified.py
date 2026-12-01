"""统一库存查询接口：跨域查询视频/书籍/种子等所有文件类型。

提供全局媒体库视图，支持：
- 跨域查询（video/book/torrent/audio/image 等）
- 统一筛选（format/scraped/size/mtime）
- 统一排序（按名称/大小/修改时间/刮削状态）
- 分页支持
"""
from flask import request, jsonify
from backend.api.video.routes.playback import video_bp
from src.control.security.decorators import require_login
from backend.core.base.storage import unified_inventory as ui


@video_bp.route('/unified/list', methods=['GET'])
@require_login
def unified_list():
    """统一库存查询接口，支持跨域查询和统一筛选。
    
    Query params:
        domain: 文件类型过滤（video/book/torrent/audio/image/document/comic/subtitle），可选
        format: 格式过滤（mp4/epub/torrent 等），可选
        scraped: 是否已刮削（0/1），可选
        keyword: 关键词搜索（匹配 name/title），可选
        sort_by: 排序字段（name/size/mtime/scraped/rating），默认 mtime
        sort_order: 排序方向（asc/desc），默认 desc
        page: 页码，默认 1
        per_page: 每页数量，默认 50（最大 500）
    
    Returns:
        {
            "items": [...],
            "total": int,
            "page": int,
            "per_page": int
        }
    """
    username = request.session.get('username', 'default')
    
    # 解析查询参数
    domain = request.args.get('domain', '').strip().lower() or None
    fmt = request.args.get('format', '').strip().lower() or None
    scraped = request.args.get('scraped', '').strip()
    scraped = int(scraped) if scraped in ('0', '1') else None
    
    keyword = request.args.get('keyword', '').strip() or None
    
    sort_by = request.args.get('sort_by', 'mtime').strip().lower()
    if sort_by not in ('name', 'size', 'mtime', 'scraped', 'rating'):
        sort_by = 'mtime'
    
    sort_order = request.args.get('sort_order', 'desc').strip().lower()
    if sort_order not in ('asc', 'desc'):
        sort_order = 'desc'
    
    page = max(1, int(request.args.get('page', 1) or 1))
    per_page = max(1, min(500, int(request.args.get('per_page', 50) or 50)))
    
    # 构建查询条件
    filters = {}
    if fmt:
        filters['format'] = fmt
    if scraped is not None:
        filters['scraped'] = scraped
    if keyword:
        filters['keyword'] = keyword
    
    try:
        # 查询 unified_inventory（暂不支持 sort_order，统一降序）
        records = ui.query_unified(
            username=username,
            domain=domain,
            filters=filters,
            sort_by=sort_by,
            limit=per_page,
            offset=(page - 1) * per_page
        )
        
        # 获取总数
        total = ui.count_unified(username, domain, filters)
        
        # 转换为前端友好格式
        items = []
        for rec in records:
            item = {
                'id': rec.get('id'),
                'domain': rec.get('domain', ''),
                'rel_path': rec.get('rel_path', ''),
                'name': rec.get('name', ''),
                'filename': rec.get('filename', ''),
                'size': rec.get('size', 0),
                'mtime': rec.get('mtime', 0),
                'format': rec.get('format', ''),
                'title': rec.get('title', '') or rec.get('name', ''),
                'author': rec.get('author', ''),
                'actors': rec.get('actors', ''),
                'code': rec.get('code', ''),
                'year': str(rec.get('year', '') or ''),
                'rating': float(rec.get('rating', 0) or 0),
                'description': rec.get('description', ''),
                'tags': rec.get('tags', []),
                'scraped': bool(rec.get('scraped', 0)),
                'poster_url': rec.get('poster_url', ''),
                'thumbnail_url': rec.get('thumbnail_url', ''),
                'subtitle_url': rec.get('subtitle_url', ''),
                'subtitle_available': bool(rec.get('subtitle_available', 0)),
                'type_specific_meta': rec.get('type_specific_meta', {}),
                # 域特定字段
                'total_size': rec.get('total_size', 0),  # torrent
                'file_count': rec.get('file_count', 0),  # torrent
                'protagonist': rec.get('protagonist', ''),  # book
                'cover_url': rec.get('cover_url', ''),  # book
                'has_cover': bool(rec.get('has_cover', 0)),  # book
            }
            items.append(item)
        
        return jsonify({
            'items': items,
            'total': total,
            'page': page,
            'per_page': per_page,
        })
        
    except Exception as e:
        import logging
        logging.getLogger(__name__).error(f'Unified list query failed: {e}', exc_info=True)
        return jsonify({'error': str(e)}), 500


@video_bp.route('/unified/stats', methods=['GET'])
@require_login
def unified_stats():
    """获取用户统一库存的统计信息。
    
    Returns:
        {
            "total_files": int,
            "by_domain": {
                "video": {"count": int, "total_size": int},
                "book": {"count": int, "total_size": int},
                ...
            },
            "scraped_count": int,
            "last_updated": float
        }
    """
    username = request.session.get('username', 'default')
    
    try:
        # 初始化数据库
        ui.init_db(username)
        conn = ui.get_conn(username)
        
        # 总文件数
        total_files = conn.execute(
            'SELECT COUNT(*) AS c FROM unified_files'
        ).fetchone()['c']
        
        # 按 domain 统计
        by_domain = {}
        domains = ['video', 'book', 'torrent', 'waiwu_book', 'audio', 'image', 'document', 'comic', 'subtitle']
        for domain in domains:
            row = conn.execute(
                'SELECT COUNT(*) AS cnt, COALESCE(SUM(size), 0) AS sz FROM unified_files WHERE domain = ?',
                (domain,)
            ).fetchone()
            if row['cnt'] > 0:
                by_domain[domain] = {
                    'count': row['cnt'],
                    'total_size': row['sz'],
                }
        
        # 已刮削数量
        scraped_count = conn.execute(
            'SELECT COUNT(*) AS c FROM unified_files WHERE scraped = 1'
        ).fetchone()['c']
        
        # 最后更新时间
        last_row = conn.execute(
            'SELECT MAX(updated_at) AS last FROM unified_files'
        ).fetchone()
        last_updated = last_row['last'] or 0
        
        conn.close()
        
        return jsonify({
            'total_files': total_files,
            'by_domain': by_domain,
            'scraped_count': scraped_count,
            'last_updated': last_updated,
        })
        
    except Exception as e:
        import logging
        logging.getLogger(__name__).error(f'Unified stats query failed: {e}', exc_info=True)
        return jsonify({'error': str(e)}), 500
