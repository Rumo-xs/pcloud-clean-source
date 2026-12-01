/**
 * filter.js - 画面滤镜模块加载器 (Lumetri 风格)
 * 按顺序加载子模块：runtime → apply → subtitle → ui → presets → advanced → superres
 * 原单文件已拆分为 web/js/filter/ 目录下的独立模块
 *
 * ⚠★ color/* 必须排在 runtime 之前（顺序敏感，v2 定案，违反即静默失效）：
 *   runtime.js 在「模块顶层」就有一段自执行补丁，会在首次编译片段着色器前
 *   读取 window.ACESPipeline.fragmentPrologue()。若 color/* 排在 runtime 之后，
 *   那一刻 ACESPipeline 还是 undefined ⇒ prologue 拿不到 ⇒ 编译出的 shader 里
 *   没有 acesApply 定义，而 grade() 又调用了它 ⇒ 编译失败 ⇒ **滤镜整体失效**
 *   （表现为「开滤镜就黑屏/无反应」，且控制台只在编译日志里留一行报错）。
 *   color/* 之间也严格有序：aces_tables → params → aces → pipeline → ui
 *   （pipeline 依赖 aces 的 ORDER/枚举，ui 依赖 aces 的枚举表生成下拉项）。
 */
(function() {
    'use strict';

    var MODULES = [
        // ---- ACES 色彩管理（必须先于 runtime）----
        'color/aces_tables', 'color/params', 'color/aces', 'color/pipeline', 'color/ui',
        // ---- 运行时与 UI（消费上面的 ACES 模块）----
        'runtime', 'apply', 'subtitle', 'ui', 'presets', 'advanced', 'superres', 'flowinterp', 'interp'
    ];

    // 子模块版本串 = 本脚本自己的 ?v=（由模板 {{ asset('js/filter.js') }} 注入的 bundle 内容哈希）。
    // 该值已涵盖 loader + 全部子模块的内容，故任一子模块变化都会让子模块 URL 一起变，
    // 不再需要手写 VERSION（旧写法是新旧不一致的隐患来源）。
    var VERSION = (function () {
        var fb = '20260917b';
        try {
            var el = document.currentScript;
            if (!el && document.scripts) {
                for (var i = document.scripts.length - 1; i >= 0; i--) {
                    if (/\/js\/filter\.js/.test(document.scripts[i].src || '')) { el = document.scripts[i]; break; }
                }
            }
            var v = el && new URL(el.src, location.href).searchParams.get('v');
            return v || fb;
        } catch (e) { return fb; }
    })();

    // 已加载则跳过（避免重复加载）
    if (window.FilterModule) return;

    // 页面解析中：用 document.write 同步加载，保证子模块在后续脚本之前执行
    if (document.readyState === 'loading') {
        for (var i = 0; i < MODULES.length; i++) {
            document.write('<script src="/js/filter/' + MODULES[i] + '.js?v=' + VERSION + '"><\/script>');
        }
        installFilterUIShims();
        return;
    }

    // 页面已解析（动态加载场景）：顺序异步注入，保证依赖顺序
    var idx = 0;
    function loadNext() {
        if (idx >= MODULES.length) { installFilterUIShims(); return; }
        var name = MODULES[idx];
        var s = document.createElement('script');
        s.src = '/js/filter/' + name + '.js?v=' + VERSION;
        s.onload = function() {
            idx++;
            loadNext();
        };
        s.onerror = function() {
            // ⚠ 必须推进：否则该模块失败会导致后续模块与 shim 永不执行
            console.warn('[filter] 子模块加载失败，跳过继续:', name);
            idx++;
            loadNext();
        };
        document.head.appendChild(s);
    }
    loadNext();
})();

// ===== 滤镜滑块防误触 =====
// 在可滚动的滤镜面板内，当触摸手势主要为纵向滑动（滚动）时，临时禁用滑块指针事件，
// 避免手指向下滑动浏览参数时误拖动 range 滑块。横向拖动仍可调滑块。
(function () {
    'use strict';
    function initFilterAntiMistouch() {
        var containers = document.querySelectorAll(
            '.filter-tab-content, .mp-filter-pane, #filter-panel, .filter-modal-overlay'
        );
        containers.forEach(function (c) {
            if (c._antiMistouchBound) return;
            c._antiMistouchBound = true;
            var startX = null, startY = null, scrolling = false;

            function reset() {
                if (scrolling) {
                    scrolling = false;
                    c.classList.remove('filter-scrolling');
                }
                startX = null; startY = null;
            }

            c.addEventListener('touchstart', function (e) {
                if (e.touches.length !== 1) { reset(); return; }
                startX = e.touches[0].clientX;
                startY = e.touches[0].clientY;
                scrolling = false;
            }, { passive: true });

            c.addEventListener('touchmove', function (e) {
                if (startY === null || e.touches.length !== 1) return;
                var dy = e.touches[0].clientY - startY;
                var dx = e.touches[0].clientX - startX;
                if (!scrolling && Math.abs(dy) > 8 && Math.abs(dy) > Math.abs(dx)) {
                    scrolling = true;
                    c.classList.add('filter-scrolling');
                }
            }, { passive: true });

            c.addEventListener('touchend', reset, { passive: true });
            c.addEventListener('touchcancel', reset, { passive: true });
        });
    }

    if (document.readyState === 'loading') {
        document.addEventListener('DOMContentLoaded', initFilterAntiMistouch);
    } else {
        initFilterAntiMistouch();
    }
})();

// ===== P3 阶段1：UI 动作注册表 + 动态转发 shim =====
// 用带 setter 的访问器替换 window.<name>：get 返回"动态查表"的转发函数，set 写进注册表。
// 这样 ui → presets → player_*/xg.js 的三层同名覆盖变成"注册表方法替换"，
// 加载顺序不再决定最终实现（此前正是靠顺序，顺序一乱就断）。
function installFilterUIShims() {
    if (window.__filterUIShimInstalled) return;
    window.__filterUIShimInstalled = true;
    var NAMES = ['switchFilterTab', 'updateFilterSlider', 'updateFilterToggle', 'updateFilterSelect', 'toggleFilterEnabled', 'toggleFilterMenu', 'closeFilterMenu', 'saveCurrentAsPreset', 'openFilterMorePresets', 'closeFilterMorePresets', 'resetFilters'];
    var R = window.FilterUI = window.FilterUI || {};
    NAMES.forEach(function (n) {
        var impl = window[n];
        if (typeof impl === 'function') R[n] = impl;
        try {
            Object.defineProperty(window, n, {
                configurable: true,
                get: function () {
                    return function () {
                        var f = R[n];
                        if (typeof f !== 'function') { console.warn('[filter] UI 动作未注册:', n); return; }
                        return f.apply(this, arguments);
                    };
                },
                set: function (f) { R[n] = f; }
            });
        } catch (e) { /* 不可配置：保持原样 */ }
    });
}

// ===== P3 阶段3：FilterSystem 门面（组件对外契约）=====
// 关键：【增强】而非替换 window.FilterModule —— 现有 10 个成员
//   (getFilterSettings/getAllPresets/saveFilterSettings/applyFilter/applyPreset/
//    disableFilter/initFilterModule/updateFilterUI/renderPresetsList/FilterAdvanced)
//   全部由 presets.js 提供，必须原样保留，否则 player 模块与 floating_player 会断。
// 本段只做两件事：① 补短名契约别名；② 暴露 actions 注册表给 xgplayer 版替换实现。
(function () {
    var FM = window.FilterModule;
    if (!FM) { console.warn('[filter] FilterModule 未就绪，门面安装跳过'); return; }
    var R = window.FilterUI || (window.FilterUI = {});
    // 短名 → 既有实现名（只在缺失时补，不覆盖已有成员）
    var ALIAS = {
        reset: 'resetFilters',
        toggleEnabled: 'toggleFilterEnabled',
        toggleMenu: 'toggleFilterMenu',
        switchTab: 'switchFilterTab',
        updateSlider: 'updateFilterSlider',
        updateToggle: 'updateFilterToggle',
        updateSelect: 'updateFilterSelect',
        closeMenu: 'closeFilterMenu',
        saveAsPreset: 'saveCurrentAsPreset',
        openMorePresets: 'openFilterMorePresets',
        closeMorePresets: 'closeFilterMorePresets'
    };
    Object.keys(ALIAS).forEach(function (short) {
        if (typeof FM[short] === 'function') return;          // 已有则不覆盖
        var full = ALIAS[short];
        FM[short] = function () {
            var f = (typeof window[full] === 'function') ? window[full] : R[full];
            if (typeof f !== 'function') { console.warn('[filter] 未实现:', full); return; }
            return f.apply(this, arguments);
        };
    });
    FM.actions = R;      // 替换实现请改这里，不要再覆盖全局同名函数
    window.FilterSystem = FM;   // 同一对象两个名字：FilterSystem 是新契约入口
})();
