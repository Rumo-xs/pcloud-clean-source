/* ===== 外部影视源专用副本（复刻自宿主 frontend/web/js/player_mobile/api.js）
 * 版本：20260918-source-1    差异：取参额外接受 ?u=src://<plugin>/<item>[#<vid>]
 * 宿主原件不动；宿主演进时按本版本号对账（见 CODE_MEMORY）。
 */
/* api.js - API 调用 */
/* 职责：封装所有与后端 API 交互的函数（视频元数据、标签、书签、播放进度、字幕任务等） */
/* 来源：从 player_mobile_inline.js 抽取 */
// ===== 加载刮削元数据 =====
// 优先调用轻量的单视频刮削接口；若失败（路径键不匹配等）则回退到视频列表接口，
// 视频列表已合并 guaxiao 元数据并返回 title 等字段，覆盖更稳定。
function loadVideoGuaxiaoMetadata() {
    if (!currentVideoPath)
        return;
    fetch('/api/guaxiao/get?path=' + encodeURIComponent(currentVideoPath))
        .then(function (r) { return r.json(); })
        .then(function (data) {
        if (data && data.success && data.video) {
            applyVideoMetadata(data.video);
        }
        else {
            fetchMetadataFromVideoList();
        }
    })
        .catch(function () {
        fetchMetadataFromVideoList();
    });
}
function fetchMetadataFromVideoList() {
    fetch('/api/video/list?sort_by=name&sort_order=asc&page=1&per_page=500')
        .then(function (r) { return r.json(); })
        .then(function (data) {
        if (!data || !data.videos)
            return;
        for (var i = 0; i < data.videos.length; i++) {
            if (data.videos[i].path === currentVideoPath) {
                applyVideoMetadata(data.videos[i]);
                break;
            }
        }
    })
        .catch(function () { });
}
function applyVideoMetadata(v) {
    if (!v)
        return;
    // 标题：刮削标题存在且与文件名不同时才覆盖
    if (v.title && v.title !== '未知' && v.title !== v.name) {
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
    if (v.rating) {
        document.getElementById('video-rating').textContent = v.rating;
    }
    if (v.description && v.description !== '未知') {
        document.getElementById('video-desc-content').textContent = v.description;
        document.getElementById('video-desc').style.display = 'block';
    }
}
// ===== 视频标签 =====
function loadVideoTags() {
    if (!currentVideoPath)
        return;
    fetch('/api/video/tags/get', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        credentials: 'same-origin',
        body: JSON.stringify({ video_path: currentVideoPath })
    }).then(function (r) { return r.json(); }).then(function (data) {
        videoTags = data.tags || [];
        renderTags();
    }).catch(function () { });
}
function savePlayerTags() {
    var input = document.getElementById('tag-input');
    var newTags = [];
    if (input && input.value.trim()) {
        newTags = input.value.split(/[,，]/).map(function (t) { return t.trim(); }).filter(function (t) { return t.length > 0; });
    }
    fetch('/api/video/tags/update', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        credentials: 'same-origin',
        body: JSON.stringify({ video_path: currentVideoPath, tags: newTags })
    }).then(function (r) {
        if (!r.ok)
            throw new Error('HTTP ' + r.status);
        return r.json();
    }).then(function (data) {
        if (data.success) {
            videoTags = newTags;
            renderTags();
            closePlayerTagEdit();
        }
        else {
            showAlert(data.error || '保存失败');
        }
    }).catch(function (e) {
        showAlert('网络错误: ' + e.message);
    });
}
// ===== 播放进度上报 =====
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
            body: JSON.stringify({ video_path: currentVideoPath, video_name: currentVideoName, progress: position, duration: duration })
        }).catch(function () { });
    }
}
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
            waitForPlayerAndResume();
        }
    }).catch(function () { });
}
// ===== 字幕状态检查 =====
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
            showSubtitleProgress(data.task_id);
        }
    }).catch(function () { });
}
// ===== 字幕请求 =====
function confirmSubtitleLang() {
    var radios = document.querySelectorAll('input[name="source_lang"]');
    var sourceLang = '';
    radios.forEach(function (r) { if (r.checked)
        sourceLang = r.value; });
    closeSubtitleLangModal();
    var payload = { video_path: currentVideoPath, source_lang: sourceLang };
    // 识别引擎：vivo 仅在插件可用且被选中时携带
    var engSel = document.getElementById('sub-lang-engine');
    if (_subLangVivoReady && engSel && engSel.value === 'vivo')
        payload.provider = 'vivo';
    fetch('/api/video/subtitle/request', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload)
    }).then(function (r) { return r.json(); }).then(function (data) {
        if (data.success) {
            subtitleTaskId = data.task_id;
            showSubtitleProgress(data.task_id);
            toggleSubtitleMenu();
        }
        else {
            showAlert(data.error || '请求失败');
        }
    }).catch(function () {
        showAlert('网络错误');
    });
}
function cancelSubtitleTaskFromMenu() {
    if (subtitleTaskId) {
        fetch('/api/video/subtitle/cancel', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ task_id: subtitleTaskId })
        }).catch(function () { });
    }
}
function cancelSubtitleTask() {
    if (subtitleTaskId) {
        fetch('/api/video/subtitle/cancel', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ task_id: subtitleTaskId })
        }).catch(function () { });
    }
    document.getElementById('subtitle-progress-modal').classList.remove('show');
}
// ===== 视频书签 API =====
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
// ===== 联网字幕搜索 API =====
function searchOnlineSubtitles() {
    var input = document.getElementById('online-sub-search-input');
    var keyword = input ? input.value.trim() : '';
    if (!keyword && currentVideoPath) {
        keyword = decodeURIComponent(currentVideoPath.split('/').pop().replace(/\.[^.]+$/, ''));
    }
    if (!keyword) {
        showAlert('请输入搜索关键词');
        return;
    }
    var btn = document.getElementById('online-sub-search-btn');
    var resultEl = document.getElementById('online-sub-result');
    var statusEl = document.getElementById('online-sub-status');
    btn.disabled = true;
    btn.textContent = '搜索中...';
    resultEl.innerHTML = '<div style="padding:32px;text-align:center;color:var(--text3);font-size:13px;">正在搜索...</div>';
    statusEl.textContent = '';
    fetch('/api/subtitle/search', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ keyword: keyword, video_path: currentVideoPath })
    }).then(function (r) { return r.json(); }).then(function (data) {
        btn.disabled = false;
        btn.textContent = '搜索';
        if (data.success && data.subtitles && data.subtitles.length > 0) {
            _onlineSubtitles = data.subtitles;
            renderOnlineSubtitleResults();
            statusEl.textContent = '找到 ' + data.count + ' 个字幕';
        }
        else {
            _onlineSubtitles = [];
            resultEl.innerHTML = '<div style="padding:32px;text-align:center;color:var(--text3);font-size:13px;">未找到字幕</div>';
            statusEl.textContent = '未找到匹配的字幕';
        }
    }).catch(function (err) {
        btn.disabled = false;
        btn.textContent = '搜索';
        resultEl.innerHTML = '<div style="padding:32px;text-align:center;color:var(--danger);font-size:13px;">搜索失败</div>';
        statusEl.textContent = '网络错误';
    });
}
function downloadAndLoadOnlineSubtitle(index) {
    var sub = _onlineSubtitles[index];
    if (!sub)
        return;
    var statusEl = document.getElementById('online-sub-status');
    statusEl.textContent = '正在下载: ' + (sub.name || '字幕');
    fetch('/api/subtitle/download', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
            url: sub.url,
            video_path: currentVideoPath,
            name: sub.name,
            ext: sub.ext,
            languages: sub.languages
        })
    })
        .then(function (r) { return r.json(); })
        .then(function (data) {
        if (data.success && data.url) {
            var label = (sub.languages && sub.languages.length ? sub.languages.join('/') + ' - ' : '') + '在线字幕';
            loadSpecificSubtitle(label, data.url);
            closeSubtitleMenu();
            showAlert('字幕已下载并加载');
            checkSubtitleStatus();
        }
        else {
            statusEl.textContent = '下载失败: ' + (data.error || '未知错误');
            showAlert(data.error || '下载失败');
        }
    })
        .catch(function (err) {
        showAlert('下载失败: ' + (err.message || '网络错误'));
    });
}
// ===== 字幕文件列表 API =====
function loadSubtitleFileList() {
    var listEl = document.getElementById('subtitle-file-list');
    if (!listEl)
        return;
    listEl.innerHTML = '<div style="padding:32px;text-align:center;color:var(--text3);font-size:13px;">加载中...</div>';
    fetch('/api/video/subtitle/list', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ video_path: currentVideoPath })
    }).then(function (r) { return r.json(); }).then(function (data) {
        var files = data.files || [];
        _availableSubtitleFiles = files;
        renderSubtitleFileList(files);
    }).catch(function (err) {
        listEl.innerHTML = '<div style="padding:32px;text-align:center;color:var(--danger);font-size:13px;">加载失败</div>';
    });
}
