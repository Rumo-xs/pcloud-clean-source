"""表格路由：完整元数据列表 + 数据透视 + CSV/XLSX 导出。

FR-8 合规：routes 层禁 subprocess/ffmpeg/ffprobe/sqlite3。
_collect_full_scraped_metadata 使用 session/_find_video_path（依赖 Flask），
按约束#3 保留在本文件内（表格专用，不与其他路由共享）。
"""
from src.base.paths import JOIN_USER_DATA_DIR, find_metadata_asset
import os
import re
import csv
import io
import time
import hashlib
import threading
import logging
from urllib.parse import quote

from flask import request, session, jsonify, Response

from src.control.security.decorators import require_login
from src.control.security.csrf import validate_csrf

from backend.api.guaxiao.routes.status import guaxiao_bp
from backend.api.guaxiao.services.config import _get_guaxiao_config
from backend.api.guaxiao.services.scanner import _get_video_info_extractor
from backend.api.guaxiao.services.dynamic import _parse_dynamic_group_from_filename
from backend.api.guaxiao.services.metadata import _build_export_headers_and_keys
from backend.api.guaxiao.routes._helpers import _find_video_path, _repair_dynamic_field

logger = logging.getLogger('guaxiao')

_META_TABLE_CACHE = {}  # {hash: {timestamp, data}}
_META_TABLE_CACHE_LOCK = threading.Lock()
_META_TABLE_CACHE_TTL = 60  # 秒


def _collect_full_scraped_metadata(bypass_cache=False):
    """收集所有已刮削视频的完整元数据（刮削字段 + ffprobe 信息 + 文件信息）。

    对 ffprobe 信息使用文件 mtime+size 进行缓存，避免每次全量扫库都重复调用。
    """
    guaxiao = _get_guaxiao_config()
    videos = guaxiao.get('videos', {})
    if not videos:
        return []

    # 计算缓存键：以数据修订号（updated_at 最大值 + 条数）为基准，
    # 与 SQLite 事实源一致（不再依赖 guaxiao.json 的 mtime）
    rev = 0.0
    for _v in videos.values():
        try:
            _u = float(_v.get('updated_at', 0) or 0)
            if _u > rev:
                rev = _u
        except (TypeError, ValueError):
            pass
    cache_key = hashlib.md5(f'{rev}_{len(videos)}'.encode()).hexdigest()

    now = time.time()
    cached = _META_TABLE_CACHE.get(cache_key)
    if not bypass_cache and cached and (now - cached.get('timestamp', 0)) < _META_TABLE_CACHE_TTL:
        return cached['data']

    extractor = _get_video_info_extractor()
    username = session.get('username', 'user')

    result = []
    idx = 1
    for vid_id in sorted(videos.keys()):
        info = videos[vid_id]
        if info.get('manual', False):
            continue  # 只包含已刮削（非 manual）的数据

        # 惰性修复 dynamic / dynamics 字段一致性（仅修改内存对象，不写回磁盘）
        info = _repair_dynamic_field(vid_id, info)

        vid_name = info.get('name') or vid_id
        video_path = _find_video_path(vid_id)

        # 基础文件信息
        file_size_str = ''
        file_size_bytes = 0
        file_ext = os.path.splitext(vid_name)[1].lower().lstrip('.')
        file_mtime = ''
        vcodec = ''

        # 优先从 guaxiao.json 中已有的 ffprobe 结果读取
        gmeta = info.get('meta') or {}
        duration_str = info.get('duration') or gmeta.get('duration_str', '') or ''
        resolution = info.get('resolution') or gmeta.get('resolution', '') or ''
        bitrate_str = info.get('bitrate') or gmeta.get('bit_rate_str', '') or ''
        fps = info.get('fps') or (str(round(gmeta.get('fps', 0), 2)) if gmeta.get('fps') else '') or ''
        if not file_ext:
            file_ext = gmeta.get('format', '') or ''

        # 从已有的元数据中尝试取 vcodec（文件编码类型）
        if isinstance(info.get('vcodec'), str):
            vcodec = info['vcodec']
        elif isinstance(gmeta.get('vcodec'), str):
            vcodec = gmeta['vcodec']
        elif isinstance(gmeta.get('video_codec'), str):
            vcodec = gmeta['video_codec']

        # 读取文件系统信息
        if video_path and os.path.isfile(video_path):
            try:
                st = os.stat(video_path)
                file_size_bytes = st.st_size
                file_mtime = time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(st.st_mtime))
                # 格式化文件大小
                s = file_size_bytes
                for unit in ['B', 'KB', 'MB', 'GB', 'TB']:
                    if s < 1024 or unit == 'TB':
                        file_size_str = f'{s:.2f} {unit}' if unit != 'B' else f'{s} {unit}'
                        break
                    s /= 1024
                if not file_ext:
                    file_ext = os.path.splitext(video_path)[1].lower().lstrip('.')
            except OSError:
                pass

        # 若必要字段缺失（分辨率/码率）且 ffprobe 可用，补查一次并写回缓存
        need_probe = (not resolution or not bitrate_str or not vcodec) and extractor and extractor.ffprobe_available
        probe_info = {}
        if need_probe and video_path:
            try:
                probe_info = extractor.get_video_info(video_path) or {}
            except Exception as e:
                logger.warning(f'collect_full_metadata ffprobe失败 {vid_id}: {e}')
                probe_info = {}
            if probe_info:
                if not resolution:
                    resolution = probe_info.get('resolution', '')
                if not bitrate_str:
                    bitrate_str = probe_info.get('bit_rate_str', '')
                if not duration_str:
                    duration_str = probe_info.get('duration_str', '')
                if not fps and probe_info.get('fps'):
                    fps = str(round(probe_info['fps'], 2))
                if not vcodec:
                    vcodec = probe_info.get('video_codec', '') or probe_info.get('vcodec', '')

        # 海报 URL + 本地海报相对路径（用于缩略图预览）
        poster_url = ''
        poster_rel = ''
        if info.get('poster'):
            poster_url = info['poster']
        else:
            poster_url = f'/api/guaxiao/poster/{quote(vid_id, safe="")}'
        # 本地海报相对路径（候选目录探测，兼容历史上未截断的全名目录）
        try:
            _p_rel = find_metadata_asset(
                username, os.path.splitext(vid_name)[0] or vid_id, '_poster.',
                ('.jpg', '.jpeg', '.png', '.webp'))
            if _p_rel and os.path.isfile(_p_rel):
                poster_rel = _p_rel.replace('\\', '/')
        except Exception:
            poster_rel = ''

        # 演员 / 厂商 / 媒体编号（code）
        title = info.get('title') or vid_name
        actors = info.get('actors') or ''
        if isinstance(actors, list):
            actors = ', '.join([str(a.get('name', a)) if isinstance(a, dict) else str(a) for a in actors])
        studio = info.get('author') or info.get('studio') or ''
        code = info.get('code') or ''
        tags = info.get('tags') or []
        if isinstance(tags, list):
            tags = ', '.join(tags)
        elif not isinstance(tags, str):
            tags = ''
        rating = info.get('rating') or ''
        year = info.get('year') or ''

        row = {
            'index': idx,
            'id': vid_id,
            'title': title,
            'name': vid_name,
            'format': file_ext.upper(),
            'bitrate': bitrate_str,
            'size': file_size_str,
            'size_bytes': file_size_bytes,
            'resolution': resolution,
            'duration': duration_str,
            'fps': fps,
            'poster': poster_url,
            'poster_rel': poster_rel,
            'dynamic': info.get('dynamic', ''),
            'dynamics': info.get('dynamics', []) if isinstance(info.get('dynamics'), list) else [],
            'actors': actors,
            'studio': studio,
            'code': code,
            'vcodec': vcodec,
            'tags': tags,
            'rating': rating,
            'year': year,
            'file_mtime': file_mtime,
            'path': video_path or '',
        }
        result.append(row)
        idx += 1

    with _META_TABLE_CACHE_LOCK:
        _META_TABLE_CACHE[cache_key] = {'timestamp': time.time(), 'data': result}
        # 淘汰过旧缓存
        expired = [k for k, v in _META_TABLE_CACHE.items()
                   if now - v.get('timestamp', 0) > _META_TABLE_CACHE_TTL]
        for k in expired:
            _META_TABLE_CACHE.pop(k, None)

    return result


def _apply_table_filters_from_args(rows):
    """根据 request.args 对 rows 做与 list 端点一致的关键字和列筛选，返回过滤后的 rows。

    用于 pivot / export 端点与 list 端点筛选条件联动。
    """
    if not request.args:
        return rows
    s = (request.args.get('q') or request.args.get('s') or '').strip().lower()
    if s:
        def _row_match(row):
            for k in ('title', 'name', 'actors', 'studio', 'code', 'tags'):
                if s in (str(row.get(k) or '')).lower():
                    return True
            return False
        rows = [r for r in rows if _row_match(r)]
    for col in ('format', 'resolution', 'vcodec', 'studio', 'actors', 'code', 'year'):
        val = (request.args.get(col) or '').strip()
        if not val:
            continue
        vl = val.lower()
        rows = [r for r in rows if vl in (str(r.get(col) or '')).lower()]
    try:
        min_sz = int(request.args.get('min_size_bytes') or 0)
        if min_sz > 0:
            rows = [r for r in rows if (r.get('size_bytes') or 0) >= min_sz]
        max_sz = int(request.args.get('max_size_bytes') or 0)
        if max_sz > 0:
            rows = [r for r in rows if (r.get('size_bytes') or 0) <= max_sz]
    except (ValueError, TypeError):
        pass
    return rows


def _build_rows_from_body_or_cache():
    """导出端点读取 body 中的 ids（可选，若为空则导出全部），同时支持 QueryString 筛选。"""
    data = {}
    if request.method == 'POST':
        data = request.get_json(silent=True) or {}
    ids = set()
    for x in (data.get('ids') or []):
        if x:
            ids.add(str(x))
    refresh = bool(data.get('refresh'))
    try:
        rows = _collect_full_scraped_metadata(bypass_cache=refresh)
    except Exception as e:
        logger.error(f'_build_rows_from_body_or_cache 失败: {e}')
        return None, str(e)
    rows = _apply_table_filters_from_args(rows)
    if ids:
        rows = [r for r in rows if r.get('id') in ids]
    return rows, None


@guaxiao_bp.route('/api/guaxiao/table/list', methods=['GET'])
@require_login
def get_scraped_table_list():
    """获取已刮削视频的完整元数据表格列表。

    可选 query 参数：
      - refresh: 1 跳过缓存强制刷新
      - s: 关键字搜索（title/name/actors/studio/code/tags）
      - format, resolution, vcodec, studio, actors, code, year: 按列筛选（精确匹配或包含匹配）
      - min_size_bytes, max_size_bytes: 按大小字节范围
      - sort_by: 排序字段（index/title/format/bitrate/size_bytes/resolution/fps/vcodec/year/...）
      - sort_order: asc | desc（默认 asc）
      - page, per_page: 分页（不传则返回全部）
    """
    try:
        refresh = int(request.args.get('refresh', 0) or 0) == 1
        rows = _collect_full_scraped_metadata(bypass_cache=refresh)
    except Exception as e:
        logger.error(f'get_scraped_table_list 收集失败: {e}')
        return jsonify({'success': False, 'error': str(e)}), 500

    # ---- 关键字搜索（同时兼容 s 和 q 参数） ----
    s = (request.args.get('q') or request.args.get('s') or '').strip().lower()
    if s:
        def _row_match(row):
            for k in ('title', 'name', 'actors', 'studio', 'code', 'tags'):
                if s in (str(row.get(k) or '')).lower():
                    return True
            return False
        rows = [r for r in rows if _row_match(r)]

    # ---- 列精确/包含筛选 ----
    for col in ('format', 'resolution', 'vcodec', 'studio', 'actors', 'code', 'year'):
        val = (request.args.get(col) or '').strip()
        if not val:
            continue
        vl = val.lower()
        rows = [r for r in rows if vl in (str(r.get(col) or '')).lower()]

    # ---- 大小筛选 ----
    try:
        min_sz = int(request.args.get('min_size_bytes') or 0)
        if min_sz > 0:
            rows = [r for r in rows if (r.get('size_bytes') or 0) >= min_sz]
        max_sz = int(request.args.get('max_size_bytes') or 0)
        if max_sz > 0:
            rows = [r for r in rows if (r.get('size_bytes') or 0) <= max_sz]
    except (ValueError, TypeError):
        pass

    # ---- 排序（兼容 sort_dir 和 sort_order） ----
    sort_by = (request.args.get('sort_by') or 'index').strip() or 'index'
    sort_order = (request.args.get('sort_dir') or request.args.get('sort_order') or 'asc').strip().lower()
    reverse = sort_order == 'desc'

    def _sort_key(r):
        v = r.get(sort_by)
        if sort_by == 'size_bytes':
            return v or 0
        return str(v or '')

    try:
        rows.sort(key=_sort_key, reverse=reverse)
    except Exception:
        pass

    total = len(rows)

    # ---- 分页 ----
    try:
        page = max(1, int(request.args.get('page') or 0))
        per_page = int(request.args.get('per_page') or 0)
    except (ValueError, TypeError):
        page, per_page = 0, 0
    if page and per_page:
        start = (page - 1) * per_page
        end = start + per_page
        paged_rows = rows[start:end]
    else:
        paged_rows = rows

    # ---- 汇总值（用于透视表 / 侧边统计） ----
    unique_formats = sorted({r['format'] for r in rows if r.get('format')})
    unique_resolutions = sorted({r['resolution'] for r in rows if r.get('resolution')})
    unique_vcodecs = sorted({r['vcodec'] for r in rows if r.get('vcodec')})
    unique_studios = sorted({r['studio'] for r in rows if r.get('studio')})
    unique_codes = sorted({r['code'] for r in rows if r.get('code')})
    unique_years = sorted({str(r.get('year')) for r in rows if r.get('year')}, reverse=True)
    total_size_bytes = sum(r.get('size_bytes') or 0 for r in rows)

    # 演员 Top N
    actor_counter = {}
    for r in rows:
        for a in re.split(r'[,，/、\s]+', (r.get('actors') or '')):
            a = a.strip()
            if a:
                actor_counter[a] = actor_counter.get(a, 0) + 1
    top_actors = sorted(actor_counter.items(), key=lambda x: -x[1])[:30]

    # 厂商 Top N
    studio_counter = {}
    for r in rows:
        st = (r.get('studio') or '').strip()
        if st:
            studio_counter[st] = studio_counter.get(st, 0) + 1
    top_studios = sorted(studio_counter.items(), key=lambda x: -x[1])[:30]

    stats = {
        'total_count': total,
        'total_size': total_size_bytes,
        'format_count': len(unique_formats),
        'resolution_count': len(unique_resolutions),
        'vcodec_count': len(unique_vcodecs),
        'studio_count': len(unique_studios),
        'actor_count': len(actor_counter),
    }

    return jsonify({
        'success': True,
        'rows': paged_rows,
        'total': total,
        'page': page or 1,
        'per_page': per_page or total,
        'aggregates': {
            'formats': unique_formats,
            'resolutions': unique_resolutions,
            'vcodecs': unique_vcodecs,
            'studios': unique_studios,
            'codes': unique_codes,
            'years': unique_years,
            'total_size_bytes': total_size_bytes,
            'stats': stats,
            'top_actors': [{'name': k, 'count': v} for k, v in top_actors],
            'top_studios': [{'name': k, 'count': v} for k, v in top_studios],
        }
    })


@guaxiao_bp.route('/api/guaxiao/table/pivot', methods=['GET'])
@require_login
def get_scraped_table_pivot():
    """数据透视：按指定维度分组统计（格式/分辨率/编码/厂商/演员/年份）。

    Query 参数:
      - dim / dimension: 维度 format | resolution | vcodec | studio | actors | year | rating
      - 其它筛选参数与 /api/guaxiao/table/list 保持一致，用于联动筛选。
    """
    dim = (request.args.get('dimension') or request.args.get('dim') or 'format').strip().lower() or 'format'
    allowed = {'format', 'resolution', 'vcodec', 'studio', 'actors', 'year', 'rating'}
    if dim not in allowed:
        return jsonify({'success': False, 'error': f'不支持的维度: {dim}'}), 400
    try:
        rows = _collect_full_scraped_metadata(bypass_cache=False)
    except Exception as e:
        logger.error(f'get_scraped_table_pivot 失败: {e}')
        return jsonify({'success': False, 'error': str(e)}), 500
    rows = _apply_table_filters_from_args(rows)
    total_count = len(rows)

    buckets = {}
    for r in rows:
        if dim == 'actors':
            parts = re.split(r'[,，/、\s]+', (r.get('actors') or ''))
        else:
            parts = [(r.get(dim) or '')]
        for p in parts:
            p = (str(p or '')).strip()
            if not p:
                continue
            b = buckets.setdefault(p, {'count': 0, 'total_size': 0})
            b['count'] += 1
            b['total_size'] += r.get('size_bytes') or 0

    arr = [{'key': k, 'count': v['count'],
            'total_size': v['total_size']} for k, v in buckets.items()]
    arr.sort(key=lambda x: -x['count'])
    return jsonify({'success': True, 'dimension': dim, 'total_count': total_count, 'groups': arr})


@guaxiao_bp.route('/api/guaxiao/table/export_csv', methods=['GET', 'POST'])
@validate_csrf
@require_login
def export_scraped_table_csv():
    """导出已刮削视频元数据为 CSV（UTF-8 with BOM，Excel 可直接打开中文）。

    - GET：用于前端 XHR 携带筛选参数，Authorization 头鉴权。@validate_csrf 自动放行 GET。
    - POST：需要 CSRF token，兼容旧调用方式。"""
    rows, err = _build_rows_from_body_or_cache()
    if err:
        return jsonify({'success': False, 'error': err}), 500
    if rows is None:
        return jsonify({'success': False, 'error': '导出失败'}), 500

    headers, keys_map = _build_export_headers_and_keys()
    buf = io.StringIO()
    buf.write('\ufeff')  # UTF-8 BOM
    writer = csv.writer(buf)
    writer.writerow(headers)
    for r in rows:
        writer.writerow([str(r.get(k) or '') for k in keys_map])

    csv_bytes = buf.getvalue().encode('utf-8')
    filename = f'guaxiao_metadata_{time.strftime("%Y%m%d_%H%M%S")}.csv'
    resp = Response(csv_bytes,
                    mimetype='text/csv; charset=utf-8',
                    headers={'Content-Disposition': f'attachment; filename*=UTF-8\'\'{quote(filename)}'})
    return resp


@guaxiao_bp.route('/api/guaxiao/table/export_xlsx', methods=['GET', 'POST'])
@validate_csrf
@require_login
def export_scraped_table_xlsx():
    """导出已刮削视频元数据为 Excel (.xlsx)。

    若未安装 openpyxl，则回退为 CSV。"""
    rows, err = _build_rows_from_body_or_cache()
    if err:
        return jsonify({'success': False, 'error': err}), 500
    if rows is None:
        return jsonify({'success': False, 'error': '导出失败'}), 500

    headers, keys_map = _build_export_headers_and_keys()

    try:
        from openpyxl import Workbook
        from openpyxl.styles import Font, Alignment, PatternFill, Border, Side
    except Exception:
        # 无 openpyxl：回退 CSV
        buf = io.StringIO()
        buf.write('\ufeff')
        writer = csv.writer(buf)
        writer.writerow(headers)
        for r in rows:
            writer.writerow([str(r.get(k) or '') for k in keys_map])
        csv_bytes = buf.getvalue().encode('utf-8')
        filename = f'guaxiao_metadata_{time.strftime("%Y%m%d_%H%M%S")}.csv'
        return Response(csv_bytes,
                        mimetype='text/csv; charset=utf-8',
                        headers={'Content-Disposition': f'attachment; filename*=UTF-8\'\'{quote(filename)}'})

    wb = Workbook()
    ws = wb.active
    ws.title = '刮削元数据'

    # 表头
    header_font = Font(bold=True, color='FFFFFF')
    header_fill = PatternFill('solid', fgColor='4472C4')
    thin = Side(style='thin', color='BFBFBF')
    border = Border(left=thin, right=thin, top=thin, bottom=thin)
    for col_idx, h in enumerate(headers, 1):
        cell = ws.cell(row=1, column=col_idx, value=h)
        cell.font = header_font
        cell.fill = header_fill
        cell.alignment = Alignment(horizontal='center', vertical='center')
        cell.border = border

    # 数据
    for i, r in enumerate(rows, 2):
        for j, k in enumerate(keys_map, 1):
            v = str(r.get(k) or '')
            cell = ws.cell(row=i, column=j, value=v)
            cell.border = border
            cell.alignment = Alignment(vertical='center', wrap_text=True)

    # 自适应列宽（近似）
    widths = [8, 40, 50, 8, 14, 14, 14, 12, 10, 16, 40, 20, 16, 30, 8, 8, 20]
    for i, w in enumerate(widths, 1):
        ws.column_dimensions[chr(64 + i)].width = min(w, 60)
    ws.freeze_panes = 'A2'

    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    xlsx_bytes = buf.getvalue()
    filename = f'guaxiao_metadata_{time.strftime("%Y%m%d_%H%M%S")}.xlsx'
    resp = Response(xlsx_bytes,
                    mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
                    headers={'Content-Disposition': f'attachment; filename*=UTF-8\'\'{quote(filename)}'})
    return resp
