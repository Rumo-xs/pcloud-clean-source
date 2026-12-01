/* base.js - 播放器基础初始化 + 全局状态变量 + 常量 + 工具函数 */
/* 职责：声明所有全局变量、常量，提供基础工具函数（对话框、字幕设置、视频变换等） */
/* 来源：从 player_swipe_inline.js 和 player_swipe_xg_inline.js 抽取 */
/* 注意：保留全局作用域，因 HTML 中 onclick 等内联事件需访问全局函数 */
/* 注意：全局变量必须在 base.js 中声明（加载顺序：base → gestures → transition → api） */

/* player_swipe_inline.js - 从 player_swipe.html 抽取的内联 JS */
/* 抽取时间: 2026-08-04 */
/* 原内联 JS 行数: 2030 行 */

// ===== 全局状态变量（来自 player_swipe_inline.js）=====
var currentVideoPath = '';
var currentVideoName = '';
var currentIndex = 0;
var allVideos = [];
var _playerInstance = null;
var _hlsInstance = null;
var isPlaying = false;
var progressTimer = null;
var isLoadingVideo = false;

// 字幕相关状态（与 player_mobile.html 统一）
let subtitleTaskId = null;
let availableSubtitles = [];
let activeSubtitleLabel = null;
let currentSubtitleUrl = null;

// 联网字幕搜索
var _onlineSubtitles = [];
var _onlineSubtitleEnabled = true;
var _availableSubtitleFiles = [];

// ===== 智能预加载下一个视频 =====
var _preloadedNext = null; // 缓存下一个视频的播放信息 { video, data, ts }
var PRELOAD_CACHE_MS = 60000; // 预加载缓存有效期 60 秒

// ====== 播放队列（统一：队列 queue.json + 系列 series.json）======
var _queueTab = 'all'; // 'all' | 'queues'
var _queues = [];       // [{id, name, video_count, type:'queue'|'series', ...}]
var _currentQueueId = null;
var _currentQueueType = null; // 'queue' | 'series'
var _allVideosCache = []; // 全部视频缓存，用于筛选
var _pickerSelected = new Set(); // 选中的视频路径集合
var _pickerFilter = '';
var _pickerActiveTags = [];
var _allTags = [];

// ====== 视频缩放和位移状态 ======
var videoScale = 1.0;
var videoTranslateX = 0;
var videoTranslateY = 0;
var STORAGE_KEY = 'pcloud_swipe_video_transform';

// ====== 触摸手势处理 ======
var touchStartTime = 0;
var singleStartY = 0;
var singleStartX = 0;
var singleEndY = 0;
var singleEndX = 0;
var isScrolling = false;

// 双指缩放相关
var pinchStartDist = 0;
var pinchStartScale = 1.0;
var pinchStartCenterX = 0;
var pinchStartCenterY = 0;
var pinchStartTx = 0;
var pinchStartTy = 0;
var isPinching = false;
var isTransforming = false;

var animFrameId = null;
var targetScale = 1.0;
var targetTx = 0;
var targetTy = 0;

// 双击重置变换
var lastTapTime = 0;

// ===== 通用对话框 =====
var dialogCallback = null;

// ===== 字幕设置 =====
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

// 字幕菜单轮询
var _subtitleMenuPollTimer = null;

// ===== 音效系统（与 player_mobile.html 统一的 WebAudio 音效）=====
var mfx = null;             // AudioFXEngine 实例
var mfxAttached = false;
var MFX_KEY = 'mobile_audio_fx';

// ===== 全局状态变量（来自 player_swipe_xg_inline.js）=====
let videoList = [];
let isDragging = false;
let isFavorited = false;
let allPlaylists = [];
let currentPlaylistId = null;
let selectedVideos = [];
let pickerFilters = [];
let pickerSearch = '';
let customDialogCallback = null;
let preloadIndex = -1;
let preloadAbort = null;

// xgplayer 音效
let swAudioFX = null;
let swAudioAttached = false;

// 顶部/底部按钮自动隐藏
let swipeHideTimer = null;

// ========================================================================
// 通用工具函数
// ========================================================================

function getQueryParam(name) {
    return new URLSearchParams(location.search).get(name);
}

// 时间格式化：采用 xg 版本（支持小时），兼容两套页面
function formatTime(seconds) {
    if (!seconds || isNaN(seconds) || seconds < 0) return '00:00';
    const total = Math.floor(seconds);
    const h = Math.floor(total / 3600);
    const m = Math.floor((total % 3600) / 60);
    const s = total % 60;
    const pad = n => String(n).padStart(2, '0');
    return h > 0 ? `${h}:${pad(m)}:${pad(s)}` : `${pad(m)}:${pad(s)}`;
}

// 返回上一页：默认实现，xgplayer 页面由 api.js 覆盖
function goBack() {
    if (window.history.length > 1) {
        window.history.back();
    } else {
        window.location.href = '/';
    }
}

function formatFileSize(bytes) {
    if (!bytes || bytes === 0) return '0B';
    if (bytes < 1024) return bytes + 'B';
    if (bytes < 1048576) return (bytes / 1024).toFixed(1) + 'KB';
    return (bytes / 1048576).toFixed(1) + 'MB';
}

function _formatSize(bytes) {
    if (!bytes) return '';
    if (bytes < 1024) return bytes + 'B';
    if (bytes < 1048576) return (bytes / 1024).toFixed(0) + 'KB';
    if (bytes < 1073741824) return (bytes / 1048576).toFixed(1) + 'MB';
    return (bytes / 1073741824).toFixed(2) + 'GB';
}

// HTML 转义（来自 xg）
function escapeHtml(str) {
    return String(str).replace(/[&<>"']/g, ch => ({
        '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'
    }[ch]));
}

function getDistance(t1, t2) {
    var dx = t1.clientX - t2.clientX;
    var dy = t1.clientY - t2.clientY;
    return Math.sqrt(dx * dx + dy * dy);
}

function clamp(val, min, max) {
    return Math.max(min, Math.min(max, val));
}

function hexToRgb(hex) {
    var result = /^#?([a-f\d]{2})([a-f\d]{2})([a-f\d]{2})$/i.exec(hex);
    return result ? { r: parseInt(result[1], 16), g: parseInt(result[2], 16), b: parseInt(result[3], 16) } : { r: 0, g: 0, b: 0 };
}

// ====================================================================
// 通用对话框（showDialog / showAlert / closeDialog）
// ====================================================================
function showDialog(config) {
    document.getElementById('dialog-title').textContent = config.title || '提示';
    document.getElementById('dialog-body').textContent = config.message || '';
    var inputWrap = document.getElementById('dialog-input-wrap');
    var input = document.getElementById('dialog-input');
    if (config.defaultValue !== undefined) {
        inputWrap.style.display = 'block';
        input.value = config.defaultValue || '';
        input.placeholder = config.placeholder || '';
        setTimeout(function(){ input.focus(); }, 100);
    } else {
        inputWrap.style.display = 'none';
        input.value = '';
    }
    var btns = document.getElementById('dialog-buttons');
    btns.innerHTML = '';
    (config.buttons || [{label:'确定',value:null,className:'dialog-btn-ok'}]).forEach(function(b) {
        var btn = document.createElement('button');
        btn.className = 'dialog-btn ' + (b.className || 'dialog-btn-ok');
        btn.textContent = b.label;
        btn.onclick = function() { closeDialog(b.value); };
        btns.appendChild(btn);
    });
    dialogCallback = config.callback || null;
    document.getElementById('custom-dialog').style.display = 'flex';
}

function closeDialog(value) {
    document.getElementById('custom-dialog').style.display = 'none';
    var cb = dialogCallback; dialogCallback = null;
    if (value !== null && cb) {
        var inputVal = document.getElementById('dialog-input').value;
        cb(value === 'ok' ? inputVal : value);
    }
}

function showAlert(msg, title) {
    showDialog({title:title||'提示',message:msg,buttons:[{label:'确定',value:null,className:'dialog-btn-ok'}]});
}
function showConfirm(msg, callback, title) {
    showDialog({title:title||'确认',message:msg,buttons:[{label:'取消',value:null,className:'dialog-btn-cancel'},{label:'确定',value:true,className:'dialog-btn-ok'}],callback:function(v){if(v&&callback)callback();}});
}
function showPrompt(msg, callback, defaultValue, placeholder, title) {
    showDialog({title:title||'输入',message:msg,defaultValue:defaultValue||'',placeholder:placeholder||'',buttons:[{label:'取消',value:null,className:'dialog-btn-cancel'},{label:'确定',value:'ok',className:'dialog-btn-ok'}],callback:callback});
}

// ====================================================================
// 视频缩放和位移（基础函数）
// ====================================================================
function getVideoEl() {
    return document.querySelector('.video-js');
}

function applyVideoTransform() {
    var videoEl = getVideoEl();
    if (!videoEl) return;
    videoEl.style.transform = 'translate(' + videoTranslateX + 'px, ' + videoTranslateY + 'px) scale(' + videoScale + ')';
}

function loadStoredTransform() {
    try {
        var raw = localStorage.getItem(STORAGE_KEY);
        if (raw) {
            var obj = JSON.parse(raw);
            videoScale = typeof obj.scale === 'number' ? obj.scale : 1.0;
            videoTranslateX = typeof obj.tx === 'number' ? obj.tx : 0;
            videoTranslateY = typeof obj.ty === 'number' ? obj.ty : 0;
        }
    } catch(e) {}
}

function saveStoredTransform() {
    try {
        localStorage.setItem(STORAGE_KEY, JSON.stringify({
            scale: videoScale,
            tx: videoTranslateX,
            ty: videoTranslateY
        }));
    } catch(e) {}
}

function resetVideoTransform() {
    videoScale = 1.0;
    videoTranslateX = 0;
    videoTranslateY = 0;
    applyVideoTransform();
    saveStoredTransform();
}

// ====================================================================
// 字幕设置（DEFAULT_SUBTITLE_SETTINGS / getSubtitleSettings / applySubtitleSettings）
// ====================================================================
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
        modal.classList.remove('show');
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
    document.getElementById('subtitle-settings-modal').classList.add('show');
}

function closeSubtitleSettings(e) {
    if (e && e.target.id !== 'subtitle-settings-modal') return;
    document.getElementById('subtitle-settings-modal').classList.remove('show');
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

// ===== 基础初始化 =====
// 初始化加载存储的变换
loadStoredTransform();
applySubtitleSettings();
