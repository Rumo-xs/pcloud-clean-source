/* base.js - 播放器基础初始化 + 全局状态变量 + 常量 */
/* 拆分自 player_pc_inline.js（原内联 JS 行数: 2753 行） */
/* 注意：保留全局作用域，因 HTML 中 onclick 等内联事件需访问全局函数 */
var mainArea = document.querySelector('.main-area');
if (mainArea) {
    mainArea.style.opacity = '1';
    mainArea.style.transform = 'none';
    mainArea.style.transition = 'none';
}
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
let currentVideoId = null;
let availableQualities = [];
let _pageCurrentQuality = '高清';
let pollingTimer = null;
let currentVideoPath = '';
let currentVideoName = '';
let currentSubtitleUrl = null;
let subtitleTaskId = null;
let allVideos = [];
let videoTags = [];
let currentSeriesId = '';
let currentSeriesVideos = [];
let currentSeriesIndex = -1;
var _resumePosition = 0;
var _resumeDuration = 0;
var _progressReportTimer = null;
var _resumePromptShown = false;
let availableSubtitles = [];
let activeSubtitleLabel = null;
// HLS 已停用：createFastHlsConfig（hls.js 快速配置）整体注释，无调用方
// function createFastHlsConfig(options) {
//     ...（已停用）
// }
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
        var timeoutId = setTimeout(function () { controller.abort(); }, 15000);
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
        }
        catch (jsonErr) {
            showRawPlayer(container, '/api/video/raw?path=' + encodeURIComponent(currentVideoPath));
            return;
        }
        if (!res.ok || !data.success) {
            if (data && (data.type === 'unsupported_codec' || data.codec)) {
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
        availableQualities = Object.keys(qualities).filter(function (q) { return qualities[q] && qualities[q].ready; });
        // HLS 已停用：后端只可能返回 raw，其余类型一律回退 raw 原始文件流播放
        showRawPlayer(container, data.url || '/api/video/raw?path=' + encodeURIComponent(currentVideoPath));
    }
    catch (err) {
        console.warn('hls_play 请求失败，降级到直连播放:', err.message);
        showRawPlayer(container, '/api/video/raw?path=' + encodeURIComponent(currentVideoPath));
    }
}
// HLS 已全面停用（2026-08-30 起仅 WebRTC + raw）。
// 以下 HLS 相关函数已停用并整体注释，无调用方：
//   showGo2rtcPlayer / showStreamingPlayer / showHlsPlayer / tryTranscodeFallback / buildHlsUrl / createFastHlsConfig
// function showGo2rtcPlayer(container, url, videoPath) { ...（已停用） }
// function showStreamingPlayer(container, token, videoId) { ...（已停用） }
// function showHlsPlayer(container, url, quality, startTime) { ...（已停用） }
// function tryTranscodeFallback(container) { ...（已停用） }
// function buildHlsUrl(quality) { ...（已停用） }
// function createFastHlsConfig(options) { ...（已停用） }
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
    if (window._playerInstance) {
        try {
            window._playerInstance.dispose();
        }
        catch (e) { }
    }
    window._playerInstance = videojs('my-video', {
        responsive: false,
        fluid: false,
        fill: true,
        playbackRates: [0.5, 0.75, 1, 1.25, 1.5, 2],
        controlBar: {
            pictureInPictureToggle: false,
            volumePanel: { inline: false, vertical: true },
            children: [
                'playToggle',
                'volumePanel',
                'currentTimeDisplay',
                'timeDivider',
                'durationDisplay',
                'progressControl',
                'liveDisplay',
                'seekToLive',
                'remainingTimeDisplay',
                'customControlSpacer',
                'playbackRateMenuButton',
                'subtitlesButton',
                'captionsButton',
                'chaptersButton',
                'descriptionsButton',
                'fullscreenToggle'
            ]
        },
        html5: { nativeTextTracks: false, overrideNativeTextTracks: true }
    });
    var _transcodeTried = false;
    window._playerInstance.on('error', function () {
        // HLS 已停用（无实时转码通道），解码失败直接提示
        console.warn('原生播放失败（HLS 已停用，无转码通道）');
    });
    var videoEl = container.querySelector('video');
    if (videoEl) {
        videoEl.addEventListener('error', function () {
            console.warn('video 元素加载失败（HLS 已停用，无转码通道）');
        });
    }
    attachAudioEffects(window._playerInstance);
    _resumePromptShown = false;
    queryAndResumePosition();
    startProgressReport();
}
// HLS 已停用：以下函数体整体注释（无调用方），如需恢复请取消注释
// function tryTranscodeFallback(container) { ...（已停用） }
// function showHlsPlayer(container, url, quality, startTime) { ...（已停用） }
// function buildHlsUrl(quality) { ...（已停用） }
