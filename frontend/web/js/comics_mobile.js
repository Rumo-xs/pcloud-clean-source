/* comics_mobile.js - 漫画移动端独立逻辑 */
(function() {
    'use strict';

    var allComics = [];      // /api/comic/list comics
    var shelfData = [];      // /api/comic/shelf categories
    var metaMap = {};        // path -> metadata
    var currentCategoryId = 'all';
    var contextPath = '';

    var $ = function(id) { return document.getElementById(id); };
    function esc(s) {
        return String(s == null ? '' : s).replace(/[&<>"']/g, function(c) {
            return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c];
        });
    }
    function toast(msg) {
        var t = document.getElementById('cm-toast');
        if (!t) { t = document.createElement('div'); t.id = 'cm-toast'; t.style.cssText = 'position:fixed;left:50%;bottom:90px;transform:translateX(-50%);background:rgba(0,0,0,0.8);color:#fff;padding:10px 18px;border-radius:999px;font-size:14px;z-index:500;transition:opacity .3s;'; document.body.appendChild(t); }
        t.textContent = msg; t.style.opacity = '1';
        clearTimeout(t._tm); t._tm = setTimeout(function() { t.style.opacity = '0'; }, 1800);
    }

    // ===== 数据加载 =====
    function loadAll() {
        Promise.all([
            fetch('/api/comic/list').then(function(r) { return r.json(); }),
            fetch('/api/comic/shelf').then(function(r) { return r.json(); }),
            fetch('/api/favorites?type=comic').then(function(r) { return r.json(); })
        ]).then(function(res) {
            allComics = res[0].comics || [];
            shelfData = res[1].categories || [];
            var faves = (res[2].items || []).map(function(it) { return it.path; });
            shelfData.forEach(function(cat) { (cat.comics || []).forEach(function(c) { c.is_favorite = faves.indexOf(c.path) >= 0; }); });
            loadMeta();
        }).catch(function() { $('cm-grid').innerHTML = '<div class="cm-loading">加载失败</div>'; });
    }

    function loadMeta() {
        var paths = [];
        shelfData.forEach(function(cat) { (cat.comics || []).forEach(function(c) { if (paths.indexOf(c.path) < 0) paths.push(c.path); }); });
        var pending = paths.length;
        if (!pending) { renderTabs(); renderGrid(); return; }
        paths.forEach(function(p) {
            fetch('/api/comic/metadata?path=' + encodeURIComponent(p)).then(function(r) { return r.json(); })
                .then(function(d) {
                    if (d.success) metaMap[p] = d.metadata || {};
                    if (--pending === 0) { renderTabs(); renderGrid(); }
                }).catch(function() { if (--pending === 0) { renderTabs(); renderGrid(); } });
        });
    }

    function allShelfComics() {
        var map = {};
        shelfData.forEach(function(cat) { (cat.comics || []).forEach(function(c) { map[c.path] = c; }); });
        return Object.keys(map).map(function(p) { return map[p]; });
    }

    function filteredComics() {
        var list = currentCategoryId === 'all' ? allShelfComics() : ((shelfData.find(function(c) { return c.id === currentCategoryId; }) || {}).comics || []);
        var kw = ($('cm-search').value || '').trim().toLowerCase();
        var st = $('cm-status').value;
        if (kw) list = list.filter(function(c) {
            var info = allComics.find(function(a) { return a.path === c.path; });
            var t = c.title || (info ? info.name : '') || '';
            return t.toLowerCase().indexOf(kw) >= 0;
        });
        if (st) list = list.filter(function(c) { return c.status === st; });
        var sb = $('cm-sort').value;
        var sorder = { '在读': 0, '未读': 1, '已读': 2 };
        list.sort(function(a, b) {
            var va, vb;
            if (sb === 'title') { va = a.title || ''; vb = b.title || ''; }
            else if (sb === 'status') { va = sorder[a.status] !== undefined ? sorder[a.status] : 3; vb = sorder[b.status] !== undefined ? sorder[b.status] : 3; }
            else { va = a.added_at || ''; vb = b.added_at || ''; }
            return typeof va === 'string' ? va.localeCompare(vb) : va - vb;
        });
        return list;
    }

    // ===== 渲染 =====
    function renderTabs() {
        var html = '<button class="cm-tab' + (currentCategoryId === 'all' ? ' active' : '') + '" data-id="all">全部 <span class="ct">' + allComics.length + '</span></button>';
        shelfData.forEach(function(cat) {
            html += '<button class="cm-tab' + (currentCategoryId === cat.id ? ' active' : '') + '" data-id="' + cat.id + '">' + esc(cat.name) + ' <span class="ct">' + (cat.book_count || 0) + '</span></button>';
        });
        html += '<button class="cm-tab" data-newcat="1">＋ 新建</button>';
        $('cm-tabs').innerHTML = html;
    }

    function renderGrid() {
        var list = filteredComics();
        var grid = $('cm-grid');
        if (!list.length) {
            grid.innerHTML = '<div class="cm-empty"><img src="/icons/nav_comics.svg" alt="" style="width:56px;height:56px;"><div>暂无漫画，点击右下角 + 添加</div></div>';
            return;
        }
        grid.innerHTML = list.map(function(c) {
            var info = allComics.find(function(a) { return a.path === c.path; });
            var cover = info && info.cover ? 'data:image/jpeg;base64,' + info.cover : '';
            var title = c.title || (info ? info.name : '') || '未知漫画';
            var status = c.status || '';
            var meta = metaMap[c.path] || {};
            var pageCount = info ? info.page_count : '';
            var badge = '';
            if (status === '已读') badge = '<div class="cm-badge read">已读</div>';
            else if (status === '在读') badge = '<div class="cm-badge reading">在读</div>';
            else if (status === '未读') badge = '<div class="cm-badge unread">未读</div>';
            var fav = c.is_favorite ? '<div class="cm-fav active" data-fav="1"><img src="/icons/ic_star.svg" alt="" class="icon-sm" style="filter:invert(0)"></div>' : '';
            var author = meta.author ? '<span>' + esc(meta.author) + '</span>' : '';
            var year = meta.year ? '<span>' + esc(meta.year) + '</span>' : '';
            var tags = (meta.tags || []).slice(0, 2).map(function(t) { return '<span class="cm-tag">#' + esc(t) + '</span>'; }).join('');
            return '<div class="cm-card" data-path="' + esc(c.path) + '">' +
                '<div class="cm-cover">' +
                    (cover ? '<img src="' + cover + '" alt="" loading="lazy">' : '<div class="cm-cover-ph"><img src="/icons/nav_comics.svg" alt="" style="width:36px;height:36px;opacity:.5"></div>') +
                    badge + fav +
                    '<div class="cm-more" data-more="1">⋯</div>' +
                '</div>' +
                '<div class="cm-title-text">' + esc(title) + '</div>' +
                '<div class="cm-meta">' + (pageCount ? '<span>' + pageCount + '页</span>' : '') + (status ? '<span>' + esc(status) + '</span>' : '') + '</div>' +
                '<div class="cm-meta-det">' + author + year + tags + '</div>' +
                '</div>';
        }).join('');
    }

    // 事件委派
    $('cm-grid').addEventListener('click', function(e) {
        if (e.target.closest('[data-fav]')) { var p = e.target.closest('.cm-card').dataset.path; toggleFavorite(p); return; }
        var card = e.target.closest('.cm-card');
        if (!card) return;
        var path = card.dataset.path;
        if (e.target.closest('[data-more]')) { contextPath = path; openSheet(); return; }
        openComic(path);
    });

    $('cm-tabs').addEventListener('click', function(e) {
        var tab = e.target.closest('.cm-tab');
        if (!tab) return;
        if (tab.dataset.newcat) { openCatModal(); return; }
        currentCategoryId = tab.dataset.id;
        renderTabs(); renderGrid();
    });

    $('cm-search').addEventListener('input', debounce(renderGrid, 300));
    $('cm-status').addEventListener('change', renderGrid);
    $('cm-sort').addEventListener('change', renderGrid);

    // ===== 打开阅读 =====
    function openComic(path) {
        window.open('/comic-reader?comic=' + encodeURIComponent(path), '_blank');
    }

    // ===== 底部操作菜单 =====
    function openSheet() { $('cm-sheet').classList.add('open'); $('cm-mask').classList.add('open'); }
    function closeSheet() { $('cm-sheet').classList.remove('open'); $('cm-mask').classList.remove('open'); }
    $('cm-sheet').addEventListener('click', function(e) {
        var act = e.target.dataset.act;
        if (!act) return;
        closeSheet();
        if (act === 'cancel') return;
        if (act === 'open') openComic(contextPath);
        else if (act === 'edit') openStatusModal();
        else if (act === 'meta') openMetaModal();
        else if (act === 'favorite') toggleFavorite(contextPath);
        else if (act === 'remove') removeFromShelf();
    });
    $('cm-mask').addEventListener('click', closeSheet);

    // ===== 收藏 =====
    function toggleFavorite(path) {
        var comic = findShelfComic(path);
        var isFav = comic && comic.is_favorite;
        var info = allComics.find(function(a) { return a.path === path; });
        var title = comic ? (comic.title || '') : '';
        var cover = info && info.cover ? 'data:image/jpeg;base64,' + info.cover : '';
        var url = isFav ? '/api/favorites/remove' : '/api/favorites/add';
        var method = isFav ? 'DELETE' : 'POST';
        fetch(url, { method: method, headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ type: 'comic', path: path, title: title, thumbnail: cover }) })
            .then(function(r) { return r.json(); })
            .then(function(d) { if (d.success) { toast(isFav ? '已取消收藏' : '已收藏'); loadAll(); } });
    }

    function findShelfComic(path) {
        for (var i = 0; i < shelfData.length; i++) {
            var c = (shelfData[i].comics || []).find(function(x) { return x.path === path; });
            if (c) return c;
        }
        return null;
    }

    // ===== 从书架移除 =====
    function removeFromShelf() {
        if (!confirm('确定从书架移除这本漫画吗？')) return;
        fetch('/api/comic/shelf/remove', { method: 'DELETE', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ path: contextPath }) })
            .then(function(r) { return r.json(); })
            .then(function(d) { if (d.success) { toast('已移除'); loadAll(); } });
    }

    // ===== 创建分类 =====
    function openCatModal() { $('cm-cat-modal').classList.add('open'); }
    var catModal = $('cm-cat-modal');
    catModal.addEventListener('click', function(e) { if (e.target.dataset.close) catModal.classList.remove('open'); });
    $('cm-cat-confirm').addEventListener('click', function() {
        var name = $('cm-cat-name').value.trim();
        if (!name) { toast('请输入分类名称'); return; }
        fetch('/api/comic/shelf/category', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ name: name }) })
            .then(function(r) { return r.json(); })
            .then(function(d) { if (d.success) { toast('分类已创建'); catModal.classList.remove('open'); $('cm-cat-name').value = ''; loadAll(); } else toast(d.error || '创建失败'); });
    });

    // ===== 编辑状态 =====
    var selStatus = '在读';
    function openStatusModal() {
        var comic = findShelfComic(contextPath);
        selStatus = comic && comic.status ? comic.status : '在读';
        document.querySelectorAll('#cm-status-options .cm-opt').forEach(function(o) { o.classList.toggle('active', o.dataset.s === selStatus); });
        $('cm-status-modal').classList.add('open');
    }
    $('cm-status-options').addEventListener('click', function(e) { var o = e.target.closest('.cm-opt'); if (o) { selStatus = o.dataset.s; document.querySelectorAll('#cm-status-options .cm-opt').forEach(function(x) { x.classList.toggle('active', x === o); }); } });
    var statusModal = $('cm-status-modal');
    statusModal.addEventListener('click', function(e) { if (e.target.dataset.close) statusModal.classList.remove('open'); });
    $('cm-status-confirm').addEventListener('click', function() {
        fetch('/api/comic/shelf/status', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ path: contextPath, status: selStatus }) })
            .then(function(r) { return r.json(); })
            .then(function(d) { if (d.success) { toast('已保存'); statusModal.classList.remove('open'); loadAll(); } else toast(d.error || '保存失败'); });
    });

    // ===== 编辑元数据 =====
    function openMetaModal() {
        var meta = metaMap[contextPath] || {};
        $('cm-meta-title').value = meta.title || '';
        $('cm-meta-author').value = meta.author || '';
        $('cm-meta-year').value = meta.year || '';
        $('cm-meta-tags').value = (meta.tags || []).join(',');
        $('cm-meta-desc').value = meta.description || '';
        $('cm-meta-modal').classList.add('open');
    }
    var metaModal = $('cm-meta-modal');
    metaModal.addEventListener('click', function(e) { if (e.target.dataset.close) metaModal.classList.remove('open'); });
    $('cm-meta-confirm').addEventListener('click', function() {
        var body = {
            path: contextPath,
            title: $('cm-meta-title').value.trim(),
            author: $('cm-meta-author').value.trim(),
            year: $('cm-meta-year').value.trim(),
            description: $('cm-meta-desc').value.trim(),
            tags: $('cm-meta-tags').value.split(',').map(function(t) { return t.trim(); }).filter(Boolean)
        };
        fetch('/api/comic/metadata', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) })
            .then(function(r) { return r.json(); })
            .then(function(d) { if (d.success) { toast('已保存'); metaModal.classList.remove('open'); loadAll(); } else toast(d.error || '保存失败'); });
    });

    // ===== 添加漫画 =====
    var addStatus = '在读', addSelected = new Set();
    $('cm-add-status').addEventListener('click', function(e) {
        var o = e.target.closest('.cm-opt');
        if (o) { addStatus = o.dataset.s; document.querySelectorAll('#cm-add-status .cm-opt').forEach(function(x) { x.classList.toggle('active', x === o); }); }
    });
    $('cm-fab').addEventListener('click', function() {
        addSelected = new Set();
        $('cm-add-category').innerHTML = shelfData.map(function(c) { return '<option value="' + c.id + '">' + esc(c.name) + '</option>'; }).join('');
        renderAddList(allAddable());
        $('cm-add-modal').classList.add('open');
    });
    function allAddable() {
        var onShelf = {};
        shelfData.forEach(function(c) { (c.comics || []).forEach(function(x) { onShelf[x.path] = 1; }); });
        return allComics.filter(function(a) { return !onShelf[a.path]; });
    }
    function renderAddList(list) {
        var kw = ($('cm-add-search').value || '').trim().toLowerCase();
        var fl = kw ? list.filter(function(a) { return (a.name || '').toLowerCase().indexOf(kw) >= 0; }) : list;
        if (!fl.length) { $('cm-add-list').innerHTML = '<div class="cm-loading">暂无可选漫画</div>'; return; }
        $('cm-add-list').innerHTML = fl.map(function(a) {
            var cover = a.cover ? 'data:image/jpeg;base64,' + a.cover : '';
            return '<label class="cm-add-item' + (addSelected.has(a.path) ? ' selected' : '') + '">' +
                '<input type="checkbox" class="cm-add-check" data-path="' + esc(a.path) + '"' + (addSelected.has(a.path) ? ' checked' : '') + '>' +
                '<span class="cm-add-cover">' + (cover ? '<img src="' + cover + '">' : '') + '</span>' +
                '<span class="cm-add-name">' + esc(a.name) + '</span></label>';
        }).join('');
    }
    $('cm-add-search').addEventListener('input', function() { renderAddList(allAddable()); });
    $('cm-add-list').addEventListener('change', function(e) {
        var cb = e.target.closest('.cm-add-check');
        if (!cb) return;
        if (cb.checked) addSelected.add(cb.dataset.path); else addSelected.delete(cb.dataset.path);
        cb.closest('.cm-add-item').classList.toggle('selected', cb.checked);
    });
    var addModal = $('cm-add-modal');
    addModal.addEventListener('click', function(e) { if (e.target.dataset.close) addModal.classList.remove('open'); });
    $('cm-add-confirm').addEventListener('click', function() {
        var categoryId = $('cm-add-category').value;
        var paths = Array.from(addSelected);
        if (!categoryId) { toast('请选择分类'); return; }
        if (!paths.length) { toast('未选择漫画'); return; }
        var done = 0;
        paths.forEach(function(p) {
            fetch('/api/comic/shelf/add', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ path: p, category_id: categoryId, status: addStatus }) })
                .then(function(r) { return r.json(); })
                .then(function(d) { if (++done === paths.length) { toast('已添加 ' + paths.length + ' 部漫画'); addModal.classList.remove('open'); loadAll(); } });
        });
    });

    function debounce(fn, ms) { var t; return function() { clearTimeout(t); t = setTimeout(fn, ms); }; }

    loadAll();
})();