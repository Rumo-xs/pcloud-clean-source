/* gallery_inline.js — 图库页面核心逻辑
 * 分页式查看（每页25张）+ 缩略图懒加载 + 智能预加载 ±10行 + 防抖
 * 依赖: image_viewer.js (openLightbox/closeLightbox/lightboxNav)
 */

// ============ 状态 ============
let allAlbums = [];
let currentAlbumIndex = -1;
let selectedImages = new Set();
let dateArchiveData = null;
let lightboxImages = [];

let currentPage = 0;
let totalPages = 0;
let totalImages = 0;
let currentKeyword = '';
let isLoading = false;
const PAGE_SIZE = 25;

// 懒加载 observer
let imgObserver = null;
// 防抖计时器
let _scrollDebounce = null;
let _resizeDebounce = null;
let _filterTimer = null;

// ============ 工具函数 ============
const escapeHtml = (s) => {
    if (s == null) return '';
    return String(s).replace(/[&<>"']/g, ch => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[ch]);
};
const escapeAttr = (s) => escapeHtml(s);

/** 防抖 */
const debounce = (fn, delay) => {
    let timer = null;
    return function(...args) {
        if (timer) clearTimeout(timer);
        timer = setTimeout(() => fn.apply(this, args), delay);
    };
};

/** 获取缩略图 URL */
const getThumbUrl = (url) => {
    const path = url.match(/[?&]path=([^&]+)/);
    if (!path) return url;
    return '/api/gallery/thumbnail?path=' + path[1] + '&size=300';
};

// ============ 懒加载初始化 ============
const initImgObserver = () => {
    if (imgObserver) return;
    if ('IntersectionObserver' in window) {
        imgObserver = new IntersectionObserver((entries) => {
            entries.forEach((entry) => {
                if (entry.isIntersecting) {
                    const img = entry.target;
                    const src = img.getAttribute('data-src');
                    if (src) {
                        img.src = src;
                        img.removeAttribute('data-src');
                    }
                    imgObserver.unobserve(img);
                }
            });
        }, { rootMargin: '300px 0px 300px 0px', threshold: 0.01 });
    }
};

/** 观察懒加载图片 — 智能预加载 ±10行 */
const observeLazyImages = (scope) => {
    const container = scope || document;
    const imgs = container.querySelectorAll('img[data-src]');
    if (imgObserver) {
        imgs.forEach(i => imgObserver.observe(i));
    } else {
        imgs.forEach(i => {
            const src = i.getAttribute('data-src');
            if (src) { i.src = src; i.removeAttribute('data-src'); }
        });
    }
};

// ============ 相册列表 ============
const loadGallery = async () => {
    try {
        const res = await fetch('/api/gallery/albums');
        const data = await res.json();
        allAlbums = data.albums || [];

        renderAlbumList();
        const firstWithImages = allAlbums.findIndex(a => a.count > 0 && a.path !== '__date__');
        currentAlbumIndex = firstWithImages >= 0 ? firstWithImages : (allAlbums.length > 0 ? 0 : -1);
        if (currentAlbumIndex >= 0) {
            selectAlbum(currentAlbumIndex);
        } else {
            renderEmpty();
        }
    } catch (e) {
        document.getElementById('gallery-grid').innerHTML =
            '<div class="empty-state" style="grid-column:1/-1;"><div class="empty-state-icon"><img src="/icons/ic_warning.svg" alt="" class="icon-lg"></div><div class="empty-state-text">加载失败：' + escapeHtml(e.message) + '</div></div>';
    }
};

const renderAlbumList = () => {
    const list = document.getElementById('gallery-album-list');
    if (allAlbums.length === 0) {
        list.innerHTML = '<div style="padding:16px;text-align:center;color:var(--text3);font-size:13px;">暂无相册</div>';
        return;
    }

    list.innerHTML = allAlbums.map((album, idx) => {
        const count = album.count || 0;
        const previewImg = album.preview || null;
        const isDateView = album.path === '__date__';
        const icon = isDateView ? '<img src="/icons/ic_calendar.svg" alt="" class="icon-sm">' : '<img src="/icons/ic_folder.svg" alt="" class="icon-sm">';
        const countText = isDateView ? '日期归档' : count + ' 张';
        return `
            <div class="gallery-album-item${idx === currentAlbumIndex ? ' active' : ''}" onclick="selectAlbum(${idx})">
                ${previewImg ? '<img src="' + previewImg + '" style="width:28px;height:28px;border-radius:var(--radius-sm);object-fit:cover;flex-shrink:0;">' : '<span class="album-icon">' + icon + '</span>'}
                <span style="flex:1;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;" title="${escapeHtml(album.name)}">${escapeHtml(album.name)}</span>
                <span class="album-count">${countText}</span>
            </div>
        `;
    }).join('');
};

const selectAlbum = (idx) => {
    currentAlbumIndex = idx;
    selectedImages.clear();
    dateArchiveData = null;
    currentKeyword = '';
    renderAlbumList();
    loadAlbumPage(1);
};

// ============ 分页加载 ============
const loadAlbumPage = async (page) => {
    const album = allAlbums[currentAlbumIndex];
    if (!album || isLoading) return;

    if (album.path === '__date__') {
        document.getElementById('gallery-album-title').innerHTML = '<img src="/icons/ic_calendar.svg" alt="" class="icon-md"> ' + escapeHtml(album.name);
        document.getElementById('gallery-subtitle').textContent = '按拍摄日期自动归档';
        document.getElementById('gallery-search').value = '';
        const delBtn = document.getElementById('gallery-delete-btn');
        if (delBtn) delBtn.style.display = 'none';
        const uploadBtn = document.getElementById('gallery-upload-btn');
        if (uploadBtn) uploadBtn.style.display = 'none';
        document.getElementById('gallery-batch-bar').style.display = 'none';
        document.getElementById('gallery-pagination').style.display = 'none';
        loadDateArchive();
        return;
    }

    document.getElementById('gallery-album-title').innerHTML = (album.path === '__all__' ? '<img src="/icons/ic_grid.svg" alt="" class="icon-md"> ' : '<img src="/icons/ic_image.svg" alt="" class="icon-md"> ') + escapeHtml(album.name);
    document.getElementById('gallery-search').value = currentKeyword;

    const delBtn = document.getElementById('gallery-delete-btn');
    if (delBtn) delBtn.style.display = (album.path === '' || album.path === '__all__') ? 'none' : '';
    const uploadBtn = document.getElementById('gallery-upload-btn');
    if (uploadBtn) uploadBtn.style.display = '';

    isLoading = true;
    initImgObserver();

    // 显示加载中
    const grid = document.getElementById('gallery-grid');
    grid.innerHTML = '<div class="empty-state" style="grid-column:1/-1;"><div class="empty-state-icon"><img src="/icons/ic_image.svg" alt="" class="icon-lg"></div><div class="empty-state-text">加载中...</div></div>';
    document.getElementById('gallery-pagination').style.display = 'none';
    lightboxImages = [];

    // 滚动到顶部
    window.scrollTo({ top: 0, behavior: 'smooth' });

    try {
        const params = new URLSearchParams();
        params.set('path', album.path);
        params.set('page', String(page));
        params.set('size', String(PAGE_SIZE));
        if (currentKeyword) params.set('keyword', currentKeyword);
        const res = await fetch('/api/gallery/album_images?' + params.toString());
        const data = await res.json();

        const images = data.images || [];
        totalImages = data.total || 0;
        totalPages = data.pages || 0;
        currentPage = data.page || page;

        document.getElementById('gallery-subtitle').textContent = '共 ' + totalImages + ' 张 · 第 ' + currentPage + '/' + (totalPages || 1) + ' 页';

        if (!images || images.length === 0) {
            grid.innerHTML = '<div class="empty-state" style="grid-column:1/-1;"><div class="empty-state-icon"><img src="/icons/ic_image.svg" alt="" class="icon-lg"></div><div class="empty-state-text">此相册暂无图片</div></div>';
        } else {
            renderImageGrid(images);
            renderPagination();
        }
        updateBatchBar();
    } catch (e) {
        grid.innerHTML = '<div class="empty-state" style="grid-column:1/-1;"><div class="empty-state-icon"><img src="/icons/ic_warning.svg" alt="" class="icon-lg"></div><div class="empty-state-text">加载失败：' + escapeHtml(e.message) + '</div></div>';
    } finally {
        isLoading = false;
    }
};

// ============ 图片网格渲染 ============
const renderImageGrid = (images) => {
    const grid = document.getElementById('gallery-grid');
    grid.innerHTML = '';
    lightboxImages = [];

    const frag = document.createDocumentFragment();
    images.forEach((img, i) => {
        lightboxImages.push(img.url);
        const idx = i;
        const isSelected = selectedImages.has(img.path);
        const thumbUrl = getThumbUrl(img.url);

        const card = document.createElement('div');
        card.className = 'image-card' + (isSelected ? ' selected' : '');
        card.setAttribute('data-path', img.path);
        card.onclick = () => openImageLightbox(idx);

        const check = document.createElement('div');
        check.className = 'image-check';
        check.onclick = (ev) => { ev.stopPropagation(); toggleImageSelect(img.path); };

        const imgEl = document.createElement('img');
        imgEl.setAttribute('data-src', thumbUrl);
        imgEl.alt = img.name || '';
        imgEl.loading = 'lazy';
        imgEl.decoding = 'async';
        imgEl.onerror = function() { this.src = '/icons/ic_image.svg'; this.style.objectFit = 'contain'; };

        card.appendChild(check);
        card.appendChild(imgEl);
        frag.appendChild(card);
    });
    grid.appendChild(frag);
    observeLazyImages(grid);
};

// ============ 分页控件 ============
const renderPagination = () => {
    const container = document.getElementById('gallery-pagination');
    if (!container) return;

    if (totalPages <= 1) {
        container.style.display = 'none';
        return;
    }

    container.style.display = 'flex';
    container.innerHTML = '';

    // 上一页
    const prevBtn = document.createElement('button');
    prevBtn.innerHTML = '<img src="/icons/ic_chevron_left.svg" alt="" style="width:14px;height:14px;">';
    prevBtn.disabled = currentPage <= 1;
    prevBtn.onclick = () => { if (currentPage > 1) loadAlbumPage(currentPage - 1); };
    container.appendChild(prevBtn);

    // 页码按钮 — 智能显示
    const maxVisible = 7;
    let start = Math.max(1, currentPage - 3);
    let end = Math.min(totalPages, start + maxVisible - 1);
    if (end - start < maxVisible - 1) start = Math.max(1, end - maxVisible + 1);

    if (start > 1) {
        const firstBtn = document.createElement('button');
        firstBtn.textContent = '1';
        firstBtn.onclick = () => loadAlbumPage(1);
        container.appendChild(firstBtn);
        if (start > 2) {
            const ellipsis = document.createElement('span');
            ellipsis.className = 'page-info';
            ellipsis.textContent = '...';
            container.appendChild(ellipsis);
        }
    }

    for (let p = start; p <= end; p++) {
        const btn = document.createElement('button');
        btn.textContent = String(p);
        if (p === currentPage) btn.classList.add('active');
        btn.onclick = () => loadAlbumPage(p);
        container.appendChild(btn);
    }

    if (end < totalPages) {
        if (end < totalPages - 1) {
            const ellipsis = document.createElement('span');
            ellipsis.className = 'page-info';
            ellipsis.textContent = '...';
            container.appendChild(ellipsis);
        }
        const lastBtn = document.createElement('button');
        lastBtn.textContent = String(totalPages);
        lastBtn.onclick = () => loadAlbumPage(totalPages);
        container.appendChild(lastBtn);
    }

    // 下一页
    const nextBtn = document.createElement('button');
    nextBtn.innerHTML = '<img src="/icons/ic_chevron_right.svg" alt="" style="width:14px;height:14px;">';
    nextBtn.disabled = currentPage >= totalPages;
    nextBtn.onclick = () => { if (currentPage < totalPages) loadAlbumPage(currentPage + 1); };
    container.appendChild(nextBtn);

    // 页码信息
    const info = document.createElement('span');
    info.className = 'page-info';
    info.textContent = currentPage + ' / ' + totalPages;
    container.appendChild(info);
};

// ============ 搜索防抖 ============
const filterImages = (keyword) => {
    if (_filterTimer) clearTimeout(_filterTimer);
    _filterTimer = setTimeout(() => {
        currentKeyword = (keyword || '').trim();
        currentPage = 0;
        lightboxImages = [];
        loadAlbumPage(1);
    }, 400);
};

// ============ 选择相关 ============
const renderEmpty = () => {
    document.getElementById('gallery-grid').innerHTML =
        '<div class="empty-state" style="grid-column:1/-1;"><div class="empty-state-icon"><img src="/icons/ic_image.svg" alt="" class="icon-lg"></div><div class="empty-state-text">暂无图片</div></div>';
    document.getElementById('gallery-pagination').style.display = 'none';
};

const openImageLightbox = (idx) => {
    openLightbox(lightboxImages, idx);
};

const updateBatchBar = () => {
    const bar = document.getElementById('gallery-batch-bar');
    const count = document.getElementById('gallery-selected-count');
    const selectAll = document.getElementById('gallery-select-all');
    const album = allAlbums[currentAlbumIndex];
    if (bar) {
        bar.style.display = (album && totalImages > 0 && album.path !== '__date__') ? 'flex' : 'none';
    }
    if (count) count.textContent = String(selectedImages.size);
    if (selectAll) {
        const visibleCards = document.querySelectorAll('#gallery-grid .image-card');
        let allChecked = 0;
        visibleCards.forEach(c => { if (selectedImages.has(c.getAttribute('data-path'))) allChecked++; });
        const totalVisible = visibleCards.length;
        if (totalVisible === 0) {
            selectAll.checked = false;
            selectAll.indeterminate = false;
        } else if (allChecked === 0) {
            selectAll.checked = false;
            selectAll.indeterminate = false;
        } else if (allChecked === totalVisible) {
            selectAll.checked = true;
            selectAll.indeterminate = false;
        } else {
            selectAll.checked = false;
            selectAll.indeterminate = true;
        }
    }
};

const toggleImageSelect = (path) => {
    if (selectedImages.has(path)) {
        selectedImages.delete(path);
    } else {
        selectedImages.add(path);
    }
    const card = document.querySelector('.image-card[data-path="' + CSS.escape(path) + '"]');
    if (card) card.classList.toggle('selected', selectedImages.has(path));
    updateBatchBar();
};

const toggleSelectAll = (checked) => {
    const visibleCards = document.querySelectorAll('#gallery-grid .image-card');
    const paths = [];
    visibleCards.forEach(c => {
        const p = c.getAttribute('data-path');
        if (p) paths.push(p);
    });
    if (checked) {
        paths.forEach(p => selectedImages.add(p));
    } else {
        paths.forEach(p => selectedImages.delete(p));
    }
    visibleCards.forEach(c => {
        c.classList.toggle('selected', selectedImages.has(c.getAttribute('data-path')));
    });
    updateBatchBar();
};

const clearImageSelection = () => {
    selectedImages.clear();
    document.querySelectorAll('#gallery-grid .image-card.selected').forEach(c => c.classList.remove('selected'));
    updateBatchBar();
};

// ============ 滚动智能预加载（防抖）============
const onScrollDebounced = debounce(() => {
    if (isLoading || totalPages === 0) return;
    // 滚动时检查视口内的图片，触发懒加载
    // IntersectionObserver 已自动处理，这里做额外预加载检查
    const cards = document.querySelectorAll('#gallery-grid .image-card img[data-src]');
    const viewportTop = window.pageYOffset;
    const viewportBottom = viewportTop + window.innerHeight;
    // 预加载 ±10 行（约 80 张图片在 8 列布局下）
    const preloadRange = window.innerHeight * 2;
    cards.forEach(img => {
        const rect = img.getBoundingClientRect();
        const imgTop = rect.top + window.pageYOffset;
        // 在视口 ±2 屏内时预加载
        if (imgTop > viewportTop - preloadRange && imgTop < viewportBottom + preloadRange) {
            const src = img.getAttribute('data-src');
            if (src) {
                img.src = src;
                img.removeAttribute('data-src');
            }
        }
    });
}, 150);

window.addEventListener('scroll', onScrollDebounced, { passive: true });

// resize 防抖
const onResizeDebounced = debounce(() => {
    // 重新观察所有未加载的图片
    observeLazyImages(document.getElementById('gallery-grid'));
}, 200);
window.addEventListener('resize', onResizeDebounced, { passive: true });

// ============ 相册管理 ============
const openCreateAlbumDialog = () => {
    showPrompt('请输入新相册名称：', (name) => {
        if (!name || !name.trim()) return;
        fetch('/api/gallery/album/create', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ name: name.trim(), parent: '' })
        }).then(r => r.json()).then(data => {
            if (data.success) {
                showAlert('相册创建成功！');
                loadGallery();
            } else {
                showAlert('创建失败：' + (data.error || '未知错误'));
            }
        }).catch(e => showAlert('网络错误：' + e.message));
    });
};

const deleteCurrentAlbum = () => {
    const album = allAlbums[currentAlbumIndex];
    if (!album) return;
    if (album.path === '' || album.path === '__all__') {
        showAlert('此相册不能删除');
        return;
    }
    const count = album.images ? album.images.length : 0;
    const msg = count > 0
        ? '确认删除相册【' + album.name + '】以及其中 ' + count + ' 张图片？此操作不可恢复。'
        : '确认删除相册【' + album.name + '】？';
    showConfirm(msg, () => {
        fetch('/api/gallery/album/delete', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ path: album.path })
        }).then(r => r.json()).then(data => {
            if (data.success) {
                showAlert('相册已删除');
                loadGallery();
            } else {
                showAlert('删除失败：' + (data.error || '未知错误'));
            }
        }).catch(e => showAlert('网络错误：' + e.message));
    });
};

const openMoveImagesDialog = () => {
    if (selectedImages.size === 0) {
        showAlert('请先选择要移动的图片');
        return;
    }
    const realAlbums = allAlbums.filter(a => a.path !== '__all__' && a.path !== '__date__');
    if (realAlbums.length === 0) {
        showAlert('没有可用的目标相册');
        return;
    }
    const lines = realAlbums.map((a, i) => (i + 1) + '. ' + a.name).join('\n');
    showPrompt('选择目标相册编号（输入数字）：\n\n' + lines + '\n\n已选 ' + selectedImages.size + ' 张图片', (input) => {
        if (!input) return;
        const idx = parseInt(input, 10) - 1;
        if (isNaN(idx) || idx < 0 || idx >= realAlbums.length) {
            showAlert('编号无效');
            return;
        }
        const target = realAlbums[idx];
        showConfirm('确认将 ' + selectedImages.size + ' 张图片移动到【' + target.name + '】？', () => {
            fetch('/api/gallery/image/move', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ images: Array.from(selectedImages), target: target.path })
            }).then(r => r.json()).then(data => {
                if (data.success) {
                    showAlert('移动完成：成功 ' + (data.moved || 0) + '，失败 ' + (data.failed || 0));
                    selectedImages.clear();
                    loadGallery();
                } else {
                    showAlert('移动失败：' + (data.error || '未知错误'));
                }
            }).catch(e => showAlert('网络错误：' + e.message));
        });
    }, '1');
};

const deleteSelectedImages = () => {
    if (selectedImages.size === 0) {
        showAlert('请先选择要删除的图片');
        return;
    }
    showConfirm('确认删除 ' + selectedImages.size + ' 张图片？此操作不可恢复。', () => {
        fetch('/api/gallery/image/delete', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ images: Array.from(selectedImages) })
        }).then(r => r.json()).then(data => {
            if (data.success) {
                showAlert('删除完成：成功 ' + (data.deleted || 0) + '，失败 ' + (data.failed || 0));
                selectedImages.clear();
                loadGallery();
            } else {
                showAlert('删除失败：' + (data.error || '未知错误'));
            }
        }).catch(e => showAlert('网络错误：' + e.message));
    });
};

const openImageUploadDialog = () => {
    const input = document.createElement('input');
    input.type = 'file';
    input.accept = 'image/*';
    input.multiple = true;
    input.onchange = async (evt) => {
        const files = Array.from(evt.target.files || []);
        if (files.length === 0) return;
        const album = allAlbums[currentAlbumIndex];
        const targetPath = (album && album.path && album.path !== '__all__') ? album.path : '';
        let success = 0, failed = 0;
        for (let i = 0; i < files.length; i++) {
            const fd = new FormData();
            fd.append('file', files[i]);
            fd.append('target', targetPath);
            try {
                const r = await fetch('/api/gallery/image/upload', { method: 'POST', body: fd });
                const data = await r.json();
                if (data && data.success) success++;
                else failed++;
            } catch (e) { failed++; }
        }
        showAlert('上传完成：成功 ' + success + '，失败 ' + failed);
        if (success > 0) loadGallery();
    };
    input.click();
};

// ============ 日期归档 ============
const loadDateArchive = async () => {
    const grid = document.getElementById('gallery-grid');
    grid.innerHTML = '<div class="empty-state" style="grid-column:1/-1;"><div class="empty-state-icon"><img src="/icons/ic_calendar.svg" alt="" class="icon-lg"></div><div class="empty-state-text">加载中...</div></div>';
    initImgObserver();
    try {
        const res = await fetch('/api/gallery/archive/by_date');
        const data = await res.json();
        if (!data.success || !data.groups || data.groups.length === 0) {
            grid.innerHTML = '<div class="empty-state" style="grid-column:1/-1;"><div class="empty-state-icon"><img src="/icons/ic_calendar.svg" alt="" class="icon-lg"></div><div class="empty-state-text">暂无图片</div></div>';
            return;
        }
        dateArchiveData = data;
        lightboxImages = [];
        let html = '';
        window._dateFlatUrls = [];
        for (const group of data.groups) {
            html += '<div class="date-group" style="margin-bottom:20px;">';
            html += '<div style="font-size:14px;font-weight:600;color:var(--text);margin-bottom:10px;display:flex;align-items:center;gap:8px;overflow:hidden;"><img src="/icons/ic_calendar.svg" alt="" class="icon-sm" style="flex-shrink:0;"> <span style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">' + escapeHtml(group.date) + '</span> <span style="font-size:11px;font-weight:400;color:var(--text3);flex-shrink:0;">' + group.images.length + ' 张</span></div>';
            html += '<div class="image-grid" style="margin-bottom:0;">';
            group.images.forEach((img) => {
                const flatIdx = window._dateFlatUrls.length;
                window._dateFlatUrls.push(img.url);
                const thumbUrl = getThumbUrl(img.url);
                html += `<div class="image-card" onclick="openDateLightboxByIndex(${flatIdx})">
                    <img data-src="${escapeAttr(thumbUrl)}" alt="${escapeAttr(img.name || '')}" loading="lazy" decoding="async" onerror="this.src='/icons/ic_image.svg';this.style.objectFit='contain'">
                </div>`;
            });
            html += '</div></div>';
        }
        grid.innerHTML = html;
        observeLazyImages(grid);
    } catch (e) {
        grid.innerHTML = '<div class="empty-state" style="grid-column:1/-1;"><div class="empty-state-icon"><img src="/icons/ic_warning.svg" alt="" class="icon-lg"></div><div class="empty-state-text">加载失败：' + escapeHtml(e.message) + '</div></div>';
    }
};

const openDateLightboxByIndex = (flatIdx) => {
    lightboxImages = window._dateFlatUrls || [];
    openLightbox(lightboxImages, flatIdx);
};

const openDateLightbox = async (dateKey, index) => {
    if (!dateArchiveData) {
        try {
            const res = await fetch('/api/gallery/archive/by_date');
            dateArchiveData = await res.json();
        } catch (e) { return; }
    }
    const allImages = [];
    let realIndex = 0;
    let found = false;
    for (const group of dateArchiveData.groups) {
        for (const img of group.images) {
            if (!found && group.date === dateKey) {
                if (realIndex === index) {
                    found = true;
                    break;
                }
                realIndex++;
            } else if (!found) {
                realIndex++;
            }
            allImages.push(img);
        }
        if (found) break;
    }
    lightboxImages = allImages.map(img => img.url);
    openLightbox(lightboxImages, realIndex);
};

// ============ 初始化 ============
loadGallery();
