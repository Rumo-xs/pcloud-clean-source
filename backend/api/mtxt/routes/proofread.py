"""mtxt 校对路由：校对历史、繁简转换、校对记忆、段落合并/拆分。

挂在 mtxt_bp 下，与 workshop.py 共用同一蓝图。
所有接口需登录，写操作需 CSRF 校验。

接口分组：
- 校对记忆：/api/mtxt/proof/memory/...  CRUD + 文本匹配
- 校对历史：/api/mtxt/proof/history/...  查询 + 写入（含 apply 接口）
- 段落操作：/api/mtxt/proof/paragraph/...  合并/拆分/重划分/排序
- 繁简转换：/api/mtxt/proof/t2s  单句/批量转换
"""
from __future__ import annotations

import os
import json
import logging

from flask import request, session, jsonify, g

from src.control.security.decorators import require_login
from src.control.security.csrf import validate_csrf

from backend.api.mtxt.routes.workshop import mtxt_bp, _user_mtxt_dir, _resolve_user_path
from backend.api.mtxt.routes.reader import _resolve_mtxt_path
from backend.api.mtxt.services.mtxt_reader import MtxtReader
from backend.api.mtxt.services.proofreading_memory import ProofreadingMemory
from backend.core.core.mtxt.t2s import convert_t2s, is_opencc_available
from backend.core.core.mtxt.paragraph_segmenter import segment_paragraphs

_log = logging.getLogger('mtxt_proof_route')


def _open_user_mtxt(filename: str) -> tuple[MtxtReader | None, str]:
    """打开用户 mtxt 文件（支持自定义输出目录），返回 (reader, error_msg)。

    失败时 reader 为 None，error_msg 为错误描述。
    """
    path = _resolve_mtxt_path(filename)
    if not path:
        return None, '文件不存在'
    try:
        return MtxtReader(path), ''
    except Exception as e:
        _log.warning('打开 mtxt 失败 %s: %s', filename, e)
        return None, f'打开文件失败: {e}'


# ===== 校对记忆 =====

@mtxt_bp.route('/api/mtxt/proof/memory/list', methods=['GET'])
@require_login
def list_memory():
    """列出当前用户的校对记忆。"""
    username = session.get('username', 'user')
    keyword = request.args.get('keyword', '')
    mem = ProofreadingMemory.get_memory(username)
    return jsonify({'success': True, 'entries': mem.list_all(keyword=keyword)})


@mtxt_bp.route('/api/mtxt/proof/memory/add', methods=['POST'])
@require_login
@validate_csrf
def add_memory():
    """新增/更新一条校对记忆。

    参数：original, replaced, context?, source_book?
    """
    data = request.get_json(silent=True) or {}
    original = (data.get('original') or '').strip()
    replaced = (data.get('replaced') or '').strip()
    if not original or not replaced or original == replaced:
        return jsonify({'success': False, 'error': 'original 与 replaced 不能为空且不能相同'}), 400
    username = session.get('username', 'user')
    mem = ProofreadingMemory.get_memory(username)
    entry = mem.add(
        original=original,
        replaced=replaced,
        context=data.get('context', ''),
        source_book=data.get('source_book', ''),
    )
    return jsonify({'success': True, 'entry': entry.to_dict()})


@mtxt_bp.route('/api/mtxt/proof/memory/<entry_id>', methods=['POST'])
@require_login
@validate_csrf
def update_memory(entry_id: str):
    """更新一条校对记忆。参数：original?, replaced?"""
    data = request.get_json(silent=True) or {}
    username = session.get('username', 'user')
    mem = ProofreadingMemory.get_memory(username)
    ok = mem.update(
        entry_id,
        original=data.get('original', ''),
        replaced=data.get('replaced', ''),
    )
    if not ok:
        return jsonify({'success': False, 'error': '记忆不存在'}), 404
    return jsonify({'success': True})


@mtxt_bp.route('/api/mtxt/proof/memory/<entry_id>', methods=['DELETE'])
@require_login
@validate_csrf
def delete_memory(entry_id: str):
    """删除一条校对记忆。"""
    username = session.get('username', 'user')
    mem = ProofreadingMemory.get_memory(username)
    ok = mem.delete(entry_id)
    if not ok:
        return jsonify({'success': False, 'error': '记忆不存在'}), 404
    return jsonify({'success': True})


@mtxt_bp.route('/api/mtxt/proof/memory/match', methods=['POST'])
@require_login
def match_memory():
    """在文本中查找命中的校对记忆。

    参数：
    - text: 单段文本（与 texts 互斥）
    - texts: 多段文本数组
    返回：matches（单段）或 results（多段，与 texts 顺序对应）
    """
    data = request.get_json(silent=True) or {}
    username = session.get('username', 'user')
    mem = ProofreadingMemory.get_memory(username)
    texts = data.get('texts')
    if texts and isinstance(texts, list):
        return jsonify({'success': True, 'results': mem.find_matches_batch(texts)})
    text = data.get('text', '')
    return jsonify({'success': True, 'matches': mem.find_matches(text)})


# ===== 校对历史 =====

@mtxt_bp.route('/api/mtxt/proof/history/<path:filename>', methods=['GET'])
@require_login
def list_history(filename: str):
    """列出 mtxt 文件的校对历史。"""
    reader, err = _open_user_mtxt(filename)
    if reader is None:
        return jsonify({'success': False, 'error': err}), 404
    try:
        limit = request.args.get('limit', 200, type=int)
        offset = request.args.get('offset', 0, type=int)
        history = reader.list_proofreading_history(limit=limit, offset=offset)
        total = reader.count_proofreading_history()
        return jsonify({'success': True, 'history': history, 'total': total})
    finally:
        reader.close()


@mtxt_bp.route('/api/mtxt/proof/sentence/<path:filename>/<int:sentence_id>', methods=['POST'])
@require_login
@validate_csrf
def proofread_sentence(filename: str, sentence_id: int):
    """校对单个句子：更新文本、标记已校对、记录历史、写入校对记忆。

    参数：
    - text: 校对后的新文本（必填）
    - record_memory: 是否写入校对记忆（默认 true）
    - source_book: 来源书名（用于记忆，可选）
    """
    data = request.get_json(silent=True) or {}
    new_text = (data.get('text') or '').strip()
    if not new_text:
        return jsonify({'success': False, 'error': 'text 不能为空'}), 400
    record_memory = data.get('record_memory', True)
    source_book = data.get('source_book', '')

    reader, err = _open_user_mtxt(filename)
    if reader is None:
        return jsonify({'success': False, 'error': err}), 404
    try:
        # 取原文（用于历史与记忆）
        row = reader.conn.execute(
            'SELECT text FROM sentences WHERE id=?', (sentence_id,)
        ).fetchone()
        if not row:
            return jsonify({'success': False, 'error': '句子不存在'}), 404
        original_text = row[0]
        if original_text == new_text:
            return jsonify({'success': True, 'changed': False, 'message': '文本未变化'})

        # 更新句子（自动保留 original_text）
        reader.set_sentence_proofread(sentence_id, new_text)
        # 记录历史
        reader.add_proofreading_history(
            sentence_id=sentence_id,
            action='edit',
            original=original_text,
            replaced=new_text,
        )
        _log.info('校对句子成功 file=%s sid=%d action=edit orig=%s... new=%s...',
                  filename, sentence_id, original_text[:20], new_text[:20])
        # 写入校对记忆（按差异提取词级，简化为整句对）
        if record_memory and original_text != new_text:
            username = session.get('username', 'user')
            mem = ProofreadingMemory.get_memory(username)
            # 简化策略：把整句作为 context，词级提取由前端做精确选择
            # 这里若两段文本长度接近且只有小段差异，记录差异片段
            try:
                _record_diff_to_memory(mem, original_text, new_text,
                                       context=original_text, source_book=source_book)
            except Exception as e:
                _log.warning('写入校对记忆失败: %s', e)
        return jsonify({'success': True, 'changed': True})
    finally:
        reader.close()


def _record_diff_to_memory(mem: ProofreadingMemory, original: str, replaced: str,
                            context: str = '', source_book: str = '') -> None:
    """把校对前后的差异片段写入校对记忆和知识库。

    简化算法：找公共前缀与公共后缀，中间差异部分作为 (original_frag, replaced_frag)。
    若差异片段过短（<2 字）则忽略，避免噪声。

    v3 新增：同时写入知识库（KnowledgeStore），用于后处理规则和热词反哺。
    """
    if not original or not replaced or original == replaced:
        return
    # 公共前缀
    prefix_len = 0
    min_len = min(len(original), len(replaced))
    while prefix_len < min_len and original[prefix_len] == replaced[prefix_len]:
        prefix_len += 1
    # 公共后缀
    suffix_len = 0
    while (suffix_len < min_len - prefix_len
           and original[len(original) - 1 - suffix_len] == replaced[len(replaced) - 1 - suffix_len]):
        suffix_len += 1
    o_frag = original[prefix_len:len(original) - suffix_len]
    r_frag = replaced[prefix_len:len(replaced) - suffix_len]
    if len(o_frag) < 2 or len(r_frag) < 2:
        # 片段过短，跳过避免噪声（如单字改动可能是上下文相关）
        return
    mem.add(o_frag, r_frag, context=context, source_book=source_book)
    # v3：同步写入知识库
    try:
        from backend.core.core.mtxt.knowledge_store import KnowledgeStore
        username = session.get('username', 'user')
        kstore = KnowledgeStore.get_store(username)
        kstore.add(o_frag, r_frag, source_book=source_book, context=context)
    except Exception as e:
        _log.warning('写入知识库失败: %s', e)


# ===== 段落合并/拆分/重划分 =====

@mtxt_bp.route('/api/mtxt/proof/paragraph/merge/<path:filename>', methods=['POST'])
@require_login
@validate_csrf
def merge_paragraphs(filename: str):
    """合并多个相邻段落为一个。

    参数：paragraph_ids: list[int]  必须是同章节相邻段落，按 ord 排序合并
    """
    data = request.get_json(silent=True) or {}
    ids = data.get('paragraph_ids') or []
    if not isinstance(ids, list) or len(ids) < 2:
        return jsonify({'success': False, 'error': '至少选择 2 个段落'}), 400

    reader, err = _open_user_mtxt(filename)
    if reader is None:
        return jsonify({'success': False, 'error': err}), 404
    try:
        # 校验：必须是同章节且相邻
        paras = []
        for pid in ids:
            row = reader.conn.execute(
                'SELECT id, chapter_id, ord FROM paragraphs WHERE id=?', (pid,)
            ).fetchone()
            if not row:
                return jsonify({'success': False, 'error': f'段落 {pid} 不存在'}), 404
            paras.append({'id': row[0], 'chapter_id': row[1], 'ord': row[2]})
        # 按 ord 排序
        paras.sort(key=lambda p: p['ord'])
        chapter_id = paras[0]['chapter_id']
        for p in paras:
            if p['chapter_id'] != chapter_id:
                return jsonify({'success': False, 'error': '段落必须属于同一章节'}), 400
        # 相邻判定：ord 必须连续
        for i in range(1, len(paras)):
            if paras[i]['ord'] != paras[i - 1]['ord'] + 1:
                return jsonify({'success': False, 'error': '段落必须相邻'}), 400

        # 把后续段落的所有句子归到第一个段落，删除后续段落
        first_id = paras[0]['id']
        first_start = reader.conn.execute(
            'SELECT start_sentence_id FROM paragraphs WHERE id=?', (first_id,)
        ).fetchone()[0]
        for p in paras[1:]:
            # 把该段落所有句子归到首段
            sents = reader.conn.execute(
                'SELECT id FROM sentences WHERE paragraph_id=?', (p['id'],)
            ).fetchall()
            for (sid,) in sents:
                reader.set_sentence_paragraph(sid, first_id)
            reader.delete_paragraph(p['id'])
        # 更新首段 bounds
        end_sid = reader.conn.execute(
            'SELECT id FROM sentences WHERE paragraph_id=? ORDER BY ord DESC LIMIT 1',
            (first_id,),
        ).fetchone()
        reader.update_paragraph(
            first_id,
            start_sentence_id=first_start,
            end_sentence_id=end_sid[0] if end_sid else None,
        )
        # 重新编号
        reader.renumber_paragraphs(chapter_id)
        # 记录历史
        reader.add_proofreading_history(
            sentence_id=None, action='merge',
            original=json.dumps([p['id'] for p in paras], ensure_ascii=False),
            replaced=str(first_id),
            detail='合并段落',
        )
        return jsonify({'success': True, 'paragraph_id': first_id})
    finally:
        reader.close()


@mtxt_bp.route('/api/mtxt/proof/paragraph/split/<path:filename>', methods=['POST'])
@require_login
@validate_csrf
def split_paragraph(filename: str):
    """拆分段落：以指定句子为分割点，分成两个段落。

    参数：
    - paragraph_id: 待拆分的段落 id
    - split_sentence_id: 分割点句子 id（属于该段落），拆分后该句子作为新段落的起始
    """
    data = request.get_json(silent=True) or {}
    pid = data.get('paragraph_id')
    split_sid = data.get('split_sentence_id')
    if not pid or not split_sid:
        return jsonify({'success': False, 'error': '缺少 paragraph_id 或 split_sentence_id'}), 400

    reader, err = _open_user_mtxt(filename)
    if reader is None:
        return jsonify({'success': False, 'error': err}), 404
    try:
        # 校验段落与句子归属
        row = reader.conn.execute(
            'SELECT id, chapter_id, ord FROM paragraphs WHERE id=?', (pid,)
        ).fetchone()
        if not row:
            return jsonify({'success': False, 'error': '段落不存在'}), 404
        chapter_id, ord_val = row[1], row[2]
        sent_row = reader.conn.execute(
            'SELECT id, ord FROM sentences WHERE id=? AND paragraph_id=?',
            (split_sid, pid),
        ).fetchone()
        if not sent_row:
            return jsonify({'success': False, 'error': '分割点句子不属于该段落'}), 400
        split_ord = sent_row[1]

        # 把 ord >= split_ord 的句子归到新段落
        # 新段落 ord 在原段落之后
        # 先把后续段落的 ord 全部 +1 给新段落腾位
        reader.conn.execute(
            'UPDATE paragraphs SET ord = ord + 1 WHERE chapter_id=? AND ord > ?',
            (chapter_id, ord_val),
        )
        reader.conn.commit()
        new_pid = reader.add_paragraph(
            chapter_id=chapter_id, ord=ord_val + 1,
            start_sentence_id=split_sid,
        )
        # 把分割点及之后的句子归到新段落
        sents = reader.conn.execute(
            'SELECT id, ord FROM sentences WHERE paragraph_id=? AND ord >= ? ORDER BY ord',
            (pid, split_ord),
        ).fetchall()
        for sid, _ord in sents:
            reader.set_sentence_paragraph(sid, new_pid)
        # 更新原段落的 end_sentence_id
        old_end = reader.conn.execute(
            'SELECT id FROM sentences WHERE paragraph_id=? AND ord < ? ORDER BY ord DESC LIMIT 1',
            (pid, split_ord),
        ).fetchone()
        reader.update_paragraph(pid, end_sentence_id=old_end[0] if old_end else None)
        # 记录历史
        reader.add_proofreading_history(
            sentence_id=split_sid, action='split',
            original=str(pid), replaced=str(new_pid),
            detail='拆分段落',
        )
        return jsonify({'success': True, 'paragraph_id': new_pid})
    finally:
        reader.close()


@mtxt_bp.route('/api/mtxt/proof/paragraph/resegment/<path:filename>', methods=['POST'])
@require_login
@validate_csrf
def resegment_paragraphs(filename: str):
    """重新划分章节下所有段落。

    参数：
    - chapter_id: 章节 id（必填）
    - silence_threshold_ms: 静音阈值（可选，默认 1500）
    - max_sentences: 段落最大句数（可选，默认 5）
    """
    data = request.get_json(silent=True) or {}
    chapter_id = data.get('chapter_id')
    if not chapter_id:
        return jsonify({'success': False, 'error': '缺少 chapter_id'}), 400
    silence_threshold_ms = int(data.get('silence_threshold_ms', 1500))
    max_sentences = int(data.get('max_sentences', 5))

    reader, err = _open_user_mtxt(filename)
    if reader is None:
        return jsonify({'success': False, 'error': err}), 404
    try:
        # 取所有句子，按 ord 排序
        sents = reader.get_sentences(chapter_id)
        if not sents:
            return jsonify({'success': False, 'error': '章节无句子'}), 400
        # 构造 segment_paragraphs 需要的 (text, start_ms, end_ms)
        sent_data = [(s['text'], s['start_ms'], s['end_ms']) for s in sents]
        groups = segment_paragraphs(
            sent_data,
            silence_threshold_ms=silence_threshold_ms,
            max_sentences=max_sentences,
        )
        # 删除原有段落
        reader.conn.execute('DELETE FROM paragraphs WHERE chapter_id=?', (chapter_id,))
        reader.conn.commit()
        # 按分组重建段落
        for p_idx, group in enumerate(groups):
            if not group:
                continue
            para_start_sid = sents[group[0]]['id']
            para_end_sid = sents[group[-1]]['id']
            new_pid = reader.add_paragraph(
                chapter_id=chapter_id, ord=p_idx,
                start_sentence_id=para_start_sid,
                end_sentence_id=para_end_sid,
            )
            for s_idx in group:
                reader.set_sentence_paragraph(sents[s_idx]['id'], new_pid)
        reader.renumber_paragraphs(chapter_id)
        reader.add_proofreading_history(
            sentence_id=None, action='resegment',
            original='', replaced='',
            detail=f'重划分章节 {chapter_id}（{len(groups)} 段）',
        )
        return jsonify({'success': True, 'paragraph_count': len(groups)})
    finally:
        reader.close()


# ===== 段落查询 =====

@mtxt_bp.route('/api/mtxt/proof/paragraphs/<path:filename>/<int:chapter_id>', methods=['GET'])
@require_login
def list_paragraphs_with_sentences(filename: str, chapter_id: int):
    """列出章节下所有段落及其句子（用于校对面板渲染）。"""
    reader, err = _open_user_mtxt(filename)
    if reader is None:
        return jsonify({'success': False, 'error': err}), 404
    try:
        paras = reader.get_all_paragraphs_with_sentences(chapter_id)
        return jsonify({'success': True, 'paragraphs': paras})
    finally:
        reader.close()


# ===== 繁简转换 =====

@mtxt_bp.route('/api/mtxt/proof/t2s', methods=['POST'])
@require_login
def convert_text_t2s():
    """繁简转换单段或批量文本。

    参数：
    - text: 单段文本
    - texts: 多段文本数组
    返回：result（单段）或 results（多段）
    """
    data = request.get_json(silent=True) or {}
    texts = data.get('texts')
    if texts and isinstance(texts, list):
        return jsonify({'success': True, 'results': [convert_t2s(t) for t in texts]})
    text = data.get('text', '')
    return jsonify({'success': True, 'result': convert_t2s(text)})


@mtxt_bp.route('/api/mtxt/proof/t2s/status', methods=['GET'])
@require_login
def t2s_status():
    """查询 OpenCC 是否可用（前端提示用）。"""
    return jsonify({'success': True, 'opencc': is_opencc_available()})


@mtxt_bp.route('/api/mtxt/proof/t2s/sentence/<path:filename>/<int:sentence_id>', methods=['POST'])
@require_login
@validate_csrf
def t2s_sentence(filename: str, sentence_id: int):
    """繁简转换单个句子并保存（标记已校对）。

    可选参数：
    - record_history: 是否记录历史（默认 true）
    - record_memory: 是否写入校对记忆（默认 false，繁简转换通常不写入词级记忆）
    """
    data = request.get_json(silent=True) or {}
    record_history = data.get('record_history', True)

    reader, err = _open_user_mtxt(filename)
    if reader is None:
        return jsonify({'success': False, 'error': err}), 404
    try:
        row = reader.conn.execute(
            'SELECT text FROM sentences WHERE id=?', (sentence_id,)
        ).fetchone()
        if not row:
            return jsonify({'success': False, 'error': '句子不存在'}), 404
        original_text = row[0]
        new_text = convert_t2s(original_text)
        if new_text == original_text:
            return jsonify({'success': True, 'changed': False, 'text': original_text})
        reader.set_sentence_proofread(sentence_id, new_text, original_text=original_text)
        if record_history:
            reader.add_proofreading_history(
                sentence_id=sentence_id, action='t2s',
                original=original_text, replaced=new_text,
                detail='繁简转换',
            )
        return jsonify({'success': True, 'changed': True, 'text': new_text})
    finally:
        reader.close()


# ===== 全文搜索替换 =====

@mtxt_bp.route('/api/mtxt/proof/replace_all/<path:filename>', methods=['POST'])
@require_login
@validate_csrf
def replace_all(filename: str):
    """全文搜索替换。

    参数：
    - chapter_id: 限定章节（可选，不传则全文）
    - find: 查找文本
    - replace: 替换文本
    - use_regex: 是否正则（默认 false）
    - case_sensitive: 大小写敏感（默认 true）
    - record_memory: 是否写入校对记忆（默认 true）
    - source_book: 来源书名
    返回：affected_sentences（受影响句子列表 [{id, old, new}]）
    """
    data = request.get_json(silent=True) or {}
    find_text = data.get('find', '')
    replace_text = data.get('replace', '')
    if not find_text:
        return jsonify({'success': False, 'error': 'find 不能为空'}), 400
    chapter_id = data.get('chapter_id')
    use_regex = data.get('use_regex', False)
    case_sensitive = data.get('case_sensitive', True)
    record_memory = data.get('record_memory', True)
    source_book = data.get('source_book', '')

    reader, err = _open_user_mtxt(filename)
    if reader is None:
        return jsonify({'success': False, 'error': err}), 404
    try:
        # 构造查询条件
        if chapter_id:
            rows = reader.conn.execute(
                'SELECT id, text FROM sentences WHERE chapter_id=? ORDER BY ord',
                (chapter_id,),
            ).fetchall()
        else:
            rows = reader.conn.execute(
                'SELECT id, text FROM sentences ORDER BY chapter_id, ord'
            ).fetchall()

        affected: list[dict] = []
        # 编译正则或构造查找逻辑
        if use_regex:
            import re
            flags = 0 if case_sensitive else re.IGNORECASE
            try:
                pattern = re.compile(find_text, flags)
            except re.error as e:
                return jsonify({'success': False, 'error': f'正则无效: {e}'}), 400
            for sid, text in rows:
                if not text:
                    continue
                new_text = pattern.sub(replace_text, text)
                if new_text != text:
                    reader.set_sentence_proofread(sid, new_text, original_text=text)
                    affected.append({'id': sid, 'old': text, 'new': new_text})
        else:
            for sid, text in rows:
                if not text:
                    continue
                if case_sensitive:
                    new_text = text.replace(find_text, replace_text)
                else:
                    # 大小写不敏感：用 re 配合 re.escape
                    import re
                    new_text = re.sub(
                        re.escape(find_text), replace_text, text, flags=re.IGNORECASE
                    )
                if new_text != text:
                    reader.set_sentence_proofread(sid, new_text, original_text=text)
                    affected.append({'id': sid, 'old': text, 'new': new_text})

        # 记录历史
        if affected:
            reader.add_proofreading_history(
                sentence_id=None, action='replace',
                original=find_text, replaced=replace_text,
                detail=json.dumps({'count': len(affected), 'use_regex': use_regex},
                                  ensure_ascii=False),
            )
            # 写入校对记忆
            if record_memory:
                username = session.get('username', 'user')
                mem = ProofreadingMemory.get_memory(username)
                try:
                    mem.add(find_text, replace_text, context='', source_book=source_book)
                except ValueError:
                    pass
        return jsonify({'success': True, 'affected': affected, 'count': len(affected)})
    finally:
        reader.close()


# ===== 统计信息 =====

@mtxt_bp.route('/api/mtxt/proof/stats/<path:filename>/<int:chapter_id>', methods=['GET'])
@require_login
def proof_stats(filename: str, chapter_id: int):
    """章节校对统计：总字数、已校对句数、未校对句数、段落数。"""
    reader, err = _open_user_mtxt(filename)
    if reader is None:
        return jsonify({'success': False, 'error': err}), 404
    try:
        # 总句数、已校对句数
        row = reader.conn.execute(
            'SELECT COUNT(*), COALESCE(SUM(proofread), 0), COALESCE(SUM(LENGTH(text)), 0) '
            'FROM sentences WHERE chapter_id=?',
            (chapter_id,),
        ).fetchone()
        total_sentences = row[0] or 0
        proofread_sentences = row[1] or 0
        total_chars = row[2] or 0
        # 段落数
        para_row = reader.conn.execute(
            'SELECT COUNT(*) FROM paragraphs WHERE chapter_id=?', (chapter_id,)
        ).fetchone()
        paragraph_count = para_row[0] if para_row else 0
        # 校对历史数
        history_count = reader.count_proofreading_history()
        return jsonify({
            'success': True,
            'total_sentences': total_sentences,
            'proofread_sentences': proofread_sentences,
            'unproofread_sentences': total_sentences - proofread_sentences,
            'total_chars': total_chars,
            'paragraph_count': paragraph_count,
            'history_count': history_count,
        })
    finally:
        reader.close()
