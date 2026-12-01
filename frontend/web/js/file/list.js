/* file/list.js - 文件列表渲染 + 导航 + 排序 + 搜索
 * 拆分自原 file_inline.js (2026-08-18)
 * 职责：加载文件列表、面包屑、双面板切换、排序、过滤、搜索（含递归）
 * 加载顺序：第 2 个加载
 */

let fmMobileMultiSelect = false;

function loadFilesSilent(dir, panel) {
    fetch('/api/file/list?dir=' + encodeURIComponent(dir || ''))
        .then(r => r.json())
        .then(function(files) {
            panels[panel].allFiles = Array.isArray(files) ? files : [];
            renderFiles(panel);
            fetchSecurityStatus(panels[panel].allFiles, panel);
        })
        .catch(function(){});
}

function loadFiles(dir, panel) {
    const p = panels[panel];
    p.currentDir = dir || '';
    const parts = p.currentDir.split('/');
    p.parentDir = parts.length > 1 ? parts.slice(0, -1).join('/') : '';
    p.selectedFiles.clear();
    updateSelectionUI();
    updatePanelTitle(panel);
    
    fetch(`/api/file/list?dir=${encodeURIComponent(p.currentDir)}`)
        .then(r => r.json())
        .then(files => {
            p.allFiles = Array.isArray(files) ? files : [];
            renderBreadcrumbs(panel);
            renderFiles(panel);
            updateStatus();
            updatePanelTitle(panel);
            fetchSecurityStatus(p.allFiles, panel);
        })
        .catch(e => {
            const emptyState = document.getElementById('empty-state-' + panel);
            emptyState.style.display = 'flex';
            emptyState.querySelector('.fm-empty-text').textContent = '加载失败：' + e.message;
            document.getElementById('file-grid-' + panel).innerHTML = '';
            document.getElementById('file-list-' + panel).innerHTML = '';
        });
}

function renderBreadcrumbs(panel) {
    const p = panels[panel];
    const bc = document.getElementById('breadcrumbs');
    // 根名是异步取的（/api/file/roots）：首次渲染先显示 @0，取到后自动重渲染一次
    if (!_fmRootsLoaded) {
        loadFmRoots(function () { renderBreadcrumbs(panel); });
    }
    let html = '<div class="fm-breadcrumb">';
    html += `<span class="fm-breadcrumb-item ${!p.currentDir ? 'current' : ''}" onclick="navigateTo('', '${panel}')"><img src="/icons/fm_home.svg" alt="根目录">根目录</span>`;
    
    if (p.currentDir) {
        const parts = p.currentDir.split('/');
        let accumulated = '';
        parts.forEach((part, i) => {
            accumulated += (accumulated ? '/' : '') + part;
            const isLast = i === parts.length - 1;
            // 多根路径形如 @0/movies：把 @0 换成真实根目录名，否则用户看不出在哪个盘
            const label = /^@\d+$/.test(part) ? (fmRoots[part] || part) : part;
            html += `<span class="fm-breadcrumb-sep">›</span>`;
            html += `<span class="fm-breadcrumb-item ${isLast ? 'current' : ''}" onclick="navigateTo('${accumulated}', '${panel}')">${escapeHtml(label)}</span>`;
        });
    }
    
    html += '</div>';
    bc.innerHTML = html;
}

function updatePanelTitle(panel) {
    const title = document.querySelector(`#fm-panel-${panel} .fm-panel-title`);
    if (title) {
        const dir = panels[panel].currentDir;
        title.textContent = `📍 ${fmDirLabel(dir)}`;
    }
    const mobilePath = document.getElementById('fm-mobile-path');
    if (mobilePath && panel === activePanel) {
        mobilePath.textContent = fmDirLabel(panels[panel].currentDir) || '根目录';
        mobilePath.title = mobilePath.textContent;
    }
}

function navigateTo(dir, panel) {
    closeFmMobileMenu();
    if (fmMobileMultiSelect) toggleFmMultiSelect(false);
    const p = panels[panel];
    p.searchQuery = '';
    document.getElementById('fm-search').value = '';
    activePanel = panel;
    loadFiles(dir, panel);
}

function selectAllMobileFiles() {
    fmMobileMultiSelect = true;
    document.body.classList.add('fm-multi-select');
    const btn = document.getElementById('fm-mobile-multiselect');
    if (btn) {
        btn.classList.add('active');
        btn.setAttribute('aria-pressed', 'true');
    }
    const selected = panels[activePanel].selectedFiles;
    selected.clear();
    getFilteredFiles(activePanel).forEach(function (file) { selected.add(file.path); });
    updateSelectionUI();
    renderFiles(activePanel);
}

function toggleFmMultiSelect(force) {
    fmMobileMultiSelect = typeof force === 'boolean' ? force : !fmMobileMultiSelect;
    if (!fmMobileMultiSelect) {
        panels.left.selectedFiles.clear();
        panels.right.selectedFiles.clear();
    }
    document.body.classList.toggle('fm-multi-select', fmMobileMultiSelect);
    const btn = document.getElementById('fm-mobile-multiselect');
    if (btn) {
        btn.classList.toggle('active', fmMobileMultiSelect);
        btn.setAttribute('aria-pressed', String(fmMobileMultiSelect));
    }
    updateSelectionUI();
    renderFiles(activePanel);
}

function toggleFmMobileMenu(force) {
    const menu = document.getElementById('fm-mobile-menu');
    const backdrop = document.getElementById('fm-mobile-menu-backdrop');
    if (!menu || !backdrop) return;
    const show = typeof force === 'boolean' ? force : menu.hidden;
    menu.hidden = !show;
    backdrop.hidden = !show;
    const trigger = document.getElementById('fm-mobile-menu-btn');
    if (trigger) trigger.setAttribute('aria-expanded', String(show));
}

function closeFmMobileMenu() {
    const menu = document.getElementById('fm-mobile-menu');
    const backdrop = document.getElementById('fm-mobile-menu-backdrop');
    if (menu) menu.hidden = true;
    if (backdrop) backdrop.hidden = true;
    const trigger = document.getElementById('fm-mobile-menu-btn');
    if (trigger) trigger.setAttribute('aria-expanded', 'false');
}

document.addEventListener('keydown', function (e) {
    if (e.key === 'Escape') closeFmMobileMenu();
});

function setPanelMode(mode) {
    if (mode === 'double' && window.matchMedia('(max-width: 768px)').matches) {
        mode = 'single';
    }
    panelMode = mode;
    const rightPanel = document.getElementById('fm-panel-right');
    const btnSingle = document.getElementById('btn-panel-single');
    const btnDouble = document.getElementById('btn-panel-double');
    const btnCompare = document.getElementById('btn-compare');
    
    if (mode === 'double') {
        rightPanel.style.display = 'flex';
        btnDouble.classList.add('active');
        btnSingle.classList.remove('active');
        btnCompare.style.display = 'flex';
        if (panels.right.currentDir === '') {
            loadFiles('', 'right');
        }
    } else {
        rightPanel.style.display = 'none';
        btnSingle.classList.add('active');
        btnDouble.classList.remove('active');
        btnCompare.style.display = 'none';
        activePanel = 'left';
    }
    updateSelectionUI();
}

const _fmMobileLayoutQuery = window.matchMedia('(max-width: 768px)');
function _syncFilePanelModeToViewport() {
    if (_fmMobileLayoutQuery.matches && panelMode === 'double') {
        setPanelMode('single');
    }
}
if (_fmMobileLayoutQuery.addEventListener) {
    _fmMobileLayoutQuery.addEventListener('change', _syncFilePanelModeToViewport);
} else if (_fmMobileLayoutQuery.addListener) {
    _fmMobileLayoutQuery.addListener(_syncFilePanelModeToViewport);
}
_syncFilePanelModeToViewport();

function closePanel(panel) {
    if (panel === 'right') {
        setPanelMode('single');
    }
}

function getFilteredFiles(panel) {
    const p = panels[panel];
    
    // 递归搜索模式：有搜索词就走搜索结果（即使为空），不回退到 allFiles
    if (searchMode === 'recursive' && p.searchQuery) {
        let files = p.searchResults.slice();
        const folders = files.filter(f => f.type === 'dir');
        const regular = files.filter(f => f.type !== 'dir');
        folders.sort((a, b) => sortCompare(a, b, p.sortField, p.sortOrder));
        regular.sort((a, b) => sortCompare(a, b, p.sortField, p.sortOrder));
        return [...folders, ...regular];
    }
    
    let files = p.allFiles.slice();
    
    if (p.searchQuery && searchMode === 'current') {
        const q = p.searchQuery.toLowerCase();
        files = files.filter(f => f.name.toLowerCase().includes(q));
    }
    
    const folders = files.filter(f => f.type === 'dir');
    const regular = files.filter(f => f.type !== 'dir');
    
    folders.sort((a, b) => sortCompare(a, b, p.sortField, p.sortOrder));
    regular.sort((a, b) => sortCompare(a, b, p.sortField, p.sortOrder));
    
    return [...folders, ...regular];
}

function sortCompare(a, b, field, order) {
    let va, vb;
    if (field === 'name') {
        va = a.name.toLowerCase();
        vb = b.name.toLowerCase();
    } else if (field === 'size') {
        va = a.size || 0;
        vb = b.size || 0;
    } else if (field === 'modified') {
        va = a.modified || 0;
        vb = b.modified || 0;
    }
    if (va < vb) return order === 'asc' ? -1 : 1;
    if (va > vb) return order === 'asc' ? 1 : -1;
    return 0;
}

function sortBy(field, panel) {
    const p = panels[panel];
    if (p.sortField === field) {
        p.sortOrder = p.sortOrder === 'asc' ? 'desc' : 'asc';
    } else {
        p.sortField = field;
        p.sortOrder = field === 'name' ? 'asc' : 'desc';
    }
    renderFiles(panel);
}

function renderFiles(panel) {
    const p = panels[panel];
    const files = getFilteredFiles(panel);
    const emptyState = document.getElementById('empty-state-' + panel);
    const gridEl = document.getElementById('file-grid-' + panel);
    const listEl = document.getElementById('file-list-' + panel);
    const listWrap = document.getElementById('file-list-wrap-' + panel);
    
    if (files.length === 0 && !p.currentDir) {
        emptyState.style.display = 'flex';
        emptyState.querySelector('.fm-empty-text').textContent = p.searchQuery ? '没有找到匹配的文件' : '此文件夹为空';
        gridEl.innerHTML = '';
        listEl.innerHTML = '';
        return;
    }
    
    emptyState.style.display = 'none';
    
    if (p.currentView === 'grid') {
        listWrap.style.display = 'none';
        gridEl.style.display = 'grid';
        gridEl.innerHTML = files.map(f => {
            const isSelected = p.selectedFiles.has(f.path);
            const cached = p.securityCache[f.path];
            const secClass = cached && cached.status === 'dangerous' ? 'dangerous-file' : '';
            const secIcon = cached && cached.status ? getSecurityIconHtml(cached.status, cached.threat_name) : '';
            // 文件夹可接收拖放（同面板内拖进子目录、跨面板拖到目标文件夹）
            const folderDrop = f.type === 'dir'
                ? ` ondragover="handleFolderDragOver(event)" ondragleave="handleFolderDragLeave(event)" ondrop="handleDropOnFolder(event, '${panel}', '${escapeAttr(f.path)}')"`
                : '';
            return `<div class="fm-grid-item ${isSelected ? 'selected' : ''} ${secClass}" 
                data-path="${escapeAttr(f.path)}"
                draggable="true"
                ondragstart="handleDragStart(event, '${panel}', '${escapeAttr(f.path)}')"
                ondragend="handleDragEnd(event)"
                onclick="handleItemClick(event, '${panel}', '${escapeAttr(f.path)}')"
                ondblclick="handleItemDblClick('${panel}', '${escapeAttr(f.path)}', '${escapeAttr(f.name)}')"
                oncontextmenu="showContextMenu(event, '${panel}', '${escapeAttr(f.path)}')"${folderDrop}>
                <div class="fm-grid-icon">${getIcon(f.name, f.type)}</div>
                <div class="fm-grid-name">${escapeHtml(f.name)}<span class="fm-security-icon">${secIcon}</span></div>
            </div>`;
        }).join('');
    } else {
        listWrap.style.display = 'block';
        gridEl.style.display = 'none';
        
        let headers = document.querySelectorAll(`#fm-panel-${panel} .fm-list-header-item`);
        headers.forEach(h => {
            h.classList.remove('sort-asc', 'sort-desc');
            if (h.textContent.includes('名称') && p.sortField === 'name') h.classList.add(p.sortOrder === 'asc' ? 'sort-asc' : 'sort-desc');
            if (h.textContent.includes('大小') && p.sortField === 'size') h.classList.add(p.sortOrder === 'asc' ? 'sort-asc' : 'sort-desc');
            if (h.textContent.includes('修改日期') && p.sortField === 'modified') h.classList.add(p.sortOrder === 'asc' ? 'sort-asc' : 'sort-desc');
        });
        
        listEl.innerHTML = files.map(f => {
            const isSelected = p.selectedFiles.has(f.path);
            const type = f.type === 'dir' ? '文件夹' : getFileType(f.name);
            const cached = p.securityCache[f.path];
            const secClass = cached && cached.status === 'dangerous' ? 'dangerous-file' : '';
            const secIcon = cached && cached.status ? getSecurityIconHtml(cached.status, cached.threat_name) : '';
            const threatBadge = secClass ? `<span class="fm-threat-badge">威胁：${escapeHtml(cached.threat_name || '未知')}</span>` : '';
            const folderDrop = f.type === 'dir'
                ? ` ondragover="handleFolderDragOver(event)" ondragleave="handleFolderDragLeave(event)" ondrop="handleDropOnFolder(event, '${panel}', '${escapeAttr(f.path)}')"`
                : '';
            return `<div class="fm-list-item ${isSelected ? 'selected' : ''} ${secClass}"
                data-path="${escapeAttr(f.path)}"
                draggable="true"
                ondragstart="handleDragStart(event, '${panel}', '${escapeAttr(f.path)}')"
                ondragend="handleDragEnd(event)"
                onclick="handleItemClick(event, '${panel}', '${escapeAttr(f.path)}')"
                ondblclick="handleItemDblClick('${panel}', '${escapeAttr(f.path)}', '${escapeAttr(f.name)}')"
                oncontextmenu="showContextMenu(event, '${panel}', '${escapeAttr(f.path)}')"${folderDrop}>
                <div class="fm-list-name">
                    <span class="fm-list-icon">${getIcon(f.name, f.type)}</span>
                    <span class="fm-list-name-text">${escapeHtml(f.name)}</span>
                    <span class="fm-security-icon">${secIcon}</span>
                    ${threatBadge}
                </div>
                <div class="fm-list-size">${f.type === 'dir' ? '-' : formatSize(f.size)}</div>
                <div class="fm-list-time">${formatTime(f.modified)}</div>
                <div class="fm-list-type">${type}</div>
            </div>`;
        }).join('');
    }
}

function handleItemClick(e, panel, path) {
    activePanel = panel;
    const p = panels[panel];
    const hasModifier = e.ctrlKey || e.metaKey || e.shiftKey;

    // 手机单面板：文件夹轻点即进入；文件第一次轻点选中，再轻点已唯一选中的文件即打开。
    // 旧实现每次点击都重绘节点，桌面 dblclick 在触屏上很难稳定触发。
    if (!hasModifier && window.matchMedia('(max-width: 768px)').matches) {
        if (fmMobileMultiSelect) {
            if (p.selectedFiles.has(path)) p.selectedFiles.delete(path);
            else p.selectedFiles.add(path);
            updateSelectionUI();
            renderFiles(panel);
            return;
        }
        const item = getFilteredFiles(panel).find(f => f.path === path);
        if (item && item.type === 'dir') {
            navigateTo(path, panel);
            return;
        }
        if (p.selectedFiles.size === 1 && p.selectedFiles.has(path)) {
            openFile(panel, path, item ? item.name : path.split('/').pop());
            return;
        }
    }

    if (e.ctrlKey || e.metaKey) {
        if (p.selectedFiles.has(path)) {
            p.selectedFiles.delete(path);
        } else {
            p.selectedFiles.add(path);
        }
    } else if (e.shiftKey) {
        p.selectedFiles.add(path);
    } else {
        p.selectedFiles.clear();
        p.selectedFiles.add(path);
    }
    updateSelectionUI();
    renderFiles(panel);
}

function handleItemDblClick(panel, path, name) {
    openFile(panel, path, name);
}

function openSelected() {
    const p = panels[activePanel];
    if (p.selectedFiles.size === 0) return;
    const path = Array.from(p.selectedFiles)[0];
    const file = p.allFiles.find(f => f.path === path);
    if (file) openFile(activePanel, path, file.name);
}

function showSelectedContextMenu(button) {
    const p = panels[activePanel];
    if (p.selectedFiles.size !== 1) return;
    const path = Array.from(p.selectedFiles)[0];
    const rect = button.getBoundingClientRect();
    showContextMenu({
        preventDefault: function () {},
        clientX: rect.left,
        clientY: rect.bottom + 4
    }, activePanel, path);
}

function openFile(panel, path, name) {
    const cached = panels[panel].securityCache[path];
    if (cached && cached.status === 'dangerous') {
        showSecurityWarning(name, () => _openFileInternal(panel, path, name));
        return;
    }
    let isDangerous = false;
    const gridItems = document.querySelectorAll(`#file-grid-${panel} .fm-grid-item`);
    const listItems = document.querySelectorAll(`#file-list-${panel} .fm-list-item`);
    for (const item of gridItems) {
        if (item.dataset.path === path && item.classList.contains('dangerous-file')) { isDangerous = true; break; }
    }
    if (!isDangerous) {
        for (const item of listItems) {
            if (item.dataset.path === path && item.classList.contains('dangerous-file')) { isDangerous = true; break; }
        }
    }
    if (isDangerous) {
        showSecurityWarning(name, () => _openFileInternal(panel, path, name));
        return;
    }
    _openFileInternal(panel, path, name);
}

function _openFileInternal(panel, path, name) {
    const ext = name.split('.').pop().toLowerCase();
    const videoExt = ['mp4', 'mkv', 'avi', 'mov', 'flv', 'wmv', 'webm', 'm4v', 'ts', 'mpeg', 'mpg', '3gp', 'f4v', 'm2ts', 'mts'];
    const bookExt = ['epub', 'pdf', 'mobi', 'azw3', 'txt'];
    const musicExt = ['mp3', 'flac', 'wav', 'ogg', 'm4a', 'aac', 'wma', 'opus', 'ape', 'aiff'];
    const comicExt = ['cbz', 'cbr', 'cbt', 'cb7', 'zip', 'rar', 'tar', '7z'];
    const imageExt = ['jpg', 'jpeg', 'png', 'gif', 'webp', 'bmp'];

    const p = panels[panel];
    const file = p.allFiles.find(f => f.path === path);
    if (file && file.type === 'dir') {
        navigateTo(path, panel);
        return;
    }

    if (videoExt.includes(ext)) {
        window.open(`/player?video=${encodeURIComponent(path)}`, '_blank');
    } else if (bookExt.includes(ext)) {
        window.open(`/reader?book=${encodeURIComponent(path)}`, '_blank');
    } else if (musicExt.includes(ext)) {
        window.open(`/music?path=${encodeURIComponent(path)}`, '_blank');
    } else if (comicExt.includes(ext)) {
        window.open(`/comic-reader?comic=${encodeURIComponent(path)}`, '_blank');
    } else if (imageExt.includes(ext)) {
        window.open(`/api/gallery/image?path=${encodeURIComponent(path)}`, '_blank');
    } else {
        downloadFile(path);
    }
}

function setView(view) {
    panels.left.currentView = view;
    panels.right.currentView = view;
    
    const gridBtn = document.getElementById('view-grid-btn');
    const listBtn = document.getElementById('view-list-btn');
    
    gridBtn.classList.toggle('active', view === 'grid');
    listBtn.classList.toggle('active', view === 'list');
    const mobileGridBtn = document.getElementById('mobile-view-grid-btn');
    const mobileListBtn = document.getElementById('mobile-view-list-btn');
    if (mobileGridBtn) mobileGridBtn.classList.toggle('active', view === 'grid');
    if (mobileListBtn) mobileListBtn.classList.toggle('active', view === 'list');
    
    localStorage.setItem('fm-view', view);
    
    renderFiles('left');
    if (panelMode === 'double') {
        renderFiles('right');
    }
}

function updateSelectionUI() {
    const p = panels[activePanel];
    const count = p.selectedFiles.size;
    
    document.getElementById('btn-back').disabled = !p.parentDir;
    const mobileBack = document.getElementById('fm-mobile-back');
    if (mobileBack) mobileBack.disabled = !p.parentDir;
    const selectionBar = document.getElementById('fm-mobile-selection-bar');
    if (selectionBar) {
        selectionBar.hidden = count === 0;
        document.body.classList.toggle('has-mobile-selection', count > 0);
        const label = document.getElementById('fm-mobile-selection-count');
        if (label) label.textContent = `已选 ${count} 项`;
        const openBtn = document.getElementById('fm-mobile-open');
        if (openBtn) openBtn.disabled = count !== 1;
        ['copy', 'move', 'delete', 'more'].forEach(function (name) {
            const btn = document.getElementById('fm-mobile-' + name);
            if (btn) btn.disabled = count === 0;
        });
    }
    const btnOpen = document.getElementById('btn-open');
    if (btnOpen) btnOpen.disabled = count !== 1;
    const btnMore = document.getElementById('btn-more');
    if (btnMore) btnMore.disabled = count === 0;
    document.getElementById('btn-delete').disabled = count === 0;
    document.getElementById('btn-rename').disabled = count !== 1;
    document.getElementById('btn-copy').disabled = count === 0;
    document.getElementById('btn-move').disabled = count === 0;
    document.getElementById('btn-compare').disabled = panelMode !== 'double' || count !== 1;
    document.getElementById('btn-extract').disabled = count === 0;
    document.getElementById('btn-compress').disabled = count === 0;
    
    const selText = count > 0 ? `已选择 ${count} 项 (${activePanel === 'left' ? '左栏' : '右栏'})` : '';
    // Vue 化后：状态栏选中文本委托 file.html 内联 Vue 实例（FileVueApi），保留原生兜底
    if (window.FileVueApi && window.FileVueApi.sel) {
        window.FileVueApi.sel(selText);
    } else {
        document.getElementById('status-selected').textContent = selText;
    }
}

function updateStatus() {
    const p = panels[activePanel];
    const files = getFilteredFiles(activePanel);
    const folders = files.filter(f => f.type === 'dir').length;
    const fileCount = files.length - folders;
    const totalSize = files.filter(f => f.type !== 'dir').reduce((sum, f) => sum + (f.size || 0), 0);
    
    let text = `${folders} 个文件夹，${fileCount} 个文件`;
    if (fileCount > 0) text += `，总计 ${formatSize(totalSize)}`;
    if (p.searchQuery) {
        const modeText = searchMode === 'recursive' ? '递归搜索' : '搜索';
        text = `${modeText}结果：${text}`;
    }
    
    document.getElementById('status-text').textContent = text;
}

function handleSearch(query) {
    const q = query.trim();
    const p = panels[activePanel];
    p.searchQuery = q;
    
    if (!q) {
        p.searchResults = [];
        if (_searchAbortController) {
            _searchAbortController.abort();
            _searchAbortController = null;
        }
        renderFiles(activePanel);
        updateStatus();
        return;
    }
    
    if (searchMode === 'recursive') {
        performRecursiveSearch(q);
    } else {
        renderFiles(activePanel);
        updateStatus();
    }
}

function toggleSearchMode() {
    searchMode = searchMode === 'current' ? 'recursive' : 'current';
    const btn = document.getElementById('search-mode-btn');
    if (btn) {
        btn.textContent = searchMode === 'current' ? '当前' : '递归';
        btn.classList.toggle('active', searchMode === 'recursive');
        btn.title = searchMode === 'current' ? '当前目录搜索' : '递归搜索子目录';
    }
    const q = panels[activePanel].searchQuery;
    if (q) {
        handleSearch(q);
    }
}

function performRecursiveSearch(keyword) {
    if (_searchTimeout) {
        clearTimeout(_searchTimeout);
    }
    if (_searchAbortController) {
        _searchAbortController.abort();
    }
    
    _searchTimeout = setTimeout(function() {
        _searchAbortController = new AbortController();
        const p = panels[activePanel];
        const dir = p.currentDir || '';
        
        fetch('/api/file/search?q=' + encodeURIComponent(keyword) + '&dir=' + encodeURIComponent(dir), {
            signal: _searchAbortController.signal
        })
            .then(r => r.json())
            .then(function(results) {
                if (Array.isArray(results)) {
                    p.searchResults = results.map(function(f) {
                        return {
                            name: f.name || f.path.split('/').pop(),
                            path: f.path,
                            type: f.type || (f.is_dir ? 'dir' : 'file'),
                            size: f.size || 0,
                            modified: f.modified || 0
                        };
                    });
                    renderFiles(activePanel);
                    updateStatus();
                }
            })
            .catch(function(e) {
                if (e.name !== 'AbortError') {
                    p.searchResults = [];
                    renderFiles(activePanel);
                    updateStatus();
                }
            });
    }, 300);
}
