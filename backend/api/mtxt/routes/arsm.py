"""mtxt 有声书集路由：目录扫描预览 / 创建整书转写会话 / 进度查询 / 手动合并 / 失败重试。

路径与权限策略与 workshop.submit_task 保持一致（绝对路径校验存在性即放行，
相对路径/@i 前缀经 FileManager 解析并校验用户允许范围）。
"""
from __future__ import annotations

import logging
import os

from flask import request, session, jsonify, current_app

from src.core.file.file_manager import FileManager
from src.control.security.decorators import require_login
from src.control.security.csrf import validate_csrf

from backend.api.mtxt.routes.workshop import mtxt_bp
from backend.api.mtxt.services.arsm_book import scan_directory, get_book_store

_log = logging.getLogger('mtxt_arsm_route')


def _resolve_dir(raw: str) -> tuple[str | None, str]:
    """解析目录路径为真实物理路径。返回 (real_path, err_reason)；成功 err_reason=''。

    支持：
    - 绝对路径（如 F:\\xxx）→ 仅校验存在性即放行；
    - 浏览选择器返回的虚拟路径（@0/xxx 等）→ FileManager 解析 + 用户权限校验。
    """
    if not raw:
        return None, 'empty'
    raw = raw.strip()
    if os.path.isabs(raw):
        if os.path.isdir(raw):
            return raw, ''
        _log.warning('书集目录不存在(绝对路径): %r', raw)
        return None, 'not_exist'
    username = session.get('username', '')
    um = current_app.config.get('USER_MANAGER')
    if not username or um is None:
        return None, 'unauth'
    user_info = um.get_user_info(username)
    if not user_info:
        return None, 'unauth'
    try:
        real = FileManager.resolve_path(user_info, raw)
        if not real:
            _log.warning('书集目录无法解析(虚拟路径): %r', raw)
            return None, 'resolve_fail'
        if not os.path.isdir(real):
            return None, 'not_exist'
        if not um.check_path_allowed(username, real):
            _log.warning('书集目录无权限: %r -> %s', raw, real)
            return None, 'denied'
        return real, ''
    except Exception as e:
        _log.warning('解析目录失败 rel=%r err=%s', raw, e)
        return None, 'resolve_fail'


def _dir_err_message(raw: str, reason: str) -> str:
    """把路径解析失败原因转成用户可读的中文提示。"""
    if reason == 'empty':
        return '请提供书集顶层目录'
    if reason == 'not_exist':
        return '目录不存在: ' + raw + '（可直接粘贴完整绝对路径，或重新点「浏览」选择）'
    if reason == 'denied':
        return '无权访问该目录: ' + raw
    return '无法解析目录路径: ' + raw + '（请粘贴完整绝对路径，或重新点「浏览」选择）'


@mtxt_bp.route('/api/mtxt/arsm/scan', methods=['GET'])
@require_login
def arsm_scan():
    """扫描有声书集目录，返回识别清单（只读，不创建任务）。

    参数: dir=顶层目录（绝对路径或 @i/xxx 相对路径）
    """
    raw = request.args.get('dir', '').strip()
    d, reason = _resolve_dir(raw)
    if not d:
        return jsonify({'success': False, 'error': _dir_err_message(raw, reason)}), 400
    result = scan_directory(d)
    if 'error' in result:
        return jsonify({'success': False, 'error': result['error']}), 400
    return jsonify({'success': True, 'scan': result})


@mtxt_bp.route('/api/mtxt/arsm/books', methods=['POST'])
@require_login
@validate_csrf
def arsm_create_book():
    """扫描并创建整书转写会话：每集作为一个 MtxtTask 提交到任务队列。

    参数(JSON):
    - root_dir: 顶层目录（必填）
    - engine: 识别引擎 auto/funasr/whisper/cloud_api/<插件引擎 id>（可选，默认 auto）
    - language: 识别语言 auto/zh/en/ja/ko/ru/fr/de/es/th（可选，受所选引擎能力约束）
    - output_dir: 成品输出目录（可选，默认用户 mtxt 目录）
    - auto_t2s: 自动繁转简（可选）
    - concurrency: 提交前设置的队列并发数 1-8（可选，0=不调整）
    - limit_first_n: 只提交前 N 集试点（可选，0=全部）
    """
    data = request.get_json(silent=True) or {}
    raw = (data.get('root_dir') or '').strip()
    d, reason = _resolve_dir(raw)
    if not d:
        return jsonify({'success': False, 'error': _dir_err_message(raw, reason)}), 400
    scan = scan_directory(d)
    if 'error' in scan:
        return jsonify({'success': False, 'error': scan['error']}), 400
    if not scan.get('episodes'):
        return jsonify({'success': False, 'error': '该目录下未识别到可转写的音频'}), 400

    username = session.get('username', 'user')
    try:
        limit_first_n = int(data.get('limit_first_n') or 0)
    except (TypeError, ValueError):
        limit_first_n = 0
    try:
        book = get_book_store().create(
            username,
            scan,
            engine=(data.get('engine') or 'auto').strip() or 'auto',
            language=(data.get('language') or 'auto').strip() or 'auto',
            auto_t2s=bool(data.get('auto_t2s', False)),
            output_dir=(data.get('output_dir') or '').strip(),
            concurrency=int(data.get('concurrency') or 0),
            limit_first_n=limit_first_n,
        )
    except ValueError as e:
        return jsonify({'success': False, 'error': str(e)}), 400
    except Exception as e:
        _log.exception('创建书集失败')
        return jsonify({'success': False, 'error': '创建书集失败: %s' % e}), 500

    out = _public_book(book)
    return jsonify({'success': True, 'book': out})


@mtxt_bp.route('/api/mtxt/arsm/books', methods=['GET'])
@require_login
def arsm_list_books():
    """列出当前用户的书集会话（含聚合进度）。"""
    store = get_book_store()
    books = []
    for b in store.list_for(session.get('username', 'user')):
        store._sync_from_queue(b)  # 顺带同步队列最新状态
        books.append(_public_book(b))
    books.sort(key=lambda x: x.get('created_at', 0), reverse=True)
    from backend.core.core.task.mtxt_task import get_task_queue
    return jsonify({'success': True, 'books': books, 'queue_paused': get_task_queue().is_paused()})


@mtxt_bp.route('/api/mtxt/arsm/books/<book_id>', methods=['GET'])
@require_login
def arsm_get_book(book_id: str):
    """查询书集会话详情。"""
    store = get_book_store()
    b = store.get(book_id)
    if not b or b.get('username') != session.get('username'):
        return jsonify({'success': False, 'error': '书集不存在'}), 404
    store._sync_from_queue(b)
    return jsonify({'success': True, 'book': _public_book(b)})


@mtxt_bp.route('/api/mtxt/arsm/books/<book_id>/merge', methods=['POST'])
@require_login
@validate_csrf
def arsm_merge(book_id: str):
    """手动触发合并（幂等）：失败集 retry 成功后再次调用即补齐。

    用于：子任务全部终态后自动合并失败/未触发时，用户手动补救。
    """
    store = get_book_store()
    b = store.get(book_id)
    if not b or b.get('username') != session.get('username'):
        return jsonify({'success': False, 'error': '书集不存在'}), 404
    try:
        store.merge_now(book_id)
    except Exception as e:
        return jsonify({'success': False, 'error': '合并失败: %s' % e}), 500
    return jsonify({'success': True, 'book': _public_book(store.get(book_id))})


@mtxt_bp.route('/api/mtxt/arsm/books/<book_id>/retry', methods=['POST'])
@require_login
@validate_csrf
def arsm_retry(book_id: str):
    """把书集中 error/canceled 的子任务重新入队（遵守队列重试规则）。"""
    store = get_book_store()
    b = store.get(book_id)
    if not b or b.get('username') != session.get('username'):
        return jsonify({'success': False, 'error': '书集不存在'}), 404
    try:
        b2 = store.retry_failed(book_id)
    except Exception as e:
        return jsonify({'success': False, 'error': '重试失败: %s' % e}), 500
    return jsonify({'success': True, 'book': _public_book(b2)})


def _public_book(b: dict) -> dict:
    """对外输出：去掉内部字段，附加 rel_path 等展示信息。"""
    out = dict(b)
    out.pop('merging', None)
    # 目录书（final_type='dir'）：final_rel = _mtxt_书名（阅读器 book 模式用），无需绝对路径换算
    if b.get('final_type') == 'dir' and b.get('book_rel'):
        out['final_rel'] = b['book_rel']
    else:
        final = b.get('final_output') or ''
        if final:
            try:
                from backend.api.mtxt.routes.reader import _abs_to_user_rel, _get_user_info
                _, ui = _get_user_info()
                if ui:
                    out['final_rel'] = _abs_to_user_rel(final, ui)
            except Exception:
                out['final_rel'] = ''
    return out
