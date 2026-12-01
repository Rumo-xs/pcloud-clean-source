/**
 * 书籍元数据管理前端（Task 5/6/7/11 合并）
 * 参考 guaxiao.js 的 CSRF 包装、列表弹窗、数据表模式
 */
var BooksCSRF = '';
var _booksListMode = '';
var _booksListCache = [];
var _booksEditorId = null;
var _booksWordsCache = [];
var _booksWordsSelected = {};
var _booksMissingCache = [];
var _booksPromptsLoaded = false;

// 数据表分页状态
var _bkTbl = {
    page: 1,
    pages: 1,
    size: 50,
    sortBy: 'index',
    sortDir: 'asc',
    loadTimer: null
};

// ============ 基础工具 ============

function booksGetCSRF() {
    if (BooksCSRF) return BooksCSRF;
    var meta = document.querySelector('meta[name="csrf-token"]');
    return meta ? meta.content : '';
}

function booksEnsureCSRF() {
    if (BooksCSRF) return Promise.resolve(BooksCSRF);
    return fetch('/api/auth/csrf_token').then(function(r) { return r.json(); }).then(function(d) {
        BooksCSRF = d.csrf_token || '';
        return BooksCSRF;
    });
}

function booksApi(url, options) {
    options = options || {};
    options.headers = options.headers || {};
    if (options.qs && typeof options.qs === 'object') {
        var q = Object.keys(options.qs).map(function(k) {
            var v = options.qs[k];
            if (v == null || v === '') return '';
            return encodeURIComponent(k) + '=' + encodeURIComponent(String(v));
        }).filter(Boolean).join('&');
        if (q) url += (url.indexOf('?') >= 0 ? '&' : '?') + q;
    }
    return booksEnsureCSRF().then(function(token) {
        options.headers['X-CSRF-Token'] = token;
        if (options.body && typeof options.body === 'object' && !(options.body instanceof FormData)) {
            options.headers['Content-Type'] = 'application/json';
            options.body = JSON.stringify(options.body);
        }
        return fetch(url, options).then(function(r) {
            if (r.status === 401) { location.href = '/login'; throw new Error('未登录'); }
            return r.json();
        });
    });
}

function booksShowToast(msg, type) {
    if (typeof auroraToast === 'function') { auroraToast(msg, type); return; }
    if (typeof showToast === 'function') { showToast(msg, type); return; }
    var el = document.createElement('div');
    el.style.cssText = 'position:fixed;top:20px;right:20px;padding:12px 20px;border-radius:8px;font-size:13px;z-index:10000;color:#fff;';
    el.style.background = type === 'error' ? '#e5535b' : '#43e97b';
    el.textContent = msg;
    document.body.appendChild(el);
    setTimeout(function() { el.remove(); }, 3000);
}

function booksEscapeHTML(s) {
    if (s == null) return '';
    return String(s).replace(/[&<>"']/g, function(c) {
        return ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'})[c];
    });
}

function booksFormatBytes(b) {
    if (b == null || b === '' || isNaN(b)) return '-';
    b = Number(b);
    if (b < 1024) return b + ' B';
    if (b < 1024 * 1024) return (b / 1024).toFixed(1) + ' KB';
    if (b < 1024 * 1024 * 1024) return (b / 1024 / 1024).toFixed(1) + ' MB';
    return (b / 1024 / 1024 / 1024).toFixed(2) + ' GB';
}

// ============ 子页切换 ============

function switchBooksSubtab(name) {
    document.querySelectorAll('#tab-books .guaxiao-subnav-item').forEach(function(item) {
        item.classList.toggle('active', item.dataset.subtab === name);
    });
    document.querySelectorAll('#tab-books .guaxiao-subtab').forEach(function(tab) {
        tab.style.display = tab.id === 'books-subtab-' + name ? '' : 'none';
    });
    if (name === 'table') loadBooksTable(false);
    if (name === 'config') loadBooksConfig();
    if (name === 'batch') bcLoadPresets();
    if (name === 'clean') loadCleanRules();
}

// ============ 扫描入库 ============

var _booksScanTimer = null;

function scanBooks() {
    if (!confirm('确认扫描用户目录内的书籍文件？这可能需要一些时间。')) return;
    var btn = document.getElementById('books-scan-btn');
    if (btn) btn.disabled = true;
    booksApi('/api/book_meta/scan', { method: 'POST' }).then(function(data) {
        if (data.error) {
            booksShowToast('扫描失败: ' + data.error, 'error');
            if (btn) btn.disabled = false;
            return;
        }
        // 显示进度面板，启动轮询
        showBooksScanProgress(true);
        startBooksScanPolling();
    }).catch(function(e) {
        booksShowToast('扫描请求失败: ' + e.message, 'error');
        if (btn) btn.disabled = false;
    });
}

function showBooksScanProgress(show) {
    var panel = document.getElementById('books-scan-progress');
    if (panel) panel.style.display = show ? 'block' : 'none';
}

function startBooksScanPolling() {
    stopBooksScanPolling();
    pollBooksScanOnce();
    _booksScanTimer = setInterval(pollBooksScanOnce, 1000);
}

function stopBooksScanPolling() {
    if (_booksScanTimer) {
        clearInterval(_booksScanTimer);
        _booksScanTimer = null;
    }
}

function pollBooksScanOnce() {
    fetch('/api/book_meta/scan/progress').then(function(r) { return r.json(); }).then(function(data) {
        updateBooksScanProgressUI(data);
        if (data.status === 'done' || data.status === 'failed') {
            stopBooksScanPolling();
            var btn = document.getElementById('books-scan-btn');
            if (btn) btn.disabled = false;
            if (data.status === 'done') {
                booksShowToast('扫描完成：新增 ' + data.added + ' 本，跳过 ' + data.skipped +
                    ' 本，缺失 ' + data.missing + ' 本，共 ' + data.total_books + ' 本');
                // 3秒后隐藏进度面板
                setTimeout(function() { showBooksScanProgress(false); }, 3000);
            } else {
                booksShowToast('扫描失败: ' + (data.error || '未知错误'), 'error');
            }
        }
    }).catch(function(e) {
        console.error('轮询扫描进度失败:', e);
    });
}

function updateBooksScanProgressUI(data) {
    var statusEl = document.getElementById('books-scan-status');
    var countEl = document.getElementById('books-scan-count');
    var barEl = document.getElementById('books-scan-bar');
    var detailEl = document.getElementById('books-scan-detail');
    var label = data.label ? (' [' + data.label + ']') : '';
    var phaseText = data.phase === 'walk' ? '正在遍历目录...' + label :
                    data.phase === 'index' ? '正在写入数据库...' + label :
                    data.phase === 'done' ? '完成' + label :
                    data.phase === 'error' ? '出错' : '处理中';
    if (statusEl) statusEl.textContent = phaseText;
    var total = data.total || 0;
    var processed = data.processed || 0;
    if (countEl) {
        if (data.phase === 'walk') {
            countEl.textContent = '已扫描 ' + processed + ' 个书籍文件';
        } else {
            countEl.textContent = processed + ' / ' + total;
        }
    }
    if (barEl) {
        var pct = total > 0 ? Math.min(100, Math.round(processed * 100 / total)) : 0;
        if (data.phase === 'walk') {
            // 遍历阶段用动画条表示活跃（不确定总量）
            pct = processed > 0 ? 50 : 10;
        }
        barEl.style.width = pct + '%';
    }
    if (detailEl) {
        var parts = [];
        if (data.added) parts.push('新增 ' + data.added);
        if (data.skipped) parts.push('跳过 ' + data.skipped);
        if (data.missing) parts.push('缺失 ' + data.missing);
        if (data.total_books != null) parts.push('总计 ' + data.total_books);
        detailEl.textContent = parts.join('  |  ');
    }
}

// ============ 指定目录扫描（使用统一 FileSelector 组件） ============

function showBooksDirScan() {
    // 使用统一 FileSelector 选择目录
    FileSelector.open({
        title: '选择扫描目录',
        root: '',
        mode: 'dir',
        multiple: false,
        confirmText: '扫描此目录',
        onConfirm: function(dirs) {
            var targetDir = dirs && dirs[0] ? dirs[0].path : '';
            confirmBooksDirScan(targetDir);
        }
    });
}

function confirmBooksDirScan(targetDir) {
    // 检查是否已有扫描在进行
    var btn = document.getElementById('books-scan-btn');
    if (btn) btn.disabled = true;

    booksApi('/api/book_meta/scan', {
        method: 'POST',
        body: { dir: targetDir }
    }).then(function(data) {
        if (data.error) {
            booksShowToast('扫描失败: ' + data.error, 'error');
            if (btn) btn.disabled = false;
            return;
        }
        showBooksScanProgress(true);
        startBooksScanPolling();
        if (data.label) {
            var statusEl = document.getElementById('books-scan-status');
            if (statusEl) statusEl.textContent = '正在扫描 ' + data.label + '...';
        }
    }).catch(function(e) {
        booksShowToast('扫描请求失败: ' + e.message, 'error');
        if (btn) btn.disabled = false;
    });
}

// ============ 书籍列表弹窗 ============

function showBooksList(mode) {
    _booksListMode = mode;
    var titles = { 'unscraped': '未刮削书籍', 'scraped': '已刮削书籍' };
    document.getElementById('books-list-title').textContent = titles[mode] || '书籍列表';
    document.getElementById('books-list-modal').style.display = 'flex';
    document.getElementById('books-list-search').value = '';
    loadBooksList(mode);
}

function closeBooksListModal(e) {
    if (e && e.target !== e.currentTarget) return;
    document.getElementById('books-list-modal').style.display = 'none';
}

function loadBooksList(mode) {
    var content = document.getElementById('books-list-content');
    content.innerHTML = '<div style="padding:20px;text-align:center;color:var(--text3);font-size:12px">加载中...</div>';
    document.getElementById('books-list-search-count').textContent = '显示 0 / 0';
    booksApi('/api/book_meta/list', { qs: { status: mode, size: 1000, sort: 'index', order: 'asc' } })
        .then(function(data) {
            if (data.error) {
                content.innerHTML = '<div style="padding:20px;text-align:center;color:#e5535b;font-size:12px">' +
                    booksEscapeHTML(data.error) + '</div>';
                return;
            }
            _booksListCache = data.items || [];
            renderBooksListItems(_booksListCache, mode);
        }).catch(function(e) {
            content.innerHTML = '<div style="padding:20px;text-align:center;color:#e5535b;font-size:12px">加载失败: ' +
                booksEscapeHTML(e.message) + '</div>';
        });
}

function filterBooksList() {
    var kw = document.getElementById('books-list-search').value.trim().toLowerCase();
    var filtered;
    if (!kw) {
        filtered = _booksListCache;
    } else {
        filtered = _booksListCache.filter(function(b) {
            return (b.title && b.title.toLowerCase().indexOf(kw) >= 0) ||
                   (b.filename && b.filename.toLowerCase().indexOf(kw) >= 0) ||
                   (b.author && b.author.toLowerCase().indexOf(kw) >= 0);
        });
    }
    renderBooksListItems(filtered, _booksListMode);
}

function renderBooksListItems(books, mode) {
    var list = document.getElementById('books-list-content');
    var countEl = document.getElementById('books-list-search-count');
    if (!books || books.length === 0) {
        list.innerHTML = '<div style="padding:20px;text-align:center;color:var(--text3);font-size:12px">暂无匹配的书籍</div>';
        countEl.textContent = '显示 0 / ' + _booksListCache.length;
        return;
    }
    countEl.textContent = '显示 ' + books.length + ' / ' + _booksListCache.length;
    var html = '';
    books.forEach(function(b) {
        var name = b.title || b.filename || '(未命名)';
        var fileLine = b.filename ? '<span style="font-size:11px;color:var(--text3);overflow:hidden;text-overflow:ellipsis;white-space:nowrap">' +
            booksEscapeHTML(b.filename) + '</span>' : '';
        var fmt = b.format ? '<span style="font-size:10px;color:var(--text3);background:var(--glass);padding:1px 6px;border-radius:4px">' +
            booksEscapeHTML(b.format.toUpperCase()) + '</span>' : '';
        var size = '<span style="font-size:11px;color:var(--text3)">' + booksFormatBytes(b.size) + '</span>';
        html +=
            '<div class="bk-list-item" data-bid="' + b.id + '" onclick="openBooksEditor(' + b.id + ')" ' +
            'style="padding:8px 12px;cursor:pointer;border-radius:4px;color:var(--text);font-size:13px;border-bottom:1px solid var(--border);display:flex;gap:12px;align-items:center;flex-wrap:wrap" ' +
            'onmouseover="this.style.background=\'var(--glass-hover)\'" onmouseout="this.style.background=\'\'">' +
            '<span style="color:var(--text3);min-width:30px;font-weight:600">' + (b.index != null ? b.index : '') + '</span>' +
            '<div style="flex:1;min-width:200px;display:flex;flex-direction:column;gap:2px">' +
            '<span style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap" title="' + booksEscapeHTML(name) + '">' +
            booksEscapeHTML(name) + '</span>' + fileLine +
            '</div>' + fmt + size +
            '</div>';
    });
    list.innerHTML = html;
}

// ============ 单本编辑器 ============

function openBooksEditor(bid) {
    _booksEditorId = bid;
    document.getElementById('books-editor-title').textContent = '编辑书籍 #' + bid;
    document.getElementById('books-editor-modal').style.display = 'flex';
    // 重置字段
    ['bk-ed-index', 'bk-ed-size', 'bk-ed-filename', 'bk-ed-title', 'bk-ed-author',
     'bk-ed-protagonist', 'bk-ed-description', 'bk-ed-tags'].forEach(function(id) {
        var el = document.getElementById(id);
        if (el) el.value = '';
    });
    ['bk-ed-translate-title', 'bk-ed-translate-description', 'bk-ed-translate-tags'].forEach(function(id) {
        var el = document.getElementById(id);
        if (el) el.checked = false;
    });
    document.getElementById('books-editor-format').textContent = '-';
    // 加载提示词下拉
    loadBookPrompts().then(function() {
        loadBookDetail(bid);
    });
}

function closeBooksEditor(e) {
    if (e && e.target !== e.currentTarget) return;
    document.getElementById('books-editor-modal').style.display = 'none';
    _booksEditorId = null;
}

function loadBookDetail(bid) {
    booksApi('/api/book_meta/' + bid).then(function(data) {
        if (data.error) { booksShowToast('加载失败: ' + data.error, 'error'); return; }
        document.getElementById('bk-ed-index').value = data.index != null ? data.index : '';
        document.getElementById('bk-ed-size').value = booksFormatBytes(data.size);
        document.getElementById('bk-ed-filename').value = data.filename || '';
        document.getElementById('bk-ed-title').value = data.title || '';
        document.getElementById('bk-ed-author').value = data.author || '';
        document.getElementById('bk-ed-protagonist').value = data.protagonist || '';
        document.getElementById('bk-ed-description').value = data.description || '';
        var tags = data.tags;
        if (Array.isArray(tags)) {
            document.getElementById('bk-ed-tags').value = tags.join(', ');
        } else {
            document.getElementById('bk-ed-tags').value = tags || '';
        }
        document.getElementById('books-editor-format').textContent = data.format ? data.format.toUpperCase() : '-';
    }).catch(function(e) { booksShowToast('加载失败: ' + e.message, 'error'); });
}

function loadBookPrompts() {
    if (_booksPromptsLoaded) return Promise.resolve();
    return booksApi('/api/ai/prompts').then(function(data) {
        if (data.error || !data.prompts) return;
        var prompts = data.prompts;
        var cats = { 'title': 'book_title', 'description': 'book_description', 'tags': 'book_tags' };
        Object.keys(cats).forEach(function(field) {
            var sel = document.getElementById('bk-ed-prompt-' + field);
            if (!sel) return;
            sel.innerHTML = '<option value="">默认提示词</option>';
            prompts.forEach(function(p) {
                if (p.category === cats[field]) {
                    var opt = document.createElement('option');
                    opt.value = p.name;
                    opt.textContent = p.name;
                    sel.appendChild(opt);
                }
            });
            // 记忆上次选择
            var saved = localStorage.getItem('book_prompt_' + field);
            if (saved) sel.value = saved;
            sel.onchange = function() {
                localStorage.setItem('book_prompt_' + field, sel.value);
            };
        });
        _booksPromptsLoaded = true;
    }).catch(function() { /* 提示词加载失败不阻塞编辑 */ });
}

function saveBookMeta() {
    if (!_booksEditorId) return;
    var bid = _booksEditorId;
    var payload = {
        title: document.getElementById('bk-ed-title').value,
        author: document.getElementById('bk-ed-author').value,
        protagonist: document.getElementById('bk-ed-protagonist').value,
        description: document.getElementById('bk-ed-description').value,
        tags: document.getElementById('bk-ed-tags').value,
        translate_flags: {
            title: document.getElementById('bk-ed-translate-title').checked,
            description: document.getElementById('bk-ed-translate-description').checked,
            tags: document.getElementById('bk-ed-translate-tags').checked
        },
        prompt_names: {
            title: document.getElementById('bk-ed-prompt-title').value,
            description: document.getElementById('bk-ed-prompt-description').value,
            tags: document.getElementById('bk-ed-prompt-tags').value
        }
    };
    booksShowToast('正在保存...', 'info');
    booksApi('/api/book_meta/' + bid, { method: 'POST', body: payload }).then(function(data) {
        if (data.error) { booksShowToast('保存失败: ' + data.error, 'error'); return; }
        booksShowToast('保存成功');
        // 回填翻译后的字段
        if (data.title != null) document.getElementById('bk-ed-title').value = data.title;
        if (data.author != null) document.getElementById('bk-ed-author').value = data.author;
        if (data.protagonist != null) document.getElementById('bk-ed-protagonist').value = data.protagonist;
        if (data.description != null) document.getElementById('bk-ed-description').value = data.description;
        if (Array.isArray(data.tags)) {
            document.getElementById('bk-ed-tags').value = data.tags.join(', ');
        }
        ['bk-ed-translate-title', 'bk-ed-translate-description', 'bk-ed-translate-tags'].forEach(function(id) {
            document.getElementById(id).checked = false;
        });
    }).catch(function(e) { booksShowToast('保存失败: ' + e.message, 'error'); });
}

// ============ 数据表 ============

function scheduleLoadBooksTable() {
    if (_bkTbl.loadTimer) clearTimeout(_bkTbl.loadTimer);
    _bkTbl.page = 1;
    _bkTbl.loadTimer = setTimeout(function() { loadBooksTable(false); }, 300);
}

function changeBooksTablePage(delta) {
    var last = Math.max(1, _bkTbl.pages || 1);
    if (delta === 100) { _bkTbl.page = last; }          // 末页 »（用真实总页数，不再跳到天文页码）
    else if (delta === -100) { _bkTbl.page = 1; }       // 首页 «
    else { _bkTbl.page = Math.min(last, Math.max(1, _bkTbl.page + delta)); }
    loadBooksTable(false);
}

function changeBooksTableSize() {
    var sel = document.getElementById('bk-tbl-perpage');
    _bkTbl.size = sel ? (parseInt(sel.value, 10) || 50) : 50;
    _bkTbl.page = 1;
    loadBooksTable(false);
}

function _bkGetQueryParams() {
    var p = {};
    var kw = document.getElementById('bk-tbl-search');
    if (kw && kw.value.trim()) p.keyword = kw.value.trim();
    var fmt = document.getElementById('bk-tbl-filter-format');
    if (fmt && fmt.value) p.format = fmt.value;
    var st = document.getElementById('bk-tbl-filter-status');
    if (st && st.value) p.status = st.value;
    var tg = document.getElementById('bk-tbl-filter-tag');
    if (tg && tg.value.trim()) p.tag = tg.value.trim();
    var pp = document.getElementById('bk-tbl-perpage');
    _bkTbl.size = pp ? (parseInt(pp.value, 10) || 50) : 50;
    if (_bkTbl.size > 0) {
        p.page = _bkTbl.page;
        p.size = _bkTbl.size;
    }
    if (_bkTbl.sortBy) p.sort = _bkTbl.sortBy;
    if (_bkTbl.sortDir) p.order = _bkTbl.sortDir;
    return p;
}

function loadBooksTable(forceRefresh) {
    var container = document.getElementById('books-table-container');
    if (!container) return;
    if (forceRefresh) container.innerHTML = '<div style="padding:20px;text-align:center;color:var(--text3);font-size:12px">加载中...</div>';
    var params = _bkGetQueryParams();
    booksApi('/api/book_meta/list', { qs: params }).then(function(data) {
        if (data.error) {
            container.innerHTML = '<div style="padding:24px;text-align:center;color:#e5535b;font-size:13px">加载失败: ' +
                booksEscapeHTML(data.error) + '</div>';
            return;
        }
        renderBooksTable(data);
    }).catch(function(e) {
        container.innerHTML = '<div style="padding:24px;text-align:center;color:#e5535b;font-size:13px">加载失败: ' +
            booksEscapeHTML(e.message) + '</div>';
    });
}

function renderBooksTable(data) {
    var container = document.getElementById('books-table-container');
    var items = data.items || [];
    var total = data.total || 0;
    var page = data.page || 1;
    var size = data.size || _bkTbl.size;
    var pages = data.pages || 0;
    _bkTbl.page = page;
    _bkTbl.pages = pages || 1;

    // 汇总栏
    var summary = document.getElementById('bk-tbl-summary');
    if (summary) {
        summary.innerHTML = '<span>共 <b style="color:var(--text)">' + total + '</b> 条</span>' +
            '<span>第 <b style="color:var(--text)">' + page + '</b> / ' + (pages || 1) + ' 页</span>';
    }

    if (items.length === 0) {
        container.innerHTML = '<div style="padding:32px;text-align:center;color:var(--text3);font-size:13px">暂无数据</div>';
        renderBooksTablePager(total, page, size, pages);
        return;
    }

    var sortIcon = function(col) {
        if (_bkTbl.sortBy !== col) return '';
        return _bkTbl.sortDir === 'asc' ? ' ▲' : ' ▼';
    };
    var sortAttr = function(col) {
        return ' onclick="bkToggleSort(\'' + col + '\')" style="cursor:pointer;user-select:none"';
    };
    var html = '<table style="border-collapse:collapse;width:max-content;min-width:100%;font-size:12px">' +
        '<thead style="position:sticky;top:0;z-index:5;background:var(--card)">' +
        '<tr style="border-bottom:2px solid var(--border)">' +
        '<th' + sortAttr('index') + ' style="padding:8px 10px;text-align:left;min-width:60px">序号' + sortIcon('index') + '</th>' +
        '<th' + sortAttr('title') + ' style="padding:8px 10px;text-align:left;min-width:200px">书名' + sortIcon('title') + '</th>' +
        '<th' + sortAttr('filename') + ' style="padding:8px 10px;text-align:left;min-width:200px">文件名' + sortIcon('filename') + '</th>' +
        '<th' + sortAttr('author') + ' style="padding:8px 10px;text-align:left;min-width:100px">作者' + sortIcon('author') + '</th>' +
        '<th' + sortAttr('protagonist') + ' style="padding:8px 10px;text-align:left;min-width:100px">主角' + sortIcon('protagonist') + '</th>' +
        '<th style="padding:8px 10px;text-align:left;min-width:160px">标签</th>' +
        '<th' + sortAttr('format') + ' style="padding:8px 10px;text-align:left;min-width:70px">格式' + sortIcon('format') + '</th>' +
        '<th' + sortAttr('size') + ' style="padding:8px 10px;text-align:right;min-width:90px">大小' + sortIcon('size') + '</th>' +
        '<th style="padding:8px 10px;text-align:center;min-width:80px">状态</th>' +
        '<th style="padding:8px 10px;text-align:center;min-width:140px">操作</th>' +
        '</tr></thead><tbody>';
    items.forEach(function(b) {
        var name = b.title || '(未命名)';
        var tags = Array.isArray(b.tags) ? b.tags.join(', ') : (b.tags || '');
        var statusText, statusColor;
        if (b.missing === 1) { statusText = '缺失'; statusColor = '#e5535b'; }
        else if (b.scraped === 1) { statusText = '已刮削'; statusColor = '#43e97b'; }
        else { statusText = '未刮削'; statusColor = 'var(--text3)'; }
        html +=
            '<tr style="border-bottom:1px solid var(--border)" onmouseover="this.style.background=\'var(--glass-hover)\'" onmouseout="this.style.background=\'\'">' +
            '<td style="padding:6px 10px;color:var(--text2)">' + (b.index != null ? b.index : '') + '</td>' +
            '<td style="padding:6px 10px;max-width:260px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap" title="' + booksEscapeHTML(name) + '">' +
            booksEscapeHTML(name) + '</td>' +
            '<td style="padding:6px 10px;max-width:260px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;color:var(--text2)" title="' + booksEscapeHTML(b.filename || '') + '">' +
            booksEscapeHTML(b.filename || '') + '</td>' +
            '<td style="padding:6px 10px;color:var(--text2)">' + booksEscapeHTML(b.author || '-') + '</td>' +
            '<td style="padding:6px 10px;color:var(--text2)">' + booksEscapeHTML(b.protagonist || '-') + '</td>' +
            '<td style="padding:6px 10px;max-width:200px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;color:var(--text2)" title="' + booksEscapeHTML(tags) + '">' +
            booksEscapeHTML(tags || '-') + '</td>' +
            '<td style="padding:6px 10px"><span style="font-size:10px;background:var(--glass);padding:1px 6px;border-radius:4px">' +
            booksEscapeHTML((b.format || '-').toUpperCase()) + '</span></td>' +
            '<td style="padding:6px 10px;text-align:right;font-family:ui-monospace,Consolas,monospace;color:var(--text2)">' +
            booksFormatBytes(b.size) + '</td>' +
            '<td style="padding:6px 10px;text-align:center"><span style="color:' + statusColor + ';font-size:11px">' + statusText + '</span></td>' +
            '<td style="padding:6px 10px;text-align:center;white-space:nowrap">' +
            '<button class="btn btn-sm btn-primary" onclick="openBooksEditor(' + b.id + ')" style="font-size:10px;padding:2px 8px">编辑</button> ' +
            '<button class="btn btn-sm btn-danger" onclick="deleteBookFromTable(' + b.id + ')" style="font-size:10px;padding:2px 8px">删除</button>' +
            '</td></tr>';
    });
    html += '</tbody></table>';
    container.innerHTML = html;
    renderBooksTablePager(total, page, size, pages);
}

function renderBooksTablePager(total, page, size, pages) {
    var pager = document.getElementById('books-table-pager');
    if (!pager) return;
    var from = 0, to = 0;
    if (size > 0 && total > 0) {
        from = (page - 1) * size + 1;
        to = Math.min(total, page * size);
    } else if (total > 0) {
        from = 1; to = total;
    }
    var sizeOptions = [50, 100, 200, 0];
    var sizeLabels = {50: '50条/页', 100: '100条/页', 200: '200条/页', 0: '全部'};
    var sizeHtml = sizeOptions.map(function(n) {
        return '<option value="' + n + '"' + (size === n ? ' selected' : '') + '>' + sizeLabels[n] + '</option>';
    }).join('');
    pager.innerHTML =
        '<span style="margin-right:auto">第 ' + from + '-' + to + ' 条，共 ' + total + ' 条</span>' +
        '<button class="btn btn-sm btn-ghost" onclick="changeBooksTablePage(-100)">«</button>' +
        '<button class="btn btn-sm btn-ghost" onclick="changeBooksTablePage(-1)">‹</button>' +
        '<span style="min-width:50px;text-align:center;font-weight:600">' + page + ' / ' + (pages || 1) + '</span>' +
        '<button class="btn btn-sm btn-ghost" onclick="changeBooksTablePage(1)">›</button>' +
        '<button class="btn btn-sm btn-ghost" onclick="changeBooksTablePage(100)">»</button>' +
        '<select id="bk-tbl-perpage" onchange="changeBooksTableSize()" style="padding:4px 6px;border:1px solid var(--border);border-radius:4px;background:var(--bg);color:var(--text);font-size:12px;margin-left:6px">' +
        sizeHtml + '</select>';
}

function bkToggleSort(col) {
    if (_bkTbl.sortBy === col) {
        _bkTbl.sortDir = _bkTbl.sortDir === 'asc' ? 'desc' : 'asc';
    } else {
        _bkTbl.sortBy = col;
        _bkTbl.sortDir = 'asc';
    }
    _bkTbl.page = 1;
    loadBooksTable(false);
}

function deleteBookFromTable(bid) {
    if (!confirm('确定删除该书籍元数据？此操作不可恢复。')) return;
    booksApi('/api/book_meta/' + bid, { method: 'DELETE' }).then(function(data) {
        if (data.error) { booksShowToast('删除失败: ' + data.error, 'error'); return; }
        booksShowToast('删除成功');
        loadBooksTable(false);
    }).catch(function(e) { booksShowToast('删除失败: ' + e.message, 'error'); });
}

function exportBooksTable(format) {
    var params = _bkGetQueryParams();
    delete params.page; delete params.size;
    params.export = format || 'csv';
    var qs = Object.keys(params).map(function(k) {
        return encodeURIComponent(k) + '=' + encodeURIComponent(params[k]);
    }).join('&');
    var url = '/api/book_meta/list' + (qs ? ('?' + qs) : '');
    // 会话认证走 Cookie，直接触发下载
    window.location.href = url;
}

// ============ 清除不存在书籍 ============

function checkMissingBooks() {
    var modal = document.getElementById('books-missing-modal');
    var content = document.getElementById('books-missing-content');
    var countEl = document.getElementById('books-missing-count');
    var selAll = document.getElementById('books-missing-select-all');
    modal.style.display = 'flex';
    selAll.checked = true;
    content.innerHTML = '<div style="padding:20px;text-align:center;color:var(--text3);font-size:12px">检查中...</div>';
    countEl.textContent = '0 条';
    booksApi('/api/book_meta/check_exist', { method: 'POST', body: {} }).then(function(data) {
        if (data.error) {
            content.innerHTML = '<div style="padding:20px;text-align:center;color:#e5535b;font-size:12px">' +
                booksEscapeHTML(data.error) + '</div>';
            return;
        }
        _booksMissingCache = data.missing || [];
        countEl.textContent = _booksMissingCache.length + ' 条';
        if (_booksMissingCache.length === 0) {
            content.innerHTML = '<div style="padding:20px;text-align:center;color:var(--text3);font-size:12px">没有发现不存在的书籍</div>';
            return;
        }
        var html = '';
        _booksMissingCache.forEach(function(m) {
            var name = m.title || m.filename || '(未命名)';
            html +=
                '<label style="display:flex;gap:8px;align-items:center;padding:6px 10px;border-bottom:1px solid var(--border);cursor:pointer;font-size:12px;color:var(--text)" onmouseover="this.style.background=\'var(--glass-hover)\'" onmouseout="this.style.background=\'\'">' +
                '<input type="checkbox" class="bk-missing-cb" value="' + m.id + '" checked onchange="updateMissingSelectedCount()" style="cursor:pointer">' +
                '<span style="color:var(--text3);min-width:40px">#' + m.id + '</span>' +
                '<span style="flex:1;overflow:hidden;text-overflow:ellipsis;white-space:nowrap" title="' + booksEscapeHTML(name) + '">' +
                booksEscapeHTML(name) + '</span>' +
                '</label>';
        });
        content.innerHTML = html;
        updateMissingSelectedCount();
    }).catch(function(e) {
        content.innerHTML = '<div style="padding:20px;text-align:center;color:#e5535b;font-size:12px">检查失败: ' +
            booksEscapeHTML(e.message) + '</div>';
    });
}

function closeBooksMissingModal(e) {
    if (e && e.target !== e.currentTarget) return;
    document.getElementById('books-missing-modal').style.display = 'none';
}

function selectAllMissingBooks(checked) {
    document.querySelectorAll('.bk-missing-cb').forEach(function(cb) { cb.checked = checked; });
    updateMissingSelectedCount();
}

function updateMissingSelectedCount() {
    var cbs = document.querySelectorAll('.bk-missing-cb');
    var selAll = document.getElementById('books-missing-select-all');
    var checked = 0;
    cbs.forEach(function(cb) { if (cb.checked) checked++; });
    if (selAll) selAll.checked = cbs.length > 0 && checked === cbs.length;
}

function deleteMissingBooks() {
    var ids = [];
    document.querySelectorAll('.bk-missing-cb').forEach(function(cb) {
        if (cb.checked) ids.push(parseInt(cb.value, 10));
    });
    if (ids.length === 0) { booksShowToast('请至少选择一条记录', 'error'); return; }
    if (!confirm('确定删除选中的 ' + ids.length + ' 条不存在书籍记录？')) return;
    booksApi('/api/book_meta/batch_delete', { method: 'POST', body: { ids: ids } }).then(function(data) {
        if (data.error) { booksShowToast('删除失败: ' + data.error, 'error'); return; }
        booksShowToast('已删除 ' + data.deleted + ' 条记录');
        closeBooksMissingModal();
        loadBooksTable(false);
    }).catch(function(e) { booksShowToast('删除失败: ' + e.message, 'error'); });
}

// ============ 分词与 AI 分析 ============

function extractBooksWords() {
    if (!_booksEditorId) { booksShowToast('请先选择书籍', 'error'); return; }
    var bid = _booksEditorId;
    var modal = document.getElementById('books-words-modal');
    var info = document.getElementById('books-words-info');
    var content = document.getElementById('books-words-content');
    var selCount = document.getElementById('books-words-selected');
    modal.style.display = 'flex';
    info.textContent = '正在提取高频词...';
    selCount.textContent = '已选 0 个';
    content.innerHTML = '<div style="padding:20px;text-align:center;color:var(--text3);font-size:12px">加载中...</div>';
    _booksWordsCache = [];
    _booksWordsSelected = {};
    var backend = 'jieba';
    try { backend = localStorage.getItem('book_segmenter_backend') || 'jieba'; } catch (e) {}
    booksApi('/api/book_meta/segment', { method: 'POST', body: { bid: bid, backend: backend } })
        .then(function(data) {
            if (data.error) {
                info.textContent = '';
                content.innerHTML = '<div style="padding:20px;text-align:center;color:#e5535b;font-size:12px">' +
                    booksEscapeHTML(data.error) + '</div>';
                return;
            }
            _booksWordsCache = data.words || [];
            var truncatedTip = data.truncated ? '（文本较长已截断，结果可能不完整）' : '';
            info.textContent = '引擎：' + (data.backend || 'jieba') + '，共 ' + _booksWordsCache.length +
                ' 个高频词' + truncatedTip;
            renderBooksWords();
        }).catch(function(e) {
            info.textContent = '';
            content.innerHTML = '<div style="padding:20px;text-align:center;color:#e5535b;font-size:12px">提取失败: ' +
                booksEscapeHTML(e.message) + '</div>';
        });
}

function renderBooksWords() {
    var content = document.getElementById('books-words-content');
    if (_booksWordsCache.length === 0) {
        content.innerHTML = '<div style="padding:20px;text-align:center;color:var(--text3);font-size:12px">未提取到高频词</div>';
        return;
    }
    var html = '';
    _booksWordsCache.forEach(function(w, i) {
        var word = w.word || '';
        var count = w.count || 0;
        var sentences = w.sentences || [];
        var wordKey = 'bk-word-' + i;
        _booksWordsSelected[wordKey] = true;
        html +=
            '<div style="padding:6px 4px;border-bottom:1px solid var(--border);font-size:12px">' +
            '<label style="display:flex;gap:8px;align-items:center;cursor:pointer;color:var(--text)">' +
            '<input type="checkbox" id="' + wordKey + '" checked onchange="updateBooksWordsSelected()" style="cursor:pointer">' +
            '<span style="font-weight:600;min-width:80px">' + booksEscapeHTML(word) + '</span>' +
            '<span style="color:var(--text3);font-size:11px">出现 ' + count + ' 次</span>' +
            (sentences.length > 0 ? '<span onclick="toggleWordSentence(\'' + wordKey + '-s\')" style="color:var(--accent);font-size:11px;cursor:pointer;margin-left:auto">例句</span>' : '') +
            '</label>' +
            (sentences.length > 0 ?
                '<div id="' + wordKey + '-s" style="display:none;padding:4px 28px;color:var(--text2);font-size:11px;line-height:1.6">' +
                sentences.map(function(s) { return '<div>· ' + booksEscapeHTML(s) + '</div>'; }).join('') + '</div>' : '') +
            '</div>';
    });
    content.innerHTML = html;
    updateBooksWordsSelected();
}

function toggleWordSentence(id) {
    var el = document.getElementById(id);
    if (el) el.style.display = el.style.display === 'none' ? 'block' : 'none';
}

function updateBooksWordsSelected() {
    var count = 0;
    _booksWordsCache.forEach(function(w, i) {
        var cb = document.getElementById('bk-word-' + i);
        _booksWordsSelected['bk-word-' + i] = cb ? cb.checked : false;
        if (cb && cb.checked) count++;
    });
    var selCount = document.getElementById('books-words-selected');
    if (selCount) selCount.textContent = '已选 ' + count + ' 个';
}

function closeBooksWordsModal(e) {
    if (e && e.target !== e.currentTarget) return;
    document.getElementById('books-words-modal').style.display = 'none';
}

function aiAnalyzeBooksWords() {
    if (!_booksEditorId) { booksShowToast('编辑器已关闭', 'error'); return; }
    var selectedWords = [];
    _booksWordsCache.forEach(function(w, i) {
        var cb = document.getElementById('bk-word-' + i);
        if (cb && cb.checked) selectedWords.push(w);
    });
    if (selectedWords.length === 0) { booksShowToast('请至少选择一个高频词', 'error'); return; }
    var info = document.getElementById('books-words-info');
    var btn = event && event.target ? event.target : null;
    if (btn) btn.disabled = true;
    info.textContent = 'AI 分析中，请稍候...';
    booksApi('/api/book_meta/ai_analyze', { method: 'POST', body: { words: selectedWords } })
        .then(function(data) {
            if (btn) btn.disabled = false;
            if (data.error) {
                info.textContent = '';
                booksShowToast('AI 分析失败: ' + data.error, 'error');
                return;
            }
            // 填入编辑器对应字段
            if (Array.isArray(data.tags) && data.tags.length > 0) {
                var tagsEl = document.getElementById('bk-ed-tags');
                if (tagsEl) tagsEl.value = data.tags.join(', ');
            }
            if (data.description) {
                var descEl = document.getElementById('bk-ed-description');
                if (descEl) descEl.value = data.description;
            }
            info.textContent = 'AI 分析完成，结果已填入编辑器';
            booksShowToast('AI 分析完成');
            closeBooksWordsModal();
        }).catch(function(e) {
            if (btn) btn.disabled = false;
            info.textContent = '';
            booksShowToast('AI 分析失败: ' + e.message, 'error');
        });
}

// ============ 配置区：分词引擎状态 ============

function checkSegmenterStatus() {
    var status = document.getElementById('books-segmenter-status');
    if (!status) return;
    status.textContent = '正在检查...';
    status.style.color = 'var(--text3)';
    booksApi('/api/admin/segmenter/status').then(function(data) {
        if (data.error) { status.textContent = '检查失败: ' + data.error; status.style.color = '#e5535b'; return; }
        var lines = [];
        var jiebaOk = data.jieba && data.jieba.installed;
        var hanlpOk = data.hanlp && data.hanlp.installed;
        lines.push('jieba: ' + (jiebaOk ? '已安装' : '未安装'));
        lines.push('HanLP: ' + (hanlpOk ? '已安装' : '未安装'));
        if (!jiebaOk && !hanlpOk) {
            lines.push('请到后台扩展服务中安装至少一个分词引擎');
            status.style.color = '#e5535b';
        } else {
            status.style.color = '#43e97b';
        }
        status.textContent = lines.join('；');
    }).catch(function(e) {
        status.textContent = '检查失败: ' + e.message;
        status.style.color = '#e5535b';
    });
}

function saveBooksSegmenterBackend() {
    var sel = document.getElementById('bk-config-segmenter-backend');
    if (!sel) return;
    var backend = sel.value;
    try { localStorage.setItem('book_segmenter_backend', backend); } catch (e) {}
    booksShowToast('已保存默认分词后端: ' + backend);
}

function saveBooksCoverMode() {
    var sel = document.getElementById('bk-config-cover-mode');
    if (!sel) return;
    var mode = sel.value;
    try { localStorage.setItem('book_cover_mode', mode); } catch (e) {}
    booksShowToast('已保存封面生成方式');
}

function saveBooksTitleFilter() {
    var inp = document.getElementById('bk-config-title-filter');
    if (!inp) return;
    var words = inp.value.trim();
    try { localStorage.setItem('book_title_filter_words', words); } catch (e) {}
    var msg = document.getElementById('bk-title-filter-msg');
    if (msg) msg.textContent = '已保存，书城刷新后生效';
    booksShowToast('已保存书名屏蔽词');
}

function loadBooksConfig() {
    try {
        var backend = localStorage.getItem('book_segmenter_backend');
        var selB = document.getElementById('bk-config-segmenter-backend');
        if (selB && backend) selB.value = backend;
        var mode = localStorage.getItem('book_cover_mode');
        var selM = document.getElementById('bk-config-cover-mode');
        if (selM && mode) selM.value = mode;
        var words = localStorage.getItem('book_title_filter_words');
        var inpF = document.getElementById('bk-config-title-filter');
        if (inpF && words) inpF.value = words;
    } catch (e) {}
}
