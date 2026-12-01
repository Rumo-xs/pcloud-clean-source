/* api.js - API 调用（视频信息/历史记录/书签/播放进度） */
/* 拆分自 player_pc_inline.js */
// ===== 加载刮削元数据 =====
function loadVideoGuaxiaoMetadata() {
    if (!currentVideoPath)
        return;
    fetch('/api/guaxiao/get?path=' + encodeURIComponent(currentVideoPath))
        .then(function (r) { return r.json(); })
        .then(function (data) {
        if (!data || !data.success || !data.video)
            return;
        var v = data.video;
        if (v.title && v.title !== '未知') {
            document.getElementById('video-title').textContent = v.title;
            document.getElementById('player-name').textContent = v.title;
            currentVideoName = v.title;
        }
        if (v.year && v.year !== '未知') {
            document.getElementById('video-year').textContent = v.year;
        }
        if (v.author && v.author !== '未知') {
            document.getElementById('video-studio').textContent = v.author;
        }
        if (v.actors && v.actors !== '未知') {
            document.getElementById('video-actors').textContent = v.actors;
        }
        if (v.description && v.description !== '未知') {
            document.getElementById('video-desc-content').textContent = v.description;
            document.getElementById('video-description').style.display = 'block';
        }
    })
        .catch(function () { });
}
function updatePlaybackPosition(position) {
    // HLS 已停用：不再上报 hls_position（后端接口已停用），仅保留历史进度上报
    reportPlaybackProgress(position);
}
function reportPlaybackProgress(position) {
    if (!currentVideoPath)
        return;
    var player = window._playerInstance;
    var duration = 0;
    try {
        if (player)
            duration = player.duration() || 0;
    }
    catch (e) { }
    if (position > 0) {
        fetch('/api/video/history/record', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({
                video_path: currentVideoPath,
                video_name: currentVideoName,
                progress: position,
                duration: duration
            })
        }).catch(function () { });
        if (typeof recordRecentVisit === 'function') {
            recordRecentVisit('video', currentVideoPath, currentVideoName, '', position, duration);
        }
    }
}
// 查询上次播放位置并恢复
function queryAndResumePosition() {
    if (!currentVideoPath)
        return;
    fetch('/api/video/history/progress', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ video_path: currentVideoPath })
    }).then(function (r) { return r.json(); }).then(function (data) {
        if (data && data.success && data.continue_watch && data.progress > 10) {
            _resumePosition = data.progress;
            _resumeDuration = data.duration;
            // 等待播放器就绪后跳转
            waitForPlayerAndResume();
        }
    }).catch(function () { });
}
function waitForPlayerAndResume() {
    var player = window._playerInstance;
    if (!player) {
        setTimeout(waitForPlayerAndResume, 300);
        return;
    }
    var tryResume = function () {
        try {
            if (player.readyState() >= 2 && player.duration() > 0) {
                player.currentTime(_resumePosition);
                player.play();
                showResumePrompt();
                startProgressReport();
                return true;
            }
        }
        catch (e) { }
        return false;
    };
    if (!tryResume()) {
        player.on('loadedmetadata', function () {
            tryResume();
        });
        // 兜底：3秒后再试一次
        setTimeout(function () {
            if (!_resumePromptShown)
                tryResume();
        }, 3000);
    }
}
// 显示"从头播放"提示横条
function showResumePrompt() {
    if (_resumePromptShown)
        return;
    _resumePromptShown = true;
    var container = document.querySelector('.video-container');
    if (!container)
        return;
    var bar = document.createElement('div');
    bar.id = 'resume-prompt';
    bar.style.cssText = 'position:absolute;bottom:42px;left:12px;z-index:20;display:flex;align-items:center;gap:8px;padding:6px 14px;background:rgba(0,0,0,0.75);backdrop-filter:blur(6px);border-radius:6px;font-size:13px;color:#eef2f8;transition:opacity 0.4s;pointer-events:auto;';
    var posMin = Math.floor(_resumePosition / 60);
    var posSec = Math.floor(_resumePosition % 60);
    bar.innerHTML = '<span>已从 ' + posMin + ':' + String(posSec).padStart(2, '0') + ' 继续播放</span>' +
        '<button onclick="restartFromBeginning()" style="padding:3px 10px;background:var(--accent);color:#fff;border:none;border-radius:4px;font-size:12px;cursor:pointer;">从头播放</button>' +
        '<button onclick="dismissResumePrompt()" style="padding:3px 8px;background:transparent;color:var(--text2);border:1px solid var(--border-solid);border-radius:4px;font-size:12px;cursor:pointer;">关闭</button>';
    container.appendChild(bar);
    // 6秒后自动消失
    setTimeout(function () {
        if (bar.parentElement) {
            bar.style.opacity = '0';
            setTimeout(function () { if (bar.parentElement)
                bar.remove(); }, 400);
        }
    }, 6000);
}
function restartFromBeginning() {
    try {
        var player = window._playerInstance;
        if (player)
            player.currentTime(0);
    }
    catch (e) { }
    dismissResumePrompt();
}
function dismissResumePrompt() {
    var bar = document.getElementById('resume-prompt');
    if (bar) {
        bar.style.opacity = '0';
        setTimeout(function () { if (bar.parentElement)
            bar.remove(); }, 400);
    }
}
// 定时上报播放进度（每15秒）
function startProgressReport() {
    if (_progressReportTimer)
        clearInterval(_progressReportTimer);
    _progressReportTimer = setInterval(function () {
        try {
            var player = window._playerInstance;
            if (player && !player.paused()) {
                reportPlaybackProgress(player.currentTime());
            }
        }
        catch (e) { }
    }, 15000);
}
function startPolling() {
    // HLS 已停用：不再轮询 hls_status（后端接口已停用）
    if (pollingTimer) {
        clearInterval(pollingTimer);
        pollingTimer = null;
    }
}
function loadVideoTags() {
    if (!currentVideoPath)
        return;
    fetch('/api/video/tags', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ video_path: currentVideoPath })
    }).then(function (r) { return r.json(); }).then(function (data) {
        videoTags = data.tags || [];
        renderTags();
    }).catch(function () { });
}
function renderTags() {
    var container = document.getElementById('tags-list');
    if (!container)
        return;
    if (!videoTags.length) {
        container.innerHTML = '<span class="bilibili-tag-item">暂无标签</span>';
        return;
    }
    container.innerHTML = videoTags.map(function (tag, index) {
        return '<span class="bilibili-tag-item" style="cursor:default;">' + tag +
            ' <span style="cursor:pointer;margin-left:4px;color:var(--text3);" onclick="removeTag(' + index + ')"><img src="/icons/ic_close.svg" alt="" class="icon-sm"></span></span>';
    }).join('');
}
function showAddTagInput() {
    document.getElementById('add-tag-row').style.display = 'flex';
    var input = document.getElementById('tag-input');
    input.value = '';
    input.focus();
}
function hideAddTagInput() {
    document.getElementById('add-tag-row').style.display = 'none';
}
function confirmAddTag() {
    var input = document.getElementById('tag-input');
    var tag = input.value.trim();
    if (!tag)
        return;
    if (tag.length > 20) {
        showAlert('标签最多20个字符');
        return;
    }
    if (videoTags.indexOf(tag) >= 0) {
        showAlert('标签已存在');
        return;
    }
    videoTags.push(tag);
    saveTags();
    hideAddTagInput();
}
function removeTag(index) {
    videoTags.splice(index, 1);
    saveTags();
}
function saveTags() {
    fetch('/api/video/tags/update', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ video_path: currentVideoPath, tags: videoTags })
    }).then(function (r) { return r.json(); }).then(function (data) {
        if (data.success) {
            renderTags();
        }
        else {
            showAlert(data.error || '保存失败');
        }
    }).catch(function () { showAlert('网络错误'); });
}
function checkSubtitleStatus() {
    if (!currentVideoPath)
        return;
    fetch('/api/video/subtitle/status', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ video_path: currentVideoPath })
    }).then(function (r) { return r.json(); }).then(function (data) {
        availableSubtitles = data.available || [];
        if (data.task_id) {
            subtitleTaskId = data.task_id;
        }
    }).catch(function () { });
}
// ===== 视频书签（章节标记）功能 =====
let videoBookmarks = [];
function loadVideoBookmarks() {
    if (!currentVideoPath)
        return;
    fetch('/api/video/bookmarks?path=' + encodeURIComponent(currentVideoPath))
        .then(function (r) { return r.json(); })
        .then(function (data) {
        if (data.success) {
            videoBookmarks = data.bookmarks || [];
            renderBookmarks();
            renderBookmarkMarkers();
        }
    })
        .catch(function () { });
}
function formatTime(seconds) {
    var h = Math.floor(seconds / 3600);
    var m = Math.floor((seconds % 3600) / 60);
    var s = Math.floor(seconds % 60);
    if (h > 0) {
        return h + ':' + String(m).padStart(2, '0') + ':' + String(s).padStart(2, '0');
    }
    return String(m).padStart(2, '0') + ':' + String(s).padStart(2, '0');
}
function renderBookmarks() {
    var container = document.getElementById('bookmark-list');
    if (!container)
        return;
    if (!videoBookmarks.length) {
        container.innerHTML = '<div class="bilibili-bookmark-empty">暂无书签</div>';
        return;
    }
    var currentTime = 0;
    try {
        if (window._playerInstance)
            currentTime = window._playerInstance.currentTime() || 0;
    }
    catch (e) { }
    container.innerHTML = videoBookmarks.map(function (bm) {
        var isRange = bm.end != null && bm.end > bm.time;
        // 区间（章节）书签优先按 [time, end) 命中；否则沿用"到下一个书签前"的旧规则
        var isActive = isRange
            ? (currentTime >= bm.time && currentTime < bm.end)
            : (currentTime >= bm.time &&
                (!videoBookmarks[videoBookmarks.indexOf(bm) + 1] ||
                    currentTime < videoBookmarks[videoBookmarks.indexOf(bm) + 1].time));
        var timeText = isRange
            ? (formatTime(bm.time) + ' - ' + formatTime(bm.end))
            : formatTime(bm.time);
        return '<div class="bilibili-bookmark-item ' + (isActive ? 'active' : '') + '" onclick="jumpToBookmark(' + bm.time + ')">' +
            '<span class="bilibili-bookmark-time">' + timeText + '</span>' +
            '<span class="bilibili-bookmark-name">' + (bm.title || '未命名章节') + '</span>' +
            '<span class="bilibili-bookmark-delete" onclick="event.stopPropagation();deleteBookmark(\'' + bm.id + '\')"><img src="/icons/ic_close.svg" alt="" class="icon-sm"></span>' +
            '</div>';
    }).join('');
}
function renderBookmarkMarkers() {
    var progressHolder = document.querySelector('.vjs-progress-holder');
    if (!progressHolder) {
        setTimeout(renderBookmarkMarkers, 500);
        return;
    }
    var existing = progressHolder.querySelectorAll('.vjs-bookmark-marker');
    existing.forEach(function (el) { el.remove(); });
    var duration = 0;
    try {
        if (window._playerInstance)
            duration = window._playerInstance.duration() || 0;
    }
    catch (e) { }
    if (duration <= 0)
        return;
    videoBookmarks.forEach(function (bm) {
        var percentage = (bm.time / duration) * 100;
        var marker = document.createElement('div');
        marker.className = 'vjs-bookmark-marker';
        marker.style.left = percentage + '%';
        marker.setAttribute('data-time', bm.time);
        marker.setAttribute('data-id', bm.id);
        marker.title = (bm.title || '未命名章节') + ' - ' + formatTime(bm.time);
        var tooltip = document.createElement('div');
        tooltip.className = 'vjs-bookmark-tooltip';
        tooltip.textContent = (bm.title || '未命名章节') + ' - ' + formatTime(bm.time);
        marker.appendChild(tooltip);
        marker.addEventListener('click', function (e) {
            e.stopPropagation();
            jumpToBookmark(bm.time);
        });
        progressHolder.appendChild(marker);
    });
}
function showCreateBookmarkInput() {
    document.getElementById('add-bookmark-row').style.display = 'flex';
    var input = document.getElementById('bookmark-title-input');
    input.value = '';
    input.focus();
}
function hideCreateBookmarkInput() {
    document.getElementById('add-bookmark-row').style.display = 'none';
}
function confirmCreateBookmark() {
    var input = document.getElementById('bookmark-title-input');
    var title = input.value.trim();
    var currentTime = 0;
    try {
        if (window._playerInstance)
            currentTime = window._playerInstance.currentTime() || 0;
    }
    catch (e) { }
    if (currentTime <= 0) {
        showAlert('请先播放视频到需要标记的位置');
        return;
    }
    fetch('/api/video/bookmarks', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
            path: currentVideoPath,
            time: currentTime,
            title: title || '未命名章节'
        })
    }).then(function (r) { return r.json(); }).then(function (data) {
        if (data.success) {
            showAlert('书签已添加');
            hideCreateBookmarkInput();
            loadVideoBookmarks();
        }
        else {
            showAlert(data.error || '添加失败');
        }
    }).catch(function () { showAlert('网络错误'); });
}
function deleteBookmark(bookmarkId) {
    if (!confirm('确定删除此书签？'))
        return;
    fetch('/api/video/bookmarks/' + bookmarkId, {
        method: 'DELETE'
    }).then(function (r) { return r.json(); }).then(function (data) {
        if (data.success) {
            loadVideoBookmarks();
        }
        else {
            showAlert(data.error || '删除失败');
        }
    }).catch(function () { showAlert('网络错误'); });
}
function jumpToBookmark(time) {
    try {
        var player = window._playerInstance;
        if (player) {
            player.currentTime(time);
            player.play();
        }
    }
    catch (e) { }
}
function updateActiveBookmark() {
    try {
        var player = window._playerInstance;
        if (!player)
            return;
        var currentTime = player.currentTime() || 0;
        var markers = document.querySelectorAll('.vjs-bookmark-marker');
        markers.forEach(function (marker) {
            var markerTime = parseFloat(marker.getAttribute('data-time'));
            marker.classList.remove('active');
        });
        for (var i = videoBookmarks.length - 1; i >= 0; i--) {
            if (currentTime >= videoBookmarks[i].time) {
                var activeMarker = document.querySelector('.vjs-bookmark-marker[data-id="' + videoBookmarks[i].id + '"]');
                if (activeMarker)
                    activeMarker.classList.add('active');
                break;
            }
        }
        renderBookmarks();
    }
    catch (e) { }
}
var _bookmarkEventsBound = false;
function bindBookmarkEvents() {
    var player = window._playerInstance;
    if (!player) {
        setTimeout(bindBookmarkEvents, 500);
        return;
    }
    if (_bookmarkEventsBound) {
        player.off('timeupdate', updateActiveBookmark);
        player.off('loadedmetadata', renderBookmarkMarkers);
    }
    player.on('timeupdate', updateActiveBookmark);
    player.on('loadedmetadata', renderBookmarkMarkers);
    _bookmarkEventsBound = true;
    renderBookmarkMarkers();
}
function reinitBookmarks() {
    _bookmarkEventsBound = false;
    bindBookmarkEvents();
}
// 右键菜单创建书签功能
var _contextMenuTime = 0;
function bindProgressContextMenu() {
    var progressControl = document.querySelector('.vjs-progress-control');
    if (!progressControl) {
        setTimeout(bindProgressContextMenu, 500);
        return;
    }
    progressControl.addEventListener('contextmenu', function (e) {
        e.preventDefault();
        var player = window._playerInstance;
        if (!player)
            return;
        var progressHolder = document.querySelector('.vjs-progress-holder');
        if (!progressHolder)
            return;
        var rect = progressHolder.getBoundingClientRect();
        var x = e.clientX - rect.left;
        var percentage = x / rect.width;
        var duration = player.duration() || 0;
        if (duration > 0) {
            _contextMenuTime = percentage * duration;
            document.getElementById('bookmark-context-time').textContent = formatTime(_contextMenuTime);
            document.getElementById('bookmark-context-title').value = '';
            document.getElementById('bookmark-context-menu').style.display = 'flex';
        }
    });
}
function closeBookmarkContextMenu(e) {
    if (e && e.target.id !== 'bookmark-context-menu' && !e.target.classList.contains('modal-close'))
        return;
    document.getElementById('bookmark-context-menu').style.display = 'none';
}
function confirmContextBookmark() {
    var input = document.getElementById('bookmark-context-title');
    var title = input.value.trim();
    if (_contextMenuTime <= 0) {
        showAlert('位置无效');
        return;
    }
    fetch('/api/video/bookmarks', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
            path: currentVideoPath,
            time: _contextMenuTime,
            title: title || '未命名章节'
        })
    }).then(function (r) { return r.json(); }).then(function (data) {
        if (data.success) {
            showAlert('书签已添加');
            closeBookmarkContextMenu({ target: { id: 'bookmark-context-menu' } });
            loadVideoBookmarks();
            try {
                window._playerInstance.currentTime(_contextMenuTime);
            }
            catch (e) { }
        }
        else {
            showAlert(data.error || '添加失败');
        }
    }).catch(function () { showAlert('网络错误'); });
}
