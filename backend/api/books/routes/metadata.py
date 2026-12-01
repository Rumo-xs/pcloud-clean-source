"""元数据管理路由：扫描入库/CRUD/列表/分词/AI分析/清理。

定义唯一的 book_meta_bp Blueprint 实例（url_prefix='/api/book_meta' 由 web_main 注册）。
FR-8 合规：routes 层禁 subprocess/sqlite3/open('w')。
- 所有 sqlite3 操作下沉 meta_service（get_book_by_id / update_book_meta_in_db 等）
- 所有 open('w') 操作下沉 meta_service（_save_meta_json 等）
- Flask 耦合的 _get_translator / _check_write_perm 保留在此文件（依赖 current_app/session）
"""
import os
import json
import logging
import threading
from datetime import datetime
from urllib.parse import quote

from flask import Blueprint, request, session, jsonify, current_app, Response

from src.control.security.decorators import require_login
from src.control.security.csrf import validate_csrf
from src.core.file.file_manager import FileManager
from src.core.engine.ai_translator import AITranslator

from backend.api.books.services.meta_service import (
    SEGMENT_TEXT_LIMIT,
    _load_meta_json, _save_meta_json, _remove_meta_dir,
    _read_epub_meta, _read_book_text,
    _sanitize_filename,
    _get_scan_progress, _do_scan_books,
    get_books_count, get_book_by_id, get_book_raw_by_id,
    get_book_path_format_by_id, get_all_books_id_path,
    update_book_meta_in_db, delete_book_from_db, batch_delete_books,
    list_books_paginated, list_books_for_export, build_books_csv,
)
from backend.api.books.services.segmenter_service import is_backend_available, extract_top_words

# ===== 唯一 book_meta_bp 实例 =====
book_meta_bp = Blueprint('book_meta', __name__)
logger = logging.getLogger('book_meta')

_book_translator = None
_translator_lock = threading.Lock()


def _get_translator():
    """延迟初始化 AITranslator（参考 guaxiao 模式）"""
    global _book_translator
    with _translator_lock:
        if _book_translator is None:
            cfg_mgr = current_app.config.get('CONFIG_MANAGER')
            _book_translator = AITranslator(config_manager=cfg_mgr, research_mode=True)
        return _book_translator


def _check_write_perm():
    """检查 manage 或 modify 权限"""
    um = current_app.config.get('USER_MANAGER')
    if not um:
        return False
    username = session.get('username')
    if not username:
        return False
    return um.check_permission(username, 'manage') or um.check_permission(username, 'modify')


# ---------- Task 2: 扫描入库 ----------
@book_meta_bp.route('/scan', methods=['POST'])
@validate_csrf
@require_login
def scan_books():
    username = session['username']
    # 已在扫描则拒绝重复触发
    prog = _get_scan_progress(username)
    if prog.get('status') == 'scanning':
        return jsonify({'error': '正在扫描中，请等待'}), 409

    um = current_app.config['USER_MANAGER']
    user = um.get_user_info(username)
    data = request.get_json(silent=True) or {}
    target_dir = (data.get('dir') or '').strip()

    if target_dir:
        # 扫描指定目录：通过 resolve_path 解析为绝对路径
        abs_path = FileManager.resolve_path(user, target_dir)
        if not abs_path or not os.path.isdir(abs_path):
            return jsonify({'error': f'目录不存在或无权限: {target_dir}'}), 400
        # 确定这个目录所属的 base 索引
        bases = FileManager._get_allowed_paths(user)
        prefix = None
        for i, base in enumerate(bases):
            abs_base = os.path.abspath(base)
            abs_norm = os.path.abspath(abs_path)
            try:
                if abs_norm == abs_base:
                    prefix = f'@{i}/'
                    break
                elif abs_norm.startswith(abs_base + os.sep):
                    rel = os.path.relpath(abs_norm, abs_base).replace('\\', '/')
                    prefix = f'@{i}/{rel}/'
                    break
            except ValueError:
                continue
        if prefix is None:
            return jsonify({'error': '目录不在允许的路径内'}), 403
        scan_dirs = [(prefix, abs_path)]
        scan_label = os.path.basename(abs_path.rstrip(os.sep)) or abs_path
    else:
        # 全量扫描所有允许目录
        bases = FileManager._get_allowed_paths(user)
        scan_dirs = [(f'@{i}/', base) for i, base in enumerate(bases)]
        scan_label = '全部目录'

    if not scan_dirs:
        return jsonify({'error': '无允许访问的目录'}), 400

    thread = threading.Thread(target=_do_scan_books, args=(username, scan_dirs, scan_label, not bool(target_dir)), daemon=True)
    thread.start()
    return jsonify({'success': True, 'message': '扫描已启动', 'label': scan_label})


@book_meta_bp.route('/scan/progress', methods=['GET'])
@require_login
def scan_progress():
    username = session['username']
    prog = _get_scan_progress(username)
    # 附加当前数据库总数
    if prog.get('status') == 'done':
        total_books = prog.get('total_books')
    else:
        total_books = get_books_count(username)
    return jsonify({
        'status': prog.get('status', 'idle'),
        'phase': prog.get('phase', ''),
        'total': prog.get('total', 0),
        'processed': prog.get('processed', 0),
        'added': prog.get('added', 0),
        'skipped': prog.get('skipped', 0),
        'missing': prog.get('missing', 0),
        'total_books': total_books,
        'label': prog.get('label', ''),
        'error': prog.get('error'),
    })


# ---------- Task 3: 单本元数据 CRUD ----------
@book_meta_bp.route('/<int:bid>', methods=['GET'])
@require_login
def get_book_meta(bid):
    username = session['username']
    data = get_book_by_id(username, bid)
    if not data:
        return jsonify({'error': '书籍不存在'}), 404

    # EPUB 元数据懒加载：title==filename 且未刮削时，尝试读取 OPF
    if (data.get('format', '').lower() == 'epub'
            and data.get('title') == data.get('filename')
            and not data.get('scraped')):
        um = current_app.config['USER_MANAGER']
        user = um.get_user_info(username)
        full_path = FileManager.resolve_path(user, data['path'])
        if full_path and os.path.isfile(full_path):
            t, a = _read_epub_meta(full_path)
            if t:
                data['title'] = t
            if a:
                data['author'] = a

    # 合并 JSON 元数据（JSON 中的额外字段补充进来，同名字段 JSON 优先）
    json_meta = _load_meta_json(username, data['path'])
    if json_meta:
        data.update(json_meta)
    return jsonify(data)


@book_meta_bp.route('/<int:bid>', methods=['POST'])
@validate_csrf
@require_login
def update_book_meta(bid):
    username = session['username']
    data = request.get_json(silent=True) or {}

    book = get_book_raw_by_id(username, bid)
    if not book:
        return jsonify({'error': '书籍不存在'}), 404

    title = (data.get('title') or '').strip()
    author = (data.get('author') or '').strip()
    protagonist = (data.get('protagonist') or '').strip()
    description = (data.get('description') or '').strip()
    tags = data.get('tags', [])
    if isinstance(tags, str):
        tags = [t.strip() for t in tags.replace('，', ',').split(',') if t.strip()]
    elif not isinstance(tags, list):
        tags = []
    else:
        tags = [str(t).strip() for t in tags if str(t).strip()]

    prompt_names = data.get('prompt_names', {}) or {}
    translate_flags = data.get('translate_flags', {}) or {}

    # AI 翻译
    has_translate = any(translate_flags.get(k) for k in ('title', 'description', 'tags'))
    translator = _get_translator()
    if has_translate and not translator.is_available():
        return jsonify({'error': '翻译 API 未启用，请在 AI 管理中启用翻译 API'}), 400
    if translator.is_available():
        def _kw(field):
            pn = (prompt_names.get(field) or '').strip()
            return {'prompt_name': pn} if pn else {}

        if translate_flags.get('title') and title:
            try:
                translated = translator.translate_text(title, 'auto', 'zh', category='book_title', **_kw('title'))
                if translated and translated != title:
                    title = translated
            except Exception as e:
                logger.error(f'title translation failed: {e}')
        if translate_flags.get('description') and description:
            try:
                translated = translator.translate_text(description, 'auto', 'zh', category='book_description', **_kw('description'))
                if translated and translated != description:
                    description = translated
            except Exception as e:
                logger.error(f'description translation failed: {e}')
        if translate_flags.get('tags') and tags:
            tags_str = ', '.join(tags)
            try:
                translated = translator.translate_text(tags_str, 'auto', 'zh', category='book_tags', **_kw('tags'))
                if translated:
                    tags = [t.strip() for t in translated.replace('，', ',').split(',') if t.strip()]
            except Exception as e:
                logger.error(f'tags translation failed: {e}')

    now = datetime.now().timestamp()
    tags_json = json.dumps(tags, ensure_ascii=False)
    # 清理标题用于安全文件名（满足 _sanitize_filename 约束）
    safe_title = _sanitize_filename(title) if title else 'unknown'

    update_book_meta_in_db(username, bid, title, author, protagonist, description, tags_json, now)

    # 保存 JSON 元数据（核心字段 + 客户端额外字段）
    json_data = {
        'title': title,
        'author': author,
        'protagonist': protagonist,
        'description': description,
        'tags': tags,
        'safe_title': safe_title,
        'updated_at': now,
    }
    extra = data.get('extra', {})
    if isinstance(extra, dict):
        json_data.update(extra)
    _save_meta_json(username, book['path'], json_data)

    return jsonify({'success': True, 'title': title, 'author': author,
                    'protagonist': protagonist, 'description': description, 'tags': tags})


@book_meta_bp.route('/<int:bid>', methods=['DELETE'])
@validate_csrf
@require_login
def delete_book_meta(bid):
    if not _check_write_perm():
        return jsonify({'error': '无管理或修改权限'}), 403
    username = session['username']
    book = delete_book_from_db(username, bid)
    if not book:
        return jsonify({'error': '书籍不存在'}), 404
    _remove_meta_dir(username, book['path'])
    return jsonify({'success': True})


# ---------- Task 4: 数据表查询 ----------
@book_meta_bp.route('/list', methods=['GET'])
@require_login
def list_books():
    username = session['username']
    page = max(1, request.args.get('page', 1, type=int))
    size = max(1, min(500, request.args.get('size', 50, type=int)))
    sort = request.args.get('sort', 'index')
    order = request.args.get('order', 'asc').lower()
    keyword = request.args.get('keyword', '').strip()
    fmt = request.args.get('format', '').strip().lower()
    status = request.args.get('status', 'all').strip().lower()
    tag = request.args.get('tag', '').strip()

    filters = {'keyword': keyword, 'format': fmt, 'status': status, 'tag': tag}

    # CSV 导出（不分页）
    if request.args.get('export') == 'csv':
        items = list_books_for_export(username, filters, sort, order)
        csv_data = build_books_csv(items)
        filename = f'books_{datetime.now().strftime("%Y%m%d_%H%M%S")}.csv'
        resp = Response(csv_data, mimetype='text/csv')
        resp.headers['Content-Disposition'] = f"attachment; filename*=UTF-8''{quote(filename)}"
        return resp

    # 使用统一库存适配器
    from backend.api.books.services.meta_service import list_library_books_unified
    items, total, pages = list_library_books_unified(username, filters, sort, order, page, size)
    return jsonify({'items': items, 'total': total, 'page': page, 'size': size, 'pages': pages})


# ---------- Task 9: 分词服务 ----------
@book_meta_bp.route('/segment', methods=['POST'])
@validate_csrf
@require_login
def segment_book():
    username = session['username']
    data = request.get_json(silent=True) or {}
    backend = data.get('backend', 'jieba')
    bid = data.get('bid')
    path = data.get('path')

    # 解析文件路径
    ext = None
    if bid:
        row = get_book_path_format_by_id(username, bid)
        if not row:
            return jsonify({'error': '书籍不存在'}), 404
        path = row['path']
        ext = '.' + row['format'].lower()
    elif path:
        ext = os.path.splitext(path)[1].lower()

    if not path:
        return jsonify({'error': '缺少 bid 或 path 参数'}), 400

    um = current_app.config['USER_MANAGER']
    user = um.get_user_info(username)
    full_path = FileManager.resolve_path(user, path)
    if not full_path or not os.path.isfile(full_path):
        return jsonify({'error': '文件不存在'}), 404

    if not is_backend_available(backend):
        return jsonify({'error': f'分词后端 {backend} 不可用'}), 400

    text, err = _read_book_text(full_path, ext)
    if err:
        return jsonify({'error': err}), 400
    if not text or not text.strip():
        return jsonify({'error': '无法提取文本内容'}), 400

    truncated = False
    if len(text) > SEGMENT_TEXT_LIMIT:
        text = text[:SEGMENT_TEXT_LIMIT]
        truncated = True

    try:
        words = extract_top_words(text, top_n=50, backend=backend)
    except RuntimeError as e:
        return jsonify({'error': str(e)}), 400

    return jsonify({'words': words, 'backend': backend, 'truncated': truncated})


# ---------- Task 10: AI 标签分析 ----------
@book_meta_bp.route('/ai_analyze', methods=['POST'])
@validate_csrf
@require_login
def ai_analyze():
    data = request.get_json(silent=True) or {}
    words = data.get('words', [])
    if not words or not isinstance(words, list):
        return jsonify({'error': '缺少分词结果'}), 400

    translator = _get_translator()
    if not translator.is_available():
        return jsonify({'error': '请在 AI 管理中启用翻译 API'}), 400

    # 构造提示文本：高频词及例句
    lines = []
    for i, w in enumerate(words, 1):
        word = w.get('word', '') if isinstance(w, dict) else str(w)
        count = w.get('count', 0) if isinstance(w, dict) else 0
        sentences = w.get('sentences', []) if isinstance(w, dict) else []
        line = f'{i}. {word} (出现{count}次)'
        if sentences:
            line += ': ' + ' | '.join(sentences[:3])
        lines.append(line)
    prompt_text = '\n'.join(lines)

    # 生成标签
    tags = []
    try:
        tags_result = translator.translate_text(prompt_text, 'auto', 'zh', category='book_tags')
        if tags_result:
            tags = [t.strip() for t in tags_result.replace('，', ',').replace('\n', ',').split(',') if t.strip()]
    except Exception as e:
        logger.error(f'ai_analyze tags failed: {e}')

    # 生成简介
    description = ''
    try:
        description = translator.translate_text(prompt_text, 'auto', 'zh', category='book_description') or ''
    except Exception as e:
        logger.error(f'ai_analyze description failed: {e}')

    return jsonify({'tags': tags, 'description': description})


# ---------- Task 15: 清理无效记录 ----------
@book_meta_bp.route('/check_exist', methods=['POST'])
@validate_csrf
@require_login
def check_exist():
    username = session['username']
    um = current_app.config['USER_MANAGER']
    user = um.get_user_info(username)

    rows = get_all_books_id_path(username)

    missing = []
    for row in rows:
        full_path = FileManager.resolve_path(user, row['path'])
        if not full_path or not os.path.isfile(full_path):
            missing.append({
                'id': row['id'],
                'path': row['path'],
                'filename': row['filename'],
                'title': row['title']
            })
    return jsonify({'missing': missing})


@book_meta_bp.route('/batch_delete', methods=['POST'])
@validate_csrf
@require_login
def batch_delete():
    if not _check_write_perm():
        return jsonify({'error': '无管理或修改权限'}), 403
    username = session['username']
    data = request.get_json(silent=True) or {}
    ids = data.get('ids', [])
    if not isinstance(ids, list) or not ids:
        return jsonify({'error': '缺少待删除 ID 列表'}), 400
    try:
        ids = [int(i) for i in ids]
    except (ValueError, TypeError):
        return jsonify({'error': 'ID 列表包含无效值'}), 400

    paths = batch_delete_books(username, ids)
    if paths is None:
        return jsonify({'error': '未找到匹配记录'}), 404

    for p in paths:
        _remove_meta_dir(username, p)

    return jsonify({'deleted': len(paths)})
