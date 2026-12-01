"""mtxt AI 校对路由。

单一职责：HTTP 接口层，调用 AiProofreadService 对指定章节进行 AI 校对。
挂在 mtxt_bp 下，所有接口需登录，写操作需 CSRF 校验。

接口：
- POST /api/mtxt/ai/proofread  对指定章节进行 AI 校对，返回段落标注+纠错建议

校对结果由前端展示为并排对比，用户逐段审核后通过 proofread_sentence 接口保存。
"""
from __future__ import annotations

import json
import logging

from flask import request, session, jsonify

from src.control.security.decorators import require_login
from src.control.security.csrf import validate_csrf

from backend.api.mtxt.routes.workshop import mtxt_bp
from backend.api.mtxt.routes.proofread import _open_user_mtxt
from backend.api.mtxt.services.ai_proofread_service import AiProofreadService
from backend.api.mtxt.services.ai_prompt_builder import ParagraphInput
from backend.api.mtxt.services import ai_proofread_store
from backend.api.mtxt.services.ai_proofread_service import (
    make_progress_key, get_progress, clear_progress,
)

_log = logging.getLogger('mtxt_ai_proofread_route')


def _ok(data=None, msg='成功') -> tuple:
    return jsonify({'success': True, 'data': data, 'msg': msg}), 200


def _fail(msg: str, code: int = 400) -> tuple:
    return jsonify({'success': False, 'error': msg}), code


@mtxt_bp.route('/api/mtxt/ai/proofread', methods=['POST'])
@require_login
@validate_csrf
def ai_proofread_chapter():
    """对指定章节进行 AI 校对。

    Body JSON:
    - filename: mtxt 文件名（支持 @i/sub/path 相对路径）
    - chapter_id: 章节 ID（可选，默认第 1 章）

    返回：
    - segments: 段落校对结果列表
        [{paragraph_id, type, original, corrected, has_error, errors}]
    - summary: {total, narration_count, dialogue_count, error_count}

    前端拿到结果后渲染并排对比弹窗，用户逐段审核，
    接受修改后通过 /api/mtxt/proof/sentence 接口保存。
    """
    data = request.get_json(silent=True) or {}
    filename = (data.get('filename') or '').strip()
    if not filename:
        return _fail('缺少 filename')
    chapter_id = data.get('chapter_id', 1)
    try:
        chapter_id = int(chapter_id)
    except (ValueError, TypeError):
        return _fail('chapter_id 必须为整数')

    # 打开 mtxt 文件
    reader, err = _open_user_mtxt(filename)
    if reader is None:
        return _fail(err, 404)
    try:
        # 读取章节段落
        paragraphs = reader.get_paragraphs(chapter_id)
        if not paragraphs:
            return _fail('该章节无段落')

        # 构建段落输入：把每个段落的所有句子合并为段落文本
        paragraph_inputs: list[ParagraphInput] = []
        for para in paragraphs:
            sents = reader.get_sentences_by_paragraph(para['id'])
            if not sents:
                continue
            para_text = ''.join(s['text'] for s in sents)
            paragraph_inputs.append(ParagraphInput(
                paragraph_id=para['id'],
                text=para_text,
            ))

        if not paragraph_inputs:
            return _fail('该章节无可校对的段落文本')

        # 构造进度跟踪 key，供前端轮询查询当前批次/总批次
        username = session.get('username', 'user')
        progress_key = make_progress_key(username, filename, chapter_id)

        # 调用 AI 校对（传入 progress_key 以便 service 更新进度）
        result = AiProofreadService.proofread_chapter(paragraph_inputs, progress_key=progress_key)
        _log.info('AI 校对完成: file=%s, chapter=%d, 段落=%d, 错误=%d',
                  filename, chapter_id,
                  result['summary']['total'], result['summary']['error_count'])

        # 持久化到用户数据目录（非 mtxt 文件）
        try:
            ai_proofread_store.save_proofread_result(
                username, filename, chapter_id,
                result['segments'], result['summary']
            )
        except Exception as e:
            _log.warning('保存 AI 校对结果失败: %s', e)

        # 校对完成，清除进度记录
        clear_progress(progress_key)

        return _ok(result, 'AI 校对完成')
    except RuntimeError as e:
        _log.warning('AI 校对失败: %s', e)
        clear_progress(progress_key)
        return _fail(str(e), 500)
    except Exception as e:
        _log.exception('AI 校对异常')
        clear_progress(progress_key)
        return _fail(f'AI 校对失败: {e}', 500)
    finally:
        reader.close()


# ===== 加载已保存的 AI 校对结果 =====

@mtxt_bp.route('/api/mtxt/ai/progress', methods=['GET'])
@require_login
def ai_get_progress():
    """查询当前 AI 校对的批次进度（前端轮询用）。

    Query:
    - filename: mtxt 文件名
    - chapter_id: 章节 ID

    返回：
    - {total, current, status} 或空对象（无进行中的校对）
    - status: 'running' | 'done' | 'error'
    """
    filename = (request.args.get('filename') or '').strip()
    if not filename:
        return _fail('缺少 filename')
    chapter_id = request.args.get('chapter_id', type=int) or 1
    username = session.get('username', 'user')
    key = make_progress_key(username, filename, chapter_id)
    progress = get_progress(key)
    return _ok(progress, '查询成功')


@mtxt_bp.route('/api/mtxt/ai/load', methods=['GET'])
@require_login
def ai_load_result():
    """加载已保存的 AI 校对结果（从用户数据目录读取）。

    Query:
    - filename: mtxt 文件名
    - chapter_id: 章节 ID（可选，默认返回全部）

    返回：
    - 有数据: {segments, summary, item_status}
    - 无数据: 空对象
    """
    filename = (request.args.get('filename') or '').strip()
    if not filename:
        return _fail('缺少 filename')
    chapter_id = request.args.get('chapter_id', type=int)
    username = session.get('username', 'user')
    try:
        result = ai_proofread_store.load_proofread_result(username, filename, chapter_id)
        return _ok(result, '加载成功')
    except Exception as e:
        _log.warning('加载 AI 校对结果失败: %s', e)
        return _fail(str(e), 500)


@mtxt_bp.route('/api/mtxt/ai/update_status', methods=['POST'])
@require_login
@validate_csrf
def ai_update_status():
    """更新单条 AI 校对纠错项的处理状态（持久化到用户数据目录）。

    Body JSON:
    - filename: mtxt 文件名
    - chapter_id: 章节 ID
    - paragraph_id: 段落 ID
    - original: 原文片段
    - corrected: 校对后片段
    - status: 'applied' | 'ignored' | 'pending'
    """
    data = request.get_json(silent=True) or {}
    filename = (data.get('filename') or '').strip()
    if not filename:
        return _fail('缺少 filename')
    chapter_id = data.get('chapter_id')
    paragraph_id = data.get('paragraph_id')
    original = data.get('original', '')
    corrected = data.get('corrected', '')
    status = data.get('status', 'pending')
    if status not in ('applied', 'ignored', 'pending'):
        return _fail('非法的 status 值')
    username = session.get('username', 'user')
    try:
        ok = ai_proofread_store.update_item_status(
            username, filename, int(chapter_id), int(paragraph_id),
            original, corrected, status
        )
        return _ok({'updated': ok}, '状态已更新')
    except Exception as e:
        _log.warning('更新 AI 校对状态失败: %s', e)
        return _fail(str(e), 500)


# ===== 批量校对（多文件串行） =====

@mtxt_bp.route('/api/mtxt/ai/proofread_batch', methods=['POST'])
@require_login
@validate_csrf
def ai_proofread_batch():
    """批量 AI 校对多个 mtxt 文件（串行处理每文件第 1 章）。

    Body JSON:
    - filenames: list[str]  mtxt 文件名列表（支持 @i/sub/path 相对路径）

    返回每个文件的处理结果：
    - results: [{filename, success, summary, error?}]
    - total_errors: 所有文件纠错总数
    """
    data = request.get_json(silent=True) or {}
    filenames = data.get('filenames', [])
    if not filenames or not isinstance(filenames, list):
        return _fail('缺少 filenames 列表')

    results = []
    total_errors = 0
    for filename in filenames:
        item = {'filename': filename, 'success': False, 'summary': None, 'error': None}
        reader, err = _open_user_mtxt(filename)
        if reader is None:
            item['error'] = err
            results.append(item)
            continue
        try:
            chapters = reader.get_chapters()
            if not chapters:
                item['error'] = '无章节'
                results.append(item)
                continue
            chapter_id = chapters[0]['id']
            paragraphs = reader.get_paragraphs(chapter_id)
            if not paragraphs:
                item['error'] = '第 1 章无段落'
                results.append(item)
                continue

            paragraph_inputs: list[ParagraphInput] = []
            for para in paragraphs:
                sents = reader.get_sentences_by_paragraph(para['id'])
                if not sents:
                    continue
                para_text = ''.join(s['text'] for s in sents)
                paragraph_inputs.append(ParagraphInput(
                    paragraph_id=para['id'], text=para_text,
                ))

            if not paragraph_inputs:
                item['error'] = '无段落文本'
                results.append(item)
                continue

            result = AiProofreadService.proofread_chapter(paragraph_inputs)
            item['success'] = True
            item['summary'] = result['summary']
            item['segments'] = result['segments']
            total_errors += result['summary']['error_count']
            _log.info('批量校对: file=%s, 段落=%d, 错误=%d',
                      filename, result['summary']['total'], result['summary']['error_count'])
        except RuntimeError as e:
            item['error'] = str(e)
        except Exception as e:
            _log.exception('批量校对异常: %s', filename)
            item['error'] = f'校对失败: {e}'
        finally:
            reader.close()
        results.append(item)

    return _ok({'results': results, 'total_errors': total_errors}, '批量校对完成')


# ===== AI 校对采用（应用纠错 + 写历史 + 入知识库） =====

@mtxt_bp.route('/api/mtxt/ai/apply', methods=['POST'])
@require_login
@validate_csrf
def ai_apply_correction():
    """采用一条 AI 校对纠错项，应用到句子并写入历史/知识库。

    Body JSON:
    - filename: mtxt 文件名
    - sentence_id: 句子 ID
    - original: 原文片段
    - corrected: 校对后片段
    - reason: 纠错原因（可选）

    返回：{history_id, changed}
    """
    from backend.api.mtxt.services.proofreading_memory import ProofreadingMemory
    from backend.api.mtxt.routes.proofread import _record_diff_to_memory

    data = request.get_json(silent=True) or {}
    filename = (data.get('filename') or '').strip()
    sentence_id = data.get('sentence_id')
    original = (data.get('original') or '').strip()
    corrected = (data.get('corrected') or '').strip()

    if not filename or not sentence_id:
        return _fail('缺少 filename 或 sentence_id')
    if not original or not corrected or original == corrected:
        return _fail('original 和 corrected 不能为空且不能相同')

    reader, err = _open_user_mtxt(filename)
    if reader is None:
        return _fail(err, 404)
    try:
        # 取当前句子文本
        row = reader.conn.execute(
            'SELECT text FROM sentences WHERE id=?', (sentence_id,)
        ).fetchone()
        if not row:
            return _fail('句子不存在', 404)
        current_text = row[0]

        # 把 original 片段替换为 corrected
        if original in current_text:
            new_text = current_text.replace(original, corrected, 1)
        else:
            # 片段不匹配，可能是整句替换
            new_text = corrected

        if new_text == current_text:
            return _ok({'history_id': None, 'changed': False}, '文本未变化')

        # 更新句子
        reader.set_sentence_proofread(sentence_id, new_text)

        # 写入校对历史（source='ai'）
        reason = data.get('reason', '')
        detail = json.dumps({'reason': reason}, ensure_ascii=False) if reason else None
        history_id = reader.add_proofreading_history(
            sentence_id=sentence_id,
            action='ai_apply',
            original=original,
            replaced=corrected,
            detail=detail,
            source='ai',
        )

        # 写入知识库（复用 proofread.py 的 _record_diff_to_memory）
        username = session.get('username', 'user')
        mem = ProofreadingMemory.get_memory(username)
        try:
            _record_diff_to_memory(mem, original, corrected,
                                   context=current_text, source_book=filename)
        except Exception as e:
            _log.warning('AI校对写入知识库失败: %s', e)

        _log.info('AI校对采用: file=%s sid=%s orig=%s... new=%s...',
                  filename, sentence_id, original[:20], corrected[:20])
        return _ok({'history_id': history_id, 'changed': True}, '已采用')
    except Exception as e:
        _log.exception('AI校对采用异常')
        return _fail(f'采用失败: {e}', 500)
    finally:
        reader.close()


# ===== AI 校对撤销 =====

@mtxt_bp.route('/api/mtxt/ai/undo', methods=['POST'])
@require_login
@validate_csrf
def ai_undo_correction():
    """撤销一条 AI 校对（把句子文本还原）。

    Body JSON:
    - filename: mtxt 文件名
    - history_id: 校对历史 ID

    返回：{restored_text}
    """
    data = request.get_json(silent=True) or {}
    filename = (data.get('filename') or '').strip()
    history_id = data.get('history_id')
    if not filename or not history_id:
        return _fail('缺少 filename 或 history_id')

    reader, err = _open_user_mtxt(filename)
    if reader is None:
        return _fail(err, 404)
    try:
        # 查询历史记录
        row = reader.conn.execute(
            'SELECT sentence_id, original, replaced FROM proofreading_history WHERE id=? AND source=?',
            (history_id, 'ai'),
        ).fetchone()
        if not row:
            return _fail('历史记录不存在或非 AI 校对', 404)

        sentence_id, original, replaced = row[0], row[1], row[2]

        # 取当前句子文本，把 replaced 还原回 original
        cur = reader.conn.execute(
            'SELECT text FROM sentences WHERE id=?', (sentence_id,)
        ).fetchone()
        if not cur:
            return _fail('句子不存在', 404)
        current_text = cur[0]

        if replaced and replaced in current_text:
            restored_text = current_text.replace(replaced, original, 1)
        else:
            restored_text = original

        reader.set_sentence_proofread(sentence_id, restored_text)

        # 记录撤销历史
        reader.add_proofreading_history(
            sentence_id=sentence_id,
            action='ai_undo',
            original=replaced,
            replaced=original,
            detail=json.dumps({'undo_history_id': history_id}, ensure_ascii=False),
            source='ai',
        )

        _log.info('AI校对撤销: file=%s history_id=%s sid=%s', filename, history_id, sentence_id)
        return _ok({'restored_text': restored_text}, '已撤销')
    except Exception as e:
        _log.exception('AI校对撤销异常')
        return _fail(f'撤销失败: {e}', 500)
    finally:
        reader.close()


# ===== 按段落查询 AI 校对采用记录（用于弹窗撤销） =====

@mtxt_bp.route('/api/mtxt/ai/paragraph_history', methods=['GET'])
@require_login
def ai_paragraph_history():
    """查询指定段落内所有 AI 校对采用记录（用于弹窗撤销列表）。

    Query:
    - filename: mtxt 文件名
    - paragraph_id: 段落 ID

    返回：{history: [{id, sentence_id, original, replaced, created_at}, ...]}
    """
    filename = (request.args.get('filename') or '').strip()
    paragraph_id = request.args.get('paragraph_id', type=int)
    if not filename or not paragraph_id:
        return _fail('缺少 filename 或 paragraph_id')

    reader, err = _open_user_mtxt(filename)
    if reader is not None:
        try:
            # 关联 sentences.paragraph_id 找到段落内所有句子的 AI 采用记录
            rows = reader.conn.execute(
                'SELECT h.id, h.sentence_id, h.original, h.replaced, h.created_at '
                'FROM proofreading_history h '
                'INNER JOIN sentences s ON h.sentence_id = s.id '
                'WHERE s.paragraph_id=? AND h.source=? AND h.action=? '
                'ORDER BY h.created_at DESC, h.id DESC',
                (paragraph_id, 'ai', 'ai_apply'),
            ).fetchall()
            history = []
            for r in rows:
                history.append({
                    'id': r[0],
                    'sentence_id': r[1],
                    'original': r[2],
                    'replaced': r[3],
                    'created_at': r[4],
                })
            return _ok({'history': history}, '查询成功')
        except Exception as e:
            _log.exception('查询段落 AI 历史失败')
            return _fail(f'查询失败: {e}', 500)
        finally:
            reader.close()
    return _fail(err, 404)


# ===== 撤销段落内所有 AI 校对采用（批量还原） =====

@mtxt_bp.route('/api/mtxt/ai/undo_paragraph', methods=['POST'])
@require_login
@validate_csrf
def ai_undo_paragraph():
    """撤销指定段落内所有 AI 校对采用记录，把句子文本还原。

    Body JSON:
    - filename: mtxt 文件名
    - paragraph_id: 段落 ID

    返回：{undo_count, restored: [{sentence_id, text}, ...]}
    """
    data = request.get_json(silent=True) or {}
    filename = (data.get('filename') or '').strip()
    paragraph_id = data.get('paragraph_id')
    if not filename or not paragraph_id:
        return _fail('缺少 filename 或 paragraph_id')

    reader, err = _open_user_mtxt(filename)
    if reader is None:
        return _fail(err, 404)
    try:
        # 查询段落内所有 AI 采用记录
        rows = reader.conn.execute(
            'SELECT h.id, h.sentence_id, h.original, h.replaced '
            'FROM proofreading_history h '
            'INNER JOIN sentences s ON h.sentence_id = s.id '
            'WHERE s.paragraph_id=? AND h.source=? AND h.action=? '
            'ORDER BY h.created_at ASC',
            (paragraph_id, 'ai', 'ai_apply'),
        ).fetchall()
        if not rows:
            return _ok({'undo_count': 0, 'restored': []}, '无 AI 校对采用记录')

        # 按 sentence_id 聚合，每个句子取最新一条采用记录作为还原依据
        # （实际上每条 ai_apply 都是独立的片段替换，按时间正序逐条撤销）
        restored = []
        undo_count = 0
        for row in rows:
            hid, sid, orig, replaced = row[0], row[1], row[2], row[3]
            cur = reader.conn.execute(
                'SELECT text FROM sentences WHERE id=?', (sid,)
            ).fetchone()
            if not cur:
                continue
            current_text = cur[0]
            # 把 replaced 还原回 orig
            if replaced and replaced in current_text:
                restored_text = current_text.replace(replaced, orig, 1)
            else:
                restored_text = current_text  # 文本已变化，跳过替换

            reader.set_sentence_proofread(sid, restored_text)
            reader.add_proofreading_history(
                sentence_id=sid,
                action='ai_undo',
                original=replaced,
                replaced=orig,
                detail=json.dumps({'undo_history_id': hid}, ensure_ascii=False),
                source='ai',
            )
            restored.append({'sentence_id': sid, 'text': restored_text})
            undo_count += 1

        _log.info('AI校对段落撤销: file=%s pid=%s count=%d', filename, paragraph_id, undo_count)
        return _ok({'undo_count': undo_count, 'restored': restored}, '已撤销')
    except Exception as e:
        _log.exception('AI校对段落撤销异常')
        return _fail(f'撤销失败: {e}', 500)
    finally:
        reader.close()


# ===== 编辑 AI 校对结果（手动修改 corrected 文本） =====

@mtxt_bp.route('/api/mtxt/ai/edit_item', methods=['POST'])
@require_login
@validate_csrf
def ai_edit_item():
    """编辑 AI 校对结果中某条纠错项的 corrected 文本。

    仅修改持久化存储中的 corrected 字段，不直接应用到句子。
    用户编辑后可在弹窗中再次点击"接受修改"应用。

    Body JSON:
    - filename: mtxt 文件名
    - chapter_id: 章节 ID
    - paragraph_id: 段落 ID
    - original: 原文片段
    - old_corrected: 旧校对文本（用于定位）
    - new_corrected: 新校对文本

    返回：{updated: bool}
    """
    data = request.get_json(silent=True) or {}
    filename = (data.get('filename') or '').strip()
    chapter_id = data.get('chapter_id')
    paragraph_id = data.get('paragraph_id')
    original = data.get('original', '')
    old_corrected = data.get('old_corrected', '')
    new_corrected = data.get('new_corrected', '')

    if not filename or not chapter_id or not paragraph_id:
        return _fail('缺少必要参数')
    if not new_corrected or new_corrected == old_corrected:
        return _fail('新校对文本不能为空且不能与原值相同')

    username = session.get('username', 'user')
    try:
        ok = ai_proofread_store.edit_item_corrected(
            username, filename, int(chapter_id), int(paragraph_id),
            original, old_corrected, new_corrected
        )
        return _ok({'updated': ok}, '已更新')
    except Exception as e:
        _log.warning('编辑 AI 校对项失败: %s', e)
        return _fail(str(e), 500)
