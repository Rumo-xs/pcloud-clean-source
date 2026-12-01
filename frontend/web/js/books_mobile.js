/* books_mobile.js - 书城移动端独立逻辑 */
(function() {
    'use strict';

    var allBooks = [];       // /api/books/list items
    var shelfData = [];      // /api/books/shelf categories
    var progressData = {};   // 阅读进度
    var currentCategoryId = 'all';
    var contextPath = '';    // 操作菜单当前书籍

    var $ = function(id) { return document.getElementById(id); };
    window.toggleBooksMobileFilters = function() {
        var open = document.body.classList.toggle('bm-filters-open');
        var btn = $('bm-mobile-filter-toggle');
        if (btn) {
            btn.setAttribute('aria-expanded', String(open));
            btn.classList.toggle('active', open);
        }
    };
    function esc(s) {
        return String(s == null ? '' : s).replace(/[&<>"']/g, function(c) {
            return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c];
        });
    }
    function toast(msg) {
        var t = document.getElementById('bm-toast');
        if (!t) { t = document.createElement('div'); t.id = 'bm-toast'; t.style.cssText = 'position:fixed;left:50%;bottom:90px;transform:translateX(-50%);background:rgba(0,0,0,0.8);color:#fff;padding:10px 18px;border-radius:999px;font-size:14px;z-index:400;transition:opacity .3s;'; document.body.appendChild(t); }
        t.textContent = msg; t.style.opacity = '1';
        clearTimeout(t._tm); t._tm = setTimeout(function() { t.style.opacity = '0'; }, 1800);
    }

    // 打开阅读器前检查物理文件；缺失时由用户确认后清理元数据（防误删，磁盘文件不动）
    function openBookWithCheck(path) {
        PcloudUtils.handleMissingSource({
            kind: 'book',
            api: 'books',
            path: path,
            proceed: function() { location.href = '/reader?book=' + encodeURIComponent(path); },
            refresh: function() { loadAll(); }
        });
    }

    // ===== 数据加载 =====
    function loadAll() {
        Promise.all([
            fetch('/api/books/list?page=1&size=200').then(function(r) { return r.json(); }),
            fetch('/api/books/shelf').then(function(r) { return r.json(); }),
            fetch('/api/books/progress/list').then(function(r) { return r.json(); }),
            fetch('/api/favorites?type=book').then(function(r) { return r.json(); })
        ]).then(function(res) {
            allBooks = res[0].items || [];
            shelfData = res[1].categories || [];
            (res[2].items || []).forEach(function(it) { progressData[it.path] = it; });
            var faves = (res[3].items || []).map(function(it) { return it.path; });
            shelfData.forEach(function(cat) {
                (cat.books || []).forEach(function(b) { b.is_favorite = faves.indexOf(b.path) >= 0; });
            });
            renderTabs();
            renderGrid();
        }).catch(function(e) { $('bm-grid').innerHTML = '<div class="bm-loading">加载失败</div>'; });
    }

    function allShelfBooks() {
        var map = {};
        shelfData.forEach(function(cat) {
            (cat.books || []).forEach(function(b) { map[b.path] = b; });
        });
        return Object.keys(map).map(function(p) { return map[p]; });
    }

    function filteredBooks() {
        var list = currentCategoryId === 'all' ? allShelfBooks() : (shelfData.find(function(c) { return c.id === currentCategoryId; }) || {}).books || [];
        var kw = ($('bm-search').value || '').trim().toLowerCase();
        var st = $('bm-status').value;
        if (kw) list = list.filter(function(b) {
            var info = allBooks.find(function(a) { return a.path === b.path; });
            var t = b.title || (info ? info.name : '') || '';
            return t.toLowerCase().indexOf(kw) >= 0;
        });
        if (st) list = list.filter(function(b) { return b.status === st; });
        var sb = $('bm-sort').value;
        var order = { 'title': 0, 'rating': 1, 'status': 2, 'added': 3 }[sb] || 0;
        var sorder = { '在读': 0, '想读': 1, '已读': 2 };
        list.sort(function(a, b) {
            var va, vb;
            if (order === 0) { va = a.title || ''; vb = b.title || ''; }
            else if (order === 1) { va = a.rating || 0; vb = b.rating || 0; }
            else if (order === 2) { va = sorder[a.status] !== undefined ? sorder[a.status] : 3; vb = sorder[b.status] !== undefined ? sorder[b.status] : 3; }
            else { va = a.added_at || ''; vb = b.added_at || ''; }
            return typeof va === 'string' ? va.localeCompare(vb) : va - vb;
        });
        return list;
    }

    // ===== 渲染 =====
    function renderTabs() {
        var allCount = 0, seen = {};
        shelfData.forEach(function(cat) { (cat.books || []).forEach(function(b) { if (!seen[b.path]) { seen[b.path] = 1; allCount++; } }); });
        var html = '<button class="bm-tab' + (currentCategoryId === 'all' ? ' active' : '') + '" data-id="all">全部 <span class="ct">' + allCount + '</span></button>';
        shelfData.forEach(function(cat) {
            html += '<button class="bm-tab' + (currentCategoryId === cat.id ? ' active' : '') + '" data-id="' + cat.id + '">' + esc(cat.name) + ' <span class="ct">' + (cat.book_count || 0) + '</span></button>';
        });
        html += '<button class="bm-tab" data-newcat="1">＋ 新建</button>';
        $('bm-tabs').innerHTML = html;
    }

    function renderGrid() {
        var list = filteredBooks();
        var grid = $('bm-grid');
        if (!list.length) {
            grid.innerHTML = '<div class="bm-empty"><img src="/icons/ic_book.svg" alt="" style="width:56px;height:56px;"><div>暂无书籍，点击右下角 + 添加</div></div>';
            return;
        }
        grid.innerHTML = list.map(function(b) {
            var info = allBooks.find(function(a) { return a.path === b.path; });
            var title = b.title || (info ? info.name : '') || '未知书籍';
            // 封面优先级：书架条目自带 cover（外部书院下载直显） > 书库索引 cover > 占位
            var cover = b.cover || (info ? info.cover : '') || '/icons/book_cover_modern.svg';
            var rating = b.rating || 0;
            var status = b.status || '';
            var progress = progressData[b.path];
            var badge = '';
            if (status === '已读') badge = '<div class="bm-badge read">已读</div>';
            else if (status === '在读') badge = '<div class="bm-badge reading">在读</div>';
            else if (status === '想读') badge = '<div class="bm-badge want">想读</div>';
            var stars = rating > 0 ? '★'.repeat(rating) : '';
            // 进度条：优先全书真实百分比（SQL 阅读记录），否则按章节数粗估
            var rp = progress && progress.percent !== undefined && progress.percent !== null ? Math.max(0, Math.min(100, progress.percent)) : Math.min(100, (progress ? progress.chapter : 0) * 10);
            var prog = progress && progress.chapter !== undefined ? '<div class="bm-progress"><div class="bm-progress-fill" style="width:' + rp + '%"></div></div>' : '';
            return '<div class="bm-card" data-path="' + esc(b.path) + '">' +
                '<div class="bm-cover"><img src="' + esc(cover) + '" alt="" loading="lazy" onerror="this.src=\'/icons/book_cover_modern.svg\'">' + badge + prog + '</div>' +
                '<div class="bm-more" data-more="1">⋯</div>' +
                '<div class="bm-title-text">' + esc(title) + '</div>' +
                '<div class="bm-meta">' + (stars ? '<span style="color:var(--bm-warning)">' + stars + '</span>' : '') + (status ? '<span>' + esc(status) + '</span>' : '') + '</div>' +
                '</div>';
        }).join('');
    }

    // 事件委派
    $('bm-grid').addEventListener('click', function(e) {
        var card = e.target.closest('.bm-card');
        if (!card) return;
        var path = card.dataset.path;
        if (e.target.closest('[data-more]')) {
            contextPath = path;
            openSheet();
            return;
        }
        openBookWithCheck(path);
    });

    $('bm-tabs').addEventListener('click', function(e) {
        var tab = e.target.closest('.bm-tab');
        if (!tab) return;
        if (tab.dataset.newcat) { openCatModal(); return; }
        currentCategoryId = tab.dataset.id;
        renderTabs();
        renderGrid();
    });

    // 搜索/筛选
    $('bm-search').addEventListener('input', debounce(function() {
        if (currentMode === 'library') loadLibrary();
        else if (currentMode === 'audio') renderAudio();
        else renderGrid();
    }, 300));
    $('bm-status').addEventListener('change', renderGrid);
    $('bm-sort').addEventListener('change', renderGrid);

    // ===== 底部操作菜单 =====
    function openSheet() { $('bm-sheet').classList.add('open'); $('bm-mask').classList.add('open'); }
    function closeSheet() { $('bm-sheet').classList.remove('open'); $('bm-mask').classList.remove('open'); }
    $('bm-sheet').addEventListener('click', function(e) {
        var act = e.target.dataset.act;
        if (!act) return;
        closeSheet();
        if (act === 'cancel') return;
        if (act === 'open') { openBookWithCheck(contextPath); }
        else if (act === 'edit') { openStatusModal(); }
        else if (act === 'remove') { removeFromShelf(); }
        else if (act === 'favorite') { toggleFavorite(); }
    });
    $('bm-mask').addEventListener('click', closeSheet);

    // ===== 收藏 =====
    function toggleFavorite() {
        var book = findShelfBook(contextPath);
        var title = book ? (book.title || '') : '';
        var info = allBooks.find(function(a) { return a.path === contextPath; });
        var cover = info ? info.cover : '';
        var isFav = book && book.is_favorite;
        var url = isFav ? '/api/favorites/remove' : '/api/favorites/add';
        var method = isFav ? 'DELETE' : 'POST';
        fetch(url, { method: method, headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ type: 'book', path: contextPath, title: title, thumbnail: cover }) })
            .then(function(r) { return r.json(); })
            .then(function(d) { if (d.success) { toast(isFav ? '已取消收藏' : '已收藏'); loadAll(); } });
    }

    function findShelfBook(path) {
        for (var i = 0; i < shelfData.length; i++) {
            var b = (shelfData[i].books || []).find(function(x) { return x.path === path; });
            if (b) return b;
        }
        return null;
    }

    // ===== 从书架移除 =====
    function removeFromShelf() {
        if (!confirm('确定从书架移除这本书吗？')) return;
        fetch('/api/books/shelf/remove', { method: 'DELETE', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ path: contextPath }) })
            .then(function(r) { return r.json(); })
            .then(function(d) { if (d.success) { toast('已移除'); loadAll(); } });
    }

    // ===== 创建分类 =====
    function openCatModal() { $('bm-cat-modal').classList.add('open'); }
    var catModal = $('bm-cat-modal');
    catModal.addEventListener('click', function(e) {
        if (e.target.dataset.close) catModal.classList.remove('open');
    });
    $('bm-cat-confirm').addEventListener('click', function() {
        var name = $('bm-cat-name').value.trim();
        if (!name) { toast('请输入分类名称'); return; }
        fetch('/api/books/shelf/category', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ name: name, icon: $('bm-cat-icon').value.trim() }) })
            .then(function(r) { return r.json(); })
            .then(function(d) {
                if (d.success) { toast('分类已创建'); catModal.classList.remove('open'); $('bm-cat-name').value = ''; loadAll(); }
                else toast(d.error || '创建失败');
            });
    });

    // ===== 编辑状态 =====
    var selStatus = '在读', selRating = 0;
    function openStatusModal() {
        var cat = shelfData.find(function(c) { return c.id === currentCategoryId; }) || {};
        var book = findShelfBook(contextPath);
        selStatus = book && book.status ? book.status : '在读';
        selRating = book ? (book.rating || 0) : 0;
        renderStatusOptions();
        $('bm-status-modal').classList.add('open');
    }
    function renderStatusOptions() {
        document.querySelectorAll('#bm-status-options .bm-opt').forEach(function(o) { o.classList.toggle('active', o.dataset.s === selStatus); });
        document.querySelectorAll('#bm-rating-options .bm-opt').forEach(function(o) { o.classList.toggle('active', o.dataset.r === String(selRating)); });
    }
    $('bm-status-options').addEventListener('click', function(e) { var o = e.target.closest('.bm-opt'); if (o) { selStatus = o.dataset.s; renderStatusOptions(); } });
    $('bm-rating-options').addEventListener('click', function(e) { var o = e.target.closest('.bm-opt'); if (o) { selRating = parseInt(o.dataset.r, 10); renderStatusOptions(); } });
    var statusModal = $('bm-status-modal');
    statusModal.addEventListener('click', function(e) { if (e.target.dataset.close) statusModal.classList.remove('open'); });
    $('bm-status-confirm').addEventListener('click', function() {
        var cat = shelfData.find(function(c) { return c.id === currentCategoryId; });
        var categoryId = cat ? cat.id : (shelfData[0] ? shelfData[0].id : '');
        fetch('/api/books/shelf/add', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ path: contextPath, category_id: categoryId, rating: selRating, status: selStatus }) })
            .then(function(r) { return r.json(); })
            .then(function(d) { if (d.success) { toast('已保存'); statusModal.classList.remove('open'); loadAll(); } else toast(d.error || '保存失败'); });
    });

    // ===== 添加书籍 =====
    var addStatus = '在读', addSelected = new Set();
    $('bm-add-status').addEventListener('click', function(e) {
        var o = e.target.closest('.bm-opt');
        if (o) { addStatus = o.dataset.s; document.querySelectorAll('#bm-add-status .bm-opt').forEach(function(x) { x.classList.toggle('active', x === o); }); }
    });
    $('bm-fab').addEventListener('click', function() {
        addSelected = new Set();
        // 填充分类下拉
        var sel = $('bm-add-category');
        sel.innerHTML = shelfData.map(function(c) { return '<option value="' + c.id + '">' + esc(c.name) + '</option>'; }).join('');
        // 可添加：书库中未加入书架的书籍
        var onShelf = {};
        shelfData.forEach(function(c) { (c.books || []).forEach(function(b) { onShelf[b.path] = 1; }); });
        var addable = allBooks.filter(function(a) { return !onShelf[a.path]; });
        renderAddList(addable);
        $('bm-add-modal').classList.add('open');
    });
    function renderAddList(list) {
        var kw = ($('bm-add-search').value || '').trim().toLowerCase();
        var fl = kw ? list.filter(function(a) { return (a.name || '').toLowerCase().indexOf(kw) >= 0; }) : list;
        if (!fl.length) { $('bm-add-list').innerHTML = '<div class="bm-loading">暂无可选书籍</div>'; return; }
        $('bm-add-list').innerHTML = fl.map(function(a) {
            var checked = addSelected.has(a.path) ? 'checked' : '';
            var cover = a.cover || '/icons/book_cover_modern.svg';
            return '<label class="bm-add-item' + (addSelected.has(a.path) ? ' selected' : '') + '">' +
                '<input type="checkbox" class="bm-add-check" data-path="' + esc(a.path) + '" ' + checked + '>' +
                '<span class="bm-add-cover"><img src="' + esc(cover) + '" onerror="this.src=\'/icons/book_cover_modern.svg\'"></span>' +
                '<span class="bm-add-name">' + esc(a.name) + '</span></label>';
        }).join('');
    }
    $('bm-add-search').addEventListener('input', function() {
        var onShelf = {};
        shelfData.forEach(function(c) { (c.books || []).forEach(function(b) { onShelf[b.path] = 1; }); });
        renderAddList(allBooks.filter(function(a) { return !onShelf[a.path]; }));
    });
    $('bm-add-list').addEventListener('change', function(e) {
        var cb = e.target.closest('.bm-add-check');
        if (!cb) return;
        if (cb.checked) addSelected.add(cb.dataset.path); else addSelected.delete(cb.dataset.path);
        cb.closest('.bm-add-item').classList.toggle('selected', cb.checked);
    });
    var addModal = $('bm-add-modal');
    addModal.addEventListener('click', function(e) { if (e.target.dataset.close) addModal.classList.remove('open'); });
    $('bm-add-confirm').addEventListener('click', function() {
        var categoryId = $('bm-add-category').value;
        if (!categoryId) { toast('请选择分类'); return; }
        var paths = Array.from(addSelected);
        if (!paths.length) { toast('未选择书籍'); return; }
        var done = 0;
        paths.forEach(function(p, i) {
            fetch('/api/books/shelf/add', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ path: p, category_id: categoryId, status: addStatus }) })
                .then(function(r) { return r.json(); })
                .then(function(d) {
                    done++;
                    if (done === paths.length) { toast('已添加 ' + paths.length + ' 本书'); addModal.classList.remove('open'); loadAll(); }
                });
        });
    });

    function debounce(fn, ms) { var t; return function() { clearTimeout(t); t = setTimeout(fn, ms); }; }

    // ===== 书库模式（书架/书库 切换）=====
    var currentMode = 'shelf';
    var libBooks = [];
    var libGenres = [];
    var currentPage = 1;
    var totalPages = 0;
    var totalBooks = 0;

    $('bm-mode').addEventListener('click', function(e) {
        var tab = e.target.closest('.bm-mode-tab');
        if (!tab) return;
        currentMode = tab.dataset.mode;
        document.querySelectorAll('#bm-mode .bm-mode-tab').forEach(function(t) { t.classList.toggle('active', t === tab); });
        $('bm-shelf-view').style.display = currentMode === 'shelf' ? '' : 'none';
        $('bm-library-view').style.display = currentMode === 'library' ? '' : 'none';
        $('bm-audio-view').style.display = currentMode === 'audio' ? '' : 'none';
        var ww = $('plugin-books-source-view');
        if (ww) ww.style.display = currentMode === 'plugin-books-source' ? '' : 'none';
        $('bm-fab').style.display = currentMode === 'shelf' ? '' : 'none';
        if (currentMode === 'library') loadLibrary();
        if (currentMode === 'audio') loadAudio();
        if (currentMode === 'plugin-books-source' && window.WaiwuBooks) window.WaiwuBooks.activate();
    });

    // ===== 有声书库模式（表格展示 mtxt 有声书）=====
    var audioBooks = [];

    function loadAudio() {
        fetch('/api/mtxt/library')
            .then(function(r) { return r.json(); })
            .then(function(d) {
                audioBooks = d.files || [];
                renderAudio();
            })
            .catch(function() {
                audioBooks = [];
                renderAudio();
            });
    }

    function renderAudio() {
        var tbody = $('bm-audio-tbody');
        if (!tbody) return;
        var kw = ($('bm-search').value || '').trim().toLowerCase();
        var type = $('bm-audio-type').value;
        var sort = $('bm-audio-sort').value;
        var list = audioBooks.filter(function(f) {
            var title = (f.title || f.filename || '').toLowerCase();
            var narrator = (f.narrator || '').toLowerCase();
            if (kw && title.indexOf(kw) < 0 && narrator.indexOf(kw) < 0) return false;
            if (type === 'book' && f.type !== 'book') return false;
            if (type === 'file' && f.type === 'book') return false;
            return true;
        });
        list.sort(function(a, b) {
            if (sort === 'duration') return (b.duration_ms || 0) - (a.duration_ms || 0);
            if (sort === 'created') return (b.created_at || 0) - (a.created_at || 0);
            return String(a.title || a.filename || '').localeCompare(String(b.title || b.filename || ''), 'zh');
        });
        if (!list.length) {
            tbody.innerHTML = '<tr><td colspan="3" class="bm-lib-empty">暂无有声书，去加工坊转写后即会显示</td></tr>';
            return;
        }
        tbody.innerHTML = list.map(function(f) {
            var isBook = f.type === 'book';
            var typeText = isBook ? '目录书' : (f.error ? '损坏' : '单本');
            var typeCls = isBook ? '' : ' bm-lib-type-file';
            var title = f.title || f.filename || '未知';
            var extra = '';
            if (isBook && f.episode_count) extra = '<span class="bm-audio-extra">' + f.episode_count + ' 集' + (f.missing_count ? ' · 缺 ' + f.missing_count : '') + '</span>';
            if (f.narrator) extra += '<span class="bm-audio-extra">' + esc(f.narrator) + '</span>';
            var dur = f.duration_ms > 0 ? fmtDur(f.duration_ms) : '—';
            return '<tr data-rel="' + esc(f.rel_path || f.filename) + '" data-kind="' + (isBook ? 'book' : 'file') + '"' + (f.error ? ' data-err="1"' : '') + '>' +
                '<td class="bm-lib-th-type"><span class="bm-lib-type' + typeCls + '">' + esc(typeText) + '</span></td>' +
                '<td class="bm-lib-th-title">' + esc(title) + extra + '</td>' +
                '<td class="bm-lib-th-author">' + dur + '</td>' +
            '</tr>';
        }).join('');
    }

    function fmtDur(ms) {
        var m = Math.floor(ms / 60000);
        if (m < 60) return m + ' 分钟';
        var h = Math.floor(m / 60); m = m % 60;
        return h + ' 小时' + (m ? ' ' + m + ' 分' : '');
    }

    $('bm-audio-tbody').addEventListener('click', function(e) {
        var tr = e.target.closest('tr[data-rel]');
        if (!tr) return;
        if (tr.dataset.err) { toast('该文件损坏，无法打开'); return; }
        var rel = tr.dataset.rel;
        var url = tr.dataset.kind === 'book'
            ? '/m/mtxt/reader?book=' + encodeURIComponent(rel)
            : '/m/mtxt/reader?file=' + encodeURIComponent(rel);
        location.href = url;
    });
    $('bm-audio-type').addEventListener('change', function() { renderAudio(); });
    $('bm-audio-sort').addEventListener('change', function() { renderAudio(); });

    function loadLibrary(page) {
        currentPage = page || 1;
        var params = new URLSearchParams();
        params.set('page', currentPage); params.set('size', 50);
        var kw = ($('bm-search').value || '').trim();
        if (kw) params.set('keyword', kw);
        var genre = $('bm-lib-genre').value;
        if (genre) params.set('genre', genre);
        params.set('sort', $('bm-lib-sort').value);
        params.set('order', 'asc');
        fetch('/api/books/list?' + params.toString())
            .then(function(r) { return r.json(); })
            .then(function(d) {
                if (d.scanning) { toast('正在建立书籍索引，请稍候…'); libBooks = []; totalBooks = 0; totalPages = 0; renderLibrary(); renderPager(); return; }
                libBooks = d.items || [];
                totalBooks = d.total || 0;
                totalPages = d.pages || 0;
                renderLibrary();
                renderPager();
                if (totalBooks > 0) {
                    window.scrollTo({ top: 0, behavior: 'smooth' });
                }
            })
            .catch(function() {
                libBooks = [];
                totalBooks = 0;
                totalPages = 0;
                renderLibrary();
                renderPager();
            });
        if (!libGenres.length) {
            fetch('/api/books/genres').then(function(r) { return r.json(); }).then(function(d) {
                libGenres = d.genres || [];
                $('bm-lib-genre').innerHTML = '<option value="">全部类型</option>' + libGenres.map(function(g) { return '<option value="' + esc(g) + '">' + esc(g) + '</option>'; }).join('');
            }).catch(function() {});
        }
    }

    function renderPager() {
        var bar = $('bm-lib-pager');
        if (!bar) return;
        // 始终显示分页状态，即使只有1页也让用户知道当前页数
        var prevDisabled = currentPage <= 1 ? ' disabled' : '';
        var nextDisabled = totalPages <= 1 ? ' disabled' : '';
        var pageInfo = totalPages > 0
            ? '第 <b id="bm-lib-cur">' + currentPage + '</b> / <b id="bm-lib-pages">' + totalPages + '</b> 页（共 ' + totalBooks + ' 本）'
            : '暂无书籍';
        bar.innerHTML =
            '<button class="bm-pager-btn" id="bm-lib-prev"' + prevDisabled + '>上一页</button>' +
            '<span class="bm-pager-info">' + pageInfo + '</span>' +
            '<button class="bm-pager-btn" id="bm-lib-next"' + nextDisabled + '>下一页</button>' +
            (totalPages > 1 ? '<span class="bm-pager-jump"><input type="number" id="bm-lib-input" min="1" value="' + currentPage + '"><button class="bm-pager-btn" id="bm-lib-jump">跳页</button></span>' : '');
        var prev = document.getElementById('bm-lib-prev');
        var next = document.getElementById('bm-lib-next');
        var jump = document.getElementById('bm-lib-jump');
        if (prev) { prev.onclick = function() { goLibraryPage(currentPage - 1); }; }
        if (next) { next.onclick = function() { goLibraryPage(currentPage + 1); }; }
        if (jump) { jump.onclick = function() {
            var p = parseInt(document.getElementById('bm-lib-input').value);
            if (p >= 1 && p <= totalPages) goLibraryPage(p);
        }; }
    }

    function goLibraryPage(p) {
        if (p < 1 || p > totalPages) return;
        loadLibrary(p);
        window.scrollTo({ top: 0, behavior: 'smooth' });
    }

    function renderLibrary() {
        var tbody = $('bm-lib-tbody');
        if (!libBooks.length) { tbody.innerHTML = '<tr><td colspan="3" class="bm-lib-empty">暂无书籍</td></tr>'; return; }
        tbody.innerHTML = libBooks.map(function(b) {
            var title = b.title || b.name || '未知书籍';
            var author = b.author || '—';
            var type = b.type || '未分类';
            return '<tr data-path="' + esc(b.path) + '">' +
                '<td class="bm-lib-th-type"><span class="bm-lib-type">' + esc(type) + '</span></td>' +
                '<td class="bm-lib-th-title">' + esc(title) + '</td>' +
                '<td class="bm-lib-th-author">' + esc(author) + '</td>' +
            '</tr>';
        }).join('');
    }

    $('bm-lib-tbody').addEventListener('click', function(e) {
        var tr = e.target.closest('tr[data-path]');
        if (tr) openBookWithCheck(decodeURIComponent(tr.dataset.path));
    });

    $('bm-lib-genre').addEventListener('change', function() { loadLibrary(); });
    $('bm-lib-sort').addEventListener('change', function() { loadLibrary(); });

    // 供外部书院等模块在下载完成后刷新书架（IIFE 内函数的外部句柄）
    window.BooksShelf = { refresh: loadAll };

    loadAll();
})();