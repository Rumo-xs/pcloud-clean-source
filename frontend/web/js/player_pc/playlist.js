/* playlist.js - 播放列表管理（上一个/下一个/列表渲染） */
/* 拆分自 player_pc_inline.js */
// ===== 播放列表管理 =====
let allPlaylists = [];
let currentPlaylistId = '';
function loadAllPlaylists() {
    fetch('/api/user/playlists').then(function (r) { return r.json(); }).then(function (data) {
        if (data.success) {
            allPlaylists = data.playlists || [];
            renderPlaylistSelector();
        }
    }).catch(function () { });
}
function renderPlaylistSelector() {
    var sel = document.getElementById('playlist-selector');
    if (!sel)
        return;
    var html = '<option value="">全部视频</option>';
    allPlaylists.forEach(function (pl) {
        html += '<option value="' + pl.id + '"' + (pl.id === currentPlaylistId ? ' selected' : '') + '>' + pl.name + ' (' + pl.videos.length + ')</option>';
    });
    sel.innerHTML = html;
    var actions = document.getElementById('playlist-actions');
    if (actions)
        actions.style.display = currentPlaylistId ? 'flex' : 'none';
}
function switchPlaylist() {
    var sel = document.getElementById('playlist-selector');
    currentPlaylistId = sel.value;
    if (currentPlaylistId) {
        var pl = allPlaylists.find(function (p) { return p.id === currentPlaylistId; });
        if (pl) {
            allVideos = pl.videos.map(function (v) {
                return { path: v.path, name: v.name, title: v.title };
            });
            renderEpisodes();
            var countEl = document.getElementById('episode-count');
            if (countEl)
                countEl.textContent = '共 ' + allVideos.length + ' 个视频';
        }
    }
    else {
        loadAllVideosForEpisodes();
    }
    renderPlaylistSelector();
}
async function showCreatePlaylist() {
    // Electron 壳不支持 window.prompt：改用通用输入浮层
    var name = await uiPrompt({ title: '新建播放列表', placeholder: '播放列表名称' });
    if (!name || !name.trim())
        return;
    fetch('/api/user/playlists/create', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ name: name.trim() })
    }).then(function (r) { return r.json(); }).then(function (data) {
        if (data.success) {
            currentPlaylistId = data.id;
            loadAllPlaylists();
            switchPlaylist();
        }
        else {
            showAlert(data.error || '创建失败');
        }
    }).catch(function () { showAlert('网络错误'); });
}
function addCurrentToPlaylist() {
    if (!currentPlaylistId || !currentVideoPath)
        return;
    fetch('/api/user/playlists/add_video', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ id: currentPlaylistId, video_path: currentVideoPath, video_name: currentVideoName })
    }).then(function (r) { return r.json(); }).then(function (data) {
        if (data.success) {
            loadAllPlaylists();
            switchPlaylist();
            showAlert('已添加到播放列表');
        }
        else {
            showAlert(data.error || '添加失败');
        }
    }).catch(function () { showAlert('网络错误'); });
}
function deleteCurrentPlaylist() {
    if (!currentPlaylistId)
        return;
    if (!confirm('确定删除此播放列表？'))
        return;
    fetch('/api/user/playlists/delete', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ id: currentPlaylistId })
    }).then(function (r) { return r.json(); }).then(function (data) {
        if (data.success) {
            currentPlaylistId = '';
            loadAllPlaylists();
            loadAllVideosForEpisodes();
        }
        else {
            showAlert(data.error || '删除失败');
        }
    }).catch(function () { showAlert('网络错误'); });
}
function loadAllVideosForEpisodes() {
    fetch('/api/video/list?sort_by=name&sort_order=asc&page=1&per_page=100').then(function (r) { return r.json(); }).then(function (data) {
        allVideos = data.videos || [];
        renderEpisodes();
        renderRelated();
        loadAllPlaylists();
    }).catch(function () { });
}
function renderEpisodes() {
    var container = document.getElementById('episode-list');
    var countEl = document.getElementById('episode-count');
    if (!container || !allVideos.length) {
        if (countEl)
            countEl.textContent = '共 0 个视频';
        return;
    }
    if (countEl)
        countEl.textContent = '共 ' + allVideos.length + ' 个视频';
    container.innerHTML = allVideos.map(function (v, index) {
        var isActive = v.path === currentVideoPath;
        var displayName = v.title || v.name || '未知';
        return '<div class="bilibili-episode-item ' + (isActive ? 'active' : '') + '" onclick="location.href=\'/player?video=' + encodeURIComponent(v.path) + '\'">' +
            '<div class="bilibili-episode-num">' + (index + 1) + '</div>' +
            '<div style="flex:1;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;" title="' + escapeHtml(v.name || '') + '">' + escapeHtml(displayName) + '</div>' +
            '</div>';
    }).join('');
}
function renderRelated() {
    var container = document.getElementById('related-list');
    if (!container)
        return;
    var related = allVideos.filter(function (v) { return v.path !== currentVideoPath; }).slice(0, 8);
    container.innerHTML = related.map(function (v) {
        var thumb = v.thumbnail || '/static/default_video.jpg';
        var duration = '';
        if (v.duration) {
            var h = Math.floor(v.duration / 3600);
            var m = Math.floor((v.duration % 3600) / 60);
            var s = Math.floor(v.duration % 60);
            if (h > 0) {
                duration = h + ':' + String(m).padStart(2, '0') + ':' + String(s).padStart(2, '0');
            }
            else {
                duration = String(m).padStart(2, '0') + ':' + String(s).padStart(2, '0');
            }
        }
        return '<div class="bilibili-related-item" onclick="location.href=\'/player?video=' + encodeURIComponent(v.path) + '\'">' +
            '<div class="bilibili-related-thumb">' +
            '<img src="' + thumb + '" alt="" loading="lazy" onerror="this.parentElement.innerHTML=\'<div style=\\\'display:flex;align-items:center;justify-content:center;height:100%;\\\'><img src=\\\'/icons/ic_video.svg\\\' alt=\\\'\\\' style=\\\'width:32px;height:32px;\\\'></div>\'">' +
            (duration ? '<div class="bilibili-related-duration">' + duration + '</div>' : '') +
            '</div>' +
            '<div class="bilibili-related-info">' +
            '<div class="bilibili-related-title-text">' + (v.name || '') + '</div>' +
            '<div class="bilibili-related-author">' + (v.root || 'Smedia') + '</div>' +
            '<div class="bilibili-related-stats">' + (v.play_count || '0') + ' 播放</div>' +
            '</div>' +
            '</div>';
    }).join('');
}
// ===== 稍后观看和自动连播功能 =====
let watchLaterQueue = [];
let autoPlayTimer = null;
let autoPlayCountdown = 5;
let autoPlayNextVideo = null;
function loadWatchLaterQueue() {
    fetch('/api/user/watch_later').then(function (r) { return r.json(); }).then(function (data) {
        if (data.success) {
            watchLaterQueue = data.queue || [];
            renderWatchLaterList();
            updateWatchLaterButtonState();
        }
    }).catch(function () { });
}
function renderWatchLaterList() {
    var container = document.getElementById('watch-later-list');
    var countEl = document.getElementById('watch-later-count');
    if (!container)
        return;
    if (countEl)
        countEl.textContent = watchLaterQueue.length + ' 个';
    if (!watchLaterQueue.length) {
        container.innerHTML = '<div class="bilibili-watch-later-empty">暂无视频</div>';
        return;
    }
    container.innerHTML = watchLaterQueue.map(function (v, index) {
        var isActive = v.path === currentVideoPath;
        return '<div class="bilibili-watch-later-item ' + (isActive ? 'active' : '') + '" onclick="playWatchLaterVideo(\'' + encodeURIComponent(v.path) + '\')">' +
            '<div class="bilibili-watch-later-num">' + (index + 1) + '</div>' +
            '<div class="bilibili-watch-later-name">' + (v.name || '未知') + '</div>' +
            '<span class="bilibili-watch-later-delete" onclick="event.stopPropagation();removeFromWatchLater(' + index + ')"><img src="/icons/ic_close.svg" alt="" class="icon-sm"></span>' +
            '</div>';
    }).join('');
}
function updateWatchLaterButtonState() {
    var btn = document.getElementById('watch-later-btn');
    if (!btn)
        return;
    var isInQueue = watchLaterQueue.some(function (v) { return v.path === currentVideoPath; });
    if (isInQueue) {
        btn.classList.add('watch-later-added');
        btn.innerHTML = '<img src="/icons/ic_check.svg" alt="" class="icon-sm"> 已添加';
    }
    else {
        btn.classList.remove('watch-later-added');
        btn.innerHTML = '<img src="/icons/ic_clock.svg" alt="" class="icon-sm"> 稍后观看';
    }
}
function toggleWatchLater() {
    if (!currentVideoPath)
        return;
    var isInQueue = watchLaterQueue.some(function (v) { return v.path === currentVideoPath; });
    if (isInQueue) {
        var index = watchLaterQueue.findIndex(function (v) { return v.path === currentVideoPath; });
        removeFromWatchLater(index);
    }
    else {
        addToWatchLater();
    }
}
function addToWatchLater() {
    fetch('/api/user/watch_later/add', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ video_path: currentVideoPath, video_name: currentVideoName })
    }).then(function (r) { return r.json(); }).then(function (data) {
        if (data.success) {
            loadWatchLaterQueue();
            showAlert('已添加到稍后观看');
        }
        else {
            showAlert(data.error || '添加失败');
        }
    }).catch(function () { showAlert('网络错误'); });
}
function removeFromWatchLater(index) {
    var video = watchLaterQueue[index];
    if (!video)
        return;
    fetch('/api/user/watch_later/remove', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ video_path: video.path })
    }).then(function (r) { return r.json(); }).then(function (data) {
        if (data.success) {
            loadWatchLaterQueue();
        }
    }).catch(function () { });
}
function playWatchLaterVideo(encodedPath) {
    var path = decodeURIComponent(encodedPath);
    if (path === currentVideoPath) {
        try {
            var player = window._playerInstance;
            if (player)
                player.currentTime(0).play();
        }
        catch (e) { }
        return;
    }
    location.href = '/player?video=' + encodedPath;
}
function getNextVideo() {
    if (currentSeriesId && currentSeriesVideos.length > 0) {
        var idx = currentSeriesVideos.indexOf(currentVideoPath);
        if (idx >= 0 && idx < currentSeriesVideos.length - 1) {
            var nextPath = currentSeriesVideos[idx + 1];
            var nextName = decodeURIComponent(nextPath.split('/').pop());
            return { path: nextPath, name: nextName };
        }
    }
    if (watchLaterQueue.length > 0) {
        var currentIndex = watchLaterQueue.findIndex(function (v) { return v.path === currentVideoPath; });
        if (currentIndex >= 0 && currentIndex < watchLaterQueue.length - 1) {
            return watchLaterQueue[currentIndex + 1];
        }
        if (currentIndex === -1 && watchLaterQueue.length > 0) {
            return watchLaterQueue[0];
        }
    }
    if (allVideos.length > 0) {
        var currentVideoIndex = allVideos.findIndex(function (v) { return v.path === currentVideoPath; });
        if (currentVideoIndex >= 0 && currentVideoIndex < allVideos.length - 1) {
            return allVideos[currentVideoIndex + 1];
        }
    }
    return null;
}
function showAutoPlayOverlay(nextVideo) {
    if (!nextVideo)
        return;
    autoPlayNextVideo = nextVideo;
    autoPlayCountdown = 5;
    var container = document.getElementById('video-container');
    if (!container)
        return;
    var overlay = document.createElement('div');
    overlay.className = 'player-auto-play-overlay';
    overlay.id = 'auto-play-overlay';
    overlay.innerHTML = '<div class="player-auto-play-content">' +
        '<div class="player-auto-play-icon"><img src="/icons/ic_play.svg" alt="" style="width:48px;height:48px;"></div>' +
        '<div class="player-auto-play-title">' + (nextVideo.name || '下一集') + '</div>' +
        '<div style="font-size:13px;color:var(--text3);">即将播放</div>' +
        '<div class="player-auto-play-countdown" id="auto-play-countdown">5</div>' +
        '<div class="player-auto-play-buttons">' +
        '<button class="player-auto-play-btn player-auto-play-btn-cancel" onclick="cancelAutoPlay()">取消</button>' +
        '<button class="player-auto-play-btn player-auto-play-btn-skip" onclick="skipToNextVideo()">立即播放</button>' +
        '</div>' +
        '</div>';
    container.appendChild(overlay);
    autoPlayTimer = setInterval(function () {
        autoPlayCountdown--;
        var countdownEl = document.getElementById('auto-play-countdown');
        if (countdownEl)
            countdownEl.textContent = autoPlayCountdown;
        if (autoPlayCountdown <= 0) {
            clearInterval(autoPlayTimer);
            autoPlayTimer = null;
            skipToNextVideo();
        }
    }, 1000);
}
function cancelAutoPlay() {
    if (autoPlayTimer) {
        clearInterval(autoPlayTimer);
        autoPlayTimer = null;
    }
    autoPlayNextVideo = null;
    var overlay = document.getElementById('auto-play-overlay');
    if (overlay && overlay.parentElement) {
        overlay.remove();
    }
}
function skipToNextVideo() {
    cancelAutoPlay();
    if (!autoPlayNextVideo)
        return;
    if (autoPlayNextVideo.path === currentVideoPath) {
        try {
            var player = window._playerInstance;
            if (player)
                player.currentTime(0).play();
        }
        catch (e) { }
        return;
    }
    var url = '/player?video=' + encodeURIComponent(autoPlayNextVideo.path);
    if (currentSeriesId && currentSeriesVideos.length > 0) {
        var nextIdx = currentSeriesVideos.indexOf(autoPlayNextVideo.path);
        url += '&series=' + currentSeriesId + '&series_videos=' + encodeURIComponent(currentSeriesVideos.join(',')) + '&index=' + nextIdx;
    }
    location.href = url;
}
function bindAutoPlayEvents() {
    var player = window._playerInstance;
    if (!player) {
        setTimeout(bindAutoPlayEvents, 500);
        return;
    }
    player.off('ended', handleVideoEnded);
    player.on('ended', handleVideoEnded);
}
function handleVideoEnded() {
    var nextVideo = getNextVideo();
    if (nextVideo) {
        showAutoPlayOverlay(nextVideo);
    }
}
