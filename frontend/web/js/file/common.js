/* file/common.js - 通用工具函数 + 全局面板状态变量
 * 拆分自原 file_inline.js (2026-08-18)
 * 职责：维护面板状态、自动刷新控制、通用工具函数（图标/类型/格式化/转义）
 * 加载顺序：第 1 个加载（最先）
 * 说明：所有变量/函数为全局作用域，HTML 中通过 onclick 直接调用
 */

let activePanel = 'left';
let panelMode = 'single';
let searchMode = 'current';
let _searchAbortController = null;
let panels = {
    left: {
        currentDir: '',
        parentDir: '',
        selectedFiles: new Set(),
        allFiles: [],
        currentView: 'grid',
        sortField: 'name',
        sortOrder: 'asc',
        searchQuery: '',
        searchResults: [],
        securityCache: {}
    },
    right: {
        currentDir: '',
        parentDir: '',
        selectedFiles: new Set(),
        allFiles: [],
        currentView: 'grid',
        sortField: 'name',
        sortOrder: 'asc',
        searchQuery: '',
        searchResults: [],
        securityCache: {}
    }
};

let _fileRefreshTimer = null;
let _fileRefreshPaused = false;

/* 根目录名字缓存：'@0' -> 'hspo'（多根时前端路径形如 @0/movies，
 * 直接显示会把面包屑变成 "@0 › movies"，用户看不出自己在哪个盘） */
let fmRoots = {};
let _fmRootsLoaded = false;
let _fmRootsLoading = false;
let _fmRootsWaiters = [];

function loadFmRoots(cb) {
    if (cb) {
        if (_fmRootsLoaded) { cb(); return; }
        _fmRootsWaiters.push(cb);
    }
    if (_fmRootsLoaded || _fmRootsLoading) return;
    _fmRootsLoading = true;
    fetch('/api/file/roots')
        .then(function (r) { return r.json(); })
        .then(function (d) {
            (d.roots || []).forEach(function (r) { fmRoots[r.path] = r.name; });
            _fmRootsLoaded = true;
        })
        .catch(function () {})
        .then(function () {
            _fmRootsLoading = false;
            const ws = _fmRootsWaiters.slice();
            _fmRootsWaiters.length = 0;
            ws.forEach(function (fn) { try { fn(); } catch (e) { } });
        });
}

/* 把 '@0/movies' 渲染成人能读的标签：'hspo › movies' */
function fmDirLabel(dir) {
    if (!dir) return '根目录';
    const parts = String(dir).split('/');
    if (/^@\d+$/.test(parts[0])) {
        parts[0] = fmRoots[parts[0]] || parts[0];
    }
    return parts.join(' › ');
}

/* 其他模块共享的顶层变量（统一在 common.js 声明） */
let draggedData = null;            // ops.js 使用
let _searchTimeout = null;         // list.js 使用
let downloadTasks = [];            // download.js 使用
let downloadRefreshTimer = null;   // download.js 使用
let downloadPanelVisible = false;  // download.js 使用
let archiveTasks = [];             // ops.js 使用
let archivePanelVisible = false;   // ops.js 使用
let _archivePollTimer = null;      // ops.js 使用

function startFileAutoRefresh() {
    stopFileAutoRefresh();
    _fileRefreshTimer = setInterval(function() {
        if (_fileRefreshPaused) return;
        if (document.hidden) return;
        loadFilesSilent(panels.left.currentDir, 'left');
        if (panelMode === 'double') {
            loadFilesSilent(panels.right.currentDir, 'right');
        }
    }, 15000);
}

function stopFileAutoRefresh() {
    if (_fileRefreshTimer) {
        clearInterval(_fileRefreshTimer);
        _fileRefreshTimer = null;
    }
}

function pauseFileAutoRefresh() { _fileRefreshPaused = true; }
function resumeFileAutoRefresh() { _fileRefreshPaused = false; }

function getIcon(filename, type) {
    if (type === 'dir') return '<img src="/icons/ic_folder.svg" alt="">';
    const ext = filename.split('.').pop().toLowerCase();
    const icons = {
        'mp4': '<img src="/icons/ic_video.svg" alt="">', 'mkv': '<img src="/icons/ic_video.svg" alt="">', 'avi': '<img src="/icons/ic_video.svg" alt="">', 'mov': '<img src="/icons/ic_video.svg" alt="">', 'flv': '<img src="/icons/ic_video.svg" alt="">', 'wmv': '<img src="/icons/ic_video.svg" alt="">',
        'mp3': '<img src="/icons/ic_music.svg" alt="">', 'wav': '<img src="/icons/ic_music.svg" alt="">', 'flac': '<img src="/icons/ic_music.svg" alt="">', 'aac': '<img src="/icons/ic_music.svg" alt="">', 'm4a': '<img src="/icons/ic_music.svg" alt="">',
        'jpg': '<img src="/icons/ic_image.svg" alt="">', 'jpeg': '<img src="/icons/ic_image.svg" alt="">', 'png': '<img src="/icons/ic_image.svg" alt="">', 'gif': '<img src="/icons/ic_image.svg" alt="">', 'webp': '<img src="/icons/ic_image.svg" alt="">', 'bmp': '<img src="/icons/ic_image.svg" alt="">',
        'pdf': '<img src="/icons/ic_doc.svg" alt="">', 'doc': '<img src="/icons/ic_edit.svg" alt="">', 'docx': '<img src="/icons/ic_edit.svg" alt="">', 'txt': '<img src="/icons/ic_edit.svg" alt="">', 'md': '<img src="/icons/ic_edit.svg" alt="">',
        'zip': '<img src="/icons/ic_package.svg" alt="">', 'rar': '<img src="/icons/ic_package.svg" alt="">', '7z': '<img src="/icons/ic_package.svg" alt="">', 'tar': '<img src="/icons/ic_package.svg" alt="">', 'gz': '<img src="/icons/ic_package.svg" alt="">',
        'html': '<img src="/icons/ic_globe.svg" alt="">'
    };
    return icons[ext] || '<img src="/icons/ic_file.svg" alt="">';
}

function getFileType(filename) {
    const ext = filename.split('.').pop().toLowerCase();
    const types = {
        'mp4': 'MP4 视频', 'mkv': 'MKV 视频', 'avi': 'AVI 视频', 'mov': 'MOV 视频',
        'mp3': 'MP3 音频', 'wav': 'WAV 音频', 'flac': 'FLAC 音频',
        'jpg': 'JPEG 图片', 'jpeg': 'JPEG 图片', 'png': 'PNG 图片', 'gif': 'GIF 图片',
        'pdf': 'PDF 文档', 'txt': '文本文档', 'zip': 'ZIP 压缩包', 'rar': 'RAR 压缩包'
    };
    return types[ext] || ext.toUpperCase() + ' 文件';
}

function formatSize(size) {
    if (!size && size !== 0) return '-';
    if (size < 1024) return size + ' B';
    if (size < 1024*1024) return (size/1024).toFixed(1) + ' KB';
    if (size < 1024*1024*1024) return (size/1024/1024).toFixed(1) + ' MB';
    return (size/1024/1024/1024).toFixed(2) + ' GB';
}

function formatTime(ts) {
    if (!ts) return '-';
    try {
        const d = new Date(ts * 1000);
        return d.toLocaleString('zh-CN', {year:'numeric', month:'2-digit', day:'2-digit', hour:'2-digit', minute:'2-digit'});
    } catch(e) { return '-'; }
}

function escapeHtml(str) {
    if (str == null) return '';
    return String(str).replace(/[&<>"']/g, ch => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'})[ch]);
}

function escapeAttr(str) {
    return String(str || '').replace(/'/g, "\\'").replace(/"/g, '&quot;');
}
