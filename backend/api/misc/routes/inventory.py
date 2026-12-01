"""统一库存管理路由：统计、列表、扫描、导出、删除。

FR-8 合规：所有接口严格用户隔离，通过 session['username'] 获取当前用户。
"""
import os
import csv
import io
import time
import logging
from flask import Blueprint, request, session, jsonify, current_app, Response

from src.control.security.decorators import require_login
from backend.core.base.storage import unified_inventory as ui

logger = logging.getLogger('inventory_api')

inventory_bp = Blueprint('inventory', __name__)


@inventory_bp.route('/api/settings/inventory/stats')
@require_login
def get_stats():
    """获取当前用户的库存统计信息。"""
    username = session.get('username')
    if not username:
        return jsonify({'error': '未登录'}), 401
    
    try:
        # 按域统计
        domain_counts = {}
        for domain in ['video', 'book', 'audio', 'image', 'document', 'comic', 'torrent', 'subtitle', 'file']:
            count = ui.count_unified(username, domain)
            domain_counts[domain] = count
        
        # 总数和总大小
        total_files = sum(domain_counts.values())
        
        # 计算总大小（需要查询）
        records = ui.query_unified(username, limit=100000)  # 获取所有记录
        total_size = sum(r.get('size', 0) for r in records if r.get('size'))
        
        # 已刮削数量
        scraped_count = ui.count_unified(username, filters={'scraped': 1})
        
        return jsonify({
            'domain_counts': domain_counts,
            'total_files': total_files,
            'total_size': total_size,
            'scraped_count': scraped_count,
        })
    
    except Exception as e:
        logger.error(f"获取统计失败: {e}", exc_info=True)
        return jsonify({'error': str(e)}), 500


@inventory_bp.route('/api/settings/inventory/list')
@require_login
def get_list():
    """获取当前用户的库存列表（支持分页、筛选、搜索）。"""
    username = session.get('username')
    if not username:
        return jsonify({'error': '未登录'}), 401
    
    try:
        page = max(1, int(request.args.get('page', 1)))
        per_page = min(200, max(1, int(request.args.get('per_page', 50))))
        domain = request.args.get('domain', '').strip()
        fmt = request.args.get('format', '').strip()
        keyword = request.args.get('keyword', '').strip()
        
        # 构建筛选条件
        filters = {}
        if fmt:
            filters['format'] = fmt
        if keyword:
            filters['keyword'] = keyword
        
        # 查询
        records = ui.query_unified(
            username=username,
            domain=domain if domain else None,
            filters=filters,
            sort_by='mtime',
            sort_order='desc',
            limit=per_page,
            offset=(page - 1) * per_page
        )
        
        total = ui.count_unified(
            username=username,
            domain=domain if domain else None,
            filters=filters
        )
        
        # 转换为前端友好格式
        items = []
        for rec in records:
            items.append({
                'id': rec.get('id'),
                'domain': rec.get('domain', ''),
                'rel_path': rec.get('rel_path', ''),
                'name': rec.get('name', '') or os.path.basename(rec.get('rel_path', '')),
                'format': rec.get('format', ''),
                'size': rec.get('size', 0),
                'mtime': rec.get('mtime', 0),
                'scraped': rec.get('scraped', 0),
                'title': rec.get('title', ''),
            })
        
        pages = (total + per_page - 1) // per_page if total > 0 else 1
        
        return jsonify({
            'items': items,
            'total': total,
            'page': page,
            'per_page': per_page,
            'pages': pages,
        })
    
    except Exception as e:
        logger.error(f"获取列表失败: {e}", exc_info=True)
        return jsonify({'error': str(e)}), 500


@inventory_bp.route('/api/settings/inventory/scan', methods=['POST'])
@require_login
def trigger_scan():
    """触发全量扫描并同步到统一库存。"""
    username = session.get('username')
    if not username:
        return jsonify({'error': '未登录'}), 401
    
    try:
        # 获取用户允许路径
        um = current_app.config['USER_MANAGER']
        user_info = um.get_user_info(username)
        allowed_paths = user_info.get('allowed_paths', []) if user_info else []
        
        if not allowed_paths:
            return jsonify({'error': '用户没有允许的扫描路径'}), 400
        
        # 执行扫描
        from backend.core.core.task.media_scan_task import scan_and_sync_unified
        result = scan_and_sync_unified(username, allowed_paths)
        
        return jsonify({
            'success': True,
            'stats': result,
        })
    
    except Exception as e:
        logger.error(f"扫描失败: {e}", exc_info=True)
        return jsonify({'error': str(e)}), 500


@inventory_bp.route('/api/settings/inventory/export')
@require_login
def export_csv():
    """导出当前用户的库存数据为 CSV。"""
    username = session.get('username')
    if not username:
        return jsonify({'error': '未登录'}), 401
    
    try:
        domain = request.args.get('domain', '').strip()
        fmt = request.args.get('format', '').strip()
        keyword = request.args.get('keyword', '').strip()
        
        # 构建筛选条件
        filters = {}
        if fmt:
            filters['format'] = fmt
        if keyword:
            filters['keyword'] = keyword
        
        # 查询所有记录（不分页）
        records = ui.query_unified(
            username=username,
            domain=domain if domain else None,
            filters=filters,
            limit=100000
        )
        
        # 生成 CSV
        output = io.StringIO()
        writer = csv.writer(output)
        
        # 表头
        writer.writerow(['域', '文件名', '相对路径', '格式', '大小(MB)', '修改时间', '刮削状态', '标题'])
        
        # 数据行
        for rec in records:
            size_mb = round(rec.get('size', 0) / 1024 / 1024, 2) if rec.get('size') else 0
            mtime = time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(rec.get('mtime', 0))) if rec.get('mtime') else ''
            writer.writerow([
                rec.get('domain', ''),
                rec.get('name', '') or os.path.basename(rec.get('rel_path', '')),
                rec.get('rel_path', ''),
                rec.get('format', ''),
                size_mb,
                mtime,
                '已刮削' if rec.get('scraped') else '未刮削',
                rec.get('title', ''),
            ])
        
        # 返回 CSV 文件
        output.seek(0)
        timestamp = time.strftime('%Y%m%d_%H%M%S')
        filename = f'inventory_{username}_{timestamp}.csv'
        
        return Response(
            output.getvalue(),
            mimetype='text/csv; charset=utf-8-sig',  # UTF-8 with BOM for Excel
            headers={
                'Content-Disposition': f'attachment; filename="{filename}"'
            }
        )
    
    except Exception as e:
        logger.error(f"导出失败: {e}", exc_info=True)
        return jsonify({'error': str(e)}), 500


@inventory_bp.route('/api/settings/inventory/delete', methods=['POST'])
@require_login
def delete_record():
    """删除指定库存记录（不删除实际文件）。"""
    username = session.get('username')
    if not username:
        return jsonify({'error': '未登录'}), 401
    
    try:
        data = request.get_json()
        domain = data.get('domain', '')
        rel_path = data.get('rel_path', '')
        
        if not domain or not rel_path:
            return jsonify({'error': '缺少参数'}), 400
        
        # 删除记录
        conn = ui._get_conn(username)
        try:
            cursor = conn.execute(
                'DELETE FROM unified_files WHERE domain=? AND rel_path=?',
                (domain, rel_path)
            )
            conn.commit()
            
            deleted = cursor.rowcount
            
            if deleted > 0:
                logger.info(f"用户 {username} 删除库存记录: {domain}/{rel_path}")
                return jsonify({'success': True, 'deleted': deleted})
            else:
                return jsonify({'error': '记录不存在或无权限'}), 404
        
        finally:
            conn.close()
    
    except Exception as e:
        logger.error(f"删除失败: {e}", exc_info=True)
        return jsonify({'error': str(e)}), 500
