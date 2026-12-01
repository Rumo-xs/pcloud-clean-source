/* ===== 外部影视源专用副本（复刻自宿主 frontend/web/js/player_mobile/base.js）
 * 版本：20260918-source-1    差异：取参额外接受 ?u=src://<plugin>/<item>[#<vid>]
 * 宿主原件不动；宿主演进时按本版本号对账（见 CODE_MEMORY）。
 */
/* base.js - 播放器基础初始化 + 全局状态变量 + 常量 */
/* 职责：声明所有全局变量、常量，提供基础工具函数（对话框、主题、HLS配置等） */
/* 来源：从 player_mobile_inline.js 和 player_mobile_xg_inline.js 抽取 */
/* 注意：保留全局作用域，因 HTML 中 onclick 等内联事件需访问全局函数 */
// ===== 全局状态变量（来自 player_mobile_inline.js）=====
var dialogCallback = null;
let currentToken = null;
let availableQualities = [];
let _pageCurrentQuality = '高清';
let pollingTimer = null;
let currentVideoPath = '';
let currentVideoName = '';
let currentSubtitleUrl = null;
var _resumePosition = 0;
var _resumePromptShown = false;
var _progressReportTimer = null;
let subtitleTaskId = null;
let allVideos = [];
let videoTags = [];
let availableSubtitles = [];
let activeSubtitleLabel = null;
let currentSeriesId = '';
let currentSeriesVideos = [];
let currentSeriesIndex = -1;
// 音效引擎状态
var mfx = null; // AudioFXEngine 实例
var mfxAttached = false;
var MFX_KEY = 'mobile_audio_fx';
// 触摸手势状态
var touchStartX = 0;
var touchStartY = 0;
var touchStartTime = 0;
var touchStartCurrentTime = 0;
var isLongPress = false;
var isDragging = false;
var longPressTimer = null;
var longPressOriginalRate = 1;
var touchMoved = false;
var lastTapAt = 0; // 上一次轻点时间戳（双击快进判定）
var lastTapX = 0; // 上一次轻点横坐标
var suppressNextClick = false; // 吞掉跟手的 click（拖动结束时 xgplayer 会误判成点击切播放）
// 手势提示 UI
var gestureHintEl = null;
var gestureHintTimer = null;
// 全屏双指缩放与拖动状态（仅在全屏模式下启用，避免影响页面正常滚动）
var fsScale = 1.0;
var fsTx = 0;
var fsTy = 0;
var fsPinchStartDist = 0;
var fsPinchStartScale = 1.0;
var fsPinchStartCenterX = 0;
var fsPinchStartCenterY = 0;
var fsPinchStartTx = 0;
var fsPinchStartTy = 0;
var fsIsPinching = false;
var fsPanStartX = 0;
var fsPanStartY = 0;
var fsPanStartTx = 0;
var fsPanStartTy = 0;
var fsIsPanning = false;
var FS_STORAGE_KEY = 'pcloud_mobile_fs_transform';
// 视频书签状态
let videoBookmarks = [];
var _bookmarkEventsBound = false;
var _lastPlayerInstance = null;
// 系列内视频自动连播状态
let autoPlayTimer = null;
let autoPlayCountdown = 5;
let autoPlayNextVideo = null;
var _lastAutoPlayPlayerInstance = null;
var _autoPlayBoundPlayer = null; // 已绑定 ended 的播放器实例（幂等去重）
// 联网字幕搜索状态
var _onlineSubtitles = [];
var _onlineSubtitleEnabled = true;
var _subtitleMenuPollTimer = null;
var _availableSubtitleFiles = [];
// 播放列表状态
let allPlaylists = [];
let currentPlaylistId = '';
// ===== 全局状态变量（来自 player_mobile_xg_inline.js）=====
let currentSubtitleLabel = '';
let subtitlePollingTimer = null;
let isFavorite = false;
// 手势状态（xgplayer 专用）
let isSeeking = false;
let isPinching = false;
let isPanning = false;
let originalRate = 1;
// 双指缩放/拖动状态（全屏时启用，xgplayer 专用）
let pinchStartDist = 0;
let pinchStartScale = 1;
let panStartX = 0, panStartY = 0;
let panStartTx = 0, panStartTy = 0;
// xgplayer 字幕任务 ID
let currentSubtitleTaskId = null;
// 缩放原点（屏幕坐标）
let pinchOriginX = 0, pinchOriginY = 0;
// xgplayer 音效引擎
let audioFX = null;
let audioFXAttached = false;
// ===== 常量 =====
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
const SUBTITLE_STYLE_KEY = 'xg_subtitle_style';
// ===== URL 参数解析 =====
const params = new URLSearchParams(location.search);
currentVideoPath = params.get('u') || params.get('video') || params.get('path') || '';
if (currentVideoPath) {
    var parts = currentVideoPath.split('/');
    currentVideoName = decodeURIComponent(parts[parts.length - 1]);
    var _pnEl = document.getElementById('player-name');
    var _vtEl = document.getElementById('video-title');
    if (_pnEl)
        _pnEl.textContent = currentVideoName;
    if (_vtEl)
        _vtEl.textContent = currentVideoName;
}
currentSeriesId = params.get('series') || '';
currentSeriesIndex = parseInt(params.get('index') || '-1');
var seriesVideosStr = params.get('series_videos');
if (seriesVideosStr) {
    currentSeriesVideos = seriesVideosStr.split(',');
}
// ===== 对话框函数 =====
function showDialog(config) {
    document.getElementById('dialog-title').textContent = config.title || '提示';
    document.getElementById('dialog-body').textContent = config.message || '';
    var inputWrap = document.getElementById('dialog-input-wrap');
    var input = document.getElementById('dialog-input');
    if (config.defaultValue !== undefined) {
        inputWrap.style.display = 'block';
        input.value = config.defaultValue || '';
        input.placeholder = config.placeholder || '';
        setTimeout(function () { input.focus(); }, 100);
    }
    else {
        inputWrap.style.display = 'none';
        input.value = '';
    }
    var btns = document.getElementById('dialog-buttons');
    btns.innerHTML = '';
    (config.buttons || [{ label: '确定', value: null, className: 'dialog-btn-ok' }]).forEach(function (b) {
        var btn = document.createElement('button');
        btn.className = 'dialog-btn ' + (b.className || 'dialog-btn-ok');
        btn.textContent = b.label;
        btn.onclick = function () { closeDialog(b.value); };
        btns.appendChild(btn);
    });
    dialogCallback = config.callback || null;
    document.getElementById('custom-dialog').style.display = 'flex';
}
function closeDialog(value) {
    document.getElementById('custom-dialog').style.display = 'none';
    var cb = dialogCallback;
    dialogCallback = null;
    if (value !== null && cb) {
        var inputVal = document.getElementById('dialog-input').value;
        cb(value === 'ok' ? inputVal : value);
    }
}
function showAlert(msg, title) {
    showDialog({ title: title || '提示', message: msg, buttons: [{ label: '确定', value: null, className: 'dialog-btn-ok' }] });
}
function showConfirm(msg, callback, title) {
    showDialog({ title: title || '确认', message: msg, buttons: [{ label: '取消', value: null, className: 'dialog-btn-cancel' }, { label: '确定', value: true, className: 'dialog-btn-ok' }], callback: function (v) { if (v && callback)
            callback(); } });
}
function showPrompt(msg, callback, defaultValue, placeholder, title) {
    showDialog({ title: title || '输入', message: msg, defaultValue: defaultValue || '', placeholder: placeholder || '', buttons: [{ label: '取消', value: null, className: 'dialog-btn-cancel' }, { label: '确定', value: 'ok', className: 'dialog-btn-ok' }], callback: callback });
}
// ===== 主题切换 =====
function toggleTheme() {
    var html = document.documentElement;
    var isDark = html.classList.contains('theme-dark');
    html.classList.toggle('theme-dark', !isDark);
    html.classList.toggle('theme-light', isDark);
    localStorage.setItem('theme', isDark ? 'light' : 'dark');
}
(function () {
    var saved = localStorage.getItem('theme');
    if (saved === 'light') {
        document.documentElement.classList.replace('theme-dark', 'theme-light');
    }
})();
// ===== HLS 配置（已停用：createFastHlsConfig 随 HLS 停用整体注释，无调用方）=====
// function createFastHlsConfig(options) { ...（已停用） }
// ===== 颜色工具 =====
function hexToRgb(hex) {
    var result = /^#?([a-f\d]{2})([a-f\d]{2})([a-f\d]{2})$/i.exec(hex);
    return result ? { r: parseInt(result[1], 16), g: parseInt(result[2], 16), b: parseInt(result[3], 16) } : { r: 0, g: 0, b: 0 };
}
// ===== HTML 转义（来自 xg） =====
function escapeHtml(str) {
    return String(str).replace(/[&<>"']/g, ch => ({
        '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'
    }[ch]));
}
function escapeMetaHtml(str) {
    if (str == null)
        return '';
    return String(str).replace(/[&<>"']/g, c => ({
        '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'
    }[c]));
}
// ===== 时间格式化 =====
function formatTime(seconds) {
    if (!seconds || isNaN(seconds) || seconds < 0)
        return '00:00';
    const total = Math.floor(seconds);
    const h = Math.floor(total / 3600);
    const m = Math.floor((total % 3600) / 60);
    const s = total % 60;
    const pad = n => String(n).padStart(2, '0');
    return h > 0 ? `${h}:${pad(m)}:${pad(s)}` : `${pad(m)}:${pad(s)}`;
}
function formatBookmarkTime(seconds) {
    var h = Math.floor(seconds / 3600);
    var m = Math.floor((seconds % 3600) / 60);
    var s = Math.floor(seconds % 60);
    if (h > 0) {
        return h + ':' + String(m).padStart(2, '0') + ':' + String(s).padStart(2, '0');
    }
    return String(m).padStart(2, '0') + ':' + String(s).padStart(2, '0');
}
function formatFileSize(bytes) {
    if (!bytes || bytes === 0)
        return '0B';
    if (bytes < 1024)
        return bytes + 'B';
    if (bytes < 1048576)
        return (bytes / 1024).toFixed(1) + 'KB';
    return (bytes / 1048576).toFixed(1) + 'MB';
}
// ===== 查询参数（来自 xg） =====
function getQueryParam(name) {
    return new URLSearchParams(location.search).get(name);
}
// ===== 返回上一页（来自 xg） =====
function goBack() {
    // 优先返回上一页，否则跳到视频列表
    if (document.referrer && document.referrer.indexOf('/login') === -1) {
        history.back();
    }
    else {
        location.href = '/video';
    }
}
