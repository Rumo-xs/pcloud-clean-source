"""种子文件管理路由：扫描 + 列表 + 解析 + 搜索 + 导出。

定义唯一 torrent_bp Blueprint。FR-8 合规：routes 层禁 subprocess/sqlite3/open('w')。
所有 sqlite3 操作已下沉 services/torrent_service.py，routes 仅调用查询函数。
路径解析依赖 current_app/session，按约束保留在 routes 层。
"""
import os
import time
import logging
import threading
import openpyxl
from io import BytesIO
from urllib.parse import unquote

from flask import Blueprint, request, session, jsonify, current_app, send_file

from src.control.security.decorators import require_login
from src.control.security.csrf import validate_csrf
from src.core.file.file_manager import FileManager

from backend.api.download.services.torrent_service import (
    TORRENT_EXTS,
    _scan_torrents,
    get_torrent_cache,
    set_torrent_cache,
    get_parse_progress,
    is_parse_running,
    _do_parse_all_torrents,
    db_exists,
    query_torrent_files_unified,
    query_search_files_unified,
    query_all_files_unified,
    query_export_table2_unified,
    query_export_table2_all_unified,
    _format_bytes_for_export,
    _sanitize_sheet_name,
)

torrent_bp = Blueprint('torrent', __name__)
logger = logging.getLogger('torrent')


# ========== Flask 依赖辅助函数 ==========

def _get_user_allowed_paths():
    """获取当前用户的 allowed_paths"""
    um = current_app.config.get('USER_MANAGER')
    if not um or not session.get('username'):
        return []
    user = um.get_user_info(session['username'])
    return FileManager._get_allowed_paths(user)


def _get_all_torrents_for_user():
    """获取当前用户所有允许目录下的种子文件"""
    allowed = _get_user_allowed_paths()
    if not allowed:
        return []

    torrents = []
    for base_idx, base in enumerate(allowed):
        try:
            abs_base = os.path.abspath(base)
            if not os.path.isdir(abs_base):
                continue
            prefix = f'@{base_idx}/' if len(allowed) > 1 else ''
            torrents.extend(_scan_torrents(abs_base, prefix))
        except Exception:
            continue
    return torrents


def _find_torrent_path(torrent_id):
    """根据种子ID找到实际文件路径"""
    um = current_app.config.get('USER_MANAGER')
    if not um or not session.get('username'):
        return None
    user = um.get_user_info(session['username'])

    video_path = FileManager.resolve_path(user, torrent_id)
    if video_path and os.path.isfile(video_path):
        return video_path

    allowed = _get_user_allowed_paths()
    if not allowed:
        return None

    clean_path = torrent_id
    if clean_path.startswith('@'):
        try:
            first_seg = clean_path.split('/', 1)[0]
            idx = int(first_seg[1:])
            if 0 <= idx < len(allowed):
                clean_path = clean_path[len(first_seg):].lstrip('/')
            else:
                clean_path = clean_path.split('/', 1)[1] if '/' in clean_path else clean_path
        except (ValueError, IndexError):
            pass

    for base in allowed:
        candidate = os.path.join(base, clean_path)
        if os.path.isfile(candidate):
            return candidate

    return None


def _torrent_path_to_abs(torrent_path):
    """将相对路径转换为种子文件的绝对路径"""
    try:
        um = current_app.config.get('USER_MANAGER')
        if um and session.get('username'):
            user = um.get_user_info(session['username'])
            resolved = FileManager.resolve_path(user, torrent_path)
            if resolved and os.path.isfile(resolved):
                return os.path.abspath(resolved)

        allowed = _get_user_allowed_paths()
        clean_path = torrent_path
        if clean_path.startswith('@'):
            try:
                first_seg = clean_path.split('/', 1)[0]
                idx = int(first_seg[1:])
                if 0 <= idx < len(allowed):
                    clean_path = clean_path[len(first_seg):].lstrip('/')
                else:
                    clean_path = clean_path.split('/', 1)[1] if '/' in clean_path else clean_path
            except (ValueError, IndexError):
                pass

        for base in allowed:
            candidate = os.path.join(base, clean_path)
            if os.path.isfile(candidate):
                return os.path.abspath(candidate)
    except Exception as e:
        logger.warning(f'转换种子路径失败 {torrent_path}: {e}')
    return torrent_path


# ========== 路由 ==========

@torrent_bp.route('/api/torrent/scan', methods=['POST'])
@validate_csrf
@require_login
def scan_torrents():
    """强制重新扫描用户目录下的种子文件"""
    try:
        torrents = _get_all_torrents_for_user()
        set_torrent_cache(session.get('username', 'user'), torrents)
        return jsonify({
            'success': True,
            'count': len(torrents),
            'message': f'扫描完成，共发现 {len(torrents)} 个种子文件'
        })
    except Exception as e:
        logger.error(f'scan_torrents 失败: {e}')
        return jsonify({'success': False, 'error': str(e)})


@torrent_bp.route('/api/torrent/list', methods=['GET'])
@require_login
def list_torrents():
    """分页列出种子文件，支持模糊搜索"""
    try:
        username = session.get('username', 'user')
        torrents = get_torrent_cache(username)
        if torrents is None:
            torrents = _get_all_torrents_for_user()
            set_torrent_cache(username, torrents)

        keyword = (request.args.get('keyword', '') or '').strip().lower()
        page = int(request.args.get('page', 1) or 1)
        per_page = int(request.args.get('per_page', 50) or 50)

        if keyword:
            filtered = [t for t in torrents if keyword in t.get('name', '').lower()]
        else:
            filtered = torrents

        total = len(filtered)
        if per_page <= 0:
            per_page = total or 1

        start = (page - 1) * per_page
        end = start + per_page
        page_items = filtered[start:end]

        for idx, item in enumerate(page_items, start=start + 1):
            item['index'] = idx

        return jsonify({
            'success': True,
            'torrents': page_items,
            'total': total,
            'page': page,
            'per_page': per_page,
            'total_pages': (total + per_page - 1) // per_page if per_page > 0 else 1
        })
    except Exception as e:
        logger.error(f'list_torrents 失败: {e}')
        return jsonify({'success': False, 'error': str(e)})


@torrent_bp.route('/api/torrent/file/<path:torrent_id>', methods=['GET'])
@require_login
def download_torrent(torrent_id):
    """下载种子文件，触发浏览器/迅雷等工具打开"""
    try:
        torrent_id = unquote(torrent_id)
        file_path = _find_torrent_path(torrent_id)
        if not file_path or not os.path.isfile(file_path):
            return jsonify({'success': False, 'error': '种子文件不存在'}), 404

        filename = os.path.basename(file_path)
        return send_file(file_path, as_attachment=True, download_name=filename)
    except Exception as e:
        logger.error(f'download_torrent 失败 {torrent_id}: {e}')
        return jsonify({'success': False, 'error': str(e)}), 500


@torrent_bp.route('/api/torrent/count', methods=['GET'])
@require_login
def count_torrents():
    """获取种子文件总数"""
    try:
        username = session.get('username', 'user')
        torrents = get_torrent_cache(username)
        if torrents is None:
            torrents = _get_all_torrents_for_user()
            set_torrent_cache(username, torrents)
        return jsonify({'success': True, 'count': len(torrents)})
    except Exception as e:
        logger.error(f'count_torrents 失败: {e}')
        return jsonify({'success': False, 'error': str(e)})


@torrent_bp.route('/api/torrent/parse_all', methods=['POST'])
@validate_csrf
@require_login
def parse_all_torrents():
    """启动后台批量解析所有已扫描的种子文件"""
    try:
        username = session.get('username', 'user')
        if is_parse_running(username):
            return jsonify({'success': False, 'error': '已有解析任务在运行中'})

        torrents = _get_all_torrents_for_user()
        set_torrent_cache(username, torrents)

        if not torrents:
            return jsonify({'success': False, 'error': '没有可解析的种子文件，请先扫描'})

        t = threading.Thread(target=_do_parse_all_torrents, args=(username, torrents), daemon=True)
        t.start()

        return jsonify({
            'success': True,
            'message': f'已启动批量解析，共 {len(torrents)} 个种子',
            'count': len(torrents)
        })
    except Exception as e:
        logger.error(f'parse_all_torrents 失败: {e}')
        return jsonify({'success': False, 'error': str(e)})


@torrent_bp.route('/api/torrent/parse_progress', methods=['GET'])
@require_login
def parse_progress():
    """查询批量解析进度"""
    try:
        username = session.get('username', 'user')
        prog = get_parse_progress(username)
        if not prog:
            return jsonify({'success': True, 'status': 'idle', 'message': '无解析任务'})
        return jsonify({'success': True, **prog})
    except Exception as e:
        logger.error(f'parse_progress 失败: {e}')
        return jsonify({'success': False, 'error': str(e)})


@torrent_bp.route('/api/torrent/files', methods=['GET'])
@require_login
def list_torrent_files():
    """获取指定种子内部的所有文件"""
    try:
        username = session.get('username', 'user')
        torrent_path = (request.args.get('torrent_path', '') or '').strip()
        if not torrent_path:
            return jsonify({'success': False, 'error': '缺少种子路径'})

        page = int(request.args.get('page', 1) or 1)
        per_page = int(request.args.get('per_page', 50) or 50)

        result = query_torrent_files_unified(username, torrent_path, page, per_page)
        return jsonify(result)
    except Exception as e:
        logger.error(f'list_torrent_files 失败: {e}')
        return jsonify({'success': False, 'error': str(e)})


@torrent_bp.route('/api/torrent/search_files', methods=['GET'])
@require_login
def search_files():
    """在已解析的种子数据库中搜索文件"""
    try:
        username = session.get('username', 'user')
        keyword = (request.args.get('keyword', '') or '').strip()
        page = int(request.args.get('page', 1) or 1)
        per_page = int(request.args.get('per_page', 50) or 50)

        result = query_search_files_unified(username, keyword, page, per_page)
        return jsonify(result)
    except Exception as e:
        logger.error(f'search_files 失败: {e}')
        return jsonify({'success': False, 'error': str(e)})


@torrent_bp.route('/api/torrent/all_files', methods=['GET'])
@require_login
def all_files():
    """获取所有种子文件，按文件名去重"""
    try:
        username = session.get('username', 'user')
        page = int(request.args.get('page', 1) or 1)
        per_page = int(request.args.get('per_page', 50) or 50)
        file_type = request.args.get('type', '')

        result = query_all_files_unified(username, page, per_page, file_type)
        return jsonify(result)
    except Exception as e:
        logger.error(f'all_files 失败: {e}')
        return jsonify({'success': False, 'error': str(e)})


@torrent_bp.route('/api/torrent/export_table1', methods=['GET'])
@require_login
def export_table1():
    """导出表一：种子列表，种子名附带绝对路径超链接"""
    try:
        username = session.get('username', 'user')
        torrents = get_torrent_cache(username)
        if torrents is None:
            torrents = _get_all_torrents_for_user()
            set_torrent_cache(username, torrents)

        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = '种子列表'
        ws.append(['序号', '种子名', '路径', '大小（字节）', '大小', '绝对路径'])

        for idx, t in enumerate(torrents, start=1):
            abs_path = _torrent_path_to_abs(t.get('path', ''))
            row_idx = idx + 1
            ws.append([idx, t.get('name', ''), t.get('path', ''), t.get('size', 0), _format_bytes_for_export(t.get('size', 0)), abs_path])
            cell = ws.cell(row=row_idx, column=2)
            cell.hyperlink = abs_path
            cell.style = 'Hyperlink'

        ws.column_dimensions['A'].width = 10
        ws.column_dimensions['B'].width = 50
        ws.column_dimensions['C'].width = 60
        ws.column_dimensions['D'].width = 15
        ws.column_dimensions['E'].width = 12
        ws.column_dimensions['F'].width = 80

        output = BytesIO()
        wb.save(output)
        output.seek(0)
        filename = f'torrent_list_{username}_{int(time.time())}.xlsx'
        return send_file(output, mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet', as_attachment=True, download_name=filename)
    except Exception as e:
        logger.error(f'export_table1 失败: {e}')
        return jsonify({'success': False, 'error': str(e)})


@torrent_bp.route('/api/torrent/export_table2', methods=['GET'])
@require_login
def export_table2():
    """导出表二：指定种子内部文件，文件名附带对应种子绝对路径超链接"""
    try:
        username = session.get('username', 'user')
        torrent_path = (request.args.get('torrent_path', '') or '').strip()
        if not torrent_path:
            return jsonify({'success': False, 'error': '缺少种子路径'})

        data = query_export_table2_unified(username, torrent_path)
        if data is None:
            return jsonify({'success': False, 'error': '数据库不存在或未找到该种子，请先解析'})

        torrent_name = data['torrent_name']
        abs_path = _torrent_path_to_abs(torrent_path)
        files = data['files']

        wb = openpyxl.Workbook()
        ws = wb.active
        safe_title = _sanitize_sheet_name(torrent_name or '种子文件')
        ws.title = safe_title
        ws.append(['序号', '文件名', '大小（字节）', '大小', '种子名', '种子绝对路径'])

        for idx, f in enumerate(files, start=1):
            row_idx = idx + 1
            ws.append([idx, f['file_name'], f['file_size'], _format_bytes_for_export(f['file_size']), torrent_name or '', abs_path])
            cell = ws.cell(row=row_idx, column=2)
            cell.hyperlink = abs_path
            cell.style = 'Hyperlink'

        ws.column_dimensions['A'].width = 10
        ws.column_dimensions['B'].width = 80
        ws.column_dimensions['C'].width = 15
        ws.column_dimensions['D'].width = 12
        ws.column_dimensions['E'].width = 40
        ws.column_dimensions['F'].width = 80

        output = BytesIO()
        wb.save(output)
        output.seek(0)
        filename = f'torrent_files_{username}_{int(time.time())}.xlsx'
        return send_file(output, mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet', as_attachment=True, download_name=filename)
    except Exception as e:
        logger.error(f'export_table2 失败: {e}')
        return jsonify({'success': False, 'error': str(e)})


@torrent_bp.route('/api/torrent/export_table2_all', methods=['GET'])
@require_login
def export_table2_all():
    """导出表二：所有种子文件去重汇总，文件名附带第一个种子的绝对路径超链接"""
    try:
        username = session.get('username', 'user')
        file_type = request.args.get('type', '')

        rows = query_export_table2_all_unified(username, file_type)
        if rows is None:
            return jsonify({'success': False, 'error': '数据库不存在，请先解析种子'})

        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = '全部种子文件'
        ws.append(['序号', '文件名', '大小（字节）', '大小', '种子名', '种子路径', '种子绝对路径'])

        for idx, row in enumerate(rows, start=1):
            abs_path = _torrent_path_to_abs(row['torrent_path'])
            row_idx = idx + 1
            ws.append([idx, row['file_name'], row['file_size'], _format_bytes_for_export(row['file_size']), row.get('torrent_name', '') or '', row.get('torrent_path', '') or '', abs_path])
            cell = ws.cell(row=row_idx, column=2)
            cell.hyperlink = abs_path
            cell.style = 'Hyperlink'

        ws.column_dimensions['A'].width = 10
        ws.column_dimensions['B'].width = 80
        ws.column_dimensions['C'].width = 15
        ws.column_dimensions['D'].width = 12
        ws.column_dimensions['E'].width = 40
        ws.column_dimensions['F'].width = 60
        ws.column_dimensions['G'].width = 80

        output = BytesIO()
        wb.save(output)
        output.seek(0)
        filename = f'torrent_all_files_{username}_{int(time.time())}.xlsx'
        return send_file(output, mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet', as_attachment=True, download_name=filename)
    except Exception as e:
        logger.error(f'export_table2_all 失败: {e}')
        return jsonify({'success': False, 'error': str(e)})
