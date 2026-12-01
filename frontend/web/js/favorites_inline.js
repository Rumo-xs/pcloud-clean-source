/* favorites_inline.js - 从 favorites.html 抽取的内联 JS */
/* 抽取时间: 2026-08-04 */
/* 原内联 JS 行数: 170 行 */
/* 注意：保留全局作用域，因 HTML 中 onclick 等内联事件需访问全局函数 */

let allFavorites = [];
let currentFilter = '';

const typeIcons = {
    video: '<img src="/icons/ic_video.svg" alt="" class="icon-sm">',
    book: '<img src="/icons/ic_book.svg" alt="" class="icon-sm">',
    comic: '<img src="/icons/ic_book.svg" alt="" class="icon-sm">',
    music: '<img src="/icons/ic_music.svg" alt="" class="icon-sm">',
    file: '<img src="/icons/ic_folder.svg" alt="" class="icon-sm">'
};

const typeNames = {
    video: '视频',
    book: '电子书',
    comic: '漫画',
    music: '音乐',
    file: '文件'
};

const formatDate = (ts) => {
    if (!ts) return '';
    const d = new Date(ts * 1000);
    return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
};

const escapeHtml = (s) => {
    if (s == null) return '';
    return String(s).replace(/[&<>"']/g, ch => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[ch]);
};

const loadFavorites = async () => {
    try {
        const params = new URLSearchParams();
        if (currentFilter) params.set('type', currentFilter);
        const res = await fetch('/api/favorites?' + params.toString());
        const data = await res.json();
        if (data.success) {
            allFavorites = data.items || [];
            renderFavorites();
            updateStats();
        }
    } catch (e) {
        console.error('加载收藏失败:', e);
        document.getElementById('favorites-grid').innerHTML =
            '<div class="empty-state"><div class="empty-state-icon"><img src="/icons/ic_warning.svg" alt="" class="icon-xl"></div><div class="empty-state-text">加载失败：' + e.message + '</div></div>';
    }
};

const renderFavorites = () => {
    const grid = document.getElementById('favorites-grid');
    if (allFavorites.length === 0) {
        grid.innerHTML = '<div class="empty-state"><div class="empty-state-icon"><img src="/icons/ic_star.svg" alt="" class="icon-xl"></div><div class="empty-state-text">暂无收藏</div><div class="empty-state-hint">在各模块中点击收藏按钮添加喜欢的内容</div></div>';
        return;
    }

    grid.innerHTML = allFavorites.map(item => {
        const title = item.title || item.path.split('/').pop() || '未知';
        const thumbnail = item.thumbnail || getDefaultThumbnail(item.type);
        return `
            <div class="favorite-card" onclick="openFavorite('${escapeHtml(item.type)}', '${escapeHtml(item.path)}')">
                <div class="favorite-thumb">
                    ${thumbnail.startsWith('data:') ? 
                        `<img src="${thumbnail}" alt="">` : 
                        `<img src="${thumbnail}" alt="" onerror="this.src='${getDefaultThumbnail('${item.type}')}'">`
                    }
                    <span class="favorite-type-badge">${typeIcons[item.type] || '<img src="/icons/ic_package.svg" alt="" class="icon-sm">'} ${typeNames[item.type] || item.type}</span>
                    <button class="favorite-remove-btn" onclick="event.stopPropagation();removeFavorite('${escapeHtml(item.type)}', '${escapeHtml(item.path)}')"><img src="/icons/ic_close.svg" alt="" class="icon-sm"></button>
                </div>
                <div class="favorite-info">
                    <div class="favorite-title" title="${escapeHtml(title)}">${escapeHtml(title)}</div>
                    <div class="favorite-meta">${formatDate(item.added_at)}</div>
                </div>
            </div>
        `;
    }).join('');
};

const getDefaultThumbnail = (type) => {
    const defaults = {
        video: '/static/default_video.jpg',
        book: '/static/default_book.jpg',
        comic: '/static/default_video.jpg',
        music: '/static/default_video.jpg',
        file: '/static/default_video.jpg'
    };
    return defaults[type] || '/static/default_video.jpg';
};

const updateStats = () => {
    const counts = {};
    allFavorites.forEach(item => {
        counts[item.type] = (counts[item.type] || 0) + 1;
    });
    counts.all = allFavorites.length;

    document.getElementById('favorites-stats').textContent = `共 ${counts.all} 个收藏`;
    ['all', 'video', 'book', 'comic', 'music', 'file'].forEach(type => {
        const el = document.getElementById(`count-${type}`);
        if (el) el.textContent = counts[type] || 0;
    });
};

const filterByType = (type) => {
    currentFilter = type;
    document.querySelectorAll('.favorites-category-tab').forEach(tab => {
        tab.classList.toggle('active', tab.dataset.type === type);
    });
    loadFavorites();
};

const openFavorite = (type, path) => {
    const encodedPath = encodeURIComponent(path);
    switch (type) {
        case 'video':
            window.open('/player?video=' + encodedPath, '_blank');
            break;
        case 'book':
            window.open('/reader?book=' + encodedPath, '_blank');
            break;
        case 'comic':
            window.open('/comic-reader?comic=' + encodedPath, '_blank');
            break;
        case 'music':
            window.location.href = '/music';
            break;
        case 'file':
            window.location.href = '/file';
            break;
        default:
            break;
    }
};

const removeFavorite = async (type, path) => {
    try {
        const res = await fetch('/api/favorites/remove', {
            method: 'DELETE',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ type, path })
        });
        const data = await res.json();
        if (data.success) {
            loadFavorites();
        }
    } catch (e) {
        console.error('移除收藏失败:', e);
        showAlert('移除收藏失败');
    }
};

const clearAllFavorites = () => {
    showConfirm('确定要清空所有收藏吗？此操作不可恢复。', async () => {
        try {
            const res = await fetch('/api/favorites/clear', {
                method: 'POST'
            });
            const data = await res.json();
            if (data.success) {
                allFavorites = [];
                renderFavorites();
                updateStats();
            }
        } catch (e) {
            console.error('清空收藏失败:', e);
            showAlert('清空收藏失败');
        }
    }, '确认清空');
};

loadFavorites();
