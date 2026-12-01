/* books_inline.js - 从 books.html 抽取的内联 JS */
/* 抽取时间: 2026-08-04 */
/* 原内联 JS 行数: 724 行 */
/* 注意：保留全局作用域，因 HTML 中 onclick 等内联事件需访问全局函数 */

(function(){
var booksGrid = document.getElementById('books-grid');
var searchInput = document.getElementById('books-search');
var categoryTabs = document.getElementById('category-tabs');
var sortBy = document.getElementById('sort-by');
var sortOrder = document.getElementById('sort-order');
var statusFilter = document.getElementById('status-filter');
var contextMenu = document.getElementById('books-context-menu');

var allBooks = [];
var shelfData = [];
var progressData = {};
var currentCategoryId = 'all';
var contextBookPath = '';
var selectedBooks = new Set();
var addBookRating = 0;

// 服务端分页状态
var currentPage = 1;
var pageSize = 60;
var totalBooks = 0;
var totalPages = 0;

// 双界面状态：shelf（书架）/ library（书库）
var currentMode = 'shelf';

// 书名显示屏蔽：按设置页「书籍管理配置」的屏蔽字符（localStorage: book_title_filter_words）
// 删除书名中的指定字符片段并净化多余分隔符；仅影响显示，不影响真实路径/搜索/排序。
var _bookTitleFilterWords = null;
function getBookTitleFilterWords() {
    if (_bookTitleFilterWords !== null) return _bookTitleFilterWords;
    _bookTitleFilterWords = [];
    try {
        var raw = (localStorage.getItem('book_title_filter_words') || '').trim();
        if (raw) {
            _bookTitleFilterWords = raw.split(/[,，\s]+/).map(function (w) { return w.trim(); })
                .filter(function (w) { return w; });
        }
    } catch (e) {}
    return _bookTitleFilterWords;
}
function applyBookTitleFilter(title) {
    if (!title) return title;
    var words = getBookTitleFilterWords();
    if (!words.length) return title;
    var out = title;
    for (var i = 0; i < words.length; i++) {
        var esc = words[i].replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
        out = out.replace(new RegExp(esc, 'g'), '');
    }
    if (out !== title) {
        // 净化：合并连续分隔符、去除首尾分隔符（. _ - @ 空格），让 www.域名@ 前缀删除后不留残渣
        out = out.replace(/([._\-@\s])\1+/g, '$1');
        out = out.replace(/^[._\-@\s]+|[._\-@\s]+$/g, '');
    }
    return out || title;  // 屏蔽后为空则回退原标题，避免显示空书名
}
var currentGenre = '';
var pendingShelfPath = '';
var shelfAddStatus = '';

function loadBooks(page, skipShelf) {
    currentPage = page || 1;
    var params = new URLSearchParams();
    params.set('page', currentPage);
    params.set('size', pageSize);
    var kw = (searchInput.value || '').trim();
    if (kw) params.set('keyword', kw);
    var sb = sortBy.value || 'title';
    // 服务端仅支持索引列排序；rating/status 为书架派生字段，分页内做客户端排序
    var serverSort = (sb === 'rating' || sb === 'status') ? 'title' : sb;
    params.set('sort', serverSort);
    params.set('order', sortOrder.value || 'asc');
    fetch('/api/books/list?' + params.toString())
    .then(function(r) { if (!r.ok) throw Error('HTTP ' + r.status); return r.json(); })
    .then(function(d) {
        if (d.scanning) { showScanning(); return; }
        hideScanning();
        allBooks = d.items || [];
        totalBooks = d.total || 0;
        totalPages = d.pages || 0;
        if (skipShelf) {
            renderBooks();
        } else {
            loadShelf();
        }
    })
    .catch(function(e) {
        console.error('加载书籍失败:', e);
        allBooks = [];
        totalBooks = 0; totalPages = 0;
        renderBooks();
    });
}

// 索引为空时显示“正在建立索引”遮罩，并轮询扫描进度
var _scanPollTimer = null;
function showScanning() {
    var ov = document.getElementById('books-scanning');
    if (ov) ov.style.display = 'flex';
    if (_scanPollTimer) return;
    pollScan();
}
function hideScanning() {
    var ov = document.getElementById('books-scanning');
    if (ov) ov.style.display = 'none';
    if (_scanPollTimer) { clearInterval(_scanPollTimer); _scanPollTimer = null; }
}
function pollScan() {
    _scanPollTimer = setInterval(function() {
        fetch('/api/book_meta/scan/progress').then(function(r){ return r.json(); }).then(function(d){
            var bar = document.getElementById('books-scan-progress-bar');
            if (bar && d.total) bar.style.width = Math.min(100, Math.round((d.processed || 0) / d.total * 100)) + '%';
            if (d.status === 'done' || d.status === 'failed') {
                hideScanning();
                if (currentMode === 'library') loadLibrary(1);
                else loadBooks(1, false);
            }
        }).catch(function() {});
    }, 1500);
}

// 翻页栏渲染（按钮用 JS 绑定事件，避免 IIFE 作用域下内联 onclick 找不到函数）
function renderPagination() {
    var bar = document.getElementById('books-pagination');
    if (!bar) return;
    if (totalPages <= 1) { bar.innerHTML = ''; return; }
    bar.innerHTML = '<button class="books-page-btn" id="book-prev"' + (currentPage <= 1 ? ' disabled' : '') + '>上一页</button>' +
        '<span class="books-page-info">第 ' + currentPage + ' / ' + totalPages + ' 页（共 ' + totalBooks + ' 本）</span>' +
        '<button class="books-page-btn" id="book-next"' + (currentPage >= totalPages ? ' disabled' : '') + '>下一页</button>' +
        '<span class="books-page-jump"><input type="number" id="book-jump-input" min="1" max="' + totalPages + '" value="' + currentPage + '"><button class="books-page-btn" id="book-jump-btn">跳页</button></span>';
    var prev = document.getElementById('book-prev');
    var next = document.getElementById('book-next');
    var jumpBtn = document.getElementById('book-jump-btn');
    if (prev) prev.addEventListener('click', function() { goBookPage(currentPage - 1); });
    if (next) next.addEventListener('click', function() { goBookPage(currentPage + 1); });
    if (jumpBtn) jumpBtn.addEventListener('click', function() {
        var p = parseInt(document.getElementById('book-jump-input').value, 10);
        if (p >= 1 && p <= totalPages) goBookPage(p);
    });
}
function loadCurrent(page) {
    if (currentMode === 'library') {
        loadLibrary(page || 1);
    } else {
        // 书架分页：已加载书架数据，skipShelf=true 避免重复拉取
        loadBooks(page || 1, true);
    }
}

function goBookPage(p) {
    if (p < 1 || p > totalPages) return;
    loadCurrent(p);
    var grid = document.getElementById('books-grid');
    if (grid) grid.scrollIntoView({ behavior: 'smooth', block: 'start' });
}

// ===== 书库（表格视图）=====
function loadLibrary(page) {
    currentPage = page || 1;
    var params = new URLSearchParams();
    params.set('page', currentPage);
    params.set('size', 50);
    var kw = (searchInput.value || '').trim();
    if (kw) params.set('keyword', kw);
    if (currentGenre) params.set('genre', currentGenre);
    var sb = (document.getElementById('lib-sort-by') || {}).value || 'title';
    var so = (document.getElementById('lib-sort-order') || {}).value || 'asc';
    params.set('sort', sb);
    params.set('order', so);
    fetch('/api/books/list?' + params.toString())
    .then(function(r){ if(!r.ok) throw Error('HTTP '+r.status); return r.json(); })
    .then(function(d){
        if (d.scanning) { showScanning(); return; }
        hideScanning();
        allBooks = d.items || [];
        totalBooks = d.total || 0;
        totalPages = d.pages || 0;
        renderLibraryTable();
    })
    .catch(function(e){
        console.error('加载书库失败:', e);
        allBooks = []; totalBooks = 0; totalPages = 0;
        renderLibraryTable();
    });
}

/* 手机端：长按书库表格行触发「加入书架」（弹出分类选择）。
   通过 touch 事件实现，只在触摸设备生效；桌面端仍用行内按钮。 */
function bindRowLongPress(tr, path) {
    var timer = null, sx = 0, sy = 0;
    tr.addEventListener('contextmenu', function(e) { e.preventDefault(); });
    tr.addEventListener('touchstart', function(e) {
        tr._didLongPress = false;
        var t = e.touches[0];
        sx = t.clientX; sy = t.clientY;
        timer = setTimeout(function() {
            tr._didLongPress = true;
            if (navigator.vibrate) { try { navigator.vibrate(30); } catch (_) {} }
            addToShelf(path);
        }, 550);
    }, { passive: true });
    tr.addEventListener('touchmove', function(e) {
        var t = e.touches[0];
        if (Math.abs(t.clientX - sx) > 8 || Math.abs(t.clientY - sy) > 8) clearTimeout(timer);
    }, { passive: true });
    function cancel() { clearTimeout(timer); }
    tr.addEventListener('touchend', cancel, { passive: true });
    tr.addEventListener('touchcancel', cancel, { passive: true });
}

function renderLibraryTable() {
    var body = document.getElementById('books-table-body');
    if (!body) return;
    if (!allBooks.length) {
        body.innerHTML = '<tr><td colspan="5" class="books-empty-state-cell">暂无书籍</td></tr>';
        renderPagination();
        return;
    }
    body.innerHTML = allBooks.map(function(b){
        var type = b.type || '未分类';
        var title = applyBookTitleFilter(b.title || b.name || '未知书籍');
        var author = b.author || '—';
        var fmt = (b.format || '').toUpperCase();
        return '<tr data-path="' + encodeURIComponent(b.path) + '">' +
            '<td class="col-type"><span class="mq-inner"><span class="cell-type" title="' + escapeHtml(type) + '">' + escapeHtml(type) + '</span></span></td>' +
            '<td class="col-title cell-title" title="' + escapeHtml(title) + '"><span class="mq-inner">' + escapeHtml(title) + '</span></td>' +
            '<td class="col-author"><span class="mq-inner">' + escapeHtml(author) + '</span></td>' +
            '<td class="col-format cell-format"><span class="mq-inner">' + escapeHtml(fmt) + '</span></td>' +
            '<td class="col-action"><button class="books-add-btn" data-add="' + encodeURIComponent(b.path) + '">加入书架</button></td>' +
        '</tr>';
    }).join('');

    var rows = body.querySelectorAll('tr[data-path]');
    rows.forEach(function(tr){
        var path = decodeURIComponent(tr.dataset.path);
        tr.addEventListener('click', function(e){
            if (e.target.closest('.books-add-btn')) return;
            if (tr._didLongPress) { tr._didLongPress = false; return; }  // 长按已处理，吞掉随后的 click
            openReader(path);
        });
        bindRowLongPress(tr, path);
    });
    var btns = body.querySelectorAll('.books-add-btn');
    btns.forEach(function(btn){
        btn.addEventListener('click', function(e){
            e.stopPropagation();
            addToShelf(decodeURIComponent(btn.dataset.add));
        });
    });
    renderPagination();
    setupMobileMarquee();
}

/* 手机端：仅当内容溢出列宽时给单元格加 .mq，触发滚动字幕；桌面端不滚动 */
var _mqResizeBound = false;
function setupMobileMarquee() {
    var isMobile = window.matchMedia('(max-width: 768px)').matches;
    if (!_mqResizeBound) {
        _mqResizeBound = true;
        var t;
        window.addEventListener('resize', function() {
            clearTimeout(t);
            t = setTimeout(setupMobileMarquee, 150);
        });
    }
    var cells = document.querySelectorAll(
        '#books-table-body td.col-type .mq-inner,' +
        '#books-table-body td.col-title .mq-inner,' +
        '#books-table-body td.col-author .mq-inner,' +
        '#books-table-body td.col-format .mq-inner'
    );
    cells.forEach(function(inner) {
        var cell = inner.parentElement;
        cell.classList.remove('mq');
        if (!isMobile) return;
        // 测量自然宽度：临时关闭动画避免干扰
        var prevAnim = inner.style.animation;
        inner.style.animation = 'none';
        var overflow = inner.scrollWidth > cell.clientWidth + 1;
        inner.style.animation = prevAnim;
        if (overflow) cell.classList.add('mq');
    });
}

function populateGenreFilter() {
    var sel = document.getElementById('genre-filter');
    if (!sel) return;
    fetch('/api/books/genres')
    .then(function(r){ return r.json(); })
    .then(function(d){
        var genres = d.genres || [];
        var cur = currentGenre;
        sel.innerHTML = '<option value="">全部类型</option>' + genres.map(function(g){
            return '<option value="' + escapeHtml(g) + '"' + (g === cur ? ' selected' : '') + '>' + escapeHtml(g) + '</option>';
        }).join('');
    })
    .catch(function(){ /* 题材接口失败时保留默认选项 */ });
}

function switchMode(mode) {
    if (mode === currentMode) return;
    currentMode = mode;
    var page = document.querySelector('.books-page');
    if (page) {
        page.classList.toggle('library-mode', mode === 'library');
        page.classList.toggle('plugin-books-source-mode', mode === 'plugin-books-source');
    }
    var tabs = document.getElementById('mode-tabs');
    if (tabs) tabs.querySelectorAll('.books-mode-tab').forEach(function(t){
        t.classList.toggle('active', t.dataset.mode === mode);
    });
    if (mode === 'library') {
        populateGenreFilter();
        loadLibrary(1);
    } else if (mode === 'plugin-books-source') {
        if (window.WaiwuBooks) window.WaiwuBooks.activate();
    } else {
        loadBooks(1, false);
        if (window.WaiwuBooks) window.WaiwuBooks.deactivate();
    }
}

// ===== 加入书架弹窗 =====
function addToShelf(path) {
    pendingShelfPath = path;
    shelfAddStatus = '';
    var sel = document.getElementById('add-shelf-category');
    sel.innerHTML = '<option value="">请选择分类</option>';
    fetch('/api/books/shelf')
    .then(function(r){ if(!r.ok) throw Error('HTTP '+r.status); return r.json(); })
    .then(function(d){
        if (d.success) {
            (d.categories || []).forEach(function(cat){
                var opt = document.createElement('option');
                opt.value = cat.id;
                opt.textContent = cat.name;
                sel.appendChild(opt);
            });
        }
    })
    .catch(function(e){ console.error('加载书架分类失败:', e); });
    document.querySelectorAll('#add-to-shelf-modal .books-status-option').forEach(function(o){
        o.classList.remove('active');
    });
    var err = document.getElementById('add-shelf-error');
    if (err) err.style.display = 'none';
    var modal = document.getElementById('add-to-shelf-modal');
    if (modal) modal.classList.add('active');
}

function selectShelfStatus(status) {
    shelfAddStatus = (shelfAddStatus === status) ? '' : status;
    document.querySelectorAll('#add-to-shelf-modal .books-status-option').forEach(function(o){
        o.classList.toggle('active', o.dataset.status === shelfAddStatus);
    });
}

function confirmAddToShelf() {
    var categoryId = document.getElementById('add-shelf-category').value;
    var err = document.getElementById('add-shelf-error');
    if (!pendingShelfPath) { closeAddToShelfModal(); return; }
    if (!categoryId) {
        if (err) { err.textContent = '请选择分类'; err.style.display = 'block'; }
        return;
    }
    fetch('/api/books/shelf/add', {
        method: 'POST',
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({
            path: pendingShelfPath,
            category_id: categoryId,
            status: shelfAddStatus || null
        })
    })
    .then(function(r){ if(!r.ok) throw Error('HTTP '+r.status); return r.json(); })
    .then(function(d){
        if (d.success) {
            showAlert('已加入书架');
            closeAddToShelfModal();
        } else {
            if (err) { err.textContent = d.error || '加入失败'; err.style.display = 'block'; }
        }
    })
    .catch(function(e){
        console.error('加入书架失败:', e);
        if (err) { err.textContent = '加入失败: ' + e.message; err.style.display = 'block'; }
    });
}

function closeAddToShelfModal() {
    var modal = document.getElementById('add-to-shelf-modal');
    if (modal) modal.classList.remove('active');
    pendingShelfPath = '';
    shelfAddStatus = '';
}

function loadShelf() {
    fetch('/api/books/shelf')
    .then(function(r) { if (!r.ok) throw Error('HTTP ' + r.status); return r.json(); })
    .then(function(d) {
        if (d.success) {
            shelfData = d.categories || [];
            renderCategoryTabs();
            loadProgress();
        }
    })
    .catch(function(e) {
        console.error('加载书架失败:', e);
        shelfData = [];
        renderBooks();
    });
}

function loadProgress() {
    fetch('/api/books/progress/list')
    .then(function(r) { if (!r.ok) throw Error('HTTP ' + r.status); return r.json(); })
    .then(function(d) {
        if (d.success && d.items) {
            d.items.forEach(function(item) {
                progressData[item.path] = item;
            });
        }
        loadBookFavorites();
        renderBooks();
        updateStats();
    })
    .catch(function(e) {
        console.error('加载阅读进度失败:', e);
        renderBooks();
        updateStats();
    });
}

function loadBookFavorites() {
    fetch('/api/favorites?type=book')
    .then(function(r) { return r.json(); })
    .then(function(d) {
        if (d.success) {
            var favoritePaths = (d.items || []).map(function(item) { return item.path; });
            shelfData.forEach(function(cat) {
                (cat.books || []).forEach(function(book) {
                    book.is_favorite = favoritePaths.indexOf(book.path) >= 0;
                });
            });
            renderBooks();
        }
    })
    .catch(function() {});
}

function toggleBookFavorite(path, title, cover) {
    var decodedPath = decodeURIComponent(path);
    fetch('/api/favorites/check?type=book&path=' + encodeURIComponent(decodedPath))
    .then(function(r) { return r.json(); })
    .then(function(d) {
        var isFavorite = d.success && d.is_favorite;
        if (isFavorite) {
            return fetch('/api/favorites/remove', {
                method: 'DELETE',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ type: 'book', path: decodedPath })
            });
        } else {
            return fetch('/api/favorites/add', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({
                    type: 'book',
                    path: decodedPath,
                    title: decodeURIComponent(title),
                    thumbnail: decodeURIComponent(cover)
                })
            });
        }
    })
    .then(function(r) { return r.json(); })
    .then(function(d) {
        if (d.success) {
            loadBookFavorites();
        }
    })
    .catch(function(e) {
        console.error('收藏操作失败:', e);
    });
}

function renderCategoryTabs() {
    var tabs = [];
    var allCount = 0;
    var seen = {};
    shelfData.forEach(function(cat) {
        (cat.books || []).forEach(function(b) {
            if (!seen[b.path]) { seen[b.path] = 1; allCount++; }
        });
    });

    tabs.push({ id: 'all', label: '全部', count: allCount, iconHtml: '' });
    shelfData.forEach(function(cat) {
        tabs.push({ id: cat.id, label: cat.name, count: cat.book_count || 0, iconHtml: (cat.icon || '<img src="/icons/ic_book.svg" alt="" class="icon-sm">') });
    });
    // Vue 化后：tabs 结构数据委托 books.html 内联 Vue 实例（ShelfVueSync），保留 innerHTML 兜底
    if (window.ShelfVueSync && window.ShelfVueSync.setTabs) {
        window.ShelfVueSync.setTabs(tabs, currentCategoryId);
        return;
    }

    var html = '<button class="books-category-tab' + (currentCategoryId === 'all' ? ' active' : '') + '" data-category-id="all">' +
        '全部 <span class="tab-count">' + allCount + '</span></button>';

    shelfData.forEach(function(cat) {
        html += '<button class="books-category-tab' + (currentCategoryId === cat.id ? ' active' : '') + '" data-category-id="' + cat.id + '">' +
            (cat.icon || '<img src="/icons/ic_book.svg" alt="" class="icon-sm">') + ' ' + cat.name + ' <span class="tab-count">' + (cat.book_count || 0) + '</span></button>';
    });

    categoryTabs.innerHTML = html;
}

function getBookShelfInfo(path) {
    for (var i = 0; i < shelfData.length; i++) {
        var cat = shelfData[i];
        var books = cat.books || [];
        for (var j = 0; j < books.length; j++) {
            if (books[j].path === path) {
                return {
                    category: cat,
                    book: books[j]
                };
            }
        }
    }
    return null;
}

function getBooksInCategory(categoryId) {
    if (categoryId === 'all') {
        var shelfMap = {};
        shelfData.forEach(function(cat) {
            (cat.books || []).forEach(function(book) {
                shelfMap[book.path] = { ...book, categoryName: cat.name };
            });
        });
        // 仅展示已加入书架的书籍，不再混入书库全集（未加入书架的书不应出现在书架界面）
        return Object.keys(shelfMap).map(function(p) { return shelfMap[p]; });
    }
    var cat = shelfData.find(function(c) { return c.id === categoryId; });
    return cat ? (cat.books || []).map(function(book) {
        return { ...book, categoryName: cat.name };
    }) : [];
}

function renderBooks() {
    var shelfBooks = getBooksInCategory(currentCategoryId);
    var filtered = shelfBooks;

    var keyword = (searchInput.value || '').trim().toLowerCase();
    // 书架（含“全部”）均基于书架子集做客户端关键词过滤
    if (keyword) {
        filtered = filtered.filter(function(b) {
            var bookInfo = allBooks.find(function(ab) { return ab.path === b.path; });
            var title = b.title || (bookInfo ? bookInfo.name : '') || '';
            return title.toLowerCase().includes(keyword);
        });
    }

    var statusVal = statusFilter.value;
    if (statusVal) {
        filtered = filtered.filter(function(b) {
            return b.status === statusVal;
        });
    }

    var sb = sortBy.value;
    var so = sortOrder.value;
    // “全部”视图且排序为索引列（title/modified）时，服务端已排好序，跳过客户端排序；
    // 仅分类视图，或排序为书架派生字段（rating/status）时做客户端排序
    var needClientSort = (currentCategoryId !== 'all') || (sb === 'rating' || sb === 'status');
    if (needClientSort) {
    filtered.sort(function(a, b) {
        var valA, valB;
        switch (sb) {
            case 'title':
                valA = a.title || '';
                valB = b.title || '';
                break;
            case 'rating':
                valA = a.rating || 0;
                valB = b.rating || 0;
                break;
            case 'status':
                var statusOrder = { '在读': 0, '想读': 1, '已读': 2 };
                valA = statusOrder[a.status] !== undefined ? statusOrder[a.status] : 3;
                valB = statusOrder[b.status] !== undefined ? statusOrder[b.status] : 3;
                break;
            case 'modified':
            default:
                valA = a.added_at || '';
                valB = b.added_at || '';
                break;
        }
        if (typeof valA === 'string' && typeof valB === 'string') {
            return so === 'asc' ? valA.localeCompare(valB) : valB.localeCompare(valA);
        }
        return so === 'asc' ? valA - valB : valB - valA;
    });
    }

    if (!filtered.length) {
        booksGrid.innerHTML = '<div class="books-empty-state"><div class="books-empty-icon"><img src="/icons/ic_book.svg" alt="" class="icon-xl"></div><div class="books-empty-text">' + (currentCategoryId === 'all' ? '暂无书籍，请点击右上角添加' : '该分类暂无书籍') + '</div></div>';
        return;
    }

    booksGrid.innerHTML = filtered.map(function(b) {
        var bookInfo = allBooks.find(function(ab) { return ab.path === b.path; });
        var title = applyBookTitleFilter(b.title || (bookInfo ? bookInfo.name : '') || '未知书籍');
        // 封面优先级：书架条目自带 cover（外部书院下载直显） > 书库索引 cover > 随机占位
        var cover = b.cover || (bookInfo ? bookInfo.cover : '') || getRandomBookCover(title);
        var rating = b.rating || 0;
        var status = b.status || '';
        var progress = progressData[b.path];

        var ratingStars = '';
        if (rating > 0) {
            var starIcon = '<img src="/icons/ic_star.svg" alt="" class="icon-sm">';
            ratingStars = starIcon.repeat(rating);
        }

        var statusBadge = '';
        var statusText = '';
        var statusClass = '';
        if (status === '已读') {
            statusBadge = '<div class="books-status-badge books-status-read">已读</div>';
            statusText = '已读';
            statusClass = 'books-status-read';
        } else if (status === '在读') {
            statusBadge = '<div class="books-status-badge books-status-reading">在读</div>';
            statusText = '在读';
            statusClass = 'books-status-reading';
        } else if (status === '想读') {
            statusBadge = '<div class="books-status-badge books-status-want">想读</div>';
            statusText = '想读';
            statusClass = 'books-status-want';
        }

        var progressHtml = '';
        if (progress && progress.chapter !== undefined) {
            // 进度条：优先全书真实百分比（SQL 阅读记录），否则按章节数粗估
            var rp = (progress.percent !== undefined && progress.percent !== null)
                ? Math.max(0, Math.min(100, progress.percent))
                : Math.min(100, progress.chapter * 10);
            progressHtml = '<div class="books-progress-bar"><div class="books-progress-fill" style="width:' + rp + '%"></div></div>';
        }

        return '<div class="books-card" data-path="' + encodeURIComponent(b.path) + '" oncontextmenu="showBooksContextMenu(event, \'' + encodeURIComponent(b.path) + '\'); return false;">' +
            '<div class="books-cover">' +
                '<img src="' + cover + '" alt="" loading="lazy" onerror="this.onerror=null;this.src=\'' + getRandomBookCover(title) + '\'">' +
                statusBadge +
                progressHtml +
            '</div>' +
            '<div class="books-title-text" title="' + escapeHtml(title) + '">' + escapeHtml(title) + '</div>' +
            '<div class="books-card-meta">' +
                (ratingStars ? '<span class="books-rating">' + ratingStars + '</span>' : '') +
                (statusText ? '<span class="books-status-text">' + statusText + '</span>' : '') +
            '</div>' +
        '</div>';
    }).join('');

    var cards = booksGrid.querySelectorAll('.books-card');
    cards.forEach(function(card) {
        card.addEventListener('click', function() {
            openReader(decodeURIComponent(card.dataset.path));
        });
    });

    // 书架（含“全部”）均基于书架子集渲染，不依赖书库服务端分页
    var bar = document.getElementById('books-pagination');
    if (bar) bar.innerHTML = '';
}

function openReader(path) {
    // 打开前检查物理文件；缺失时由用户确认后清理元数据（防误删，磁盘文件不动）
    PcloudUtils.handleMissingSource({
        kind: 'book',
        api: 'books',
        path: path,
        proceed: function() { location.href = '/reader?book=' + encodeURIComponent(path); },
        refresh: function() { loadCurrent(currentPage); }
    });
}

function updateStats() {
    var total = 0;
    var seen = {};
    shelfData.forEach(function(cat) {
        (cat.books || []).forEach(function(b) {
            if (!seen[b.path]) { seen[b.path] = 1; total++; }
        });
    });
    var read = 0;
    var reading = 0;
    var want = 0;

    shelfData.forEach(function(cat) {
        var books = cat.books || [];
        books.forEach(function(book) {
            if (book.status === '已读') read++;
            else if (book.status === '在读') reading++;
            else if (book.status === '想读') want++;
        });
    });

    document.getElementById('stat-total').textContent = total;
    document.getElementById('stat-read').textContent = read;
    document.getElementById('stat-reading').textContent = reading;
    document.getElementById('stat-want').textContent = want;

    var allBtn = categoryTabs.querySelector('.books-category-tab[data-category-id="all"] .tab-count');
    if (allBtn) allBtn.textContent = total;
    // Vue 化后：计数同步 books.html 内联 Vue 实例
    if (window.ShelfVueSync && window.ShelfVueSync.updateCount) {
        window.ShelfVueSync.updateCount('all', total);
    }
}

function setActiveCategory(categoryId) {
    currentCategoryId = categoryId;
    // Vue 化后：激活态委托 books.html 内联 Vue 实例，保证外部点击后 Vue 高亮同步
    if (window.ShelfVueSync && window.ShelfVueSync.setActive) {
        window.ShelfVueSync.setActive(categoryId);
    }
    var tabs = categoryTabs.querySelectorAll('.books-category-tab');
    tabs.forEach(function(t) {
        t.classList.toggle('active', t.dataset.categoryId === categoryId);
    });
    if (categoryId === 'all') {
        loadBooks(1, true);
    } else {
        renderBooks();
    }
}

function showCreateCategoryModal() {
    document.getElementById('category-name-input').value = '';
    document.getElementById('category-icon-input').value = '';
    document.getElementById('category-error').style.display = 'none';
    document.getElementById('create-category-modal').classList.add('active');
}

function closeCreateCategoryModal() {
    document.getElementById('create-category-modal').classList.remove('active');
}

function createCategory() {
    var name = document.getElementById('category-name-input').value.trim();
    var icon = document.getElementById('category-icon-input').value.trim();

    if (!name) {
        document.getElementById('category-error').textContent = '请输入分类名称';
        document.getElementById('category-error').style.display = 'block';
        return;
    }

    fetch('/api/books/shelf/category', {
        method: 'POST',
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({name: name, icon: icon})
    })
    .then(function(r) { if (!r.ok) throw Error('HTTP ' + r.status); return r.json(); })
    .then(function(d) {
        if (d.success) {
            showAlert('分类创建成功');
            closeCreateCategoryModal();
            loadShelf();
        } else {
            document.getElementById('category-error').textContent = d.error || '创建失败';
            document.getElementById('category-error').style.display = 'block';
        }
    })
    .catch(function(e) {
        console.error('创建分类失败:', e);
        document.getElementById('category-error').textContent = '创建失败: ' + e.message;
        document.getElementById('category-error').style.display = 'block';
    });
}

function showAddBookModal() {
    selectedBooks.clear();
    addBookRating = 0;
    document.getElementById('add-book-search').value = '';
    document.getElementById('add-book-status').value = '';
    document.getElementById('add-book-error').style.display = 'none';
    document.getElementById('add-book-modal').classList.add('active');

    document.querySelectorAll('.books-status-option').forEach(function(opt) {
        opt.classList.remove('active');
    });
    setAddBookRating(0);

    var categorySelect = document.getElementById('add-book-category');
    categorySelect.innerHTML = '<option value="">请选择分类</option>';
    shelfData.forEach(function(cat) {
        var opt = document.createElement('option');
        opt.value = cat.id;
        opt.textContent = cat.name;
        categorySelect.appendChild(opt);
    });

    renderAddBookList();
}

function closeAddBookModal() {
    document.getElementById('add-book-modal').classList.remove('active');
    selectedBooks.clear();
}

function selectAddBookStatus(status) {
    var current = document.getElementById('add-book-status').value;
    document.getElementById('add-book-status').value = current === status ? '' : status;
    
    document.querySelectorAll('.books-status-option').forEach(function(opt) {
        opt.classList.toggle('active', opt.dataset.status === status && current !== status);
    });
}

function setAddBookRating(rating) {
    addBookRating = rating;
    var stars = document.querySelectorAll('#add-book-rating .books-rating-star');
    stars.forEach(function(star, index) {
        star.classList.toggle('active', index < rating);
        star.classList.toggle('inactive', index >= rating);
    });
}

function renderAddBookList() {
    var keyword = (document.getElementById('add-book-search').value || '').trim();
    var shelfPaths = new Set();
    shelfData.forEach(function(cat) {
        (cat.books || []).forEach(function(book) {
            shelfPaths.add(book.path);
        });
    });

    // 改为服务端关键词搜索（避免把全量书籍拉进内存）
    var url = '/api/books/list?page=1&size=200' + (keyword ? '&keyword=' + encodeURIComponent(keyword) : '');
    fetch(url)
    .then(function(r) { if (!r.ok) throw Error('HTTP ' + r.status); return r.json(); })
    .then(function(d) {
        var books = d.items || [];
        var filtered = books.filter(function(b) { return !shelfPaths.has(b.path); });
        if (!filtered.length) {
            document.getElementById('add-book-list').innerHTML = '<div style="padding:20px;text-align:center;color:var(--text3);font-size:13px;">' + (keyword ? '未找到匹配书籍' : '所有书籍都已添加到书架中') + '</div>';
            return;
        }
        document.getElementById('add-book-list').innerHTML = filtered.map(function(b) {
            var cover = b.cover || getRandomBookCover(b.name || '');
            var selected = selectedBooks.has(b.path);
            return '<div class="add-book-item' + (selected ? ' selected' : '') + '" data-path="' + b.path + '" onclick="toggleSelectAddBook(\'' + b.path + '\')">' +
                '<input type="checkbox" class="add-book-checkbox"' + (selected ? ' checked' : '') + ' onchange="toggleSelectAddBook(\'' + b.path + '\')">' +
                '<div class="add-book-cover">' +
                    '<img src="' + cover + '" alt="" loading="lazy" onerror="this.onerror=null;this.src=\'' + getRandomBookCover(b.name || '') + '\'">' +
                '</div>' +
                '<div class="add-book-info">' +
                    '<div class="add-book-name" title="' + (b.name || '') + '">' + (b.name || '') + '</div>' +
                    '<div class="add-book-path">' + (b.path || '') + '</div>' +
                '</div>' +
            '</div>';
        }).join('');
    })
    .catch(function(e) {
        console.error('加载可选书籍失败:', e);
        document.getElementById('add-book-list').innerHTML = '<div style="padding:20px;text-align:center;color:#e5535b;font-size:13px;">加载失败</div>';
    });
}

function toggleSelectAddBook(path) {
    if (selectedBooks.has(path)) {
        selectedBooks.delete(path);
    } else {
        selectedBooks.add(path);
    }
    renderAddBookList();
}

function confirmAddBooks() {
    if (selectedBooks.size === 0) {
        document.getElementById('add-book-error').textContent = '请选择要添加的书籍';
        document.getElementById('add-book-error').style.display = 'block';
        return;
    }

    var categoryId = document.getElementById('add-book-category').value;
    if (!categoryId) {
        document.getElementById('add-book-error').textContent = '请选择目标分类';
        document.getElementById('add-book-error').style.display = 'block';
        return;
    }

    var status = document.getElementById('add-book-status').value;
    var rating = addBookRating;

    var count = 0;
    var total = selectedBooks.size;

    selectedBooks.forEach(function(path) {
        fetch('/api/books/shelf/add', {
            method: 'POST',
            headers: {'Content-Type': 'application/json'},
            body: JSON.stringify({
                path: path,
                category_id: categoryId,
                rating: rating || null,
                status: status || null
            })
        })
        .then(function() { count++; })
        .catch(function() { count++; })
        .finally(function() {
            if (count >= total) {
                showAlert('已添加 ' + total + ' 本书籍');
                closeAddBookModal();
                loadShelf();
            }
        });
    });
}

function showBooksContextMenu(e, path) {
    contextBookPath = decodeURIComponent(path);
    e.preventDefault();
    contextMenu.style.left = e.pageX + 'px';
    contextMenu.style.top = e.pageY + 'px';
    contextMenu.classList.add('active');
}

function openBookFromMenu() {
    contextMenu.classList.remove('active');
    openReader(contextBookPath);
}

function editBookStatusFromMenu() {
    contextMenu.classList.remove('active');
    showEditBookStatusModal(contextBookPath);
}

function removeBookFromShelfMenu() {
    contextMenu.classList.remove('active');
    showConfirm('确定要从书架移除这本书吗？', function() {
        fetch('/api/books/shelf/remove', {
            method: 'DELETE',
            headers: {'Content-Type': 'application/json'},
            body: JSON.stringify({path: contextBookPath})
        })
        .then(function(r) { if (!r.ok) throw Error('HTTP ' + r.status); return r.json(); })
        .then(function(d) {
            if (d.success) {
                showAlert('已从书架移除');
                loadShelf();
            } else {
                showAlert(d.error || '移除失败');
            }
        })
        .catch(function(e) {
            console.error('移除书籍失败:', e);
            showAlert('移除失败: ' + e.message);
        });
    }, '确认移除');
}

function showEditBookStatusModal(path) {
    var shelfInfo = getBookShelfInfo(path);
    if (!shelfInfo) {
        showAlert('书籍不在书架中');
        return;
    }

    var book = shelfInfo.book;
    addBookRating = book.rating || 0;
    document.getElementById('add-book-status').value = book.status || '';
    document.getElementById('add-book-error').style.display = 'none';

    var categorySelect = document.getElementById('add-book-category');
    categorySelect.innerHTML = '<option value="">请选择分类</option>';
    shelfData.forEach(function(cat) {
        var opt = document.createElement('option');
        opt.value = cat.id;
        opt.textContent = cat.name;
        if (cat.id === shelfInfo.category.id) {
            opt.selected = true;
        }
        categorySelect.appendChild(opt);
    });

    document.querySelectorAll('.books-status-option').forEach(function(opt) {
        opt.classList.toggle('active', opt.dataset.status === book.status);
    });
    setAddBookRating(book.rating || 0);

    document.querySelectorAll('.add-book-item').forEach(function(item) {
        item.style.display = 'none';
    });

    var modal = document.getElementById('add-book-modal');
    var title = modal.querySelector('.books-modal-title');
    var saveBtn = modal.querySelector('.books-modal-btn-save');
    
    title.textContent = '编辑书籍状态';
    saveBtn.textContent = '保存';
    saveBtn.onclick = function() { saveBookStatus(path); };

    document.getElementById('add-book-search').value = '';
    document.getElementById('add-book-list').innerHTML = '<div style="padding:20px;text-align:center;color:var(--text3);font-size:13px;">正在编辑书籍状态</div>';
    
    modal.classList.add('active');
}

function saveBookStatus(path) {
    var categoryId = document.getElementById('add-book-category').value;
    var status = document.getElementById('add-book-status').value;
    var rating = addBookRating;

    if (!categoryId) {
        document.getElementById('add-book-error').textContent = '请选择分类';
        document.getElementById('add-book-error').style.display = 'block';
        return;
    }

    fetch('/api/books/shelf/add', {
        method: 'POST',
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({
            path: path,
            category_id: categoryId,
            rating: rating || null,
            status: status || null
        })
    })
    .then(function(r) { if (!r.ok) throw Error('HTTP ' + r.status); return r.json(); })
    .then(function(d) {
        if (d.success) {
            showAlert('状态更新成功');
            closeAddBookModal();
            loadShelf();
        } else {
            document.getElementById('add-book-error').textContent = d.error || '保存失败';
            document.getElementById('add-book-error').style.display = 'block';
        }
    })
    .catch(function(e) {
        console.error('保存状态失败:', e);
        document.getElementById('add-book-error').textContent = '保存失败: ' + e.message;
        document.getElementById('add-book-error').style.display = 'block';
    });
}

function escapeHtml(s) {
    if (s == null) return '';
    return String(s).replace(/[&<>"']/g, function(ch) {
        var map = { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' };
        return map[ch];
    });
}

var BOOK_COVERS = [
    '/icons/book_cover_modern.svg'
];

function getRandomBookCover(title) {
    return BOOK_COVERS[0];
}

searchInput.addEventListener('keydown', function(e) {
    if (e.key === 'Enter') loadCurrent(1);
});
searchInput.addEventListener('input', debounce(function() { loadCurrent(1); }, 300));

categoryTabs.addEventListener('click', function(e) {
    var tab = e.target.closest('.books-category-tab');
    if (tab) {
        setActiveCategory(tab.dataset.categoryId);
    }
});

sortBy.addEventListener('change', function() { loadCurrent(1); });
sortOrder.addEventListener('change', function() { loadCurrent(1); });
statusFilter.addEventListener('change', renderBooks);

// 书架 / 书库 主 Tab 切换
var modeTabs = document.getElementById('mode-tabs');
if (modeTabs) {
    modeTabs.addEventListener('click', function(e) {
        var tab = e.target.closest('.books-mode-tab');
        if (tab) switchMode(tab.dataset.mode);
    });
}

// 书库：类型筛选 + 排序
var genreFilter = document.getElementById('genre-filter');
if (genreFilter) {
    genreFilter.addEventListener('change', function() {
        currentGenre = genreFilter.value;
        if (currentMode === 'library') loadLibrary(1);
    });
}
var libSortBy = document.getElementById('lib-sort-by');
var libSortOrder = document.getElementById('lib-sort-order');
if (libSortBy) libSortBy.addEventListener('change', function() { if (currentMode === 'library') loadLibrary(1); });
if (libSortOrder) libSortOrder.addEventListener('change', function() { if (currentMode === 'library') loadLibrary(1); });

// 加入书架弹窗：点击遮罩关闭
var addShelfModal = document.getElementById('add-to-shelf-modal');
if (addShelfModal) {
    addShelfModal.addEventListener('click', function(e) {
        if (e.target === addShelfModal) closeAddToShelfModal();
    });
}

document.getElementById('add-book-search').addEventListener('input', renderAddBookList);

var ratingStars = document.getElementById('add-book-rating');
if (ratingStars) {
    ratingStars.addEventListener('click', function(e) {
        var star = e.target.closest('.books-rating-star');
        if (star) {
            var rating = parseInt(star.dataset.rating);
            setAddBookRating(rating);
        }
    });
}

document.addEventListener('click', function(e) {
    if (!contextMenu.contains(e.target)) {
        contextMenu.classList.remove('active');
    }
});

document.getElementById('create-category-modal').addEventListener('click', function(e) {
    if (e.target === document.getElementById('create-category-modal')) {
        closeCreateCategoryModal();
    }
});

document.getElementById('add-book-modal').addEventListener('click', function(e) {
    if (e.target === document.getElementById('add-book-modal')) {
        closeAddBookModal();
    }
});

function debounce(fn, delay) {
    var timer;
    return function(...args) {
        clearTimeout(timer);
        timer = setTimeout(function() { fn(...args); }, delay);
    };
}

// 供外部书院等模块在下载完成后刷新书架（IIFE 内函数的外部句柄）
window.BooksShelf = { refresh: loadShelf };

loadBooks(1, false);
})();
