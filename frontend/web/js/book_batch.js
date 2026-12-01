/**
 * 书籍管理 → 批量清洗工作区
 * 职责：目录选择 + 预览渲染 + 逐行编辑 + 批量写回 / 回滚。
 * 依赖 books_manage.js 的 booksApi / booksShowToast / booksEscapeHTML / booksFormatBytes。
 *
 * 数据流：
 *   选目录(bcPickDir) → 生成预览(bcPreview, 调 /api/book_clean/preview)
 *   → 表格内逐行改 书名/作者/标签 → 勾选要写入的行
 *   → 写入选中(bcApply, 调 /api/book_clean/apply) / 回滚(bcReset, 调 /api/book_clean/reset)
 */
var _bcDir = '';                 // 用户选择的目标目录（'' = 全部目录）
var _bcItems = [];               // 当前预览条目（与后端 _to_preview_row 字段一致）
var _bcPresetStore = { active_id: '', presets: [] };
var _bcLoaded = false;
var _bcBound = false;
var _bcOffset = 0;               // 当前预览偏移（分页）
var _bcPageSize = 500;           // 每页条数
var _bcScopeTotal = 0;           // 目录下（按 include_protected 计算后的）可清洗总数
var _bcTotal = 0;                // 目录下书籍总数（含受保护）
var _bcLoading = false;          // 预览/载入进行中

// ============ 规则预设下拉 ============

function bcLoadPresets(force) {
    if (_bcLoaded && !force) { bcRenderPresetSelect(); return; }
    bcBindControls();
    booksApi('/api/book_clean/presets').then(function(data) {
        if (data.error) { booksShowToast('加载规则失败: ' + data.error, 'error'); return; }
        _bcPresetStore = data;
        _bcLoaded = true;
        bcRenderPresetSelect();
    }).catch(function(e) {
        booksShowToast('加载规则失败: ' + e.message, 'error');
    });
}

function bcRenderPresetSelect() {
    var sel = document.getElementById('bc-preset');
    if (!sel) return;
    sel.innerHTML = (_bcPresetStore.presets || []).map(function(p) {
        var star = p.id === _bcPresetStore.active_id ? '★ ' : '';
        return '<option value="' + p.id + '">' + star + booksEscapeHTML(p.name) + '</option>';
    }).join('');
    if (_bcPresetStore.active_id) sel.value = _bcPresetStore.active_id;
}

function bcBindControls() {
    if (_bcBound) return;
    _bcBound = true;
    var ow = document.getElementById('bc-overwrite');
    if (ow) ow.addEventListener('change', bcOnOverwriteToggle);
}

function bcOnOverwriteToggle() {
    var ow = _bcOverwriteOn();
    // 勾选「强制覆盖」时默认选中受保护行，便于改写；取消时取消选中。
    _bcItems.forEach(function(it) {
        if (it.protected) it.selected = !!ow;
    });
    bcRenderTable();
}

function _bcOverwriteOn() {
    return !!(document.getElementById('bc-overwrite') || {}).checked;
}

function _bcDirTagVal() {
    return (document.getElementById('bc-dir-tag') || {}).value || '';
}

// ============ 选目录 ============

function bcPickDir() {
    if (typeof FileSelector === 'undefined') {
        booksShowToast('文件选择组件未加载', 'error');
        return;
    }
    FileSelector.open({
        title: '选择批量清洗目录',
        root: '',
        mode: 'dir',
        multiple: false,
        confirmText: '选定此目录',
        onConfirm: function(dirs) {
            _bcDir = dirs && dirs[0] ? (dirs[0].path || '') : '';
            var label = (dirs && dirs[0] && dirs[0].name) ? dirs[0].name : (_bcDir || '全部目录');
            var el = document.getElementById('bc-dir-label');
            if (el) el.textContent = label;
        }
    });
}

// ============ 生成预览（支持分页） ============

// offset 缺省为 0：重新预览并替换已载入条目；>=1：载入后续页并追加（累积进选中集合）。
function bcPreview(offset) {
    if (_bcLoading) return;
    if (offset === undefined || offset === null) offset = 0;
    bcLoadPresets();
    var presetId = (document.getElementById('bc-preset') || {}).value || '';
    var includeProtected = !!(document.getElementById('bc-include-protected') || {}).checked;
    var limit = Number((document.getElementById('bc-limit') || {}).value) || 500;
    _bcPageSize = limit;
    var btn = document.getElementById('bc-preview-btn');
    if (btn) btn.disabled = true;
    _bcLoading = true;
    bcSetPagerEnabled(false);
    booksApi('/api/book_clean/preview', {
        method: 'POST',
        body: {
            dir: _bcDir,
            preset_id: presetId,
            include_protected: includeProtected,
            limit: limit,
            offset: offset,
            dir_tag: _bcDirTagVal()
        }
    }).then(function(data) {
        if (btn) btn.disabled = false;
        _bcLoading = false;
        if (data.error) { booksShowToast('预览失败: ' + data.error, 'error'); bcSetPagerEnabled(true); return; }
        _bcTotal = data.total || 0;
        _bcScopeTotal = data.scope_total || 0;
        if (offset === 0) {
            _bcItems = data.items || [];
        } else {
            var seen = {};
            _bcItems.forEach(function(it) { seen[it.id] = true; });
            (data.items || []).forEach(function(it) { if (!seen[it.id]) _bcItems.push(it); });
        }
        _bcOffset = offset;
        bcRenderSummary(data);
        bcRenderTable();
        bcRenderPager();
    }).catch(function(e) {
        if (btn) btn.disabled = false;
        _bcLoading = false;
        bcSetPagerEnabled(true);
        booksShowToast('预览请求失败: ' + e.message, 'error');
    });
}

function bcRenderSummary(data) {
    var el = document.getElementById('bc-summary');
    if (!el) return;
    var parts = [];
    parts.push('目录：<b>' + booksEscapeHTML(data.label || '全部目录') + '</b>');
    parts.push('范围 <b>' + (_bcScopeTotal || 0) + '</b> 本');
    if (data.protected) parts.push('其中已刮削受保护 <b>' + data.protected + '</b> 本');
    parts.push('本页载入 <b>' + (data.shown || 0) + '</b> 本');
    parts.push('已累计 <b>' + _bcItems.length + '</b> 本');
    el.innerHTML = parts.join(' ｜ ');
}

// ============ 分页导航 ============

function bcSetPagerEnabled(on) {
    var prev = document.getElementById('bc-prev-btn');
    var next = document.getElementById('bc-next-btn');
    var all = document.getElementById('bc-all-btn');
    if (prev) prev.disabled = !on;
    if (next) next.disabled = !on;
    if (all) all.disabled = !on;
}

function bcRenderPager() {
    var pager = document.getElementById('bc-pager');
    if (!pager) return;
    if (!_bcItems.length) { pager.style.display = 'none'; return; }
    pager.style.display = '';
    var pageSize = _bcPageSize || 500;
    var totalPages = Math.max(1, Math.ceil((_bcScopeTotal || 1) / pageSize));
    var curPage = Math.floor(_bcOffset / pageSize) + 1;
    var info = document.getElementById('bc-page-info');
    if (info) info.textContent = '第 ' + curPage + ' / ' + totalPages + ' 页 · 共 ' + _bcScopeTotal + ' 本（已载入 ' + _bcItems.length + '）';
    var prev = document.getElementById('bc-prev-btn');
    var next = document.getElementById('bc-next-btn');
    var all = document.getElementById('bc-all-btn');
    if (prev) prev.disabled = (curPage <= 1) || _bcLoading;
    if (next) next.disabled = (curPage >= totalPages) || _bcLoading;
    if (all) all.disabled = (curPage >= totalPages) || _bcLoading;
}

function bcPrevPage() {
    if (_bcOffset <= 0) return;
    bcPreview(_bcOffset - _bcPageSize);
}

function bcNextPage() {
    var pageSize = _bcPageSize || 500;
    if (_bcOffset + pageSize >= _bcScopeTotal) return;
    bcPreview(_bcOffset + pageSize);
}

// 一次性把该目录下所有可清洗书籍载入（受 200 页安全上限保护），便于超大目录整批处理。
function bcLoadAll() {
    if (_bcLoading) return;
    var pageSize = _bcPageSize || 500;
    var totalPages = Math.ceil((_bcScopeTotal || 0) / pageSize);
    if (!totalPages) return;
    var presetId = (document.getElementById('bc-preset') || {}).value || '';
    var includeProtected = !!(document.getElementById('bc-include-protected') || {}).checked;
    _bcLoading = true;
    bcSetPagerEnabled(false);
    var info = document.getElementById('bc-page-info');
    function loadOne(off) {
        if (off >= _bcScopeTotal) {
            _bcLoading = false;
            bcRenderSummary({ label: '', scope_total: _bcScopeTotal, protected: 0, shown: 0 });
            bcRenderTable();
            bcRenderPager();
            booksShowToast('已全部载入 ' + _bcItems.length + ' 本');
            return;
        }
        if (info) info.textContent = '载入中… 已载入 ' + _bcItems.length + ' / ' + _bcScopeTotal + ' 本';
        booksApi('/api/book_clean/preview', {
            method: 'POST',
            body: { dir: _bcDir, preset_id: presetId, include_protected: includeProtected, limit: pageSize, offset: off, dir_tag: _bcDirTagVal() }
        }).then(function(data) {
            if (data.error) throw new Error(data.error);
            var seen = {};
            _bcItems.forEach(function(it) { seen[it.id] = true; });
            (data.items || []).forEach(function(it) { if (!seen[it.id]) _bcItems.push(it); });
            _bcOffset = off;
            bcRenderTable();
            loadOne(off + pageSize);
        }).catch(function(e) {
            _bcLoading = false;
            bcSetPagerEnabled(true);
            booksShowToast('载入中断（已载入 ' + _bcItems.length + ' 本）: ' + (e.message || e), 'error');
        });
    }
    loadOne(_bcOffset + pageSize);
}

// ============ 预览表格 ============

function bcRenderTable() {
    var wrap = document.getElementById('bc-table-container');
    if (!wrap) return;
    var bulk = document.getElementById('bc-bulkbar');
    var applyBtn = document.getElementById('bc-apply-btn');

    if (!_bcItems.length) {
        wrap.innerHTML = '<div class="bc-empty">该目录下没有可清洗的书籍记录</div>';
        if (bulk) bulk.style.display = 'none';
        if (applyBtn) applyBtn.disabled = true;
        return;
    }
    if (bulk) bulk.style.display = '';
    if (applyBtn) applyBtn.disabled = false;

    var ow = _bcOverwriteOn();
    var head = '<table class="bc-table"><thead><tr>' +
        '<th style="width:36px;"><input type="checkbox" id="bc-head-check" onchange="bcSelectAll(this.checked)"></th>' +
        '<th>原文件名</th><th>体积</th><th>书名</th><th>作者</th>' +
        '<th>标签（逗号分隔）</th><th>题材 / 体积标签</th>' +
        '</tr></thead><tbody>';

    var rows = _bcItems.map(function(it, i) {
        var locked = it.protected && !ow;          // 勾选覆盖后受保护行可编辑
        var canEdit = !locked;
        var tagsText = (it.tags || []).join(', ');
        var genreHtml = (it.genres || []).map(function(g) {
            return '<span class="bc-badge">' + booksEscapeHTML(g) + '</span>';
        }).join('');
        if (it.size_tag) genreHtml += '<span class="bc-badge size">' + booksEscapeHTML(it.size_tag) + '</span>';

        var cb = '<input type="checkbox" ' + (it.selected ? 'checked ' : '') +
            (canEdit ? 'onchange="bcToggleRow(' + i + ',this.checked)"' : 'disabled title="已刮削，受保护"') + '>';
        var titleIn = '<input type="text" value="' + booksEscapeHTML(it.title || '') + '" ' +
            (canEdit ? 'onchange="bcEditField(' + i + ',\'title\',this.value)"' : 'disabled') + '>';
        var authorIn = '<input type="text" value="' + booksEscapeHTML(it.author || '') + '" ' +
            (canEdit ? 'onchange="bcEditField(' + i + ',\'author\',this.value)"' : 'disabled') + '>';
        var tagsIn = '<input type="text" value="' + booksEscapeHTML(tagsText) + '" ' +
            (canEdit ? 'onchange="bcEditFieldTags(' + i + ',this.value)"' : 'disabled') + '>';

        return '<tr' + (locked ? ' class="bc-locked"' : '') + ' data-i="' + i + '">' +
            '<td>' + cb + '</td>' +
            '<td class="bc-raw">' + booksEscapeHTML(it.filename || '') + '</td>' +
            '<td>' + booksFormatBytes(it.size) + '</td>' +
            '<td>' + titleIn + '</td>' +
            '<td>' + authorIn + '</td>' +
            '<td>' + tagsIn + '</td>' +
            '<td>' + (genreHtml || '<span class="bc-count">—</span>') + '</td>' +
            '</tr>';
    }).join('');

    wrap.innerHTML = head + rows + '</tbody></table>';
    var headCheck = document.getElementById('bc-head-check');
    if (headCheck) headCheck.checked = _bcItems.length > 0 && _bcItems.every(function(x) { return x.selected; });
    bcUpdateCount();
}

function bcEditField(i, field, value) {
    if (_bcItems[i]) _bcItems[i][field] = (value || '').trim();
}

function bcEditFieldTags(i, value) {
    if (!_bcItems[i]) return;
    _bcItems[i].tags = (value || '').split(',').map(function(s) { return s.trim(); }).filter(Boolean);
}

function bcToggleRow(i, checked) {
    if (_bcItems[i]) _bcItems[i].selected = checked;
    bcUpdateCount();
    var head = document.getElementById('bc-head-check');
    if (head) head.checked = _bcItems.length > 0 && _bcItems.every(function(x) { return x.selected; });
}

function bcUpdateCount() {
    var el = document.getElementById('bc-selected-count');
    if (!el) return;
    var n = _bcItems.filter(function(x) { return x.selected; }).length;
    el.textContent = '已选 ' + n + ' / ' + _bcItems.length + ' 本';
}

// ============ 批量选择 ============

function bcSelectAll(on) {
    var ow = _bcOverwriteOn();
    _bcItems.forEach(function(it) {
        if (it.protected && !ow) return;   // 受保护且未开启覆盖：不可选
        it.selected = !!on;
    });
    bcRenderTable();
}

function bcSelectInvert() {
    var ow = _bcOverwriteOn();
    _bcItems.forEach(function(it) {
        if (it.protected && !ow) return;
        it.selected = !it.selected;
    });
    bcRenderTable();
}

// ============ 进度条 ============

function bcShowProgress(text, pct) {
    var box = document.getElementById('bc-progress');
    var fill = document.getElementById('bc-progress-fill');
    var tx = document.getElementById('bc-progress-text');
    if (box) box.style.display = '';
    if (fill) fill.style.width = (pct || 0) + '%';
    if (tx) tx.textContent = text || '';
}

function bcHideProgress() {
    var box = document.getElementById('bc-progress');
    if (box) box.style.display = 'none';
    var fill = document.getElementById('bc-progress-fill');
    if (fill) fill.style.width = '0%';
}

// ============ 写入选中 ============

var _BC_BATCH = 50;   // 每批提交的书籍数量（用于进度反馈）

function bcApply() {
    var selected = _bcItems.filter(function(it) { return it.selected; });
    if (!selected.length) { booksShowToast('请先勾选要写入的书籍', 'error'); return; }

    var overwrite = _bcOverwriteOn();
    if (overwrite) {
        var willOverwrite = selected.some(function(it) { return it.protected; });
        if (willOverwrite && !confirm('已勾选「强制覆盖」，该操作会改写已刮削书籍的元数据且无法通过回滚恢复。确认继续？')) return;
    }

    var applyBtn = document.getElementById('bc-apply-btn');
    var resetBtn = document.getElementById('bc-reset-btn');
    if (applyBtn) applyBtn.disabled = true;
    if (resetBtn) resetBtn.disabled = true;

    var total = selected.length;
    var done = 0, updatedTotal = 0, skippedTotal = 0;
    bcShowProgress('正在处理第 0 / 共 ' + total + ' 本', 0);

    function sendChunk(start) {
        if (start >= total) { finish(); return; }
        var chunk = selected.slice(start, start + _BC_BATCH);
        var payload = chunk.map(function(it) {
            return { id: it.id, title: it.title, author: it.author, tags: it.tags };
        });
        booksApi('/api/book_clean/apply', {
            method: 'POST',
            body: { items: payload, overwrite: overwrite }
        }).then(function(data) {
            if (data.error) throw new Error(data.error);
            updatedTotal += data.updated || 0;
            skippedTotal += data.skipped || 0;
            done += chunk.length;
            bcShowProgress('正在处理第 ' + done + ' / 共 ' + total + ' 本', Math.round(done / total * 100));
            sendChunk(start + _BC_BATCH);
        }).catch(function(e) {
            if (applyBtn) applyBtn.disabled = false;
            if (resetBtn) resetBtn.disabled = false;
            booksShowToast('写入中断（已处理 ' + done + ' / ' + total + ' 本）: ' + (e.message || e), 'error');
            bcHideProgress();
        });
    }

    function finish() {
        if (applyBtn) applyBtn.disabled = false;
        if (resetBtn) resetBtn.disabled = false;
        booksShowToast('已写入 ' + updatedTotal + ' 本，跳过 ' + skippedTotal + ' 本');
        bcHideProgress();
        bcPreview();   // 刷新预览，反映最新状态
    }

    sendChunk(0);
}

// ============ 回滚批量结果 ============

function bcReset() {
    if (!_bcDir && !confirm('未选择目录，将回滚「全部目录」下的批量清洗结果，确认？')) return;
    if (!confirm('将把目标目录下由批量清洗生成的元数据还原为未刮削，确认？')) return;
    var resetBtn = document.getElementById('bc-reset-btn');
    var applyBtn = document.getElementById('bc-apply-btn');
    if (resetBtn) resetBtn.disabled = true;
    if (applyBtn) applyBtn.disabled = true;
    bcShowProgress('正在回滚…', 0);
    booksApi('/api/book_clean/reset', { method: 'POST', body: { dir: _bcDir } })
        .then(function(data) {
            if (resetBtn) resetBtn.disabled = false;
            if (applyBtn) applyBtn.disabled = false;
            if (data.error) { booksShowToast('回滚失败: ' + data.error, 'error'); bcHideProgress(); return; }
            bcShowProgress('回滚完成', 100);
            booksShowToast('已回滚 ' + (data.reverted || 0) + ' 本');
            setTimeout(bcHideProgress, 600);
            _bcItems = [];
            _bcOffset = 0;
            _bcScopeTotal = 0;
            bcRenderSummary({ label: '', scope_total: 0, shown: 0 });
            bcRenderTable();
            bcRenderPager();
        }).catch(function(e) {
            if (resetBtn) resetBtn.disabled = false;
            if (applyBtn) applyBtn.disabled = false;
            booksShowToast('回滚失败: ' + e.message, 'error');
            bcHideProgress();
        });
}
