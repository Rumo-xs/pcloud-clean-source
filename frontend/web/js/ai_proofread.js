/**
 * AI 校对前端逻辑
 *
 * 职责：
 * 1. 调用 /api/mtxt/ai/proofread 对当前章节进行 AI 校对
 * 2. 弹出并排对比弹窗，逐段审核（接受/忽略）
 * 3. 接受时把 errors 列表中的 original→corrected 替换应用到段落内每个句子，逐句保存
 * 4. 左栏下半区显示当前段落的 AI 校对详情，支持逐项接受/忽略
 *
 * 依赖：mtxt_reader.js 的 _state、_csrfHeaders、_toast、_renderContent、_loadProofHistory、_refreshCurrentStats
 * 单一职责：只处理 AI 校对流程，不直接修改 mtxt 数据结构
 */
(function () {
    'use strict';
    // ===== 内部状态 =====
    // 左栏详情区状态：按段落缓存错误项的处理状态
    // {paragraph_id: {errors: [{original, corrected, reason}], status: {original+corrected: 'pending|applied|ignored'}}}
    var _aiState = {
        pending: [], // 待处理段落列表
        processed: new Set(), // 已处理的 paragraph_id 集合
        detailCache: {}, // paragraph_id -> {errors, status, type}
        activeParagraphId: null,
        chapterId: null, // 当前已校对的章节 ID
        itemStatus: {}, // 持久化的处理状态（从后端加载）
        progressTimer: null, // 进度轮询定时器
        progressChapterId: null // 当前正在校对的章节 ID（用于轮询查询）
    };
    // ===== 工具：复用 mtxt_reader 暴露的全局函数 =====
    function _csrf() {
        return (typeof window._csrfHeaders === 'function') ? window._csrfHeaders() : {};
    }
    function _toast(msg, type) {
        // 优先用 mtxt_reader 暴露的 _toast（带 auroraToast 回退）
        if (typeof window._toast === 'function') {
            window._toast(msg, type);
            return;
        }
        if (typeof window.auroraToast === 'function') {
            window.auroraToast(msg, type || 'info', 2000);
            return;
        }
        _fallbackToast(msg, type);
    }
    function _fallbackToast(msg, type) {
        var el = document.createElement('div');
        el.textContent = msg;
        var bg = '#1f2937';
        if (type === 'success')
            bg = '#22c55e';
        if (type === 'error')
            bg = '#ef4444';
        el.style.cssText = 'position:fixed;top:20px;right:20px;padding:10px 16px;border-radius:8px;background:' + bg + ';color:#fff;font-size:13px;z-index:3000;transition:opacity .3s';
        document.body.appendChild(el);
        setTimeout(function () { el.style.opacity = '0'; }, 1800);
        setTimeout(function () { el.remove(); }, 2200);
    }
    function _esc(s) {
        if (s == null)
            return '';
        return String(s).replace(/[&<>"']/g, function (c) {
            return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c];
        });
    }
    // ===== 触发 AI 校对 =====
    window.startAiProofread = function (chapterId) {
        var st = window._state || {};
        var filename = st.filename || '';
        if (!filename) {
            _toast('未加载文件', 'error');
            return;
        }
        var chId = chapterId;
        if (!chId) {
            chId = st.activeChapterId || (st.chapters[0] && st.chapters[0].id);
        }
        if (!chId) {
            _toast('未指定章节', 'error');
            return;
        }
        // 优先尝试加载已保存的校对结果；若存在则直接展示，避免重复调用 AI
        _tryLoadSavedOrProofread(filename, chId);
    };
    // 检查是否有已保存的校对结果：有则直接展示弹窗，无则发起全新 AI 校对
    function _tryLoadSavedOrProofread(filename, chapterId) {
        var url = '/api/mtxt/ai/load?filename=' + encodeURIComponent(filename) +
            '&chapter_id=' + chapterId;
        fetch(url).then(function (r) { return r.json(); }).then(function (res) {
            if (res.success && res.data && res.data.segments) {
                var segs = res.data.segments || [];
                var hasErrors = segs.some(function (s) {
                    return s.has_error && s.errors && s.errors.length > 0;
                });
                if (hasErrors) {
                    // 已有保存的校对结果，直接展示
                    _restoreReviewFromSaved(segs, res.data.summary || {}, chapterId, res.data.item_status || {});
                    return;
                }
            }
            // 无保存结果，发起全新校对
            _doProofread(filename, chapterId);
        }).catch(function () {
            _doProofread(filename, chapterId);
        });
    }
    // 从已保存的结果恢复弹窗和左栏详情
    function _restoreReviewFromSaved(segments, summary, chapterId, itemStatus) {
        _aiState.pending = segments.filter(function (s) {
            return s.has_error && s.errors && s.errors.length > 0;
        });
        _aiState.processed = new Set();
        _aiState.chapterId = chapterId;
        _aiState.itemStatus = itemStatus || {};
        _buildDetailCache(_aiState.pending, _aiState.itemStatus);
        _toast('已加载上次的 AI 校对结果', 'info');
        _showReviewDialog(_aiState.pending, summary);
        // 立即渲染左栏
        if (window._state && window._state.activeSentenceId) {
            _renderAiDetailForSentence(window._state.activeSentenceId);
        }
        else if (_aiState.pending.length > 0) {
            _renderAiDetailPane(_aiState.pending[0].paragraph_id);
        }
    }
    // 重新打开已保存的 AI 校对对比弹窗（工具栏"AI校对结果"按钮调用）
    // 加载当前章节的已保存数据，展示含状态标记的对比卡片，支持撤销/编辑
    window.reopenAiReviewDialog = function () {
        var st = window._state || {};
        var filename = st.filename || '';
        if (!filename) {
            _toast('未加载文件', 'error');
            return;
        }
        var chId = st.activeChapterId || (st.chapters && st.chapters[0] && st.chapters[0].id);
        if (!chId) {
            _toast('未指定章节', 'error');
            return;
        }
        var url = '/api/mtxt/ai/load?filename=' + encodeURIComponent(filename) +
            '&chapter_id=' + chId;
        _toast('正在加载已保存的校对结果...', 'info');
        fetch(url).then(function (r) { return r.json(); }).then(function (res) {
            if (!res.success || !res.data || !res.data.segments) {
                _toast('当前章节暂无已保存的 AI 校对结果，请先执行 AI 校对', 'error');
                return;
            }
            var segs = res.data.segments || [];
            var hasErrors = segs.some(function (s) {
                return s.has_error && s.errors && s.errors.length > 0;
            });
            if (!hasErrors) {
                _toast('当前章节暂无 AI 校对建议', 'error');
                return;
            }
            _restoreReviewFromSaved(segs, res.data.summary || {}, chId, res.data.item_status || {});
        }).catch(function (err) {
            _toast('加载失败: ' + err.message, 'error');
        });
    };
    // 发起全新 AI 校对（确认后调用）
    function _doProofread(filename, chId) {
        // 确认弹窗
        if (!confirm('将对当前章节进行 AI 校对，可能需要 30-60 秒，是否继续？'))
            return;
        _toast('AI 校对中，请稍候...', 'info');
        var btn = document.getElementById('ai-proof-btn');
        if (btn) {
            btn.disabled = true;
            btn.innerHTML = '<img src="/icons/ic_clock.svg" alt=""> 校对中...';
        }
        // 显示进度条并启动轮询
        _aiState.progressChapterId = chId;
        _showProgress(true, '准备中...');
        _startProgressPolling(filename, chId);
        fetch('/api/mtxt/ai/proofread', {
            method: 'POST',
            headers: Object.assign({ 'Content-Type': 'application/json' }, _csrf()),
            body: JSON.stringify({ filename: filename, chapter_id: chId })
        }).then(function (r) { return r.json(); }).then(function (res) {
            if (!res.success) {
                _toast(res.error || 'AI 校对失败', 'error');
                return;
            }
            var summary = res.data.summary || {};
            _toast('AI 校对完成：' + summary.total + ' 段，' + summary.error_count + ' 处错误', 'success');
            _aiState.pending = (res.data.segments || []).filter(function (s) {
                return s.has_error && s.errors && s.errors.length > 0;
            });
            _aiState.processed = new Set();
            _aiState.chapterId = chId;
            // 填充左栏详情区缓存（新校对，状态全为 pending）
            _buildDetailCache(_aiState.pending);
            _showReviewDialog(_aiState.pending, res.data.summary);
            // 立即渲染左栏：优先用当前激活句子，否则显示第一条有错误段落
            if (window._state && window._state.activeSentenceId) {
                _renderAiDetailForSentence(window._state.activeSentenceId);
            }
            else if (_aiState.pending.length > 0) {
                _renderAiDetailPane(_aiState.pending[0].paragraph_id);
            }
        }).catch(function (err) {
            _toast('网络错误: ' + err.message, 'error');
        }).finally(function () {
            // 停止进度轮询并隐藏进度条
            _stopProgressPolling();
            _showProgress(false);
            if (btn) {
                btn.disabled = false;
                btn.innerHTML = '<img src="/icons/ic_edit2.svg" alt=""> AI校对';
            }
        });
    }
    ;
    // ===== AI 校对批次进度轮询 =====
    // 后端在 proofread_chapter 中按批次更新进度，前端每秒轮询一次更新底部进度条
    function _startProgressPolling(filename, chapterId) {
        _stopProgressPolling();
        _aiState.progressChapterId = chapterId;
        // 立即查询一次，再设定定时器
        _pollProgressOnce(filename, chapterId);
        _aiState.progressTimer = setInterval(function () {
            _pollProgressOnce(filename, chapterId);
        }, 1000);
    }
    function _stopProgressPolling() {
        if (_aiState.progressTimer) {
            clearInterval(_aiState.progressTimer);
            _aiState.progressTimer = null;
        }
        _aiState.progressChapterId = null;
    }
    function _pollProgressOnce(filename, chapterId) {
        if (!filename || !chapterId)
            return;
        var url = '/api/mtxt/ai/progress?filename=' + encodeURIComponent(filename) +
            '&chapter_id=' + chapterId;
        fetch(url).then(function (r) { return r.json(); }).then(function (res) {
            if (!res.success || !res.data)
                return;
            var p = res.data;
            // 无进度记录（尚未开始或已清除）时不更新
            if (!p || !p.status)
                return;
            _updateProgressUI(p);
        }).catch(function () { });
    }
    // 根据 {total, current, status} 更新底部进度条
    function _updateProgressUI(progress) {
        var total = progress.total || 0;
        var current = progress.current || 0;
        var status = progress.status || '';
        var fillEl = document.getElementById('ai-progress-fill');
        var textEl = document.getElementById('ai-progress-text');
        if (!fillEl || !textEl)
            return;
        var percent = total > 0 ? Math.round((current / total) * 100) : 0;
        fillEl.style.width = percent + '%';
        var text = '';
        if (status === 'running') {
            text = '校对中 · 第 ' + current + '/' + total + ' 批 (' + percent + '%)';
        }
        else if (status === 'done') {
            text = '校对完成 · 共 ' + total + ' 批';
            fillEl.style.width = '100%';
        }
        else if (status === 'error') {
            text = '<span class="err">校对失败</span>';
        }
        textEl.innerHTML = text;
    }
    // 显示/隐藏进度条容器
    function _showProgress(show, initialText) {
        var el = document.getElementById('ai-proof-progress');
        if (!el)
            return;
        el.style.display = show ? 'block' : 'none';
        if (show && initialText) {
            var textEl = document.getElementById('ai-progress-text');
            if (textEl)
                textEl.textContent = initialText;
            var fillEl = document.getElementById('ai-progress-fill');
            if (fillEl)
                fillEl.style.width = '0%';
        }
    }
    // 构建左栏详情区缓存：按 paragraph_id 索引错误项及处理状态
    // savedStatus: 可选，从后端加载的持久化状态 {paragraph_id: {original||corrected: 'pending|applied|ignored'}}
    function _buildDetailCache(segments, savedStatus) {
        _aiState.detailCache = {};
        savedStatus = savedStatus || {};
        (segments || []).forEach(function (seg) {
            if (!seg.paragraph_id || !seg.errors)
                return;
            var pid = seg.paragraph_id;
            var status = {};
            var pidStatus = savedStatus[pid] || savedStatus[String(pid)] || {};
            seg.errors.forEach(function (e) {
                var key = _errKey(e.original, e.corrected);
                // 优先用持久化的状态，否则默认 pending
                status[key] = pidStatus[key] || 'pending';
            });
            _aiState.detailCache[pid] = {
                errors: seg.errors.slice(),
                status: status,
                type: seg.type
            };
        });
    }
    // 从后端加载已保存的 AI 校对结果（页面加载时调用）
    window._loadSavedAiResult = function (chapterId) {
        var st = window._state;
        if (!st || !st.filename)
            return;
        var url = '/api/mtxt/ai/load?filename=' + encodeURIComponent(st.filename);
        if (chapterId)
            url += '&chapter_id=' + chapterId;
        fetch(url).then(function (r) { return r.json(); }).then(function (res) {
            if (!res.success || !res.data || !res.data.segments)
                return;
            var data = res.data;
            _aiState.pending = (data.segments || []).filter(function (s) {
                return s.has_error && s.errors && s.errors.length > 0;
            });
            _aiState.processed = new Set();
            _aiState.chapterId = chapterId || null;
            _aiState.itemStatus = data.item_status || {};
            _buildDetailCache(_aiState.pending, _aiState.itemStatus);
            // 若有错误段落，立即渲染第一条
            if (_aiState.pending.length > 0) {
                var firstPid = _aiState.pending[0].paragraph_id;
                _renderAiDetailPane(firstPid);
            }
        }).catch(function () { });
    };
    function _errKey(original, corrected) {
        return (original || '') + '||' + (corrected || '');
    }
    // 注册句子激活回调：mtxt_reader 在 _setActiveSentence / 历史定位后会调用
    window._onSentenceActivated = function (sentenceId) {
        if (!sentenceId)
            return;
        // 仅在所属段落变化时重新渲染，避免音频播放时频繁刷新
        var st = window._state;
        if (!st)
            return;
        var sents = st.allSentences.length > 0 ? st.allSentences : st.sentences;
        var target = null;
        for (var i = 0; i < sents.length; i++) {
            if (sents[i].id === sentenceId) {
                target = sents[i];
                break;
            }
        }
        var pid = target ? target.paragraph_id : null;
        if (pid === _aiState.activeParagraphId)
            return;
        _renderAiDetailForSentence(sentenceId);
    };
    // 根据句子 ID 找到所属段落，渲染该段落的 AI 校对详情
    function _renderAiDetailForSentence(sentenceId) {
        if (!sentenceId)
            return;
        var st = window._state;
        if (!st)
            return;
        var sents = st.allSentences.length > 0 ? st.allSentences : st.sentences;
        var target = null;
        for (var i = 0; i < sents.length; i++) {
            if (sents[i].id === sentenceId) {
                target = sents[i];
                break;
            }
        }
        if (!target || !target.paragraph_id) {
            _renderAiDetailEmpty('当前句子无段落信息');
            return;
        }
        _renderAiDetailPane(target.paragraph_id);
    }
    // 渲染左栏 AI 详情区
    function _renderAiDetailPane(paragraphId) {
        _aiState.activeParagraphId = paragraphId;
        var list = document.getElementById('proof-quick-list');
        var countEl = document.getElementById('ai-detail-count');
        if (!list)
            return;
        var cache = _aiState.detailCache[paragraphId];
        if (!cache) {
            _renderAiDetailEmpty('该段落暂无 AI 校对建议');
            if (countEl)
                countEl.textContent = '0';
            return;
        }
        var errors = cache.errors || [];
        var status = cache.status || {};
        var pendingCount = errors.filter(function (e) {
            return status[_errKey(e.original, e.corrected)] === 'pending';
        }).length;
        if (countEl)
            countEl.textContent = pendingCount + '/' + errors.length;
        if (errors.length === 0) {
            _renderAiDetailEmpty('该段落无 AI 校对建议');
            return;
        }
        var typeLabel = cache.type === 'dialogue' ? '对话' : '旁白';
        var html = '<div class="mtxt-ai-detail-head">';
        html += '<span>段落 #' + paragraphId + ' · ' + typeLabel + '</span>';
        html += '<span class="ai-err-num">' + pendingCount + ' 项待处理</span>';
        html += '</div>';
        errors.forEach(function (e, idx) {
            var key = _errKey(e.original, e.corrected);
            var st = status[key] || 'pending';
            var cls = 'mtxt-ai-detail-item';
            if (st === 'applied')
                cls += ' applied';
            else if (st === 'ignored')
                cls += ' ignored';
            html += '<div class="' + cls + '" data-idx="' + idx + '">';
            html += '<div class="mtxt-ai-diff-line">';
            html += '<span class="ai-old">' + _esc(e.original) + '</span>';
            html += '<span class="ai-arrow">→</span>';
            html += '<span class="ai-new">' + _esc(e.corrected) + '</span>';
            html += '</div>';
            if (e.reason) {
                html += '<div class="mtxt-ai-reason">' + _esc(e.reason) + '</div>';
            }
            html += '<div class="mtxt-ai-item-actions">';
            if (st === 'pending') {
                html += '<button class="mtxt-ai-btn accept" onclick="window._aiDetailAccept(' + paragraphId + ',' + idx + ')">接受</button>';
                html += '<button class="mtxt-ai-btn ignore" onclick="window._aiDetailIgnore(' + paragraphId + ',' + idx + ')">忽略</button>';
            }
            else if (st === 'applied') {
                html += '<span style="font-size:11px;color:#22c55e">已采用</span>';
            }
            else if (st === 'ignored') {
                html += '<span style="font-size:11px;color:var(--text3)">已忽略</span>';
            }
            html += '</div>';
            html += '</div>';
        });
        list.innerHTML = html;
    }
    function _renderAiDetailEmpty(msg) {
        var list = document.getElementById('proof-quick-list');
        if (!list)
            return;
        list.innerHTML = '<div class="mtxt-proof-quick-empty">'
            + '<img src="/icons/ic_edit2.svg" alt="" style="width:28px;height:28px;opacity:.3;margin-bottom:6px">'
            + '<div>' + _esc(msg || '点击句子查看该段落的 AI 校对建议') + '</div>'
            + '</div>';
    }
    // 详情区：接受单条 AI 纠错
    // 串行锁：防止用户快速点击多条"接受"导致并发修改同一 mtxt 文件
    var _aiAcceptLock = false;
    window._aiDetailAccept = function (paragraphId, errIdx) {
        if (_aiAcceptLock) {
            _toast('上一次操作尚未完成，请稍候', 'info');
            return;
        }
        var cache = _aiState.detailCache[paragraphId];
        if (!cache) {
            _toast('段落缓存不存在', 'error');
            return;
        }
        var err = cache.errors[errIdx];
        if (!err) {
            _toast('错误项不存在', 'error');
            return;
        }
        var key = _errKey(err.original, err.corrected);
        if (cache.status[key] !== 'pending')
            return;
        var st = window._state;
        if (!st) {
            _toast('阅读器状态未加载', 'error');
            return;
        }
        var filename = st.filename;
        // 找到段落内第一个包含 original 的句子
        var sents = st.allSentences.length > 0 ? st.allSentences : st.sentences;
        var target = null;
        for (var i = 0; i < sents.length; i++) {
            if (sents[i].paragraph_id === paragraphId && sents[i].text && sents[i].text.indexOf(err.original) >= 0) {
                target = sents[i];
                break;
            }
        }
        if (!target) {
            _toast('未找到包含「' + err.original.substring(0, 20) + '」的句子', 'error');
            return;
        }
        _aiAcceptLock = true;
        fetch('/api/mtxt/ai/apply', {
            method: 'POST',
            headers: Object.assign({ 'Content-Type': 'application/json' }, _csrf()),
            body: JSON.stringify({
                filename: filename,
                sentence_id: target.id,
                original: err.original,
                corrected: err.corrected,
                reason: err.reason || ''
            })
        }).then(function (r) { return r.json(); }).then(function (res) {
            if (!res.success) {
                _toast(res.error || '采用失败', 'error');
                return;
            }
            cache.status[key] = 'applied';
            // 持久化处理状态到后端
            _persistItemStatus(paragraphId, err.original, err.corrected, 'applied');
            // 更新本地句子文本
            if (res.data && res.data.changed !== false) {
                target.text = target.text.replace(err.original, err.corrected, 1);
                if (!target.original_text)
                    target.original_text = target.text;
                target.proofread = 1;
            }
            _toast('已采用 AI 修改', 'success');
            _renderAiDetailPane(paragraphId);
            if (typeof window._renderContent === 'function')
                window._renderContent();
            if (typeof window._loadProofHistory === 'function')
                window._loadProofHistory();
            if (typeof window._refreshCurrentStats === 'function')
                window._refreshCurrentStats();
        }).catch(function (err2) {
            _toast('网络错误: ' + err2.message, 'error');
        }).finally(function () {
            _aiAcceptLock = false;
        });
    };
    // 详情区：忽略单条 AI 纠错
    window._aiDetailIgnore = function (paragraphId, errIdx) {
        var cache = _aiState.detailCache[paragraphId];
        if (!cache)
            return;
        var err = cache.errors[errIdx];
        if (!err)
            return;
        var key = _errKey(err.original, err.corrected);
        cache.status[key] = 'ignored';
        // 持久化处理状态到后端
        _persistItemStatus(paragraphId, err.original, err.corrected, 'ignored');
        _renderAiDetailPane(paragraphId);
    };
    // 持久化单条纠错项状态到后端
    function _persistItemStatus(paragraphId, original, corrected, status) {
        var st = window._state;
        if (!st || !st.filename || !_aiState.chapterId)
            return;
        fetch('/api/mtxt/ai/update_status', {
            method: 'POST',
            headers: Object.assign({ 'Content-Type': 'application/json' }, _csrf()),
            body: JSON.stringify({
                filename: st.filename,
                chapter_id: _aiState.chapterId,
                paragraph_id: paragraphId,
                original: original,
                corrected: corrected,
                status: status
            })
        }).catch(function () { });
    }
    // ===== 弹窗：显示 AI 校对结果 =====
    function _showReviewDialog(segments, summary) {
        var modal = document.getElementById('ai-review-modal');
        if (!modal) {
            _buildReviewModal();
            modal = document.getElementById('ai-review-modal');
        }
        // 统计信息
        var statEl = document.getElementById('ai-review-summary');
        if (statEl && summary) {
            statEl.textContent = '共 ' + (summary.total || 0) + ' 段 · 旁白 ' +
                (summary.narration_count || 0) + ' · 对话 ' + (summary.dialogue_count || 0) +
                ' · 待修改 ' + (summary.error_count || 0);
        }
        _renderSegments(segments);
        modal.classList.add('show');
    }
    // 动态构建弹窗 DOM（仅构建一次）
    function _buildReviewModal() {
        var html = '<div class="ai-review-modal" id="ai-review-modal" onclick="_aiReviewClose(event)">' +
            '<div class="ai-review-box" onclick="event.stopPropagation()">' +
            '<div class="ai-review-head">' +
            '<h3><img src="/icons/ic_edit2.svg" alt=""> AI 校对结果</h3>' +
            '<div class="ai-review-summary" id="ai-review-summary"></div>' +
            '<button class="ai-review-close" onclick="_aiReviewClose()"><img src="/icons/ic_close.svg" alt=""></button>' +
            '</div>' +
            '<div class="ai-review-toolbar">' +
            '<button class="ai-btn ai-btn-primary" onclick="window._aiReviewAcceptAll()">' +
            '<img src="/icons/ic_check2.svg" alt=""> 全部接受</button>' +
            '<span class="ai-review-tip" id="ai-review-tip">逐段审核后接受修改，忽略的段落保持原样</span>' +
            '</div>' +
            '<div class="ai-review-body" id="ai-review-body"></div>' +
            '</div>' +
            '</div>';
        var div = document.createElement('div');
        div.innerHTML = html;
        document.body.appendChild(div.firstElementChild);
        // 注入样式（仅一次）
        if (!document.getElementById('ai-review-style')) {
            var style = document.createElement('style');
            style.id = 'ai-review-style';
            style.textContent = _reviewStyle();
            document.head.appendChild(style);
        }
    }
    function _reviewStyle() {
        return [
            '.ai-review-modal{position:fixed;inset:0;background:rgba(0,0,0,.5);z-index:2400;display:none;align-items:center;justify-content:center}',
            '.ai-review-modal.show{display:flex}',
            '.ai-review-box{background:var(--bg);border:1px solid var(--border);border-radius:12px;width:92%;max-width:960px;display:flex;flex-direction:column;max-height:88vh}',
            '.ai-review-head{padding:14px 16px;border-bottom:1px solid var(--border);display:flex;justify-content:space-between;align-items:center;gap:10px;background:var(--bg2);border-radius:12px 12px 0 0}',
            '.ai-review-head h3{margin:0;font-size:15px;color:var(--text);display:flex;align-items:center;gap:8px}',
            '.ai-review-head h3 img{width:18px;height:18px}',
            '.ai-review-summary{font-size:12px;color:var(--text3);flex:1;text-align:center}',
            '.ai-review-close{border:none;background:none;cursor:pointer;padding:4px;border-radius:4px}',
            '.ai-review-close:hover{background:var(--bg3)}',
            '.ai-review-close img{width:16px;height:16px}',
            '.ai-review-toolbar{padding:10px 16px;border-bottom:1px solid var(--border);display:flex;gap:10px;align-items:center;background:var(--bg2)}',
            '.ai-review-tip{font-size:12px;color:var(--text3)}',
            '.ai-review-body{flex:1;overflow-y:auto;padding:12px 16px;display:flex;flex-direction:column;gap:10px}',
            '.ai-review-card{background:var(--bg2);border:1px solid var(--border);border-radius:8px;padding:12px;transition:opacity .2s}',
            '.ai-review-card.processed{opacity:.5}',
            '.ai-review-card-head{display:flex;align-items:center;gap:8px;margin-bottom:8px;font-size:12px}',
            '.ai-type-tag{padding:2px 8px;border-radius:4px;color:#fff;font-weight:500}',
            '.ai-type-narration{background:#4f8cff}',
            '.ai-type-dialogue{background:#ff6b6b}',
            '.ai-pid{color:var(--text3);font-family:Consolas,monospace}',
            '.ai-err-count{margin-left:auto;color:#ef4444;font-weight:600}',
            '.ai-diff{display:grid;grid-template-columns:1fr 1fr;gap:8px;margin-bottom:8px}',
            '.ai-diff-col{padding:8px 10px;border-radius:6px;font-size:13px;line-height:1.6}',
            '.ai-diff-orig{background:rgba(239,68,68,.06);border-left:2px solid #ef4444}',
            '.ai-diff-new{background:rgba(34,197,94,.06);border-left:2px solid #22c55e}',
            '.ai-diff-label{font-size:11px;color:var(--text3);margin-bottom:4px;font-weight:500}',
            '.ai-errors{padding:8px 10px;background:var(--bg);border-radius:6px;margin-bottom:8px;font-size:12px}',
            '.ai-error-item{display:flex;align-items:flex-start;gap:6px;margin-bottom:4px;flex-wrap:wrap}',
            '.ai-error-item:last-child{margin-bottom:0}',
            '.ai-err-old{color:#ef4444;text-decoration:line-through}',
            '.ai-err-arrow{color:var(--text3)}',
            '.ai-err-new{color:#22c55e;font-weight:600}',
            '.ai-err-reason{color:var(--text3);font-size:11px;width:100%;padding-left:8px}',
            '.ai-card-actions{display:flex;gap:6px;justify-content:flex-end}',
            '.ai-btn{padding:5px 12px;border:1px solid var(--border);border-radius:6px;background:var(--bg);color:var(--text);font-size:12px;cursor:pointer;display:inline-flex;align-items:center;gap:4px;font-family:inherit;transition:all .15s}',
            '.ai-btn:hover{background:var(--bg3);border-color:var(--accent)}',
            '.ai-btn img{width:12px;height:12px}',
            '.ai-btn-primary{background:var(--accent);color:#fff;border-color:var(--accent)}',
            '.ai-btn-primary:hover{background:var(--accent2)}',
            '.ai-btn-danger{color:#ef4444;border-color:#ef4444}',
            '.ai-btn-danger:hover{background:rgba(239,68,68,.1)}',
            '.ai-btn-warn{color:#f39c12;border-color:#f39c12}',
            '.ai-btn-warn:hover{background:rgba(243,156,18,.1)}',
            // 状态徽章样式
            '.ai-status-tag{padding:2px 6px;border-radius:3px;font-size:11px;font-weight:500;margin-left:auto;margin-right:8px}',
            '.ai-status-applied{background:rgba(34,197,94,.15);color:#22c55e}',
            '.ai-status-partial{background:rgba(243,156,18,.15);color:#f39c12}',
            '.ai-status-ignored{background:rgba(107,122,148,.15);color:var(--text3)}',
            '.ai-status-pending{background:rgba(79,140,255,.15);color:#4f8cff}',
            // 段落卡片已采用状态（不透明，区别于 processed 的半透明）
            '.ai-review-card.applied{border-left:3px solid #22c55e}',
            // 错误项状态标签
            '.ai-err-status{padding:1px 5px;border-radius:3px;font-size:10px;margin-left:6px}',
            '.ai-err-status.st-applied{background:rgba(34,197,94,.15);color:#22c55e}',
            '.ai-err-status.st-ignored{background:rgba(107,122,148,.15);color:var(--text3)}',
            '.ai-err-status.st-pending{background:rgba(79,140,255,.15);color:#4f8cff}',
            // 编辑表单
            '.ai-edit-form{margin-top:8px;padding:8px;background:var(--bg);border-radius:6px;border:1px solid var(--accent)}',
            '.ai-edit-form textarea{width:100%;min-height:80px;padding:6px 8px;border:1px solid var(--border);border-radius:4px;background:var(--bg2);color:var(--text);font-size:13px;font-family:inherit;resize:vertical}',
            '.ai-edit-actions{display:flex;gap:6px;justify-content:flex-end;margin-top:6px}',
            '.ai-review-empty{text-align:center;padding:40px 20px;color:var(--text3);font-size:13px}',
            '@media(max-width:768px){.ai-diff{grid-template-columns:1fr}.ai-review-box{width:96%}}'
        ].join('\n');
    }
    // ===== 渲染段落卡片列表 =====
    // 卡片显示状态：根据 itemStatus 中各纠错项的状态显示"全部已采用/部分已采用/已忽略/待处理"
    // 已采用的段落提供"撤销"按钮（恢复原文）；任意段落提供"编辑"按钮（手动修改校对后文本）
    function _renderSegments(segments) {
        var body = document.getElementById('ai-review-body');
        if (!segments || segments.length === 0) {
            body.innerHTML = '<div class="ai-review-empty"><img src="/icons/ic_check2.svg" alt="" style="width:36px;height:36px;opacity:.3;margin-bottom:8px"><div>AI 未发现需要修改的内容</div></div>';
            _updateTip(0, 0);
            return;
        }
        var html = '';
        segments.forEach(function (seg) {
            var processed = _aiState.processed.has(seg.paragraph_id);
            var typeLabel = seg.type === 'dialogue' ? '对话' : '旁白';
            var typeCls = seg.type === 'dialogue' ? 'ai-type-dialogue' : 'ai-type-narration';
            var errCount = (seg.errors || []).length;
            // 统计段落内各纠错项的处理状态
            var pidStatus = _aiState.itemStatus[seg.paragraph_id] || _aiState.itemStatus[String(seg.paragraph_id)] || {};
            var appliedCount = 0;
            var ignoredCount = 0;
            var pendingCount = 0;
            (seg.errors || []).forEach(function (e) {
                var key = _errKey(e.original, e.corrected);
                var st = pidStatus[key] || 'pending';
                if (st === 'applied')
                    appliedCount++;
                else if (st === 'ignored')
                    ignoredCount++;
                else
                    pendingCount++;
            });
            // 状态徽章
            var statusBadge = '';
            if (appliedCount > 0 && pendingCount === 0 && ignoredCount === 0) {
                statusBadge = '<span class="ai-status-tag ai-status-applied">● 已采用</span>';
            }
            else if (appliedCount > 0) {
                statusBadge = '<span class="ai-status-tag ai-status-partial">◐ 部分采用</span>';
            }
            else if (ignoredCount > 0 && pendingCount === 0) {
                statusBadge = '<span class="ai-status-tag ai-status-ignored">○ 已忽略</span>';
            }
            else {
                statusBadge = '<span class="ai-status-tag ai-status-pending">○ 待处理</span>';
            }
            var cardCls = 'ai-review-card';
            if (appliedCount > 0 && pendingCount === 0)
                cardCls += ' applied';
            else if (processed || (pendingCount === 0 && ignoredCount > 0))
                cardCls += ' processed';
            html += '<div class="' + cardCls + '" data-pid="' + seg.paragraph_id + '">';
            html += '  <div class="ai-review-card-head">';
            html += '    <span class="ai-type-tag ' + typeCls + '">' + typeLabel + '</span>';
            html += '    <span class="ai-pid">段落 #' + seg.paragraph_id + '</span>';
            html += '    ' + statusBadge;
            html += '    <span class="ai-err-count">' + errCount + ' 处修改</span>';
            html += '  </div>';
            html += '  <div class="ai-diff">';
            html += '    <div class="ai-diff-col ai-diff-orig"><div class="ai-diff-label">原文</div>' + _esc(seg.original) + '</div>';
            html += '    <div class="ai-diff-col ai-diff-new"><div class="ai-diff-label">校对后</div>' + _esc(seg.corrected) + '</div>';
            html += '  </div>';
            if (seg.errors && seg.errors.length > 0) {
                html += '  <div class="ai-errors">';
                seg.errors.forEach(function (e, errIdx) {
                    var key = _errKey(e.original, e.corrected);
                    var eSt = pidStatus[key] || 'pending';
                    var eStCls = 'ai-err-status ';
                    var eStLabel = '';
                    if (eSt === 'applied') {
                        eStCls += 'st-applied';
                        eStLabel = '已采用';
                    }
                    else if (eSt === 'ignored') {
                        eStCls += 'st-ignored';
                        eStLabel = '已忽略';
                    }
                    else {
                        eStCls += 'st-pending';
                        eStLabel = '待处理';
                    }
                    html += '    <div class="ai-error-item">';
                    html += '      <span class="ai-err-old">' + _esc(e.original) + '</span>';
                    html += '      <span class="ai-err-arrow">→</span>';
                    html += '      <span class="ai-err-new">' + _esc(e.corrected) + '</span>';
                    html += '      <span class="' + eStCls + '">' + eStLabel + '</span>';
                    if (e.reason)
                        html += '      <div class="ai-err-reason">' + _esc(e.reason) + '</div>';
                    html += '    </div>';
                });
                html += '  </div>';
            }
            html += '  <div class="ai-card-actions">';
            // 待处理段落：显示接受/忽略
            if (pendingCount > 0) {
                html += '    <button class="ai-btn ai-btn-primary" onclick="window._aiReviewAccept(' + seg.paragraph_id + ')"><img src="/icons/ic_check2.svg" alt=""> 接受修改</button>';
                html += '    <button class="ai-btn ai-btn-danger" onclick="window._aiReviewDismiss(' + seg.paragraph_id + ')">忽略</button>';
            }
            // 已采用的段落：显示撤销按钮（恢复原文）
            if (appliedCount > 0) {
                html += '    <button class="ai-btn ai-btn-warn" onclick="window._aiReviewUndo(' + seg.paragraph_id + ')"><img src="/icons/ic_chevron_left.svg" alt=""> 撤销采用</button>';
            }
            // 任意段落：显示编辑按钮（手动修改校对后文本）
            html += '    <button class="ai-btn" onclick="window._aiReviewEdit(' + seg.paragraph_id + ')"><img src="/icons/ic_edit.svg" alt=""> 编辑</button>';
            html += '  </div>';
            html += '</div>';
        });
        body.innerHTML = html;
        _updateTip(segments.length - _aiState.processed.size, segments.length);
    }
    function _updateTip(remaining, total) {
        var tip = document.getElementById('ai-review-tip');
        if (tip) {
            tip.textContent = '剩余 ' + remaining + ' / ' + total + ' 段待处理';
        }
    }
    // ===== 关闭弹窗 =====
    window._aiReviewClose = function (e) {
        if (e && e.target !== e.currentTarget)
            return;
        var modal = document.getElementById('ai-review-modal');
        if (modal)
            modal.classList.remove('show');
    };
    // ===== 接受单段修改 =====
    // 串行应用到句子，并把每条纠错项状态持久化为 applied
    window._aiReviewAccept = function (paragraphId) {
        if (_aiAcceptLock) {
            _toast('上一次操作尚未完成，请稍候', 'info');
            return;
        }
        var seg = _aiState.pending.find(function (s) { return s.paragraph_id === paragraphId; });
        if (!seg) {
            _toast('未找到段落', 'error');
            return;
        }
        _aiAcceptLock = true;
        _applyErrorsToParagraph(paragraphId, seg.errors || []).then(function (count) {
            _aiState.processed.add(paragraphId);
            // 持久化每条纠错项状态为 applied
            (seg.errors || []).forEach(function (e) {
                _updateLocalItemStatus(paragraphId, e.original, e.corrected, 'applied');
                _persistItemStatus(paragraphId, e.original, e.corrected, 'applied');
            });
            _toast('已应用 ' + count + ' 个句子的修改', 'success');
            _renderSegments(_aiState.pending);
            _updateTip(_aiState.pending.length - _aiState.processed.size, _aiState.pending.length);
            if (typeof window._renderContent === 'function')
                window._renderContent();
            if (typeof window._loadProofHistory === 'function')
                window._loadProofHistory();
            if (typeof window._refreshCurrentStats === 'function')
                window._refreshCurrentStats();
        }).catch(function (err) {
            _toast('应用失败: ' + err.message, 'error');
        }).finally(function () {
            _aiAcceptLock = false;
        });
    };
    // ===== 忽略单段 =====
    // 持久化每条纠错项状态为 ignored
    window._aiReviewDismiss = function (paragraphId) {
        var seg = _aiState.pending.find(function (s) { return s.paragraph_id === paragraphId; });
        if (!seg) {
            _toast('未找到段落', 'error');
            return;
        }
        _aiState.processed.add(paragraphId);
        (seg.errors || []).forEach(function (e) {
            _updateLocalItemStatus(paragraphId, e.original, e.corrected, 'ignored');
            _persistItemStatus(paragraphId, e.original, e.corrected, 'ignored');
        });
        _renderSegments(_aiState.pending);
        _updateTip(_aiState.pending.length - _aiState.processed.size, _aiState.pending.length);
    };
    // 更新本地 itemStatus 和 detailCache 的状态
    function _updateLocalItemStatus(paragraphId, original, corrected, status) {
        var key = _errKey(original, corrected);
        var pidStr = String(paragraphId);
        if (!_aiState.itemStatus[pidStr])
            _aiState.itemStatus[pidStr] = {};
        _aiState.itemStatus[pidStr][key] = status;
        var cache = _aiState.detailCache[paragraphId];
        if (cache && cache.status)
            cache.status[key] = status;
    }
    // ===== 全部接受 =====
    // 串行应用，并把每条纠错项状态持久化为 applied
    window._aiReviewAcceptAll = function () {
        if (_aiAcceptLock) {
            _toast('上一次操作尚未完成，请稍候', 'info');
            return;
        }
        var unprocessed = _aiState.pending.filter(function (s) {
            return !_aiState.processed.has(s.paragraph_id);
        });
        if (unprocessed.length === 0) {
            _toast('没有待处理的段落', 'info');
            return;
        }
        if (!confirm('确认接受剩余 ' + unprocessed.length + ' 段的所有修改？'))
            return;
        _aiAcceptLock = true;
        // 串行处理，避免并发冲突
        var idx = 0;
        function next() {
            if (idx >= unprocessed.length) {
                _aiAcceptLock = false;
                _renderSegments(_aiState.pending);
                _toast('全部应用完成', 'success');
                if (typeof window._renderContent === 'function')
                    window._renderContent();
                if (typeof window._loadProofHistory === 'function')
                    window._loadProofHistory();
                if (typeof window._refreshCurrentStats === 'function')
                    window._refreshCurrentStats();
                return;
            }
            var seg = unprocessed[idx++];
            _applyErrorsToParagraph(seg.paragraph_id, seg.errors || []).then(function () {
                _aiState.processed.add(seg.paragraph_id);
                // 持久化每条纠错项状态为 applied
                (seg.errors || []).forEach(function (e) {
                    _updateLocalItemStatus(seg.paragraph_id, e.original, e.corrected, 'applied');
                    _persistItemStatus(seg.paragraph_id, e.original, e.corrected, 'applied');
                });
                _updateTip(_aiState.pending.length - _aiState.processed.size, _aiState.pending.length);
                next();
            }).catch(function (err) {
                console.error('[ai proofread] apply failed:', err);
                next(); // 失败也继续
            });
        }
        next();
    };
    // ===== 把 errors 替换应用到段落内所有句子，逐句保存 =====
    // 串行处理，避免并发修改同一 mtxt 文件导致 "File is not a zip file" 错误
    function _applyErrorsToParagraph(paragraphId, errors) {
        return new Promise(function (resolve, reject) {
            var st = window._state;
            if (!st) {
                reject(new Error('阅读器状态未加载'));
                return;
            }
            var allSents = st.allSentences || [];
            var sents = (allSents.length > 0 ? allSents : (st.sentences || []))
                .filter(function (s) { return s.paragraph_id === paragraphId; });
            if (sents.length === 0) {
                reject(new Error('段落 ' + paragraphId + ' 无句子'));
                return;
            }
            var filename = st.filename;
            var bookTitle = (st.meta && st.meta.title) || '';
            // 预计算每个句子替换后的文本
            var pending = sents.map(function (s) {
                var newText = s.text;
                (errors || []).forEach(function (e) {
                    if (e.original && newText.indexOf(e.original) >= 0) {
                        newText = newText.split(e.original).join(e.corrected);
                    }
                });
                return { sid: s.id, old_text: s.text, new_text: newText, changed: newText !== s.text };
            });
            var changedCount = 0;
            var idx = 0;
            function next() {
                if (idx >= pending.length) {
                    resolve(changedCount);
                    return;
                }
                var item = pending[idx++];
                if (!item.changed) {
                    next();
                    return;
                }
                fetch('/api/mtxt/proof/sentence/' + encodeURIComponent(filename) + '/' + item.sid, {
                    method: 'POST',
                    headers: Object.assign({ 'Content-Type': 'application/json' }, _csrf()),
                    body: JSON.stringify({
                        text: item.new_text,
                        record_memory: true,
                        source_book: bookTitle
                    })
                }).then(function (r) { return r.json(); }).then(function (d) {
                    if (!d.success)
                        throw new Error(d.error || '保存失败');
                    if (d.changed) {
                        changedCount++;
                        var target = null;
                        if (allSents.length > 0) {
                            target = allSents.find(function (x) { return x.id === item.sid; });
                        }
                        if (!target && st.sentences && st.sentences.length > 0) {
                            target = st.sentences.find(function (x) { return x.id === item.sid; });
                        }
                        if (target) {
                            if (!target.original_text)
                                target.original_text = item.old_text;
                            target.text = item.new_text;
                            target.proofread = 1;
                        }
                    }
                    next();
                }).catch(reject);
            }
            next();
        });
    }
    // ===== 撤销段落内所有 AI 校对采用 =====
    // 调用后端 /api/mtxt/ai/undo_paragraph 批量还原句子文本，
    // 并把该段落所有纠错项状态重置为 pending
    window._aiReviewUndo = function (paragraphId) {
        if (_aiAcceptLock) {
            _toast('上一次操作尚未完成，请稍候', 'info');
            return;
        }
        var st = window._state || {};
        var filename = st.filename || '';
        if (!filename) {
            _toast('未加载文件', 'error');
            return;
        }
        var seg = _aiState.pending.find(function (s) { return s.paragraph_id === paragraphId; });
        if (!seg) {
            _toast('未找到段落', 'error');
            return;
        }
        if (!confirm('确认撤销段落 #' + paragraphId + ' 内所有 AI 校对采用？句子文本将还原为原文。'))
            return;
        _aiAcceptLock = true;
        fetch('/api/mtxt/ai/undo_paragraph', {
            method: 'POST',
            headers: Object.assign({ 'Content-Type': 'application/json' }, _csrf()),
            body: JSON.stringify({ filename: filename, paragraph_id: paragraphId })
        }).then(function (r) { return r.json(); }).then(function (res) {
            if (!res.success) {
                _toast(res.error || '撤销失败', 'error');
                return;
            }
            var undone = (res.data && res.data.undo_count) || 0;
            // 同步本地句子文本
            var restored = (res.data && res.data.restored) || [];
            var allSents = st.allSentences && st.allSentences.length > 0 ? st.allSentences : (st.sentences || []);
            restored.forEach(function (item) {
                for (var i = 0; i < allSents.length; i++) {
                    if (allSents[i].id === item.sentence_id) {
                        allSents[i].text = item.text;
                        allSents[i].proofread = 0;
                        break;
                    }
                }
            });
            // 只重置 applied 状态的纠错项为 pending，保留 ignored 状态
            (seg.errors || []).forEach(function (e) {
                var key = _errKey(e.original, e.corrected);
                var pidStr = String(paragraphId);
                var curStatus = (_aiState.itemStatus[pidStr] || {})[key] || 'pending';
                if (curStatus === 'applied') {
                    _updateLocalItemStatus(paragraphId, e.original, e.corrected, 'pending');
                    _persistItemStatus(paragraphId, e.original, e.corrected, 'pending');
                }
            });
            // 撤销后段落可能仍有未处理项，从 processed 移除
            var hasPending = (seg.errors || []).some(function (e) {
                var key = _errKey(e.original, e.corrected);
                var pidStr = String(paragraphId);
                return ((_aiState.itemStatus[pidStr] || {})[key] || 'pending') === 'pending';
            });
            if (hasPending)
                _aiState.processed.delete(paragraphId);
            _toast('已撤销 ' + undone + ' 处 AI 校对', 'success');
            _renderSegments(_aiState.pending);
            _updateTip(_aiState.pending.length - _aiState.processed.size, _aiState.pending.length);
            if (typeof window._renderContent === 'function')
                window._renderContent();
            if (typeof window._loadProofHistory === 'function')
                window._loadProofHistory();
            if (typeof window._refreshCurrentStats === 'function')
                window._refreshCurrentStats();
        }).catch(function (err) {
            _toast('网络错误: ' + err.message, 'error');
        }).finally(function () {
            _aiAcceptLock = false;
        });
    };
    // ===== 编辑 AI 校对结果（手动修改 corrected 文本） =====
    // 弹出编辑表单，调用后端 /api/mtxt/ai/edit_item 保存新文本
    window._aiReviewEdit = function (paragraphId) {
        var seg = _aiState.pending.find(function (s) { return s.paragraph_id === paragraphId; });
        if (!seg) {
            _toast('未找到段落', 'error');
            return;
        }
        var st = window._state || {};
        var filename = st.filename || '';
        if (!filename) {
            _toast('未加载文件', 'error');
            return;
        }
        if (!_aiState.chapterId) {
            _toast('章节信息缺失', 'error');
            return;
        }
        _showEditForm(paragraphId, seg, filename);
    };
    // 显示编辑表单弹窗：列出所有纠错项，可逐条修改 corrected 文本
    function _showEditForm(paragraphId, seg, filename) {
        var existing = document.getElementById('ai-edit-modal');
        if (existing)
            existing.remove();
        var modal = document.createElement('div');
        modal.id = 'ai-edit-modal';
        modal.className = 'ai-review-modal show';
        var errors = seg.errors || [];
        var html = '<div class="ai-review-box" style="max-width:680px">';
        html += '<div class="ai-review-head">';
        html += '  <div class="ai-review-title">编辑段落 #' + paragraphId + ' 的 AI 校对结果</div>';
        html += '  <button class="ai-review-close" onclick="document.getElementById(\'ai-edit-modal\').remove()">×</button>';
        html += '</div>';
        html += '<div style="padding:14px 18px;max-height:60vh;overflow:auto">';
        html += '<div style="font-size:12px;color:var(--text3);margin-bottom:10px">修改后状态会重置为待处理，需重新点击"接受修改"应用</div>';
        errors.forEach(function (e, idx) {
            html += '<div class="ai-edit-item" style="margin-bottom:14px;padding:10px;border:1px solid var(--border2);border-radius:6px">';
            html += '  <div style="font-size:12px;color:var(--text3);margin-bottom:4px">原文片段</div>';
            html += '  <div style="font-size:13px;margin-bottom:8px;padding:6px 8px;background:var(--bg2);border-radius:4px">' + _esc(e.original) + '</div>';
            html += '  <div style="font-size:12px;color:var(--text3);margin-bottom:4px">校对后文本</div>';
            html += '  <textarea class="ai-edit-textarea" data-idx="' + idx + '" data-original="' + _esc(e.original) + '" data-old="' + _esc(e.corrected) + '"';
            html += '    style="width:100%;min-height:60px;padding:6px 8px;border:1px solid var(--border2);border-radius:4px;font-size:13px;resize:vertical;font-family:inherit">' + _esc(e.corrected) + '</textarea>';
            html += '</div>';
        });
        html += '</div>';
        html += '<div class="ai-review-foot">';
        html += '  <button class="ai-btn" onclick="document.getElementById(\'ai-edit-modal\').remove()">取消</button>';
        html += '  <button class="ai-btn ai-btn-primary" onclick="window._aiEditSave(' + paragraphId + ',\'' + _esc(filename) + '\')">保存修改</button>';
        html += '</div>';
        html += '</div>';
        modal.innerHTML = html;
        document.body.appendChild(modal);
    }
    // 保存编辑结果：串行调用后端 edit_item，更新本地状态并重新渲染
    window._aiEditSave = function (paragraphId, filename) {
        var textareas = document.querySelectorAll('#ai-edit-modal .ai-edit-textarea');
        if (!textareas || textareas.length === 0) {
            document.getElementById('ai-edit-modal').remove();
            return;
        }
        // 先收集修改项，并记录每项的 old_corrected（用于本地状态键迁移）
        var items = [];
        textareas.forEach(function (ta) {
            var newTxt = ta.value.trim();
            var oldTxt = ta.getAttribute('data-old') || '';
            var orig = ta.getAttribute('data-original') || '';
            if (newTxt && newTxt !== oldTxt) {
                items.push({ original: orig, old_corrected: oldTxt, new_corrected: newTxt });
            }
        });
        if (items.length === 0) {
            _toast('没有修改', 'info');
            document.getElementById('ai-edit-modal').remove();
            return;
        }
        // 串行调用后端接口，避免并发冲突
        var idx = 0;
        var chId = _aiState.chapterId;
        function next() {
            if (idx >= items.length) {
                _toast('已保存 ' + items.length + ' 处修改', 'success');
                document.getElementById('ai-edit-modal').remove();
                // 更新本地 errors 数据：替换 corrected 文本
                var seg = _aiState.pending.find(function (s) { return s.paragraph_id === paragraphId; });
                if (seg) {
                    // 先记录每个 error 的旧 corrected，再更新
                    var oldCorrectedMap = {};
                    (seg.errors || []).forEach(function (e, i) {
                        oldCorrectedMap[i] = e.corrected;
                    });
                    items.forEach(function (it) {
                        (seg.errors || []).forEach(function (e, i) {
                            if (e.original === it.original && e.corrected === it.old_corrected) {
                                e.corrected = it.new_corrected;
                            }
                        });
                    });
                    // 同步更新 detailCache 和 itemStatus：编辑过的项状态重置为 pending
                    var pidStr = String(paragraphId);
                    if (!_aiState.itemStatus[pidStr])
                        _aiState.itemStatus[pidStr] = {};
                    if (_aiState.detailCache[paragraphId]) {
                        var cache = _aiState.detailCache[paragraphId];
                        var newStatus = {};
                        (seg.errors || []).forEach(function (e, i) {
                            var newKey = _errKey(e.original, e.corrected);
                            var oldKey = _errKey(e.original, oldCorrectedMap[i]);
                            // 编辑过的项（键变了）重置为 pending；未编辑的保留原状态
                            if (newKey !== oldKey) {
                                newStatus[newKey] = 'pending';
                                _aiState.itemStatus[pidStr][newKey] = 'pending';
                                // 清理旧键
                                delete _aiState.itemStatus[pidStr][oldKey];
                            }
                            else {
                                newStatus[newKey] = cache.status[oldKey] || 'pending';
                            }
                        });
                        cache.status = newStatus;
                        cache.errors = seg.errors.slice();
                    }
                }
                _renderSegments(_aiState.pending);
                return;
            }
            var it = items[idx++];
            fetch('/api/mtxt/ai/edit_item', {
                method: 'POST',
                headers: Object.assign({ 'Content-Type': 'application/json' }, _csrf()),
                body: JSON.stringify({
                    filename: filename,
                    chapter_id: chId,
                    paragraph_id: paragraphId,
                    original: it.original,
                    old_corrected: it.old_corrected,
                    new_corrected: it.new_corrected
                })
            }).then(function (r) { return r.json(); }).then(function (res) {
                if (!res.success) {
                    _toast('保存失败: ' + (res.error || ''), 'error');
                }
                next();
            }).catch(function (err) {
                _toast('网络错误: ' + err.message, 'error');
                next();
            });
        }
        next();
    };
})();
