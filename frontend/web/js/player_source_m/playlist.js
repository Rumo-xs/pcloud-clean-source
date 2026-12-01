/* ===== 外部影视源专用副本（复刻自宿主 frontend/web/js/player_mobile/playlist.js）
 * 版本：20260918-source-1    差异：取参额外接受 ?u=src://<plugin>/<item>[#<vid>]
 * 宿主原件不动；宿主演进时按本版本号对账（见 CODE_MEMORY）。
 */
/* playlist.js - 播放列表管理 */
/* 职责：剧集列表渲染、播放列表CRUD、相关视频推荐、标签渲染与编辑 */
/* 来源：从 player_mobile_inline.js 抽取 */
/* 注意：保留全局作用域，因 HTML 中 onclick 等内联事件需访问全局函数 */
// ===== 标签渲染与编辑 =====
function renderTags() {
    var container = document.getElementById('tags-list');
    if (!container)
        return;
    if (!videoTags.length) {
        container.innerHTML = '<span class="mp-tag-item">暂无标签</span><span class="mp-tag-edit-btn" onclick="openPlayerTagEdit()">✏️ 编辑标签</span>';
        return;
    }
    container.innerHTML = videoTags.map(function (tag) {
        return '<span class="mp-tag-item">' + tag + '</span>';
    }).join('') + '<span class="mp-tag-edit-btn" onclick="openPlayerTagEdit()">✏️ 编辑标签</span>';
}
function openPlayerTagEdit() {
    var input = document.getElementById('tag-input');
    if (input) {
        input.value = videoTags.join(', ');
    }
    document.getElementById('player-tag-edit-modal').classList.add('show');
}
function closePlayerTagEdit(e) {
    if (e) {
        var target = e.target;
        if (target.id !== 'player-tag-edit-modal' && !target.closest('.modal-close'))
            return;
    }
    document.getElementById('player-tag-edit-modal').classList.remove('show');
}
// ===== 剧集列表与相关视频 =====
function loadAllVideosForEpisodes() {
    fetch('/api/video/list?sort_by=name&sort_order=asc&page=1&per_page=100').then(function (r) { return r.json(); }).then(function (data) {
        allVideos = data.videos || [];
        renderEpisodes();
        renderRelated();
    }).catch(function () { });
    loadAllPlaylists();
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
        return '<div class="mp-episode-item ' + (isActive ? 'active' : '') + '" onclick="location.href=\'/player?video=' + encodeURIComponent(v.path) + '\'">' +
            '<div class="mp-episode-num">' + (index + 1) + '</div>' +
            '<div style="flex:1;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;" title="' + escapeHtml(v.name || '') + '">' + escapeHtml(displayName) + '</div>' +
            '</div>';
    }).join('');
}
// ===== 播放列表 CRUD =====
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
    }).catch(function () { });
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
        }
    }).catch(function () { });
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
    }).catch(function () { });
}
// ===== 相关视频推荐 =====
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
        return '<div class="mp-related-item" onclick="location.href=\'/player?video=' + encodeURIComponent(v.path) + '\'">' +
            '<div class="mp-related-thumb">' +
            '<img src="' + thumb + '" alt="" loading="lazy" onerror="this.parentElement.innerHTML=\'<div style=\\\'display:flex;align-items:center;justify-content:center;height:100%;font-size:20px;\\\'>🎬</div>\'">' +
            (duration ? '<div class="mp-related-duration">' + duration + '</div>' : '') +
            '</div>' +
            '<div class="mp-related-info">' +
            '<div class="mp-related-title-text">' + (v.name || '') + '</div>' +
            '<div class="mp-related-author">' + (v.root || 'Smedia') + '</div>' +
            '<div class="mp-related-stats">' + (v.play_count || '0') + ' 播放</div>' +
            '</div>' +
            '</div>';
    }).join('');
}
