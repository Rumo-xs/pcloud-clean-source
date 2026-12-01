/**
 * mtxt_reader_settings — 有声小说阅读器外观设置
 *
 * 模块形态：**IIFE + 'use strict'**。不引入 import/export。
 *
 * 职责：
 * 1. 底部半屏面板的显示/隐藏
 * 2. 主题/字体/字号/行高/段落间距/边距/缩进的加载与应用
 * 3. localStorage 即时缓存 + 服务端跨设备同步
 * 4. 防抖保存，避免频繁写入
 *
 * 依赖：mtxt_reader.html 中的 DOM 元素（rs-* 系列 id）
 * 单一职责：仅管理阅读器外观，不涉及音效（由 mtxt_audio_fx.js 负责）
 *
 * 跨文件全局依赖：`window._csrfHeaders()`（csrf_guard 出口，返回 CSRF 头集合；
 *   本文件用 `typeof === 'function'` 探测后调用，符合 D8「如实反映运行时行为」）。
 *
 * `localStorage.getItem` 可能返回 null，本文件以 `if (s)` 显式判真后才 `JSON.parse`，
 *    失败走 `catch {}` 兜底返回 DEFAULTS；原样保留该判真与兜底，未改变取值语义。
 */
(function () {
    'use strict';
    /** localStorage 缓存键。 */
    var LS_KEY = 'mtxt_reader_settings';
    // 主题预设：背景色 + 文字色
    /** 主题预设表：theme key → { bg, text }。 */
    var THEMES = {
        white: { bg: '#ffffff', text: '#333333' },
        eyecare: { bg: '#cce8cf', text: '#2d5a30' },
        parchment: { bg: '#f4ecd8', text: '#5c4033' },
        dark: { bg: '#1a1a1a', text: '#e0e0e0' },
    };
    /** 默认外观设置。 */
    var DEFAULTS = {
        theme: 'white',
        custom_bg: '#ffffff',
        custom_text: '#333333',
        font_family: 'Microsoft YaHei,PingFang SC,sans-serif',
        font_size: 18,
        line_height: 1.8,
        para_spacing: 24,
        padding_h: 32,
        indent: true,
    };
    /** 当前生效的设置对象（初始化前为 null）。 */
    var _settings = null;
    /** 防抖保存定时器句柄。 */
    var _saveTimer = null;
    // CSRF 头
    /** 取 CSRF 头（优先用全局 `_csrfHeaders()`；不可用则返回空对象）。 */
    function _csrf() {
        if (typeof window._csrfHeaders === 'function')
            return window._csrfHeaders();
        return {};
    }
    // 从 localStorage 加载（即时显示用）
    /** 从 localStorage 读取设置并与 DEFAULTS 合并（解析失败则纯 DEFAULTS）。 */
    function _loadLocal() {
        try {
            var s = localStorage.getItem(LS_KEY);
            if (s)
                return Object.assign({}, DEFAULTS, JSON.parse(s));
        }
        catch (e) { }
        return Object.assign({}, DEFAULTS);
    }
    /**
     * 写入 localStorage（即时缓存，失败静默）。
     * @param settings 要缓存的设置对象
     */
    function _saveLocal(settings) {
        try {
            localStorage.setItem(LS_KEY, JSON.stringify(settings));
        }
        catch (e) { }
    }
    // 从服务端加载（跨设备同步）
    /** 从服务端拉取设置（服务端数据优先），成功后本地缓存 + 应用 + 同步 UI。 */
    function _loadRemote() {
        fetch('/api/user/mtxt_reader_settings')
            .then(function (r) { return r.json(); })
            .then(function (res) {
            if (!res.success || !res.settings)
                return;
            var remote = Object.assign({}, DEFAULTS, res.settings);
            // 服务端数据优先，合并到本地
            _settings = remote;
            _saveLocal(remote);
            _applyAll(remote);
            _syncUI(remote);
        })
            .catch(function () { });
    }
    /**
     * 防抖保存到服务端（600ms 合并窗口）。
     * @param settings 要保存的设置对象
     */
    function _saveRemote(settings) {
        if (_saveTimer)
            clearTimeout(_saveTimer);
        _saveTimer = setTimeout(function () {
            fetch('/api/user/mtxt_reader_settings', {
                method: 'POST',
                headers: Object.assign({ 'Content-Type': 'application/json' }, _csrf()),
                body: JSON.stringify(settings),
            }).catch(function () { });
        }, 600);
    }
    /**
     * 应用所有设置到 CSS 变量（含首行缩进类切换）。
     * @param s 设置对象
     */
    function _applyAll(s) {
        var root = document.documentElement;
        // 主题预设优先；自定义色覆盖主题
        var themeColors = THEMES[s.theme] || THEMES.white;
        var bg = s.custom_bg || themeColors.bg;
        var text = s.custom_text || themeColors.text;
        root.style.setProperty('--mtxt-bg', bg);
        root.style.setProperty('--mtxt-text', text);
        root.style.setProperty('--mtxt-font', s.font_family);
        root.style.setProperty('--mtxt-font-size', s.font_size + 'px');
        root.style.setProperty('--mtxt-line-height', String(s.line_height));
        root.style.setProperty('--mtxt-para-spacing', s.para_spacing + 'px');
        root.style.setProperty('--mtxt-padding-h', s.padding_h + 'px');
        // 首行缩进
        var content = document.getElementById('reader-content');
        if (content) {
            if (s.indent) {
                content.classList.remove('no-indent');
            }
            else {
                content.classList.add('no-indent');
            }
        }
    }
    /**
     * 同步设置值到 UI 控件（主题高亮 / 自定义色 / 字体 / range / 缩进开关）。
     * @param s 设置对象
     */
    function _syncUI(s) {
        // 主题按钮高亮
        var themeBtns = document.querySelectorAll('#rs-theme-group .mtxt-theme-btn');
        themeBtns.forEach(function (btn) {
            btn.classList.toggle('active', btn.dataset.theme === s.theme);
        });
        // 自定义色
        var bgInput = document.getElementById('rs-custom-bg');
        var textInput = document.getElementById('rs-custom-text');
        if (bgInput)
            bgInput.value = s.custom_bg;
        if (textInput)
            textInput.value = s.custom_text;
        // 字体
        var fontSel = document.getElementById('rs-font-family');
        if (fontSel)
            fontSel.value = s.font_family;
        // range 控件 + 数值显示
        _setRange('rs-font-size', 'rs-font-size-val', s.font_size, 'px');
        _setRange('rs-line-height', 'rs-line-height-val', s.line_height, '');
        _setRange('rs-para-spacing', 'rs-para-spacing-val', s.para_spacing, 'px');
        _setRange('rs-padding-h', 'rs-padding-h-val', s.padding_h, 'px');
        // 缩进开关
        var indentToggle = document.getElementById('rs-indent-toggle');
        if (indentToggle)
            indentToggle.classList.toggle('on', s.indent);
    }
    /**
     * 回填一个 range 控件及其数值展示。
     * @param rangeId range 元素 id
     * @param valId 数值展示元素 id
     * @param value 值（number 或 string）
     * @param unit 单位后缀（如 'px' / ''）
     */
    function _setRange(rangeId, valId, value, unit) {
        var el = document.getElementById(rangeId);
        var valEl = document.getElementById(valId);
        if (el)
            el.value = value;
        if (valEl)
            valEl.textContent = value + unit;
    }
    /**
     * 统一更新某项设置并持久化（应用 + 本地缓存 + 防抖上云）。
     * @param key 设置键
     * @param value 新值
     */
    function _update(key, value) {
        if (!_settings)
            return;
        _settings[key] = value;
        _applyAll(_settings);
        _saveLocal(_settings);
        _saveRemote(_settings);
    }
    // ===== 初始化 =====
    /** 初始化：先用 localStorage 即时应用（防闪烁），再异步同步服务端，最后绑事件。 */
    function _init() {
        // 先用 localStorage 即时应用，避免页面闪烁
        _settings = _loadLocal();
        _applyAll(_settings);
        // 异步从服务端同步（跨设备）
        _loadRemote();
        _bindEvents();
    }
    /** 绑定全部交互事件（主题/自定义色/字体/range/缩进）。 */
    function _bindEvents() {
        // 主题切换
        var themeBtns = document.querySelectorAll('#rs-theme-group .mtxt-theme-btn');
        themeBtns.forEach(function (btn) {
            btn.addEventListener('click', function () {
                var theme = btn.dataset.theme;
                var colors = THEMES[theme] || THEMES.white;
                _update('theme', theme);
                _update('custom_bg', colors.bg);
                _update('custom_text', colors.text);
                _syncUI(_settings);
            });
        });
        // 自定义背景色
        var bgInput = document.getElementById('rs-custom-bg');
        if (bgInput) {
            bgInput.addEventListener('input', function () {
                _update('custom_bg', bgInput.value);
                // 自定义色后主题标记为 custom（不高亮预设）
                _settings.theme = 'custom';
                _syncUI(_settings);
            });
        }
        // 自定义文字色
        var textInput = document.getElementById('rs-custom-text');
        if (textInput) {
            textInput.addEventListener('input', function () {
                _update('custom_text', textInput.value);
                _settings.theme = 'custom';
                _syncUI(_settings);
            });
        }
        // 字体
        var fontSel = document.getElementById('rs-font-family');
        if (fontSel) {
            fontSel.addEventListener('change', function () {
                _update('font_family', fontSel.value);
            });
        }
        // range 控件
        _bindRange('rs-font-size', 'rs-font-size-val', 'font_size', 'px');
        _bindRange('rs-line-height', 'rs-line-height-val', 'line_height', '');
        _bindRange('rs-para-spacing', 'rs-para-spacing-val', 'para_spacing', 'px');
        _bindRange('rs-padding-h', 'rs-padding-h-val', 'padding_h', 'px');
        // 缩进开关
        var indentToggle = document.getElementById('rs-indent-toggle');
        if (indentToggle) {
            indentToggle.addEventListener('click', function () {
                var newVal = !indentToggle.classList.contains('on');
                indentToggle.classList.toggle('on', newVal);
                _update('indent', newVal);
            });
        }
    }
    /**
     * 绑定一个 range 控件：input 时更新数值显示并持久化。
     * @param rangeId range 元素 id
     * @param valId 数值展示元素 id
     * @param settingKey 设置键
     * @param unit 单位后缀
     */
    function _bindRange(rangeId, valId, settingKey, unit) {
        var el = document.getElementById(rangeId);
        var valEl = document.getElementById(valId);
        if (!el)
            return;
        el.addEventListener('input', function () {
            var v = parseFloat(el.value);
            if (valEl)
                valEl.textContent = v + unit;
            _update(settingKey, v);
        });
    }
    // ===== 面板显示/隐藏 =====
    /** 显示底部设置面板（sheet + mask 加 show，并刷新 UI 回显）。 */
    function _show() {
        var sheet = document.getElementById('reader-settings-sheet');
        var mask = document.getElementById('reader-settings-mask');
        if (sheet)
            sheet.classList.add('show');
        if (mask)
            mask.classList.add('show');
        if (_settings)
            _syncUI(_settings);
    }
    /** 隐藏底部设置面板（sheet + mask 去 show）。 */
    function _hide() {
        var sheet = document.getElementById('reader-settings-sheet');
        var mask = document.getElementById('reader-settings-mask');
        if (sheet)
            sheet.classList.remove('show');
        if (mask)
            mask.classList.remove('show');
    }
    // DOM 就绪后初始化
    if (document.readyState === 'loading') {
        document.addEventListener('DOMContentLoaded', _init);
    }
    else {
        _init();
    }
    // 暴露到全局
    window.MtxtReaderSettings = {
        /** 面板开/关切换。 */
        toggle: function () {
            var sheet = document.getElementById('reader-settings-sheet');
            if (sheet && sheet.classList.contains('show')) {
                _hide();
            }
            else {
                _show();
            }
        },
        show: _show,
        hide: _hide,
        /** 取当前设置对象（初始化前为 null）。 */
        getSettings: function () { return _settings; },
    };
})();
