let booksData = [];
const RECENT_KEY = 'recent_books';

function _parseJsonSafe(raw, fallback) {
    try {
        return JSON.parse(raw);
    } catch (e) {
        return fallback;
    }
}

function getRecentBooks() {
    const v = _parseJsonSafe(localStorage.getItem(RECENT_KEY), []);
    return Array.isArray(v) ? v : [];
}

function addRecent(path) {
    let recents = getRecentBooks();
    recents = recents.filter(p => p !== path);
    recents.unshift(path);
    if (recents.length > 10) recents.pop();
    localStorage.setItem(RECENT_KEY, JSON.stringify(recents));
}

async function loadBookList() {
    const res = await fetch('/api/books/list');
    booksData = await res.json();
    sortAndFilter();
}

function sortAndFilter() {
    const q = document.getElementById('search-book')?.value?.toLowerCase() || '';
    const sort = document.getElementById('sort-book')?.value || 'name';
    const order = document.getElementById('order-book')?.value || 'asc';
    let list = [...booksData];
    if (q) list = list.filter(b => b.name.toLowerCase().includes(q));
    const reverse = order === 'desc';
    if (sort === 'size') list.sort((a,b) => reverse ? b.size - a.size : a.size - b.size);
    else if (sort === 'modified') list.sort((a,b) => reverse ? b.modified - a.modified : a.modified - b.modified);
    else list.sort((a,b) => reverse ? b.name.localeCompare(a.name) : a.name.localeCompare(b.name));
    renderBooks(list);
    buildTagFilter();
}

function renderBooks(books) {
    const container = document.getElementById('book-list');
    if (!container) return;
    if (books.length === 0) {
        container.innerHTML = '<div style="text-align:center;padding:40px;color:var(--text-secondary);font-size:14px;">未找到匹配的书籍</div>';
        return;
    }
    const recents = getRecentBooks();
    // 第一行是最近浏览的
    const recentBooks = [];
    const otherBooks = [];
    books.forEach(b => {
        if (recents.includes(b.path)) recentBooks.push(b);
        else otherBooks.push(b);
    });
    // 按照最近浏览顺序
    recentBooks.sort((a,b) => recents.indexOf(a.path) - recents.indexOf(b.path));
    const ordered = [...recentBooks, ...otherBooks];

    container.innerHTML = '';
    ordered.forEach(b => {
        const card = document.createElement('div');
        card.className = 'book-card';
        card.onclick = () => {
            addRecent(b.path);
            location.href = `/reader?book=${encodeURIComponent(b.path)}`;
        };
        const tags = getBookTags(b.path).map(t => `<span class="tag">${t}</span>`).join('');
        card.innerHTML = `
            <img src="${b.cover}" class="book-cover" onerror="this.src='/static/default_book.jpg'">
            <div class="book-info">
                <div class="book-title">${b.name}</div>
                <div class="book-meta">${formatSize(b.size)}</div>
                <div class="book-tags">${tags}</div>
            </div>
        `;
        container.appendChild(card);
    });
}

// 标签管理（与视频标签共享逻辑）
function getBookTags(path) {
    const all = _parseJsonSafe(localStorage.getItem('book_tags'), {});
    return (all && typeof all === 'object') ? (all[path] || []) : [];
}
function saveBookTags(path, tags) {
    const all = _parseJsonSafe(localStorage.getItem('book_tags'), {}) || {};
    all[path] = tags;
    localStorage.setItem('book_tags', JSON.stringify(all));
}
async function addBookTag(path) {
    // 原 prompt 在 Electron 壳里静默失效（不弹窗、返回 null），改用通用输入浮层
    const tag = await uiPrompt({ title: '输入标签', placeholder: '例如：已读 / 收藏' });
    if (!tag) return;
    const tags = getBookTags(path);
    if (!tags.includes(tag)) {
        tags.push(tag);
        saveBookTags(path, tags);
        sortAndFilter();
    }
}
function removeBookTag(path, tag) {
    let tags = getBookTags(path);
    tags = tags.filter(t => t !== tag);
    saveBookTags(path, tags);
    sortAndFilter();
}

function buildTagFilter() {
    const tagFilter = document.getElementById('book-tag-filter');
    if (!tagFilter) return;
    const tagSet = new Set();
    booksData.forEach(b => getBookTags(b.path).forEach(t => tagSet.add(t)));
    tagFilter.innerHTML = '<span class="tag active" onclick="filterBooks(\'all\')">全部</span>';
    Array.from(tagSet).sort().forEach(t => {
        const span = document.createElement('span');
        span.className = 'tag';
        span.innerText = t;
        span.onclick = () => {
            document.querySelectorAll('#book-tag-filter .tag').forEach(el => el.classList.remove('active'));
            span.classList.add('active');
            filterBooks(t);
        };
        tagFilter.appendChild(span);
    });
}

function filterBooks(tag) {
    if (tag === 'all') { sortAndFilter(); return; }
    const q = document.getElementById('search-book')?.value?.toLowerCase() || '';
    let list = booksData.filter(b => {
        if (q && !b.name.toLowerCase().includes(q)) return false;
        return getBookTags(b.path).includes(tag);
    });
    renderBooks(list);
}

function formatSize(bytes) {
    if (bytes < 1024) return bytes + ' B';
    else if (bytes < 1048576) return (bytes/1024).toFixed(1) + ' KB';
    else if (bytes < 1073741824) return (bytes/1048576).toFixed(1) + ' MB';
    else return (bytes/1073741824).toFixed(1) + ' GB';
}

window.addEventListener('DOMContentLoaded', () => {
    loadBookList();
    document.getElementById('search-book')?.addEventListener('input', debounce(sortAndFilter, 300));
    document.getElementById('sort-book')?.addEventListener('change', sortAndFilter);
    document.getElementById('order-book')?.addEventListener('change', sortAndFilter);
});

function debounce(fn, delay) { let timer; return (...args) => { clearTimeout(timer); timer = setTimeout(() => fn(...args), delay); }; }