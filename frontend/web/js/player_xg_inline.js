/* player_xg_inline.js - 从 player_xg.html 抽取的内联 JS */
/* 抽取时间: 2026-08-04 */
/* 原内联 JS 行数: 412 行 */
/* 注意：保留全局作用域，因 HTML 中 onclick 等内联事件需访问全局函数 */

// ===== 全局状态 =====
let currentVideoPath = new URLSearchParams(location.search).get('video') || '';
let currentBookmarks = [];
let availableSubtitles = [];
let activeSubtitleUrl = null;
let subtitleTaskId = null;
let subtitlePollTimer = null;

// ===== 入口：页面初始化 =====
async function initPage() {
    if (!currentVideoPath) {
        document.getElementById('player-title').textContent = '未指定视频';
        document.getElementById('video-title').textContent = '未指定视频';
        return;
    }

    const videoName = decodeURIComponent(currentVideoPath.split('/').pop());
    document.getElementById('player-title').textContent = videoName;
    document.getElementById('video-title').textContent = videoName;

    // 设置书签标记渲染回调
    XgPlayerHelper.setBookmarkRenderer(renderBookmarkMarkers);

    try {
        // 1. 获取上次播放进度
        const progress = await XgPlayerHelper.getProgress(currentVideoPath);

        // 2. 初始化播放器
        await XgPlayerHelper.initPlayer('xg-player', currentVideoPath, {
            videoName: videoName,
            startTime: progress,
            onEnded: handlePlayEnded
        });

        // 3. 加载视频信息
        loadVideoInfo();

        // 4. 加载书签
        await loadBookmarks();

        // 5. 检查收藏
        await checkFavorite();

        // 6. 加载字幕状态
        await loadSubtitles();
    } catch (err) {
        console.error('[player_xg] 初始化失败:', err);
    }
}

// ===== 视频信息加载 =====
function loadVideoInfo() {
    fetch('/api/video/info?path=' + encodeURIComponent(currentVideoPath))
        .then(r => r.json())
        .then(data => {
            if (data.duration) {
                document.getElementById('video-duration').textContent = formatTime(data.duration);
            }
            if (data.size) {
                document.getElementById('video-size').textContent = formatSize(data.size);
            }
        })
        .catch(() => {});
}

// ===== 书签功能 =====
async function loadBookmarks() {
    currentBookmarks = await XgPlayerHelper.loadBookmarks(currentVideoPath);
    renderBookmarkList(currentBookmarks);
    renderBookmarkMarkers();
}

function renderBookmarkList(bookmarks) {
    const container = document.getElementById('bookmark-list');
    const countEl = document.getElementById('bookmark-count');
    countEl.textContent = bookmarks.length;

    if (!bookmarks.length) {
        container.innerHTML = '<div class="xg-empty-hint">暂无书签，点击"添加书签"创建</div>';
        return;
    }

    container.innerHTML = bookmarks.map(bm => {
        return '<div class="xg-bookmark-item" onclick="onSeekBookmark(' + bm.time + ')">' +
            '<span class="xg-bookmark-time">' + formatTime(bm.time) + '</span>' +
            '<span class="xg-bookmark-label">' + escapeHtml(bm.title || '未命名书签') + '</span>' +
            '<button class="xg-bookmark-delete" onclick="event.stopPropagation();onDeleteBookmark(' + bm.id + ')" title="删除">✕</button>' +
            '</div>';
    }).join('');
}

// 渲染进度条上的书签标记点（由 helper 的 TIME_UPDATE 回调触发）
function renderBookmarkMarkers() {
    const container = document.getElementById('bookmark-markers');
    if (!container) return;

    const player = XgPlayerHelper.getPlayer();
    const duration = player ? (player.duration || 0) : 0;
    if (!duration || !currentBookmarks.length) {
        container.innerHTML = '';
        return;
    }

    container.innerHTML = currentBookmarks.map(bm => {
        const percent = Math.min(100, Math.max(0, (bm.time / duration) * 100));
        return '<div class="xg-bookmark-marker" style="left:' + percent + '%" ' +
            'title="' + escapeHtml(bm.title || '书签') + ' @ ' + formatTime(bm.time) + '" ' +
            'onclick="onSeekBookmark(' + bm.time + ')"></div>';
    }).join('');
}

async function onAddBookmark() {
    const player = XgPlayerHelper.getPlayer();
    if (!player) {
        showAlert('播放器未就绪');
        return;
    }

    const currentTime = player.currentTime || 0;
    if (!currentTime) {
        showAlert('请先开始播放');
        return;
    }

    showPrompt('请输入书签标题：', function(title) {
        if (title === null) return;
        doCreateBookmark(currentTime, title);
    }, '', '书签标题（可选）', '添加书签');
}

async function doCreateBookmark(time, title) {
    const result = await XgPlayerHelper.createBookmark(currentVideoPath, time, title);
    if (result.success === false) {
        showAlert(result.error || '书签创建失败');
        return;
    }
    await loadBookmarks();
}

async function onDeleteBookmark(bookmarkId) {
    const result = await XgPlayerHelper.deleteBookmark(bookmarkId, currentVideoPath);
    if (result.success === false) {
        showAlert(result.error || '书签删除失败');
        return;
    }
    await loadBookmarks();
}

function onSeekBookmark(time) {
    XgPlayerHelper.seekToBookmark(time);
}

// ===== 收藏功能 =====
async function checkFavorite() {
    const result = await XgPlayerHelper.checkFavorite(currentVideoPath);
    updateFavoriteUI(result.favorited);
}

async function onToggleFavorite() {
    const result = await XgPlayerHelper.toggleFavorite(currentVideoPath);
    if (result.success !== false) {
        updateFavoriteUI(result.favorited);
    }
}

function updateFavoriteUI(favorited) {
    const btn = document.getElementById('btn-favorite');
    const icon = document.getElementById('favorite-icon');
    if (favorited) {
        btn.classList.add('active');
        icon.innerHTML = '<img src="/icons/ic_star.svg" alt="" class="icon-sm">';
    } else {
        btn.classList.remove('active');
        icon.innerHTML = '<img src="/icons/ic_star.svg" alt="" class="icon-sm">';
    }
}

// ===== 字幕功能 =====
async function loadSubtitles() {
    const data = await XgPlayerHelper.loadSubtitles(currentVideoPath);
    availableSubtitles = data.available || [];
    updateSubtitleUI(availableSubtitles);

    // 如果有进行中的字幕任务，恢复进度显示
    if (data.task_id) {
        subtitleTaskId = data.task_id;
        startSubtitlePolling();
    }
}

function updateSubtitleUI(subtitles) {
    const el = document.getElementById('subtitle-available');
    if (!subtitles.length) {
        el.textContent = '无';
        el.className = 'xg-subtitle-value';
        return;
    }
    el.textContent = subtitles.length + ' 条';
    el.className = 'xg-subtitle-value ready';
}

function openSubtitleMenu() {
    const dynamicList = document.getElementById('subtitle-dynamic-list');
    if (availableSubtitles.length) {
        dynamicList.innerHTML = availableSubtitles.map(sub => {
            return '<div class="xg-sub-option' + (activeSubtitleUrl === sub.url ? ' active' : '') + '" ' +
                'onclick="onLoadSubtitle(\'' + escapeAttr(sub.url) + '\', \'' + escapeAttr(sub.label) + '\')">' +
                sub.label + '</div>';
        }).join('');
    } else {
        dynamicList.innerHTML = '<div class="xg-sub-option" style="opacity:0.5;cursor:default;">暂无可用字幕</div>';
    }
    document.getElementById('subtitle-modal').classList.add('show');
}

function closeSubtitleMenu(event) {
    if (event && event.target.id !== 'subtitle-modal') return;
    document.getElementById('subtitle-modal').classList.remove('show');
}

function onLoadSubtitle(url, label) {
    activeSubtitleUrl = url;
    loadSubtitleTrack(url, label);
    closeSubtitleMenu();
}

function onDisableSubtitles() {
    activeSubtitleUrl = null;
    removeSubtitleTrack();
    closeSubtitleMenu();
}

// 将字幕轨道挂载到 xgplayer 实例
function loadSubtitleTrack(url, label) {
    const player = XgPlayerHelper.getPlayer();
    if (!player) return;

    removeSubtitleTrack();

    const video = player.video || (player.root && player.root.querySelector('video'));
    if (!video) return;

    const track = document.createElement('track');
    track.kind = 'subtitles';
    track.label = label || '字幕';
    track.srclang = 'zh';
    track.src = url;
    track.default = true;
    video.appendChild(track);

    // 激活字幕轨道
    if (video.textTracks && video.textTracks.length) {
        for (let i = 0; i < video.textTracks.length; i++) {
            video.textTracks[i].mode = (i === video.textTracks.length - 1) ? 'showing' : 'disabled';
        }
    }
}

function removeSubtitleTrack() {
    const player = XgPlayerHelper.getPlayer();
    if (!player) return;
    const video = player.video || (player.root && player.root.querySelector('video'));
    if (!video) return;

    video.querySelectorAll('track').forEach(t => t.remove());
    if (video.textTracks) {
        for (let i = 0; i < video.textTracks.length; i++) {
            video.textTracks[i].mode = 'disabled';
        }
    }
}

async function onRequestSubtitle() {
    closeSubtitleMenu();
    const result = await XgPlayerHelper.requestSubtitle(currentVideoPath);
    if (result.success === false) {
        showAlert(result.error || '字幕请求失败');
        return;
    }
    subtitleTaskId = result.task_id;
    startSubtitlePolling();
}

// 轮询字幕生成进度
function startSubtitlePolling() {
    stopSubtitlePolling();
    if (!subtitleTaskId) return;

    document.getElementById('subtitle-progress-wrap').style.display = 'block';
    document.getElementById('btn-ai-subtitle').disabled = true;

    subtitlePollTimer = setInterval(pollSubtitleProgress, 1500);
    pollSubtitleProgress();
}

function stopSubtitlePolling() {
    if (subtitlePollTimer) {
        clearInterval(subtitlePollTimer);
        subtitlePollTimer = null;
    }
}

async function pollSubtitleProgress() {
    if (!subtitleTaskId) return;

    try {
        const resp = await fetch('/api/video/subtitle/progress', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ task_id: subtitleTaskId })
        });
        const data = await resp.json();

        const progress = data.progress || 0;
        document.getElementById('subtitle-progress-fill').style.width = progress + '%';
        document.getElementById('subtitle-progress-pct').textContent = Math.round(progress) + '%';

        const statusMap = {
            queued: '排队中...',
            running: '生成中...',
            completed: '已完成',
            failed: '失败',
            cancelled: '已取消'
        };
        document.getElementById('subtitle-progress-status').textContent = statusMap[data.status] || '处理中...';

        if (data.status === 'completed') {
            stopSubtitlePolling();
            subtitleTaskId = null;
            document.getElementById('btn-ai-subtitle').disabled = false;
            setTimeout(() => {
                document.getElementById('subtitle-progress-wrap').style.display = 'none';
            }, 2000);
            await loadSubtitles();
        } else if (data.status === 'failed' || data.status === 'cancelled') {
            stopSubtitlePolling();
            subtitleTaskId = null;
            document.getElementById('btn-ai-subtitle').disabled = false;
            setTimeout(() => {
                document.getElementById('subtitle-progress-wrap').style.display = 'none';
            }, 3000);
        }
    } catch (err) {
        // 网络错误时静默，等下次轮询
    }
}

// ===== 工具函数 =====
function handlePlayEnded() {
    console.log('[player_xg] 播放结束');
}

function goBack() {
    if (document.referrer && document.referrer.indexOf('/login') === -1) {
        history.back();
    } else {
        location.href = '/video';
    }
}

function onShareVideo() {
    const url = window.location.href;
    if (navigator.clipboard) {
        navigator.clipboard.writeText(url).then(() => {
            showAlert('链接已复制到剪贴板');
        }).catch(() => {
            showAlert('复制失败，请手动复制');
        });
    } else {
        showAlert(url);
    }
}

// 时间格式化：秒 -> HH:MM:SS 或 MM:SS
function formatTime(seconds) {
    if (!seconds || seconds < 0) return '00:00';
    const h = Math.floor(seconds / 3600);
    const m = Math.floor((seconds % 3600) / 60);
    const s = Math.floor(seconds % 60);
    if (h > 0) {
        return h + ':' + String(m).padStart(2, '0') + ':' + String(s).padStart(2, '0');
    }
    return String(m).padStart(2, '0') + ':' + String(s).padStart(2, '0');
}

// 文件大小格式化：字节 -> 人类可读
function formatSize(bytes) {
    if (!bytes) return '--';
    const units = ['B', 'KB', 'MB', 'GB', 'TB'];
    let size = bytes;
    let unitIndex = 0;
    while (size >= 1024 && unitIndex < units.length - 1) {
        size /= 1024;
        unitIndex++;
    }
    return size.toFixed(1) + ' ' + units[unitIndex];
}

// HTML 转义，防止 XSS
function escapeHtml(text) {
    const div = document.createElement('div');
    div.textContent = String(text);
    return div.innerHTML;
}

// 属性转义，用于内联 onclick 参数
function escapeAttr(text) {
    return String(text).replace(/'/g, "\\'").replace(/"/g, '&quot;');
}

// ===== 启动 =====
initPage();
