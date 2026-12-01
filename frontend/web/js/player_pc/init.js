/* init.js - 初始化逻辑 + 事件绑定 + DOMContentLoaded */
/* 拆分自 player_pc_inline.js */
// ===== 解析 URL 参数并触发初始化 =====
const params = new URLSearchParams(location.search);
currentVideoPath = params.get('video') || params.get('path') || '';
if (currentVideoPath) {
    var parts = currentVideoPath.split('/');
    currentVideoName = decodeURIComponent(parts[parts.length - 1]);
    document.getElementById('player-name').textContent = currentVideoName;
    document.getElementById('video-title').textContent = currentVideoName;
}
currentSeriesId = params.get('series') || '';
currentSeriesIndex = parseInt(params.get('index') || '-1');
var seriesVideosStr = params.get('series_videos');
if (seriesVideosStr) {
    currentSeriesVideos = seriesVideosStr.split(',');
}
initPlayer();
loadVideoTags();
checkSubtitleStatus();
loadAllVideosForEpisodes();
loadVideoGuaxiaoMetadata();
// ===== 音效引擎初始化 =====
document.addEventListener('DOMContentLoaded', function () {
    initAudioEffects();
});
// ===== 标签输入框回车提交 =====
document.addEventListener('DOMContentLoaded', function () {
    var tagInput = document.getElementById('tag-input');
    if (tagInput) {
        tagInput.addEventListener('keydown', function (e) {
            if (e.key === 'Enter') {
                e.preventDefault();
                confirmAddTag();
            }
            if (e.key === 'Escape') {
                hideAddTagInput();
            }
        });
    }
});
// ===== 书签初始化 =====
loadVideoBookmarks();
bindBookmarkEvents();
var _lastPlayerInstance = null;
setInterval(function () {
    if (window._playerInstance && window._playerInstance !== _lastPlayerInstance) {
        _lastPlayerInstance = window._playerInstance;
        reinitBookmarks();
    }
}, 1000);
// 右键菜单创建书签功能
bindProgressContextMenu();
// 书签输入框回车提交
document.addEventListener('DOMContentLoaded', function () {
    var bookmarkInput = document.getElementById('bookmark-title-input');
    if (bookmarkInput) {
        bookmarkInput.addEventListener('keydown', function (e) {
            if (e.key === 'Enter') {
                e.preventDefault();
                confirmCreateBookmark();
            }
            if (e.key === 'Escape') {
                hideCreateBookmarkInput();
            }
        });
    }
    var contextInput = document.getElementById('bookmark-context-title');
    if (contextInput) {
        contextInput.addEventListener('keydown', function (e) {
            if (e.key === 'Enter') {
                e.preventDefault();
                confirmContextBookmark();
            }
            if (e.key === 'Escape') {
                closeBookmarkContextMenu({ target: { id: 'bookmark-context-menu' } });
            }
        });
    }
});
// ===== 稍后观看和自动连播初始化 =====
loadWatchLaterQueue();
bindAutoPlayEvents();
var _lastAutoPlayPlayerInstance = null;
setInterval(function () {
    if (window._playerInstance && window._playerInstance !== _lastAutoPlayPlayerInstance) {
        _lastAutoPlayPlayerInstance = window._playerInstance;
        bindAutoPlayEvents();
    }
}, 1000);
// ===== 联网字幕状态检查 =====
checkOnlineSubtitleStatus();
// ===== 页面卸载时保存播放进度和清理转码会话 =====
window.addEventListener('beforeunload', function () {
    try {
        var p = window._playerInstance;
        if (p && currentVideoPath) {
            var pos = p.currentTime();
            var dur = p.duration() || 0;
            if (pos > 0 && navigator.sendBeacon) {
                var blob = new Blob([JSON.stringify({
                        video_path: currentVideoPath,
                        video_name: currentVideoName,
                        progress: pos,
                        duration: dur
                    })], { type: 'application/json' });
                navigator.sendBeacon('/api/video/history/record', blob);
            }
        }
    }
    catch (e) { }
    if (currentToken && navigator.sendBeacon) {
        var blob2 = new Blob([JSON.stringify({ token: currentToken })], { type: 'application/json' });
        navigator.sendBeacon('/api/video/hls_end', blob2);
    }
});
