/* player_inline.js - 从 player.html 抽取的内联 JS */
/* 抽取时间: 2026-08-04 */
/* 原内联 JS 行数: 1007 行 */
/* 注意：保留全局作用域，因 HTML 中 onclick 等内联事件需访问全局函数 */

(function() {
    var mainArea = document.querySelector('.main-area');
    if (mainArea) {
        mainArea.style.opacity = '1';
        mainArea.style.transform = 'none';
        mainArea.style.transition = 'none';
    }
})();

const DEFAULT_SUBTITLE_SETTINGS = {
    fontSize: 22,
    fontFamily: 'Microsoft YaHei,SimHei,sans-serif',
    position: 10,
    textColor: '#ffffff',
    bgColor: '#000000',
    bgOpacity: 50,
    fontWeight: 'bold',
    textShadow: 'medium'
};

let currentToken = null;
let availableQualities = [];
let _pageCurrentQuality = '高清';
let pollingTimer = null;
let currentVideoPath = '';
let currentVideoName = '';
let currentSubtitleUrl = null;
let subtitleTaskId = null;
let allVideos = [];
let videoTags = [];
let availableSubtitles = [];
let activeSubtitleLabel = null;

function getSubtitleSettings() {
    try {
        var saved = localStorage.getItem('subtitleSettings');
        if (saved) return Object.assign({}, DEFAULT_SUBTITLE_SETTINGS, JSON.parse(saved));
    } catch(e) {}
    return Object.assign({}, DEFAULT_SUBTITLE_SETTINGS);
}

function saveSubtitleSettings(settings) {
    try { localStorage.setItem('subtitleSettings', JSON.stringify(settings)); } catch(e) {}
}

function hexToRgb(hex) {
    var result = /^#?([a-f\d]{2})([a-f\d]{2})([a-f\d]{2})$/i.exec(hex);
    return result ? { r: parseInt(result[1], 16), g: parseInt(result[2], 16), b: parseInt(result[3], 16) } : { r: 0, g: 0, b: 0 };
}

function applySubtitleSettings() {
    var settings = getSubtitleSettings();
    var styleEl = document.getElementById('subtitle-dynamic-style');
    if (!styleEl) return;

    var bgRgb = hexToRgb(settings.bgColor);
    var bgAlpha = settings.bgOpacity / 100;
    var bgWithAlpha = 'rgba(' + bgRgb.r + ', ' + bgRgb.g + ', ' + bgRgb.b + ', ' + bgAlpha + ')';

    var textShadow = 'none';
    if (settings.textShadow === 'small') {
        textShadow = '0 0 1px #000, 0 0 2px #000';
    } else if (settings.textShadow === 'medium') {
        textShadow = '0 0 2px #000, 0 0 4px #000, 1px 1px 2px #000';
    } else if (settings.textShadow === 'large') {
        textShadow = '0 0 3px #000, 0 0 6px #000, 2px 2px 4px #000, -1px -1px 2px #000';
    }

    var bottomPad = settings.position;
    var css = '';

    css += '#video-container video::cue,\n#my-video::cue,\nvideo::cue {\n';
    css += '    font-family: ' + settings.fontFamily + ' !important;\n';
    css += '    font-size: ' + settings.fontSize + 'px !important;\n';
    css += '    color: ' + settings.textColor + ' !important;\n';
    css += '    background-color: ' + bgWithAlpha + ' !important;\n';
    css += '    background: ' + bgWithAlpha + ' !important;\n';
    css += '    font-weight: ' + settings.fontWeight + ' !important;\n';
    css += '    text-shadow: ' + textShadow + ' !important;\n';
    css += '    line-height: 1.4 !important;\n';
    css += '    padding: 2px 6px !important;\n';
    css += '    border-radius: 4px !important;\n';
    css += '    opacity: 1 !important;\n';
    css += '}\n';

    css += '#video-container video::-webkit-media-text-track-container,\nvideo::-webkit-media-text-track-container {\n';
    css += '    bottom: ' + bottomPad + '% !important;\n';
    css += '    top: auto !important;\n';
    css += '    transform: none !important;\n';
    css += '}\n';

    css += '#video-container video::-webkit-media-text-track-display {\n';
    css += '    bottom: 0 !important;\n';
    css += '    top: auto !important;\n';
    css += '    transform: none !important;\n';
    css += '}\n';

    css += '.video-js .vjs-text-track-display,\n#video-container .vjs-text-track-display {\n';
    css += '    bottom: ' + bottomPad + '% !important;\n';
    css += '    top: auto !important;\n';
    css += '    height: auto !important;\n';
    css += '    pointer-events: none !important;\n';
    css += '}\n';

    css += '.video-js .vjs-text-track-cue,\n.video-js .vjs-text-track-cue div,\n#video-container .vjs-text-track-cue {\n';
    css += '    font-family: ' + settings.fontFamily + ' !important;\n';
    css += '    font-size: ' + settings.fontSize + 'px !important;\n';
    css += '    color: ' + settings.textColor + ' !important;\n';
    css += '    background-color: ' + bgWithAlpha + ' !important;\n';
    css += '    background: ' + bgWithAlpha + ' !important;\n';
    css += '    font-weight: ' + settings.fontWeight + ' !important;\n';
    css += '    text-shadow: ' + textShadow + ' !important;\n';
    css += '    padding: 2px 6px !important;\n';
    css += '    border-radius: 4px !important;\n';
    css += '}\n';

    css += 'video::cue(c.chinese) { font-size: 1.8em !important; font-weight: bold !important; line-height: 1.2 !important; }\n';
    css += 'video::cue(c.original) { font-size: 0.6em !important; font-weight: normal !important; line-height: 1.2 !important; opacity: 0.85 !important; }\n';
    css += '.video-js .vjs-text-track-cue div c.chinese,\n#video-container .vjs-text-track-cue div c.chinese { font-size: 1.8em !important; font-weight: bold !important; line-height: 1.2 !important; display: block !important; }\n';
    css += '.video-js .vjs-text-track-cue div c.original,\n#video-container .vjs-text-track-cue div c.original { font-size: 0.6em !important; font-weight: normal !important; line-height: 1.2 !important; opacity: 0.85 !important; display: block !important; }\n';

    styleEl.textContent = css;

    var trackDisplays = document.querySelectorAll('#video-container .vjs-text-track-display');
    trackDisplays.forEach(function(el) {
        try {
            el.style.setProperty('bottom', bottomPad + '%', 'important');
            el.style.setProperty('top', 'auto', 'important');
            el.style.pointerEvents = 'none';
        } catch(e) {}
    });
}

function openSubtitleSettings() {
    var modal = document.getElementById('subtitle-menu-modal');
    if (modal) {
        modal.style.display = 'none';
        modal.classList.remove('control-bar-mode');
        modal.style.background = '';
        modal.style.backdropFilter = '';
        modal.style.webkitBackdropFilter = '';
        modal.style.pointerEvents = '';
        var panel = modal.querySelector('.modal-panel');
        if (panel) { panel.style.bottom = ''; panel.style.right = ''; panel.style.pointerEvents = ''; }
    }
    var settings = getSubtitleSettings();
    document.getElementById('sub-font-size').value = settings.fontSize;
    document.getElementById('sub-font-size-val').textContent = settings.fontSize + 'px';
    document.getElementById('sub-font-family').value = settings.fontFamily;
    document.getElementById('sub-position').value = settings.position;
    document.getElementById('sub-position-val').textContent = settings.position + '%';
    document.getElementById('sub-text-color').value = settings.textColor;
    document.getElementById('sub-text-color-val').textContent = settings.textColor;
    document.getElementById('sub-bg-color').value = settings.bgColor;
    document.getElementById('sub-bg-color-val').textContent = settings.bgColor;
    document.getElementById('sub-bg-opacity').value = settings.bgOpacity;
    document.getElementById('sub-bg-opacity-val').textContent = settings.bgOpacity + '%';
    document.getElementById('sub-font-weight').value = settings.fontWeight;
    document.getElementById('sub-text-shadow').value = settings.textShadow;
    document.getElementById('subtitle-settings-modal').style.display = 'flex';
}

function closeSubtitleSettings(e) {
    if (e && e.target.id !== 'subtitle-settings-modal') return;
    document.getElementById('subtitle-settings-modal').style.display = 'none';
}

function updateSubtitleSetting(key, value) {
    var settings = getSubtitleSettings();
    settings[key] = value;
    saveSubtitleSettings(settings);
    applySubtitleSettings();
    var valEl = document.getElementById('sub-' + key.replace(/([A-Z])/g, '-$1').toLowerCase() + '-val');
    if (valEl) {
        if (key === 'fontSize') valEl.textContent = value + 'px';
        else if (key === 'position') valEl.textContent = value + '%';
        else if (key === 'bgOpacity') valEl.textContent = value + '%';
        else valEl.textContent = value;
    }
}

function resetSubtitleSettings() {
    saveSubtitleSettings(DEFAULT_SUBTITLE_SETTINGS);
    applySubtitleSettings();
    var s = DEFAULT_SUBTITLE_SETTINGS;
    document.getElementById('sub-font-size').value = s.fontSize;
    document.getElementById('sub-font-size-val').textContent = s.fontSize + 'px';
    document.getElementById('sub-font-family').value = s.fontFamily;
    document.getElementById('sub-position').value = s.position;
    document.getElementById('sub-position-val').textContent = s.position + '%';
    document.getElementById('sub-text-color').value = s.textColor;
    document.getElementById('sub-text-color-val').textContent = s.textColor;
    document.getElementById('sub-bg-color').value = s.bgColor;
    document.getElementById('sub-bg-color-val').textContent = s.bgColor;
    document.getElementById('sub-bg-opacity').value = s.bgOpacity;
    document.getElementById('sub-bg-opacity-val').textContent = s.bgOpacity + '%';
    document.getElementById('sub-font-weight').value = s.fontWeight;
    document.getElementById('sub-text-shadow').value = s.textShadow;
}

applySubtitleSettings();

const params = new URLSearchParams(location.search);
currentVideoPath = params.get('video') || params.get('path') || '';
if (currentVideoPath) {
    var parts = currentVideoPath.split('/');
    currentVideoName = decodeURIComponent(parts[parts.length - 1]);
    document.getElementById('player-name').textContent = currentVideoName;
    document.getElementById('video-title').textContent = currentVideoName;
}

initPlayer();
loadVideoTags();
checkSubtitleStatus();
loadAllVideosForEpisodes();

async function initPlayer() {
    var container = document.getElementById('video-container');
    if (!currentVideoPath) {
        container.innerHTML = '<div class="player-error">未指定视频</div>';
        return;
    }
    
    if (typeof videojs === 'undefined') {
        container.innerHTML = '<div class="player-error">播放器组件加载失败，请刷新页面重试</div>';
        console.error('videojs is not defined');
        return;
    }
    try {
        var controller = new AbortController();
        var timeoutId = setTimeout(function() { controller.abort(); }, 15000);
        
        var res = await fetch('/api/video/hls_play', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ video_path: currentVideoPath, caps: (window.ClientCaps ? ClientCaps.get() : null) }),
            signal: controller.signal
        });
        clearTimeout(timeoutId);

        var data;
        try {
            data = await res.json();
        } catch (jsonErr) {
            showRawPlayer(container, '/api/video/raw?path=' + encodeURIComponent(currentVideoPath));
            return;
        }

        if (!res.ok || !data.success) {
            if (data && (data.type === 'unsupported_codec' || data.codec)) {
                // 优先用服务端给的精确原因（能力感知决策：可能实测不支持/容器不支持）
                var msg = data.error || ('当前视频编码为 ' + (data.codec || '未知') + '，浏览器无法原生播放，请先转码。');
                msg += '\n是否前往“转码任务”？';
                if (confirm(msg)) {
                    window.location.href = (data.transcode_url || '/settings/video-mgr?tab=transcode-jobs&open_transcode=1') +
                        '&video_path=' + encodeURIComponent(currentVideoPath);
                }
                return;
            }
            if (data && data.url) {
                console.warn('hls_play 返回错误，使用回退URL:', data.error);
                showRawPlayer(container, data.url);
                return;
            }
            showRawPlayer(container, '/api/video/raw?path=' + encodeURIComponent(currentVideoPath));
            return;
        }
        var qualities = data.qualities || {};
        availableQualities = Object.keys(qualities).filter(function(q) { return qualities[q] && qualities[q].ready; });

        // HLS 已停用：后端只可能返回 raw，其余类型一律回退 raw 原始文件流播放
        showRawPlayer(container, data.url || '/api/video/raw?path=' + encodeURIComponent(currentVideoPath));
    } catch (err) {
        console.warn('hls_play 请求失败，降级到直连播放:', err.message);
        showRawPlayer(container, '/api/video/raw?path=' + encodeURIComponent(currentVideoPath));
    }
}

function showRawPlayer(container, url) {
    if (typeof videojs === 'undefined') {
        container.innerHTML = '<div class="player-error">播放器组件加载失败，请刷新页面重试</div>';
        return;
    }
    var ext = 'mp4';
    var pathMatch = url.match(/path=([^&]+)/);
    if (pathMatch) {
        var filePath = decodeURIComponent(pathMatch[1]);
        var parts = filePath.split('.');
        if (parts.length > 1) {
            ext = parts[parts.length - 1].toLowerCase();
        }
    }
    var typeMap = {
        'mp4': 'video/mp4',
        'mkv': 'video/x-matroska',
        'avi': 'video/x-msvideo',
        'mov': 'video/quicktime',
        'flv': 'video/x-flv',
        'wmv': 'video/x-ms-wmv',
        'webm': 'video/webm',
        'm4v': 'video/x-m4v',
        'ts': 'video/mp2t',
        'mpg': 'video/mpeg',
        'mpeg': 'video/mpeg',
        '3gp': 'video/3gpp',
        'f4v': 'video/x-f4v',
        'm2ts': 'video/mp2t',
        'mts': 'video/mp2t',
    };
    var mimeType = typeMap[ext] || 'video/mp4';
    container.innerHTML = '<div class="video-wrap"><video id="my-video" class="video-js vjs-big-play-centered" controls autoplay playsinline style="width:100%;height:100%;background:#000;"><source src="' + url + '" type="' + mimeType + '"></video></div>';
    if (window._playerInstance) { try { window._playerInstance.dispose(); } catch(e) {} }
    window._playerInstance = videojs('my-video', {
        responsive: false,
        fluid: false,
        fill: true,
        controlBar: { pictureInPictureToggle: false },
        html5: { nativeAudioTracks: true, nativeVideoTracks: true }
    });
    
    var _transcodeTried = false;
    window._playerInstance.on('error', function() {
        // HLS 已停用（无实时转码通道），解码失败直接提示
        console.warn('原生播放失败（HLS 已停用，无转码通道）');
    });
    
    var videoEl = container.querySelector('video');
    if (videoEl) {
        videoEl.addEventListener('error', function() {
            console.warn('video 元素加载失败（HLS 已停用，无转码通道）');
        });
    }
}

// HLS 已全面停用（2026-08-30 起仅 WebRTC + raw）。
// 以下 HLS 相关函数已停用并整体注释，无调用方：
//   showGo2rtcPlayer / tryTranscodeFallback / showHlsPlayer / buildHlsUrl / startPolling
// function showGo2rtcPlayer(container, url, videoPath) { ...（已停用） }
// function tryTranscodeFallback(container) { ...（已停用） }
// function showHlsPlayer(container, url, quality) { ...（已停用） }
// function buildHlsUrl(quality) { ...（已停用） }
// function startPolling() { ...（已停用） }

function loadVideoTags() {
    if (!currentVideoPath) return;
    fetch('/api/video/tags', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ video_path: currentVideoPath })
    }).then(function(r) { return r.json(); }).then(function(data) {
        videoTags = data.tags || [];
        renderTags();
    }).catch(function() {});
}

function renderTags() {
    var container = document.getElementById('tags-list');
    if (!container) return;
    if (!videoTags.length) {
        container.innerHTML = '<span class="bilibili-tag-item">暂无标签</span>';
        return;
    }
    container.innerHTML = videoTags.map(function(tag) {
        return '<span class="bilibili-tag-item">' + tag + '</span>';
    }).join('');
}

function loadAllVideosForEpisodes() {
    fetch('/api/video/list?sort_by=name&sort_order=asc&page=1&per_page=100').then(function(r) { return r.json(); }).then(function(data) {
        allVideos = data.videos || [];
        renderEpisodes();
        renderRelated();
    }).catch(function() {});
}

function renderEpisodes() {
    var container = document.getElementById('episode-list');
    var countEl = document.getElementById('episode-count');
    if (!container || !allVideos.length) {
        if (countEl) countEl.textContent = '共 0 集';
        return;
    }
    if (countEl) countEl.textContent = '共 ' + allVideos.length + ' 集';
    container.innerHTML = allVideos.map(function(v, index) {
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
    if (!container) return;
    var related = allVideos.filter(function(v) { return v.path !== currentVideoPath; }).slice(0, 8);
    container.innerHTML = related.map(function(v) {
        var thumb = v.thumbnail || '/static/default_video.jpg';
        var duration = '';
        if (v.duration) {
            var h = Math.floor(v.duration / 3600);
            var m = Math.floor((v.duration % 3600) / 60);
            var s = Math.floor(v.duration % 60);
            if (h > 0) {
                duration = h + ':' + String(m).padStart(2, '0') + ':' + String(s).padStart(2, '0');
            } else {
                duration = String(m).padStart(2, '0') + ':' + String(s).padStart(2, '0');
            }
        }
        return '<div class="bilibili-related-item" onclick="location.href=\'/player?video=' + encodeURIComponent(v.path) + '\'">' +
            '<div class="bilibili-related-thumb">' +
                '<img src="' + thumb + '" alt="" loading="lazy" onerror="this.parentElement.innerHTML=\'<div style=\\\'display:flex;align-items:center;justify-content:center;height:100%;font-size:20px;\\\'>🎬</div>\'">' +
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

function checkSubtitleStatus() {
    if (!currentVideoPath) return;
    fetch('/api/video/subtitle/status', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ video_path: currentVideoPath })
    }).then(function(r) { return r.json(); }).then(function(data) {
        availableSubtitles = data.available || [];
        if (data.task_id) {
            subtitleTaskId = data.task_id;
            showSubtitleProgress(data.task_id);
        }
    }).catch(function() {});
}

function toggleLike() {
    var el = document.getElementById('action-like');
    el.classList.toggle('active');
    var countEl = document.getElementById('video-like-count');
    var count = parseInt(countEl.textContent) || 0;
    countEl.textContent = el.classList.contains('active') ? count + 1 : count - 1;
}

function toggleDislike() {
    var el = document.getElementById('action-dislike');
    el.classList.toggle('active');
}

function toggleCollect() {
    var el = document.getElementById('action-collect');
    el.classList.toggle('active');
    var countEl = document.getElementById('video-collect-count');
    var count = parseInt(countEl.textContent) || 0;
    countEl.textContent = el.classList.contains('active') ? count + 1 : count - 1;
}

function shareVideo() {
    navigator.clipboard.writeText(window.location.href).then(function() {
        showAlert('链接已复制');
    }).catch(function() {
        showAlert('复制失败，请手动复制');
    });
}

function disableSubtitles() {
    activeSubtitleLabel = null;
    currentSubtitleUrl = null;
    var player = window._playerInstance;
    if (player && player.remoteTextTracks) {
        try {
            var tracks = player.remoteTextTracks();
            for (var i = tracks.length - 1; i >= 0; i--) {
                player.removeRemoteTextTrack(tracks[i]);
            }
        } catch(e) {}
    }
    closeSubtitleMenu();
}

function loadSpecificSubtitle(label, url) {
    activeSubtitleLabel = label;
    currentSubtitleUrl = url;
    var player = window._playerInstance;
    if (player && player.addRemoteTextTrack) {
        try {
            var prev = player.remoteTextTracks ? player.remoteTextTracks() : [];
            for (var i = prev.length - 1; i >= 0; i--) {
                player.removeRemoteTextTrack(prev[i]);
            }
        } catch(e) {}
        player.addRemoteTextTrack({ kind: 'subtitles', label: label, srclang: 'zh', src: url, default: true }, false);
    }
    closeSubtitleMenu();
}

function toggleSubtitleMenu() {
    var modal = document.getElementById('subtitle-menu-modal');
    if (!modal) return;
    if (modal.style.display === 'flex') {
        closeSubtitleMenu();
        return;
    }
    
    var mainView = document.getElementById('subtitle-menu-main');
    var onlineView = document.getElementById('subtitle-menu-online');
    var title = document.getElementById('subtitle-menu-title');
    if (mainView) mainView.style.display = 'block';
    if (onlineView) onlineView.style.display = 'none';
    if (title) title.textContent = '字幕';
    
    var dyn = document.getElementById('subtitle-menu-dynamic');
    if (availableSubtitles.length > 0) {
        var order = ['原版字幕', '中文翻译', '双语字幕'];
        var sorted = availableSubtitles.slice().sort(function(a, b) {
            var ai = order.indexOf(a.label);
            var bi = order.indexOf(b.label);
            return (ai < 0 ? 99 : ai) - (bi < 0 ? 99 : bi);
        });
        dyn.innerHTML = sorted.map(function(sub) {
            return '<div class="sub-menu-item' + (activeSubtitleLabel === sub.label ? ' active' : '') + '" onclick="loadSpecificSubtitle(\'' + sub.label + '\', \'' + sub.url + '\')">' + sub.label + '</div>';
        }).join('');
    } else {
        dyn.innerHTML = '<div class="sub-menu-item" style="opacity:0.5;cursor:default;">暂无字幕</div>';
    }
    
    updateSubtitleMenuProgress();
    modal.style.display = 'flex';
}

function closeSubtitleMenu(e) {
    if (e && e.target.id !== 'subtitle-menu-modal' && !e.target.classList.contains('modal-close')) return;
    document.getElementById('subtitle-menu-modal').style.display = 'none';
}

function requestSubtitle() {
    document.getElementById('subtitle-menu-modal').style.display = 'none';
    document.getElementById('subtitle-lang-modal').style.display = 'flex';
}

function closeSubtitleLangModal(e) {
    if (e && e.target.id !== 'subtitle-lang-modal' && !e.target.classList.contains('modal-close')) return;
    document.getElementById('subtitle-lang-modal').style.display = 'none';
}

function confirmSubtitleLang() {
    var radios = document.querySelectorAll('input[name="source_lang"]');
    var sourceLang = '';
    radios.forEach(function(r) { if (r.checked) sourceLang = r.value; });
    
    closeSubtitleLangModal();
    
    fetch('/api/video/subtitle/request', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ video_path: currentVideoPath, source_lang: sourceLang })
    }).then(function(r) { return r.json(); }).then(function(data) {
        if (data.success) {
            subtitleTaskId = data.task_id;
            showSubtitleProgress(data.task_id);
            toggleSubtitleMenu();
        } else {
            showAlert(data.error || '请求失败');
        }
    }).catch(function() {
        showAlert('网络错误');
    });
}

var _subtitleMenuPollTimer = null;

function updateSubtitleMenuProgress() {
    var progEl = document.getElementById('subtitle-menu-progress');
    var genBtn = document.getElementById('subtitle-menu-generate-btn');
    if (!progEl || !genBtn) return;
    
    if (subtitleTaskId) {
        progEl.style.display = 'block';
        genBtn.style.display = 'none';
        startSubtitleMenuPolling();
    } else {
        progEl.style.display = 'none';
        genBtn.style.display = '';
        stopSubtitleMenuPolling();
    }
}

function startSubtitleMenuPolling() {
    stopSubtitleMenuPolling();
    if (!subtitleTaskId) return;
    
    function poll() {
        fetch('/api/video/subtitle/progress', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ task_id: subtitleTaskId })
        }).then(function(r) { return r.json(); }).then(function(data) {
            var bar = document.getElementById('subtitle-menu-bar');
            var pct = document.getElementById('subtitle-menu-pct');
            var statusEl = document.getElementById('subtitle-menu-status');
            var detailEl = document.getElementById('subtitle-menu-detail');
            
            var progress = data.progress || 0;
            if (bar) bar.style.width = progress + '%';
            if (pct) pct.textContent = Math.round(progress) + '%';
            
            var statusText = '处理中...';
            if (data.status === 'queued') statusText = '排队中...';
            else if (data.status === 'running') statusText = '生成中...';
            else if (data.status === 'completed') statusText = '已完成';
            else if (data.status === 'failed') statusText = '失败';
            else if (data.status === 'cancelled') statusText = '已取消';
            if (statusEl) statusEl.textContent = statusText;
            if (detailEl) detailEl.textContent = data.detail || '';
            
            if (data.status === 'completed') {
                stopSubtitleMenuPolling();
                setTimeout(function() {
                    subtitleTaskId = null;
                    updateSubtitleMenuProgress();
                    checkSubtitleStatus();
                }, 2000);
            } else if (data.status === 'failed' || data.status === 'cancelled') {
                stopSubtitleMenuPolling();
                setTimeout(function() {
                    subtitleTaskId = null;
                    updateSubtitleMenuProgress();
                }, 3000);
            }
        }).catch(function() {});
    }
    
    _subtitleMenuPollTimer = setInterval(poll, 1000);
    poll();
}

function stopSubtitleMenuPolling() {
    if (_subtitleMenuPollTimer) {
        clearInterval(_subtitleMenuPollTimer);
        _subtitleMenuPollTimer = null;
    }
}

function cancelSubtitleTaskFromMenu() {
    if (subtitleTaskId) {
        fetch('/api/video/subtitle/cancel', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ task_id: subtitleTaskId })
        }).catch(function() {});
    }
}

function showSubtitleProgress(taskId) {
    var modal = document.getElementById('subtitle-progress-modal');
    if (!modal) return;
    modal.style.display = 'flex';
    
    function poll() {
        fetch('/api/video/subtitle/progress', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ task_id: taskId })
        }).then(function(r) { return r.json(); }).then(function(data) {
            var pbar = document.getElementById('subtitle-pbar');
            var pinfo = document.getElementById('subtitle-pinfo');
            var pdetail = document.getElementById('subtitle-pdetail');
            
            if (pbar) pbar.style.width = (data.progress || 0) + '%';
            if (pinfo) pinfo.textContent = data.status || '处理中...';
            if (pdetail) pdetail.textContent = data.detail || '';
            
            if (data.status === 'completed') {
                clearInterval(pollTimer);
                setTimeout(function() {
                    modal.style.display = 'none';
                    checkSubtitleStatus();
                }, 2000);
            } else if (data.status === 'failed') {
                clearInterval(pollTimer);
                pinfo.textContent = '生成失败';
                pdetail.textContent = data.error || '未知错误';
            }
        }).catch(function() {
            setTimeout(poll, 1000);
        });
    }
    
    var pollTimer = setInterval(poll, 1000);
    poll();
}

function closeSubtitleProgress(e) {
    if (e && e.target.id !== 'subtitle-progress-modal' && !e.target.classList.contains('modal-close')) return;
    document.getElementById('subtitle-progress-modal').style.display = 'none';
}

function cancelSubtitleTask() {
    if (subtitleTaskId) {
        fetch('/api/video/subtitle/cancel', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ task_id: subtitleTaskId })
        }).catch(function() {});
    }
    document.getElementById('subtitle-progress-modal').style.display = 'none';
}

// ===== 联网字幕搜索（迅雷源，内嵌在字幕菜单内）=====
var _onlineSubtitles = [];

function showOnlineSubtitleView() {
    var mainView = document.getElementById('subtitle-menu-main');
    var onlineView = document.getElementById('subtitle-menu-online');
    var title = document.getElementById('subtitle-menu-title');
    if (!mainView || !onlineView) return;
    mainView.style.display = 'none';
    onlineView.style.display = 'block';
    if (title) title.innerHTML = '<img src="/icons/ic_search.svg" alt="" class="icon-sm"> 联网搜索字幕';
    var input = document.getElementById('online-sub-search-input');
    if (input && currentVideoPath) {
        var name = currentVideoPath.split('/').pop();
        input.value = name.replace(/\.[^.]+$/, '');
    }
    document.getElementById('online-sub-result').innerHTML = '<div style="padding:32px;text-align:center;color:var(--text3);font-size:13px;">点击"搜索"按钮查找在线字幕</div>';
    document.getElementById('online-sub-status').textContent = '';
}

function backToSubtitleMainMenu() {
    var mainView = document.getElementById('subtitle-menu-main');
    var onlineView = document.getElementById('subtitle-menu-online');
    var title = document.getElementById('subtitle-menu-title');
    if (!mainView || !onlineView) return;
    mainView.style.display = 'block';
    onlineView.style.display = 'none';
    if (title) title.textContent = '字幕';
}

function searchOnlineSubtitles() {
    var input = document.getElementById('online-sub-search-input');
    var keyword = input ? input.value.trim() : '';
    if (!keyword && currentVideoPath) {
        keyword = currentVideoPath.split('/').pop().replace(/\.[^.]+$/, '');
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
    }).then(function(r) { return r.json(); }).then(function(data) {
        btn.disabled = false;
        btn.textContent = '搜索';
        if (data.success && data.subtitles && data.subtitles.length > 0) {
            _onlineSubtitles = data.subtitles;
            renderOnlineSubtitleList(data.subtitles);
            statusEl.textContent = '找到 ' + data.count + ' 个字幕';
        } else {
            _onlineSubtitles = [];
            resultEl.innerHTML = '<div style="padding:32px;text-align:center;color:var(--text3);font-size:13px;">未找到字幕</div>';
            statusEl.textContent = '未找到匹配的字幕';
        }
    }).catch(function(err) {
        btn.disabled = false;
        btn.textContent = '搜索';
        resultEl.innerHTML = '<div style="padding:32px;text-align:center;color:var(--danger);font-size:13px;">搜索失败</div>';
        statusEl.textContent = '网络错误';
    });
}

function formatDuration(ms) {
    if (!ms) return '';
    var sec = Math.floor(ms / 1000);
    var h = Math.floor(sec / 3600);
    var m = Math.floor((sec % 3600) / 60);
    var s = sec % 60;
    if (h > 0) return h + ':' + String(m).padStart(2,'0') + ':' + String(s).padStart(2,'0');
    return m + ':' + String(s).padStart(2,'0');
}

function escapeHtml(s) {
    var d = document.createElement('div');
    d.appendChild(document.createTextNode(s));
    return d.innerHTML;
}

function renderOnlineSubtitleList(subs) {
    var resultEl = document.getElementById('online-sub-result');
    var html = '';
    for (var i = 0; i < subs.length; i++) {
        var s = subs[i];
        var langs = (s.languages || []).join(' / ');
        var dur = formatDuration(s.duration);
        var mtTag = s.mt ? '<span style="padding:2px 6px;background:rgba(255,180,0,0.15);color:#ffb400;border-radius:4px;font-size:11px;margin-left:6px;">机翻</span>' : '';
        var extTag = '<span style="padding:2px 6px;background:var(--glass);border-radius:4px;font-size:11px;color:var(--text2);margin-left:6px;">' + (s.ext || 'srt').toUpperCase() + '</span>';
        html += '<div style="padding:10px 12px;border:1px solid var(--border);border-radius:8px;margin-bottom:8px;cursor:pointer;transition:all 0.2s;" onmouseover="this.style.borderColor=\'var(--primary)\'" onmouseout="this.style.borderColor=\'var(--border)\'" onclick="downloadOnlineSubtitle(' + i + ')">' +
            '<div style="display:flex;justify-content:space-between;align-items:start;gap:8px;">' +
            '<div style="flex:1;min-width:0;">' +
            '<div style="font-size:13px;font-weight:500;color:var(--text);word-break:break-all;">' + escapeHtml(s.name || '') + '</div>' +
            '<div style="font-size:11px;color:var(--text3);margin-top:4px;display:flex;align-items:center;flex-wrap:wrap;gap:4px;">' +
            '<span><img src="/icons/ic_globe.svg" alt="" class="icon-sm"> ' + (langs || '未知') + '</span>' +
            (dur ? '<span><img src="/icons/ic_clock.svg" alt="" class="icon-sm"> ' + dur + '</span>' : '') +
            extTag + mtTag +
            '</div>' +
            '</div>' +
            '<div style="font-size:12px;color:var(--primary);font-weight:500;white-space:nowrap;">下载↓</div>' +
            '</div></div>';
    }
    resultEl.innerHTML = html;
}

function downloadOnlineSubtitle(index) {
    var sub = _onlineSubtitles[index];
    if (!sub) return;
    var statusEl = document.getElementById('online-sub-status');
    statusEl.textContent = '正在下载: ' + sub.name;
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
    }).then(function(r) { return r.json(); }).then(function(data) {
        if (data.success) {
            statusEl.textContent = '下载成功: ' + data.filename;
            closeSubtitleMenu();
            if (data.url) {
                var label = (sub.languages && sub.languages.length ? sub.languages.join('/') + ' - ' : '') + '在线字幕';
                loadSpecificSubtitle(label, data.url);
            }
        } else {
            statusEl.textContent = '下载失败: ' + (data.error || '未知错误');
        }
    }).catch(function() {
        statusEl.textContent = '下载失败: 网络错误';
    });
}

function reloadSubtitleList() {
    if (!currentVideoPath) return;
    fetch('/api/video/subtitle/check?video_path=' + encodeURIComponent(currentVideoPath))
        .then(function(r) { return r.json(); })
        .then(function(data) {
            if (data.subtitles && data.subtitles.length > 0) {
            }
        }).catch(function() {});
}
