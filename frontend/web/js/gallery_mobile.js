/* gallery_mobile.js - 图库移动端独立逻辑
 * 相册横滑切换 + 图片网格 + 批量选择/移动/删除 + 上传 + 大图查看(内置 lightbox)
 * 依赖: 无（内置 lightbox 与弹窗，不依赖 layout.html）
 */
(function() {
    'use strict';

    var $ = function(id) { return document.getElementById(id); };
    function esc(s) {
        return String(s == null ? '' : s).replace(/[&<>"']/g, function(c) {
            return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c];
        });
    }
    function toast(msg) {
        var t = $('gl-toast');
        if (!t) {
            t = document.createElement('div'); t.id = 'gl-toast';
            t.className = 'gl-toast'; document.body.appendChild(t);
        }
        t.textContent = msg; t.style.opacity = '1';
        clearTimeout(t._tm); t._tm = setTimeout(function() { t.style.opacity = '0'; }, 1800);
    }

    // ===== 状态 =====
    var allAlbums = [];
    var currentAlbumIndex = -1;
    var selected = new Set();
    var images = [];          // 当前页图片 [{path,url,name}]
    var lightboxList = [];    // 大图 URL 列表
    var currentKeyword = '';
    var PAGE_SIZE = 50;
    var currentPage = 1, totalPages = 1, totalImages = 0;
    var dateArchiveData = null;
    var isLoading = false;
    var selecting = false;    // 是否处于选择模式

    // ===== 轻提示 =====

    // ===== 数据加载 =====
    function loadGallery() {
        fetch('/api/gallery/albums')
            .then(function(r) { return r.json(); })
            .then(function(data) {
                allAlbums = data.albums || [];
                renderAlbumTabs();
                var first = allAlbums.findIndex(function(a) { return a.count > 0 && a.path !== '__date__'; });
                currentAlbumIndex = first >= 0 ? first : (allAlbums.length > 0 ? 0 : -1);
                if (currentAlbumIndex >= 0) selectAlbum(currentAlbumIndex);
                else renderEmpty();
            })
            .catch(function() { $('gl-grid').innerHTML = '<div class="gl-empty">加载失败</div>'; });
    }

    function renderAlbumTabs() {
        var wrap = $('gl-albums');
        if (!allAlbums.length) { wrap.innerHTML = '<div class="gl-album">暂无相册</div>'; return; }
        wrap.innerHTML = allAlbums.map(function(a, idx) {
            var isDate = a.path === '__date__';
            var cnt = isDate ? '日期' : (a.count || 0);
            return '<div class="gl-album' + (idx === currentAlbumIndex ? ' active' : '') + '" data-idx="' + idx + '">' +
                esc(a.name) + ' <span class="cnt">' + cnt + '</span></div>';
        }).join('');
    }

    function selectAlbum(idx) {
        currentAlbumIndex = idx;
        selected.clear();
        dateArchiveData = null;
        currentKeyword = '';
        $('gl-search').value = '';
        renderAlbumTabs();
        updateSelecting(false);
        var album = allAlbums[idx];
        if (!album) return;
        $('gl-title').innerHTML = '<img src="/icons/nav_gallery.svg" alt="">' + esc(album.name);
        if (album.path === '__date__') {
            loadDateArchive();
        } else {
            loadAlbumPage(1);
        }
    }

    // ===== 分页加载 =====
    function loadAlbumPage(page) {
        var album = allAlbums[currentAlbumIndex];
        if (!album || isLoading) return;
        isLoading = true;
        renderLoading();
        var params = ['path=' + encodeURIComponent(album.path), 'page=' + page, 'size=' + PAGE_SIZE];
        if (currentKeyword) params.push('keyword=' + encodeURIComponent(currentKeyword));
        fetch('/api/gallery/album_images?' + params.join('&'))
            .then(function(r) { return r.json(); })
            .then(function(data) {
                images = data.images || [];
                totalImages = data.total || 0;
                totalPages = data.pages || 1;
                currentPage = data.page || page;
                $('gl-subtitle-text').textContent = '共 ' + totalImages + ' 张';
                renderGrid();
            })
            .catch(function() { renderEmpty(); })
            .finally(function() { isLoading = false; });
    }

    // ===== 网格渲染 =====
    function renderGrid() {
        var grid = $('gl-grid');
        if (!images.length) { grid.innerHTML = '<div class="gl-empty" style="grid-column:1/-1;"><img src="/icons/ic_image.svg" alt="" style="width:56px;height:56px;"><div>此相册暂无图片</div></div>'; return; }
        lightboxList = images.map(function(i) { return i.url; });
        grid.innerHTML = images.map(function(img, i) {
            var isSel = selected.has(img.path);
            var thumb = '/api/gallery/thumbnail?path=' + encodeURIComponent(img.path) + '&size=300';
            return '<div class="gl-card' + (isSel ? ' selected' : '') + (selecting ? ' selecting' : '') + '" data-idx="' + i + '" data-path="' + esc(img.path) + '">' +
                '<div class="gl-check"></div>' +
                '<img src="' + esc(thumb) + '" alt="' + esc(img.name || '') + '" loading="lazy" onerror="this.src=\'/icons/ic_image.svg\'">' +
                '</div>';
        }).join('');
    }

    function renderLoading() {
        $('gl-grid').innerHTML = '<div class="gl-empty" style="grid-column:1/-1;padding:50px 0;">加载中...</div>';
    }
    function renderEmpty() {
        $('gl-grid').innerHTML = '<div class="gl-empty" style="grid-column:1/-1;"><img src="/icons/ic_image.svg" alt="" style="width:56px;height:56px;"><div>暂无图片</div></div>';
    }

    // ===== 日期归档 =====
    function loadDateArchive() {
        $('gl-grid').innerHTML = '<div class="gl-empty" style="grid-column:1/-1;padding:50px 0;">加载中...</div>';
        $('gl-subtitle-text').textContent = '按拍摄日期自动归档';
        fetch('/api/gallery/archive/by_date')
            .then(function(r) { return r.json(); })
            .then(function(data) {
                if (!data.success || !data.groups || !data.groups.length) { renderEmpty(); return; }
                var grid = $('gl-grid');
                var flat = [];
                var html = '';
                data.groups.forEach(function(g) {
                    html += '<div style="grid-column:1/-1;padding:10px 4px 4px;font-size:13px;font-weight:600;display:flex;gap:6px;align-items:center;"><img src="/icons/ic_calendar.svg" alt="" style="width:14px;height:14px;">' + esc(g.date) + ' <span style="font-weight:400;color:var(--gl-text3);font-size:11px;">' + g.images.length + ' 张</span></div>';
                    g.images.forEach(function(img) {
                        var flatIdx = flat.length;
                        flat.push(img.url);
                        html += '<div class="gl-card" data-flat="' + flatIdx + '"><img src="' + esc(getThumb(img.url)) + '" loading="lazy" onerror="this.src=\'/icons/ic_image.svg\'"></div>';
                    });
                });
                grid.innerHTML = html;
                lightboxList = flat;
            })
            .catch(function() { renderEmpty(); });
    }
    function getThumb(url) {
        var m = url.match(/[?&]path=([^&]+)/);
        if (!m) return url;
        return '/api/gallery/thumbnail?path=' + m[1] + '&size=300';
    }

    // ===== 选择模式 =====
    function updateSelecting(on) {
        selecting = on;
        $('gl-batch').classList.toggle('show', on && selected.size > 0);
        updateSelectedCount();
        document.querySelectorAll('#gl-grid .gl-card').forEach(function(c) {
            c.classList.toggle('selecting', selecting);
        });
    }
    function updateSelectedCount() {
        $('gl-selected-count').textContent = String(selected.size);
        $('gl-batch').classList.toggle('show', selected.size > 0);
    }

    // ===== 网格点击 =====
    $('gl-grid').addEventListener('click', function(e) {
        var card = e.target.closest('.gl-card');
        if (!card) return;
        var album = allAlbums[currentAlbumIndex];
        var isDate = album && album.path === '__date__';
        if (isDate) {
            if (selecting) return;
            var idx = parseInt(card.dataset.flat, 10);
            openLightbox(idx);
            return;
        }
        var path = card.dataset.path;
        var idx = parseInt(card.dataset.idx, 10);
        if (selecting) {
            if (selected.has(path)) selected.delete(path); else selected.add(path);
            card.classList.toggle('selected', selected.has(path));
            updateSelectedCount();
            return;
        }
        // 长按区分：此处简短点击打开查看
        openLightbox(idx);
    });

    // 长按进入选择模式
    var pressTimer = null;
    $('gl-grid').addEventListener('touchstart', function(e) {
        var card = e.target.closest('.gl-card');
        if (!card || selecting) return;
        var album = allAlbums[currentAlbumIndex];
        if (album && album.path === '__date__') return;
        pressTimer = setTimeout(function() {
            selecting = true;
            var path = card.dataset.path;
            selected.add(path);
            updateSelecting(true);
            document.querySelectorAll('#gl-grid .gl-card').forEach(function(c) {
                c.classList.toggle('selected', c.dataset.path === path);
            });
            navigator.vibrate && navigator.vibrate(30);
        }, 400);
    }, { passive: true });
    $('gl-grid').addEventListener('touchend', function() { clearTimeout(pressTimer); });
    $('gl-grid').addEventListener('touchmove', function() { clearTimeout(pressTimer); });

    // ===== 大图查看（内置 lightbox）=====
    var lbIndex = 0, lbScale = 1;
    function openLightbox(idx) {
        if (!lightboxList.length) return;
        lbIndex = Math.max(0, Math.min(idx || 0, lightboxList.length - 1));
        lbScale = 1;
        updateLb();
        $('gl-lightbox').classList.add('show');
        document.body.style.overflow = 'hidden';
    }
    window.closeMobileLightbox = function() {
        $('gl-lightbox').classList.remove('show');
        document.body.style.overflow = '';
        lbScale = 1;
        $('gl-lb-img').style.transform = '';
    };
    window.mobileLbNav = function(dir) {
        var ni = lbIndex + dir;
        if (ni < 0 || ni >= lightboxList.length) return;
        lbIndex = ni; lbScale = 1;
        updateLb();
    };
    function updateLb() {
        var img = $('gl-lb-img');
        img.src = lightboxList[lbIndex];
        img.style.transform = '';
        $('gl-lb-cap').textContent = (lbIndex + 1) + ' / ' + lightboxList.length;
    }
    $('gl-lightbox').addEventListener('click', function(e) {
        if (e.target === this) closeMobileLightbox();
    });
    $('gl-lb-zoom-in').addEventListener('click', function(e) { e.stopPropagation(); lbScale = Math.min(lbScale * 1.2, 8); applyLbTransform(); });
    $('gl-lb-zoom-out').addEventListener('click', function(e) { e.stopPropagation(); lbScale = Math.max(lbScale / 1.2, 0.3); applyLbTransform(); });
    $('gl-lb-reset').addEventListener('click', function(e) { e.stopPropagation(); lbScale = 1; applyLbTransform(); });
    $('gl-lb-download').addEventListener('click', function(e) {
        e.stopPropagation();
        var a = document.createElement('a');
        a.href = lightboxList[lbIndex]; a.download = 'image_' + (lbIndex + 1); a.target = '_blank';
        document.body.appendChild(a); a.click(); document.body.removeChild(a);
    });
    function applyLbTransform() { $('gl-lb-img').style.transform = 'scale(' + lbScale + ')'; }

    // ===== 搜索 =====
    var searchTimer = null;
    $('gl-search').addEventListener('input', function(e) {
        clearTimeout(searchTimer);
        searchTimer = setTimeout(function() {
            currentKeyword = e.target.value.trim();
            var album = allAlbums[currentAlbumIndex];
            if (album && album.path !== '__date__') loadAlbumPage(1);
        }, 400);
    });

    // ===== 上传 =====
    $('gl-upload').addEventListener('click', function() {
        var album = allAlbums[currentAlbumIndex];
        var targetPath = (album && album.path && album.path !== '__date__' && album.path !== '__all__') ? album.path : '';
        var input = document.createElement('input');
        input.type = 'file'; input.accept = 'image/*'; input.multiple = true;
        input.onchange = function() {
            var files = Array.prototype.slice.call(input.files || []);
            if (!files.length) return;
            var ok = 0, fail = 0, done = 0;
            files.forEach(function(f) {
                var fd = new FormData();
                fd.append('file', f); fd.append('target', targetPath);
                fetch('/api/gallery/image/upload', { method: 'POST', body: fd })
                    .then(function(r) { return r.json(); })
                    .then(function(d) { if (d && d.success) ok++; else fail++; })
                    .catch(function() { fail++; })
                    .finally(function() {
                        done++;
                        if (done === files.length) {
                            toast('上传完成：成功 ' + ok + '，失败 ' + fail);
                            if (ok > 0) loadGallery();
                        }
                    });
            });
        };
        input.click();
    });

    // ===== 底部菜单（更多）=====
    function openSheet() { $('gl-sheet').classList.add('open'); $('gl-mask').classList.add('open'); }
    function closeSheet() { $('gl-sheet').classList.remove('open'); $('gl-mask').classList.remove('open'); }
    $('gl-more').addEventListener('click', openSheet);
    $('gl-mask').addEventListener('click', closeSheet);
    $('gl-sheet-cancel').addEventListener('click', closeSheet);
    $('gl-sheet-new').addEventListener('click', function() { closeSheet(); openNewModal(); });
    $('gl-sheet-delete-in-here').addEventListener('click', function() { closeSheet(); deleteCurrentAlbum(); });

    // ===== 新建相册 =====
    function openNewModal() { $('gl-new-modal').classList.add('open'); $('gl-new-name').focus(); }
    function closeNewModal() { $('gl-new-modal').classList.remove('open'); $('gl-new-name').value = ''; }
    document.querySelectorAll('[data-close]').forEach(function(b) {
        b.addEventListener('click', function() { $(b.dataset.close).classList.remove('open'); });
    });
    $('gl-new-confirm').addEventListener('click', function() {
        var name = $('gl-new-name').value.trim();
        if (!name) { toast('请输入名称'); return; }
        fetch('/api/gallery/album/create', {
            method: 'POST', headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ name: name, parent: '' })
        }).then(function(r) { return r.json(); })
        .then(function(d) {
            if (d.success) { toast('已创建'); closeNewModal(); loadGallery(); }
            else toast(d.error || '创建失败');
        });
    });

    // ===== 删除当前相册 =====
    function deleteCurrentAlbum() {
        var album = allAlbums[currentAlbumIndex];
        if (!album || album.path === '' || album.path === '__all__' || album.path === '__date__') { toast('此相册不能删除'); return; }
        if (!confirm('确认删除相册【' + album.name + '】及其中图片？此操作不可恢复。')) return;
        fetch('/api/gallery/album/delete', {
            method: 'POST', headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ path: album.path })
        }).then(function(r) { return r.json(); })
        .then(function(d) {
            if (d.success) { toast('已删除'); loadGallery(); }
            else toast(d.error || '删除失败');
        });
    }

    // ===== 批量操作 =====
    $('gl-batch-clear').addEventListener('click', function() {
        selected.clear();
        updateSelecting(false);
        renderGrid();
    });
    $('gl-batch-delete').addEventListener('click', function() {
        if (!selected.size) return;
        if (!confirm('确认删除 ' + selected.size + ' 张图片？此操作不可恢复。')) return;
        fetch('/api/gallery/image/delete', {
            method: 'POST', headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ images: Array.prototype.slice.call(selected) })
        }).then(function(r) { return r.json(); })
        .then(function(d) {
            toast('删除完成：成功 ' + (d.deleted || 0) + '，失败 ' + (d.failed || 0));
            selected.clear();
            updateSelecting(false);
            loadGallery();
        });
    });
    $('gl-batch-move').addEventListener('click', function() {
        if (!selected.size) { toast('请先选择图片'); return; }
        var real = allAlbums.filter(function(a) { return a.path !== '__all__' && a.path !== '__date__'; });
        if (!real.length) { toast('没有可用目标相册'); return; }
        $('gl-move-list').innerHTML = real.map(function(a) {
            return '<div class="gl-opt" data-path="' + esc(a.path) + '">' + esc(a.name) + '</div>';
        }).join('');
        $('gl-move-modal').classList.add('open');
    });
    $('gl-move-list').addEventListener('click', function(e) {
        var opt = e.target.closest('.gl-opt');
        if (!opt) return;
        var target = opt.dataset.path;
        $('gl-move-modal').classList.remove('open');
        fetch('/api/gallery/image/move', {
            method: 'POST', headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ images: Array.prototype.slice.call(selected), target: target })
        }).then(function(r) { return r.json(); })
        .then(function(d) {
            toast('移动完成：成功 ' + (d.moved || 0) + '，失败 ' + (d.failed || 0));
            selected.clear();
            updateSelecting(false);
            loadGallery();
        });
    });

    // ===== 相册切换 =====
    $('gl-albums').addEventListener('click', function(e) {
        var tab = e.target.closest('.gl-album');
        if (!tab) return;
        selectAlbum(parseInt(tab.dataset.idx, 10));
    });

    loadGallery();
})();