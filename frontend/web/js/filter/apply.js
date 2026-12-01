/**
 * filter/apply.js - 滤镜应用
 * 职责：默认设置/设置读写/视频元素获取/滤镜应用
 * 加载顺序：第 2 个加载（runtime → apply）
 */
'use strict';

// 获取默认滤镜设置
function getDefaultFilterSettings() {
    const settings = { enabled: false };
    FILTER_PARAMS.forEach(p => {
        settings[p.key] = p.default;
    });
    return settings;
}

const DEFAULT_FILTER_SETTINGS = getDefaultFilterSettings();

// ===== 滤镜设置存储（服务端 + localStorage 缓存） =====

function getFilterSettings() {
    try {
        const saved = localStorage.getItem(FILTER_SETTINGS_KEY);
        if (saved) {
            return { ...DEFAULT_FILTER_SETTINGS, ...JSON.parse(saved) };
        }
    } catch(e) {}
    return { ...DEFAULT_FILTER_SETTINGS };
}

let _filterSaveTimer = null;
let _filterLsTimer = null;
/**
 * 保存滤镜设置。
 * @param {object} settings 设置对象
 * @param {boolean} immediate true=立即落盘（松手/关闭面板时）
 *
 * ⚠ 两处防抖都是必须的：
 *   · localStorage.setItem 在 Electron / WebView2 里是**同步磁盘写**，
 *     滑块拖动时 input 每秒数十次 ⇒ 主线程被同步写盘阻塞 ⇒ 页面卡死、窗口应用无响应/崩溃。
 *   · 服务端同步写盘同理，只是走网络。
 */
function saveFilterSettings(settings, immediate) {
    if (_filterLsTimer) clearTimeout(_filterLsTimer);
    var write = function () {
        _filterLsTimer = null;
        try { localStorage.setItem(FILTER_SETTINGS_KEY, JSON.stringify(settings)); } catch(e) {}
    };
    if (immediate) write();
    else _filterLsTimer = setTimeout(write, 180);

    if (_filterSaveTimer) clearTimeout(_filterSaveTimer);
    _filterSaveTimer = setTimeout(function() {
        _filterSaveTimer = null;
        fetch('/api/user/filter/settings', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(settings)
        }).catch(function() {});
    }, 400);
}

// 从服务端加载设置（页面初始化时调用）
function loadFilterSettingsFromServer() {
    fetch('/api/user/filter/settings').then(function(r) { return r.json(); }).then(function(data) {
        if (data && data.success && data.settings) {
            localStorage.setItem(FILTER_SETTINGS_KEY, JSON.stringify(data.settings));
        }
    }).catch(function() {});
}

function loadFilterPresetsFromServer() {
    fetch('/api/user/filter/presets').then(function(r) { return r.json(); }).then(function(data) {
        if (data && data.success && data.presets) {
            localStorage.setItem(CUSTOM_PRESETS_KEY, JSON.stringify(data.presets));
        }
    }).catch(function() {});
}

// ===== 视频元素获取 =====

function getVideoElement() {
    const player = window._playerInstance;
    if (player) {
        const vidEl = player.el().querySelector('video');
        if (vidEl) return vidEl;
    }
    const vidEl = document.getElementById('my-video');
    if (vidEl) return vidEl;
    // 兼容 PC/移动端 xgplayer 模板
    return document.querySelector('#video-container video') ||
           document.querySelector('#xg-player video') ||
           document.querySelector('#floating-player video');
}

function isFilterDefault(settings) {
    for (const key of Object.keys(DEFAULT_FILTER_SETTINGS)) {
        if (settings[key] !== DEFAULT_FILTER_SETTINGS[key]) return false;
    }
    return true;
}

// ===== 滤镜应用 =====

function applyFilter(settings) {
    const vidEl = getVideoElement();
    if (!vidEl) return;

    if (!settings || !settings.enabled) {
        if (filterEnabled) disableFilter();
        if (window.SuperResWebGPU) window.SuperResWebGPU.stop();
        vidEl.style.filter = '';
        vidEl.style.willChange = '';
        vidEl.style.transform = '';
        vidEl.style.opacity = '1';
        vidEl.style.visibility = '';

        const filterBtn = document.getElementById('filter-btn');
        if (filterBtn) filterBtn.classList.remove('active');
        return;
    }

    if (!filterEnabled) {
        enableFilter();
    }

    const filterBtn = document.getElementById('filter-btn');
    if (filterBtn) filterBtn.classList.add('active');
}
