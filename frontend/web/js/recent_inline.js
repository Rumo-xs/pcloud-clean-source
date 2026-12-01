/* recent_inline.js - 从 recent.html 抽取的内联 JS */
/* 抽取时间: 2026-08-04 */
/* 原内联 JS 行数: 247 行 */
/* 注意：保留全局作用域，因 HTML 中 onclick 等内联事件需访问全局函数 */

let allRecent = [];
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
    const now = new Date();
    const diff = now.getTime() - d.getTime();
    const days = Math.floor(diff / (1000 * 60 * 60 * 24));
    if (days === 0) return '今天';
    if (days === 1) return '昨天';
    if (days < 7) return days + '天前';
    return `${d.getMonth() + 1}-${d.getDate()}`;
};

const formatTime = (seconds) => {
    if (!seconds || seconds < 0) return '00:00';
    const h = Math.floor(seconds / 3600);
    const m = Math.floor((seconds % 3600) / 60);
    const s = Math.floor(seconds % 60);
    if (h > 0) {
        return `${h}:${String(m).padStart(2, '0')}:${String(s).padStart(2, '0')}`;
    }
    return `${String(m).padStart(2, '0')}:${String(s).padStart(2, '0')}`;
};

const escapeHtml = (s) => {
    if (s == null) return '';
    return String(s).replace(/[&<>"']/g, ch => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[ch]);
};

const loadRecent = async () => {
    try {
        const params = new URLSearchParams();
        if (currentFilter) params.set('type', currentFilter);
        const res = await fetch('/api/recent?' + params.toString());
        const data = await res.json();
        if (data.success) {
            allRecent = data.items || [];
            renderRecent();
            renderContinueSection();
            updateStats();
        }
    } catch (e) {
        console.error('加载最近访问失败:', e);
        document.getElementById('recent-grid').innerHTML =
            '<div class="empty-state"><div class="empty-state-icon"><img src="/icons/ic_warning.svg" alt="" class="icon-xl"></div><div class="empty-state-text">加载失败：' + e.message + '</div></div>';
    }
};

const renderRecent = () => {
    const grid = document.getElementById('recent-grid');
    if (allRecent.length === 0) {
        grid.innerHTML = '<div class="empty-state"><div class="empty-state-icon"><img src="/icons/ic_clock.svg" alt="" class="icon-xl"></div><div class="empty-state-text">暂无访问记录</div><div class="empty-state-hint">浏览视频、书籍、音乐等内容后会记录在这里</div></div>';
        return;
    }

    grid.innerHTML = allRecent.map(item => {
        const title = item.title || item.path.split('/').pop() || '未知';
        const thumbnail = item.thumbnail || getDefaultThumbnail(item.type);
        const progress = item.duration > 0 ? (item.position / item.duration * 100) : 0;
        const hasProgress = item.position > 0 && item.duration > 0 && item.position < item.duration;
        return `
            <div class="recent-card" onclick="openRecent('${escapeHtml(item.type)}', '${escapeHtml(item.path)}')">
                <div class="recent-thumb">
                    ${thumbnail.startsWith('data:') ? 
                        `<img src="${thumbnail}" alt="">` : 
                        `<img src="${thumbnail}" alt="" onerror="this.src='${getDefaultThumbnail(item.type)}'">`
                    }
                    <span class="recent-type-badge">${typeIcons[item.type] || '<img src="/icons/ic_package.svg" alt="" class="icon-sm">'} ${typeNames[item.type] || item.type}</span>
                    ${hasProgress ? `
                        <div class="recent-progress-bar">
                            <div class="recent-progress-fill" style="width:${Math.min(progress, 100)}%"></div>
                        </div>
                        <span class="recent-continue-badge">${formatTime(item.position)}/${formatTime(item.duration)}</span>
                    ` : ''}
                    <button class="recent-remove-btn" onclick="event.stopPropagation();removeRecent('${escapeHtml(item.type)}', '${escapeHtml(item.path)}')"><img src="/icons/ic_close.svg" alt="" class="icon-sm"></button>
                </div>
                <div class="recent-info">
                    <div class="recent-title-text" title="${escapeHtml(title)}">${escapeHtml(title)}</div>
                    <div class="recent-meta">
                        <span>${formatDate(item.last_access_at)}</span>
                        ${hasProgress ? `<span class="recent-position">${Math.round(progress)}%</span>` : ''}
                    </div>
                </div>
            </div>
        `;
    }).join('');
};

const renderContinueSection = () => {
    const continueSection = document.getElementById('continue-section');
    const continueGrid = document.getElementById('continue-grid');
    
    const continueItems = allRecent.filter(item => {
        if (!item.duration || !item.position) return false;
        if (item.type === 'video') return item.position > 10 && item.position < item.duration * 0.95;
        if (item.type === 'book') return item.position > 0;
        if (item.type === 'comic') return item.position > 0;
        if (item.type === 'music') return item.position > 0 && item.position < item.duration * 0.95;
        return false;
    }).slice(0, 4);

    if (continueItems.length === 0) {
        continueSection.style.display = 'none';
        return;
    }

    continueSection.style.display = 'block';
    continueGrid.innerHTML = continueItems.map(item => {
        const title = item.title || item.path.split('/').pop() || '未知';
        const thumbnail = item.thumbnail || getDefaultThumbnail(item.type);
        const progress = item.duration > 0 ? (item.position / item.duration * 100) : 0;
        return `
            <div class="recent-card" onclick="openRecent('${escapeHtml(item.type)}', '${escapeHtml(item.path)}')">
                <div class="recent-thumb">
                    ${thumbnail.startsWith('data:') ? 
                        `<img src="${thumbnail}" alt="">` : 
                        `<img src="${thumbnail}" alt="" onerror="this.src='${getDefaultThumbnail(item.type)}'">`
                    }
                    <span class="recent-type-badge">${typeIcons[item.type] || '<img src="/icons/ic_package.svg" alt="" class="icon-sm">'}</span>
                    <div class="recent-progress-bar">
                        <div class="recent-progress-fill" style="width:${Math.min(progress, 100)}%"></div>
                    </div>
                    <span class="recent-continue-badge">${formatTime(item.position)}/${formatTime(item.duration)}</span>
                </div>
                <div class="recent-info">
                    <div class="recent-title-text" title="${escapeHtml(title)}">${escapeHtml(title)}</div>
                    <div class="recent-meta">
                        <span class="recent-position">继续${item.type === 'video' ? '观看' : item.type === 'book' ? '阅读' : item.type === 'music' ? '收听' : '浏览'}</span>
                    </div>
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
    allRecent.forEach(item => {
        counts[item.type] = (counts[item.type] || 0) + 1;
    });
    counts.all = allRecent.length;

    document.getElementById('recent-stats').textContent = `共 ${counts.all} 条记录`;
    ['all', 'video', 'book', 'comic', 'music', 'file'].forEach(type => {
        const el = document.getElementById(`count-${type}`);
        if (el) el.textContent = counts[type] || 0;
    });
};

const filterByType = (type) => {
    currentFilter = type;
    document.querySelectorAll('.recent-category-tab').forEach(tab => {
        tab.classList.toggle('active', tab.dataset.type === type);
    });
    loadRecent();
};

const openRecent = (type, path) => {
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

const removeRecent = async (type, path) => {
    try {
        const res = await fetch('/api/recent/remove', {
            method: 'DELETE',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ type, path })
        });
        const data = await res.json();
        if (data.success) {
            loadRecent();
        }
    } catch (e) {
        console.error('移除记录失败:', e);
        showAlert('移除记录失败');
    }
};

const clearAllRecent = () => {
    showConfirm('确定要清空所有访问记录吗？此操作不可恢复。', async () => {
        try {
            const res = await fetch('/api/recent/clear', {
                method: 'POST'
            });
            const data = await res.json();
            if (data.success) {
                allRecent = [];
                renderRecent();
                renderContinueSection();
                updateStats();
            }
        } catch (e) {
            console.error('清空记录失败:', e);
            showAlert('清空记录失败');
        }
    }, '确认清空');
};

loadRecent();
