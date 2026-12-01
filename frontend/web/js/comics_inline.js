/* comics_inline.js - 从 comics.html 抽取的内联 JS */
/* 抽取时间: 2026-08-04 */
/* 原内联 JS 行数: 835 行 */
/* 注意：保留全局作用域，因 HTML 中 onclick 等内联事件需访问全局函数 */

(function(){
var comicsGrid = document.getElementById('comics-grid');
var searchInput = document.getElementById('comics-search');
var categoryTabs = document.getElementById('category-tabs');
var statusFilter = document.getElementById('status-filter');
var sortBy = document.getElementById('sort-by');
var sortOrder = document.getElementById('sort-order');
var contextMenu = document.getElementById('comics-context-menu');

var allComics = [];
var shelfData = [];
var currentCategoryId = 'all';
var contextComicPath = '';
var selectedComics = new Set();

function loadComics() {
    fetch('/api/comic/list')
    .then(function(r) { if (!r.ok) throw Error('HTTP ' + r.status); return r.json(); })
    .then(function(d) {
        allComics = Array.isArray(d.comics) ? d.comics : [];
        loadShelf();
    })
    .catch(function(e) {
        console.error('加载漫画失败:', e);
        allComics = [];
        renderComics();
    });
}

// ===== 漫画目录设置（白名单：只有勾选目录内的压缩文件才视为漫画）=====
function openComicDirSettings() {
    const list = document.getElementById('comic-dir-list');
    if (!list) return;
    list.innerHTML = '<div style="padding:12px;text-align:center;color:var(--text3);font-size:13px;">加载目录中…</div>';
    document.getElementById('comic-dir-modal').classList.add('active');

    Promise.all([
        fetch('/api/comic/dirs/selectable').then(function (r) { return r.json(); }),
        fetch('/api/comic/whitelist').then(function (r) { return r.json(); })
    ]).then(function (arr) {
        const sel = arr[0], wl = arr[1];
        const dirs = sel.dirs || [];
        const checked = {};
        (wl.dirs || []).forEach(function (d) { if (d.valid && d.path !== null) checked[d.path] = true; });
        let html = dirs.map(function (item) {
            const depth = item.path ? item.path.split('/').length - 1 : 0;
            const has = depth > 0;
            return '<div style="padding:4px 0;padding-left:' + (depth * 18) + 'px;">' +
                '<label style="display:flex;align-items:center;gap:6px;cursor:pointer;font-size:13px;">' +
                '<input type="checkbox" class="comic-dir-cb" data-path="' + escapeAttr(item.path) + '" ' + (checked[item.path] ? 'checked' : '') + '>' +
                (has ? '└ ' : '📁 ') + escapeHtml(item.name) + '</label></div>';
        }).join('');
        list.innerHTML = html || '<div style="padding:12px;text-align:center;color:var(--text3);font-size:13px;">无可选目录（请在账号设置中补充允许目录）</div>';
    }).catch(function (e) {
        list.innerHTML = '<div style="padding:12px;text-align:center;color:var(--danger,#e8463a);font-size:13px;">加载失败：' + escapeHtml(e.message) + '</div>';
    });
}

function closeComicDirSettings() {
    document.getElementById('comic-dir-modal').classList.remove('active');
}

function saveComicDirSettings() {
    const dirs = [];
    document.querySelectorAll('#comic-dir-list .comic-dir-cb:checked').forEach(function (cb) {
        dirs.push(cb.getAttribute('data-path'));
    });
    fetch('/api/comic/whitelist', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ dirs: dirs })
    }).then(function (r) { return r.json(); }).then(function (d) {
        if (d.success) {
            closeComicDirSettings();
            loadComics();
        } else {
            alert('保存失败：' + (d.error || '未知错误'));
        }
    }).catch(function () {
        alert('保存失败，请重试');
    });
}

function loadShelf() {
    fetch('/api/comic/shelf')
    .then(function(r) { if (!r.ok) throw Error('HTTP ' + r.status); return r.json(); })
    .then(function(d) {
        if (d.success) {
            shelfData = d.categories || [];
            renderCategoryTabs();
            loadComicFavorites();
            loadComicMetadata();
            updateStats();
            loadRecentSection();
        }
    })
    .catch(function(e) {
        console.error('加载书架失败:', e);
        shelfData = [];
        renderComics();
    });
}

function loadComicFavorites() {
    fetch('/api/favorites?type=comic')
    .then(function(r) { return r.json(); })
    .then(function(d) {
        if (d.success) {
            var favoritePaths = (d.items || []).map(function(item) { return item.path; });
            shelfData.forEach(function(cat) {
                (cat.comics || []).forEach(function(comic) {
                    comic.is_favorite = favoritePaths.indexOf(comic.path) >= 0;
                });
            });
            renderComics();
        }
    })
    .catch(function() {});
}

var comicMetadataMap = {};

function loadComicMetadata() {
    comicMetadataMap = {};
    var allPaths = [];
    shelfData.forEach(function(cat) {
        (cat.comics || []).forEach(function(comic) {
            allPaths.push(comic.path);
        });
    });
    
    if (allPaths.length === 0) {
        renderComics();
        return;
    }
    
    var path = allPaths[0];
    fetch('/api/comic/metadata?path=' + encodeURIComponent(path))
    .then(function(r) { if (!r.ok) throw Error('HTTP ' + r.status); return r.json(); })
    .then(function(d) {
        if (d.success && d.metadata) {
            comicMetadataMap[path] = d.metadata;
        }
        renderComics();
    })
    .catch(function() {
        renderComics();
    });
}

function getComicMetadata(path) {
    return comicMetadataMap[path] || {};
}

function showEditMetadataModal(path) {
    document.getElementById('metadata-path').value = path;
    document.getElementById('metadata-error').style.display = 'none';
    
    fetch('/api/comic/metadata?path=' + encodeURIComponent(path))
    .then(function(r) { if (!r.ok) throw Error('HTTP ' + r.status); return r.json(); })
    .then(function(d) {
        var metadata = d.success && d.metadata ? d.metadata : {};
        document.getElementById('metadata-title').value = metadata.title || '';
        document.getElementById('metadata-author').value = metadata.author || '';
        document.getElementById('metadata-publisher').value = metadata.publisher || '';
        document.getElementById('metadata-year').value = metadata.year || '';
        document.getElementById('metadata-tags').value = (metadata.tags || []).join(', ');
        document.getElementById('metadata-description').value = metadata.description || '';
        
        document.getElementById('edit-metadata-modal').classList.add('active');
    })
    .catch(function(e) {
        console.error('加载元数据失败:', e);
        document.getElementById('metadata-title').value = '';
        document.getElementById('metadata-author').value = '';
        document.getElementById('metadata-publisher').value = '';
        document.getElementById('metadata-year').value = '';
        document.getElementById('metadata-tags').value = '';
        document.getElementById('metadata-description').value = '';
        
        document.getElementById('edit-metadata-modal').classList.add('active');
    });
}

function closeEditMetadataModal() {
    document.getElementById('edit-metadata-modal').classList.remove('active');
}

function saveComicMetadata() {
    var path = document.getElementById('metadata-path').value;
    var title = document.getElementById('metadata-title').value.trim();
    var author = document.getElementById('metadata-author').value.trim();
    var publisher = document.getElementById('metadata-publisher').value.trim();
    var year = document.getElementById('metadata-year').value;
    var tagsInput = document.getElementById('metadata-tags').value.trim();
    var description = document.getElementById('metadata-description').value.trim();
    
    var tags = tagsInput ? tagsInput.split(/[,，]/).map(function(t) { return t.trim(); }).filter(function(t) { return t; }) : [];
    
    fetch('/api/comic/metadata', {
        method: 'POST',
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({
            path: path,
            title: title || null,
            author: author || null,
            publisher: publisher || null,
            year: year ? parseInt(year) : null,
            tags: tags,
            description: description || null
        })
    })
    .then(function(r) { if (!r.ok) throw Error('HTTP ' + r.status); return r.json(); })
    .then(function(d) {
        if (d.success) {
            showAlert('元数据保存成功');
            closeEditMetadataModal();
            loadComicMetadata();
        } else {
            document.getElementById('metadata-error').textContent = d.error || '保存失败';
            document.getElementById('metadata-error').style.display = 'block';
        }
    })
    .catch(function(e) {
        console.error('保存元数据失败:', e);
        document.getElementById('metadata-error').textContent = '保存失败: ' + e.message;
        document.getElementById('metadata-error').style.display = 'block';
    });
}

function editComicMetadataFromMenu() {
    contextMenu.classList.remove('active');
    showEditMetadataModal(contextComicPath);
}

function toggleComicFavorite(path, title, cover) {
    var decodedPath = decodeURIComponent(path);
    fetch('/api/favorites/check?type=comic&path=' + encodeURIComponent(decodedPath))
    .then(function(r) { return r.json(); })
    .then(function(d) {
        var isFavorite = d.success && d.is_favorite;
        if (isFavorite) {
            return fetch('/api/favorites/remove', {
                method: 'DELETE',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ type: 'comic', path: decodedPath })
            });
        } else {
            return fetch('/api/favorites/add', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({
                    type: 'comic',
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
            loadComicFavorites();
        }
    })
    .catch(function(e) {
        console.error('收藏操作失败:', e);
    });
}

function renderCategoryTabs() {
    var allCount = allComics.length;

    var tabs = [];
    tabs.push({ id: 'all', label: '全部', count: allCount });
    shelfData.forEach(function(cat) {
        tabs.push({ id: cat.id, label: cat.name, count: cat.book_count || 0 });
    });
    // Vue 化后：tabs 结构数据委托 comics.html 内联 Vue 实例（ShelfVueSync），保留 innerHTML 兜底
    if (window.ShelfVueSync && window.ShelfVueSync.setTabs) {
        window.ShelfVueSync.setTabs(tabs, currentCategoryId);
        return;
    }

    var html = '<button class="comics-category-tab' + (currentCategoryId === 'all' ? ' active' : '') + '" data-category-id="all">' +
        '全部 <span class="tab-count">' + allCount + '</span></button>';

    shelfData.forEach(function(cat) {
        html += '<button class="comics-category-tab' + (currentCategoryId === cat.id ? ' active' : '') + '" data-category-id="' + cat.id + '">' +
            cat.name + ' <span class="tab-count">' + (cat.book_count || 0) + '</span></button>';
    });

    categoryTabs.innerHTML = html;
}

function getComicShelfInfo(path) {
    for (var i = 0; i < shelfData.length; i++) {
        var cat = shelfData[i];
        var comics = cat.comics || [];
        for (var j = 0; j < comics.length; j++) {
            if (comics[j].path === path) {
                return {
                    category: cat,
                    comic: comics[j]
                };
            }
        }
    }
    return null;
}

function getComicsInCategory(categoryId) {
    if (categoryId === 'all') {
        var shelfMap = {};
        shelfData.forEach(function(cat) {
            (cat.comics || []).forEach(function(comic) {
                shelfMap[comic.path] = { ...comic, categoryName: cat.name };
            });
        });
        return allComics.map(function(ac) {
            var shelfInfo = shelfMap[ac.path];
            return shelfInfo ? { ...ac, ...shelfInfo } : { ...ac, title: ac.name };
        });
    }
    var cat = shelfData.find(function(c) { return c.id === categoryId; });
    return cat ? (cat.comics || []).map(function(comic) {
        return { ...comic, categoryName: cat.name };
    }) : [];
}

function renderComics() {
    var shelfComics = getComicsInCategory(currentCategoryId);
    var filtered = shelfComics;

    var keyword = (searchInput.value || '').trim().toLowerCase();
    if (keyword) {
        filtered = filtered.filter(function(c) {
            var comicInfo = allComics.find(function(ac) { return ac.path === c.path; });
            var title = c.title || (comicInfo ? comicInfo.name : '') || '';
            return title.toLowerCase().includes(keyword);
        });
    }

    var statusVal = statusFilter.value;
    if (statusVal) {
        filtered = filtered.filter(function(c) {
            return c.status === statusVal;
        });
    }

    var sb = sortBy.value;
    var so = sortOrder.value;
    filtered.sort(function(a, b) {
        var valA, valB;
        switch (sb) {
            case 'title':
                valA = a.title || '';
                valB = b.title || '';
                break;
            case 'status':
                var statusOrder = { '在读': 0, '未读': 1, '已读': 2 };
                valA = statusOrder[a.status] !== undefined ? statusOrder[a.status] : 3;
                valB = statusOrder[b.status] !== undefined ? statusOrder[b.status] : 3;
                break;
            case 'added':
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

    if (!filtered.length) {
        comicsGrid.innerHTML = '<div class="comics-empty-state"><div class="comics-empty-icon"><img src="/icons/ic_book.svg" alt="" class="icon-xl"></div><div class="comics-empty-text">' + (currentCategoryId === 'all' ? '暂无漫画，请点击右上角添加' : '该分类暂无漫画') + '</div></div>';
        return;
    }

    comicsGrid.innerHTML = filtered.map(function(c) {
        var comicInfo = allComics.find(function(ac) { return ac.path === c.path; });
        var cover = comicInfo ? (comicInfo.cover ? 'data:image/jpeg;base64,' + comicInfo.cover : '') : '';
        var title = c.title || (comicInfo ? comicInfo.name : '') || '未知漫画';
        var status = c.status || '';
        var pageCount = comicInfo ? comicInfo.page_count : '';
        
        var metadata = getComicMetadata(c.path);
        var author = metadata.author || '';
        var year = metadata.year || '';
        var tags = metadata.tags || [];

        var statusBadge = '';
        var statusText = '';
        if (status === '已读') {
            statusBadge = '<div class="comics-status-badge comics-status-read">已读</div>';
            statusText = '已读';
        } else if (status === '在读') {
            statusBadge = '<div class="comics-status-badge comics-status-reading">在读</div>';
            statusText = '在读';
        } else if (status === '未读') {
            statusBadge = '<div class="comics-status-badge comics-status-unread">未读</div>';
            statusText = '未读';
        }

        var authorHtml = author ? '<span class="comics-meta-item comics-author"><img src="/icons/ic_user.svg" alt="" class="icon-sm"> ' + escapeHtml(author) + '</span>' : '';
        var yearHtml = year ? '<span class="comics-meta-item comics-year"><img src="/icons/ic_calendar.svg" alt="" class="icon-sm"> ' + year + '</span>' : '';
        var tagsHtml = tags.length > 0 ? tags.slice(0, 3).map(function(tag) {
            return '<span class="comics-meta-item comics-tag"># ' + escapeHtml(tag) + '</span>';
        }).join('') : '';

        return '<div class="comics-card" data-path="' + encodeURIComponent(c.path) + '" oncontextmenu="showComicsContextMenu(event, \'' + encodeURIComponent(c.path) + '\'); return false;">' +
            '<div class="comics-cover">' +
                (cover ? '<img src="' + cover + '" alt="" loading="lazy" onerror="this.parentElement.innerHTML=\'<div class=\\\'cover-placeholder\\\'><img src=\\\'/icons/ic_book.svg\\\' alt=\\\'\\\' class=\\\'icon-lg\\\'></div>\'">' : '<div class="cover-placeholder"><img src="/icons/ic_book.svg" alt="" class="icon-lg"></div>') +
                '<div class="comics-card-menu" onclick="event.stopPropagation(); showComicsContextMenu(event, \'' + encodeURIComponent(c.path) + '\');">⋮</div>' +
                '<div class="comics-favorite-btn' + (c.is_favorite ? ' active' : '') + '" onclick="event.stopPropagation(); toggleComicFavorite(\'' + encodeURIComponent(c.path) + '\', \'' + encodeURIComponent(title) + '\', \'' + encodeURIComponent(cover) + '\');" title="收藏"><img src="/icons/ic_star.svg" alt="" class="icon-sm"></div>' +
                statusBadge +
            '</div>' +
            '<div class="comics-title-text" title="' + escapeHtml(title) + '">' + escapeHtml(title) + '</div>' +
            '<div class="comics-card-meta">' +
                (pageCount ? '<span class="comics-page-count">' + pageCount + '页</span>' : '') +
                (statusText ? '<span class="comics-status-text">' + statusText + '</span>' : '') +
            '</div>' +
            '<div class="comics-card-meta-detail">' +
                authorHtml +
                yearHtml +
                tagsHtml +
            '</div>' +
        '</div>';
    }).join('');

    var cards = comicsGrid.querySelectorAll('.comics-card');
    cards.forEach(function(card) {
        card.addEventListener('click', function(e) {
            if (!e.target.classList.contains('comics-card-menu')) {
                var path = decodeURIComponent(card.dataset.path);
                openComic(path);
            }
        });
    });
}

function openComic(path) {
    var comic = allComics.find(function(c) { return c.path === path; });
    if (comic) {
        saveRecentComic(comic);
        loadRecentSection();
    }
    window.open('/comic-reader?comic=' + encodeURIComponent(path), '_blank');
}

function updateStats() {
    var total = allComics.length;
    var read = 0;
    var reading = 0;
    var unread = 0;

    var statusMap = {};
    shelfData.forEach(function(cat) {
        var comics = cat.comics || [];
        comics.forEach(function(comic) {
            if (comic.status === '已读') statusMap[comic.path] = '已读';
            else if (comic.status === '在读') statusMap[comic.path] = '在读';
            else if (comic.status === '未读') statusMap[comic.path] = '未读';
        });
    });

    allComics.forEach(function(comic) {
        var status = statusMap[comic.path];
        if (status === '已读') read++;
        else if (status === '在读') reading++;
        else if (status === '未读') unread++;
    });

    document.getElementById('stat-total').textContent = total;
    document.getElementById('stat-read').textContent = read;
    document.getElementById('stat-reading').textContent = reading;
    document.getElementById('stat-unread').textContent = unread;

    var allBtn = categoryTabs.querySelector('.comics-category-tab[data-category-id="all"] .tab-count');
    if (allBtn) allBtn.textContent = total;
    // Vue 化后：计数同步 comics.html 内联 Vue 实例
    if (window.ShelfVueSync && window.ShelfVueSync.updateCount) {
        window.ShelfVueSync.updateCount('all', total);
    }
}

function setActiveCategory(categoryId) {
    currentCategoryId = categoryId;
    // Vue 化后：激活态委托 comics.html 内联 Vue 实例，保证外部点击后 Vue 高亮同步
    if (window.ShelfVueSync && window.ShelfVueSync.setActive) {
        window.ShelfVueSync.setActive(categoryId);
    }
    var tabs = categoryTabs.querySelectorAll('.comics-category-tab');
    tabs.forEach(function(t) {
        t.classList.toggle('active', t.dataset.categoryId === categoryId);
    });
    renderComics();
}

function showCreateCategoryModal() {
    document.getElementById('category-name-input').value = '';
    document.getElementById('category-error').style.display = 'none';
    document.getElementById('create-category-modal').classList.add('active');
}

function closeCreateCategoryModal() {
    document.getElementById('create-category-modal').classList.remove('active');
}

function createCategory() {
    var name = document.getElementById('category-name-input').value.trim();

    if (!name) {
        document.getElementById('category-error').textContent = '请输入分类名称';
        document.getElementById('category-error').style.display = 'block';
        return;
    }

    fetch('/api/comic/shelf/category', {
        method: 'POST',
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({name: name})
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

function showAddComicModal() {
    selectedComics.clear();
    document.getElementById('add-comic-search').value = '';
    document.getElementById('add-comic-status').value = '';
    document.getElementById('add-comic-error').style.display = 'none';
    document.getElementById('add-comic-modal').classList.add('active');

    document.querySelectorAll('.comics-status-option').forEach(function(opt) {
        opt.classList.remove('active');
    });

    var categorySelect = document.getElementById('add-comic-category');
    categorySelect.innerHTML = '<option value="">请选择分类</option>';
    shelfData.forEach(function(cat) {
        var opt = document.createElement('option');
        opt.value = cat.id;
        opt.textContent = cat.name;
        categorySelect.appendChild(opt);
    });

    renderAddComicList();
}

function closeAddComicModal() {
    document.getElementById('add-comic-modal').classList.remove('active');
    selectedComics.clear();
}

function selectAddComicStatus(status) {
    var current = document.getElementById('add-comic-status').value;
    document.getElementById('add-comic-status').value = current === status ? '' : status;
    
    document.querySelectorAll('.comics-status-option').forEach(function(opt) {
        opt.classList.toggle('active', opt.dataset.status === status && current !== status);
    });
}

function renderAddComicList() {
    var keyword = (document.getElementById('add-comic-search').value || '').trim().toLowerCase();
    
    var shelfPaths = new Set();
    shelfData.forEach(function(cat) {
        (cat.comics || []).forEach(function(comic) {
            shelfPaths.add(comic.path);
        });
    });

    var filtered = allComics.filter(function(c) {
        var inShelf = shelfPaths.has(c.path);
        var matchKeyword = !keyword || (c.name || '').toLowerCase().includes(keyword);
        return !inShelf && matchKeyword;
    });

    if (!filtered.length) {
        document.getElementById('add-comic-list').innerHTML = '<div style="padding:20px;text-align:center;color:var(--text3);font-size:13px;">' + (keyword ? '未找到匹配漫画' : '所有漫画都已添加到书架中') + '</div>';
        return;
    }

    document.getElementById('add-comic-list').innerHTML = filtered.map(function(c) {
        var cover = c.cover ? 'data:image/jpeg;base64,' + c.cover : '';
        var selected = selectedComics.has(c.path);
        return '<div class="add-comic-item' + (selected ? ' selected' : '') + '" data-path="' + c.path + '" onclick="toggleSelectAddComic(\'' + c.path + '\')">' +
            '<input type="checkbox" class="add-comic-checkbox"' + (selected ? ' checked' : '') + ' onchange="toggleSelectAddComic(\'' + c.path + '\')">' +
            '<div class="add-comic-cover">' +
                (cover ? '<img src="' + cover + '" alt="" loading="lazy" onerror="this.parentElement.innerHTML=\'<div class=\\\'cover-placeholder\\\'><img src=\\\'/icons/ic_book.svg\\\' alt=\\\'\\\' class=\\\'icon-md\\\'></div>\'">' : '<div class="cover-placeholder"><img src="/icons/ic_book.svg" alt="" class="icon-md"></div>') +
            '</div>' +
            '<div class="add-comic-info">' +
                '<div class="add-comic-name" title="' + (c.name || '') + '">' + (c.name || '') + '</div>' +
                '<div class="add-comic-path">' + (c.path || '') + '</div>' +
            '</div>' +
        '</div>';
    }).join('');
}

function toggleSelectAddComic(path) {
    if (selectedComics.has(path)) {
        selectedComics.delete(path);
    } else {
        selectedComics.add(path);
    }
    renderAddComicList();
}

function confirmAddComics() {
    if (selectedComics.size === 0) {
        document.getElementById('add-comic-error').textContent = '请选择要添加的漫画';
        document.getElementById('add-comic-error').style.display = 'block';
        return;
    }

    var categoryId = document.getElementById('add-comic-category').value;
    if (!categoryId) {
        document.getElementById('add-comic-error').textContent = '请选择目标分类';
        document.getElementById('add-comic-error').style.display = 'block';
        return;
    }

    var status = document.getElementById('add-comic-status').value;

    var count = 0;
    var total = selectedComics.size;

    selectedComics.forEach(function(path) {
        fetch('/api/comic/shelf/add', {
            method: 'POST',
            headers: {'Content-Type': 'application/json'},
            body: JSON.stringify({
                path: path,
                category_id: categoryId,
                status: status || null
            })
        })
        .then(function() { count++; })
        .catch(function() { count++; })
        .finally(function() {
            if (count >= total) {
                showAlert('已添加 ' + total + ' 本漫画');
                closeAddComicModal();
                loadShelf();
            }
        });
    });
}

function showComicsContextMenu(e, path) {
    contextComicPath = decodeURIComponent(path);
    e.preventDefault();
    contextMenu.style.left = e.pageX + 'px';
    contextMenu.style.top = e.pageY + 'px';
    contextMenu.classList.add('active');
}

function openComicFromMenu() {
    contextMenu.classList.remove('active');
    openComic(contextComicPath);
}

function editComicStatusFromMenu() {
    contextMenu.classList.remove('active');
    showEditComicStatusModal(contextComicPath);
}

function removeComicFromShelfMenu() {
    contextMenu.classList.remove('active');
    showConfirm('确定要从书架移除这本漫画吗？', function() {
        fetch('/api/comic/shelf/remove', {
            method: 'DELETE',
            headers: {'Content-Type': 'application/json'},
            body: JSON.stringify({path: contextComicPath})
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
            console.error('移除漫画失败:', e);
            showAlert('移除失败: ' + e.message);
        });
    }, '确认移除');
}

function showEditComicStatusModal(path) {
    var shelfInfo = getComicShelfInfo(path);
    if (!shelfInfo) {
        showAlert('漫画不在书架中');
        return;
    }

    var comic = shelfInfo.comic;
    document.getElementById('add-comic-status').value = comic.status || '';
    document.getElementById('add-comic-error').style.display = 'none';

    var categorySelect = document.getElementById('add-comic-category');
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

    document.querySelectorAll('.comics-status-option').forEach(function(opt) {
        opt.classList.toggle('active', opt.dataset.status === comic.status);
    });

    document.querySelectorAll('.add-comic-item').forEach(function(item) {
        item.style.display = 'none';
    });

    var modal = document.getElementById('add-comic-modal');
    var title = modal.querySelector('.comics-modal-title');
    var saveBtn = modal.querySelector('.comics-modal-btn-save');
    
    title.textContent = '编辑漫画状态';
    saveBtn.textContent = '保存';
    saveBtn.onclick = function() { saveComicStatus(path); };

    document.getElementById('add-comic-search').value = '';
    document.getElementById('add-comic-list').innerHTML = '<div style="padding:20px;text-align:center;color:var(--text3);font-size:13px;">正在编辑漫画状态</div>';
    
    modal.classList.add('active');
}

function saveComicStatus(path) {
    var categoryId = document.getElementById('add-comic-category').value;
    var status = document.getElementById('add-comic-status').value;

    if (!categoryId) {
        document.getElementById('add-comic-error').textContent = '请选择分类';
        document.getElementById('add-comic-error').style.display = 'block';
        return;
    }

    fetch('/api/comic/shelf/add', {
        method: 'POST',
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({
            path: path,
            category_id: categoryId,
            status: status || null
        })
    })
    .then(function(r) { if (!r.ok) throw Error('HTTP ' + r.status); return r.json(); })
    .then(function(d) {
        if (d.success) {
            showAlert('状态更新成功');
            closeAddComicModal();
            loadShelf();
        } else {
            document.getElementById('add-comic-error').textContent = d.error || '保存失败';
            document.getElementById('add-comic-error').style.display = 'block';
        }
    })
    .catch(function(e) {
        console.error('保存状态失败:', e);
        document.getElementById('add-comic-error').textContent = '保存失败: ' + e.message;
        document.getElementById('add-comic-error').style.display = 'block';
    });
}

function getRecentComics() {
    try {
        var saved = localStorage.getItem('recentComics');
        return saved ? JSON.parse(saved) : [];
    } catch (e) {
        return [];
    }
}

function saveRecentComic(comic) {
    var recentComics = getRecentComics();
    var idx = recentComics.findIndex(function(c) { return c.path === comic.path; });
    if (idx >= 0) recentComics.splice(idx, 1);
    recentComics.unshift({
        name: comic.name,
        path: comic.path,
        cover: comic.cover,
        page_count: comic.page_count,
        time: Date.now()
    });
    if (recentComics.length > 20) recentComics = recentComics.slice(0, 20);
    try {
        localStorage.setItem('recentComics', JSON.stringify(recentComics));
    } catch (e) {}
}

function loadRecentSection() {
    var recentComics = getRecentComics();
    if (recentComics.length > 0) {
        document.getElementById('recent-section').style.display = 'block';
        renderRecentComics(recentComics);
    } else {
        document.getElementById('recent-section').style.display = 'none';
    }
}

function renderRecentComics(recentComics) {
    var container = document.getElementById('recent-list');
    container.innerHTML = recentComics.slice(0, 8).map(function(c) {
        return '<div class="recent-card" onclick="openComic(\'' + escapeAttr(c.path) + '\')" title="' + escapeHtml(c.name) + '">' +
            '<div class="recent-cover">' +
                (c.cover ? '<img src="data:image/jpeg;base64,' + c.cover + '" alt="">' : '<div class="cover-placeholder"><img src="/icons/ic_book.svg" alt="" class="icon-md"></div>') +
            '</div>' +
            '<div class="recent-name">' + escapeHtml(c.name) + '</div>' +
        '</div>';
    }).join('');
}

function escapeHtml(s) {
    if (s == null) return '';
    return String(s).replace(/[&<>"']/g, function(ch) {
        var map = { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' };
        return map[ch];
    });
}

function escapeAttr(s) {
    if (s == null) return '';
    return String(s).replace(/[&<>"']/g, function(ch) {
        var map = { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' };
        return map[ch];
    });
}

function debounce(fn, delay) {
    var timer;
    return function(...args) {
        clearTimeout(timer);
        timer = setTimeout(function() { fn(...args); }, delay);
    };
}

searchInput.addEventListener('keydown', function(e) {
    if (e.key === 'Enter') renderComics();
});
searchInput.addEventListener('input', debounce(renderComics, 300));

categoryTabs.addEventListener('click', function(e) {
    var tab = e.target.closest('.comics-category-tab');
    if (tab) {
        setActiveCategory(tab.dataset.categoryId);
    }
});

statusFilter.addEventListener('change', renderComics);
sortBy.addEventListener('change', renderComics);
sortOrder.addEventListener('change', renderComics);

document.getElementById('add-comic-search').addEventListener('input', renderAddComicList);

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

document.getElementById('add-comic-modal').addEventListener('click', function(e) {
    if (e.target === document.getElementById('add-comic-modal')) {
        closeAddComicModal();
    }
});

document.getElementById('edit-metadata-modal').addEventListener('click', function(e) {
    if (e.target === document.getElementById('edit-metadata-modal')) {
        closeEditMetadataModal();
    }
});

loadComics();
})();
