/**
 * filter/ui.js - UI 交互
 * 职责：标签切换/滑块更新/菜单开关/滚动锁定
 * 加载顺序：第 3 个加载（runtime → apply → ui）
 */
'use strict';

// ===== 标签页切换 =====

function switchFilterTab(tabName) {
    document.querySelectorAll('.filter-tab').forEach(tab => {
        tab.classList.toggle('active', tab.dataset.tab === tabName);
    });
    document.querySelectorAll('.filter-tab-pane').forEach(pane => {
        pane.classList.toggle('active', pane.id === 'tab-' + tabName);
    });
}

// ===== 滤镜滑块更新 =====

/* ===== 滤镜设置的内存缓存 + 应用节流 =====
 * 病灶：拖动滑块时 input 每秒数十次，原实现每次都
 *   ① getFilterSettings() 从 localStorage 读 + JSON.parse
 *   ② saveFilterSettings() 同步写 localStorage（Electron 里是同步磁盘 IO）
 *   ③ applyFilter() 立即重算
 *   ④ renderPresetsList() 全量重建预设 DOM
 * 四件事叠加 ⇒ 主线程被占满，web 端卡死、窗口应用崩溃。
 * 现在：设置只在内存里改；应用走 rAF（每帧最多一次）；预设列表只在松手/失焦时重建。
 */
let _filterSettingsFast = null;
let _applyRafId = 0;

function getFilterSettingsFast() {
    if (!_filterSettingsFast) _filterSettingsFast = getFilterSettings();
    return _filterSettingsFast;
}

function scheduleApplyFilter(settings) {
    if (_applyRafId) return;
    _applyRafId = requestAnimationFrame(function () {
        _applyRafId = 0;
        try { applyFilter(settings); } catch (e) { console.error('[filter] apply 失败', e); }
    });
}

function updateFilterSlider(key, value) {
    const settings = getFilterSettingsFast();
    settings[key] = parseFloat(value);
    if (!settings.enabled) {
        settings.enabled = true;
        const enabledCheckbox = document.getElementById('filter-enabled');
        if (enabledCheckbox) enabledCheckbox.checked = true;
    }
    saveFilterSettings(settings);        // 内部已防抖，不会每次落盘
    scheduleApplyFilter(settings);       // 每帧最多应用一次
    updateFilterValueDisplay(key, value);
    currentPresetId = null;
    // 拖动中**不**重建预设列表（松手时由 commitFilterChange 触发）
}

/** 松手 / 失焦 / 关闭面板时提交：立即落盘 + 重建预设列表（标出"已偏离预设"状态）。 */
function commitFilterChange() {
    const settings = getFilterSettingsFast();
    saveFilterSettings(settings, true);
    renderPresetsList();
}

// ===== 全局兜底绑定：range/checkbox/select → 设置 =====
// 背景：player_pc_xg / player_source 等模板的滤镜滑块**大量漏写 oninput**
//       （实测 player_pc_xg.html 26 个 range 只有 f-cstStrength 带 oninput）
//       ⇒ 用户拖动曝光度/对比度/色彩/创意/颜色平衡/HSL/LUT 全部无反应。
// 修法：不去逐个补 HTML 属性（10 个模板 × 30 个控件，必漏且难维护），
//       而是在唯一的共享模块 ui.js 里做**事件委托**：
//       - 元素已带 oninput 时不动它（避免重复触发）
//       - 未带的按 id 前缀 f-<key> 反查 FILTER_PARAMS 决定走
//         updateFilterSlider / updateFilterToggle / updateFilterSelect
// 幂等：_filterDelegateBound 保证只装一次；依赖各面板都在 DOM 内（xg 面板是常驻节点）。
(function initFilterControlDelegation() {
    'use strict';
    if (window.__filterCtrlDelegateBound) return;
    window.__filterCtrlDelegateBound = true;

    // 面板容器白名单：只在滤镜面板内委托，避免误伤播放器其它 range（音量/字幕/音效）
    var PANEL_SELECTOR = '#filter-panel, #filter-modal, #filter-menu-modal, ' +
                         '#sw-filter-popover, .filter-panel-overlay, .mp-popover, .sw-popover';

    function findParam(key) {
        if (typeof FILTER_PARAMS === 'undefined') return null;
        for (var i = 0; i < FILTER_PARAMS.length; i++) {
            if (FILTER_PARAMS[i].key === key) return FILTER_PARAMS[i];
        }
        return null;
    }

    // 从 id="f-xxx" 取出 key，并判定该走哪个更新函数
    function dispatch(el) {
        var id = el.id || '';
        if (id.indexOf('f-') !== 0) return false;
        var key = id.slice(2);
        var p = findParam(key);
        if (!p) return false;

        var type = p.type || 'slider';
        if (type === 'toggle') {
            updateFilterToggle(key, el.checked);
        } else if (type === 'select') {
            updateFilterSelect(key, el.value);
        } else {
            updateFilterSlider(key, el.value);
        }
        return true;
    }

    function inPanel(el) {
        return !!(el.closest && el.closest(PANEL_SELECTOR));
    }

    // 只兜底「没有内联 oninput/onchange」的元素
    function hasInlineHandler(el) {
        return !!(el.getAttribute('oninput') || el.getAttribute('onchange'));
    }

    function onInput(e) {
        var el = e.target;
        if (!el || !el.id || !inPanel(el)) return;
        // change = 松手/失焦：提交一次（立即落盘 + 重建预设），即便带了内联 oninput 也要提交
        if (e.type === 'change') {
            if (!hasInlineHandler(el)) dispatch(el);
            if (typeof commitFilterChange === 'function') commitFilterChange();
            return;
        }
        if (hasInlineHandler(el)) return;
        dispatch(el);
    }

    document.addEventListener('input', onInput, true);
    document.addEventListener('change', onInput, true);

    // 多绑一个 keydown：滑块聚焦后用方向键微调也应即时生效（部分浏览器 input 事件正常，此处兜底）
    document.addEventListener('keydown', function (e) {
        var el = e.target;
        if (!el || !el.id || !inPanel(el) || hasInlineHandler(el)) return;
        if (e.key !== 'ArrowLeft' && e.key !== 'ArrowRight' &&
            e.key !== 'ArrowUp' && e.key !== 'ArrowDown' &&
            e.key !== 'PageUp' && e.key !== 'PageDown' &&
            e.key !== 'Home' && e.key !== 'End') return;
        // push 到事件循环末，等浏览器把 value 更新完再读
        setTimeout(function () { dispatch(el); }, 0);
    }, true);
})();

// ===== 滤镜面板 tab 条：鼠标滚轮横向滚动 =====
// 背景（2026-09-29 用户反馈）：xg 体系 tab 条滚动条是刻意隐藏的
// （scrollbar-width:none + ::-webkit-scrollbar{display:none}，用两端渐隐替代滚动条提示），
// 但鼠标滚轮的 deltaY 不会自动转成横向滚动 ⇒ PC 鼠标用户悬停在 tab 条上
// 无法到达右侧 tab（LUT/超分/ACES）。触控板双指横滑（deltaX）有原生支持，
// 移动端有 touch-action:pan-x，唯独鼠标滚轮缺失。
// 修法：事件委托（与上方控件委托同思路，一处覆盖 9 模板 + color/ui.js 注入的 ACES tab）——
// 滚轮落在 4 体系 tab 容器（.filter-tabs/.xg-filter-tabs/.mp-filter-tabs/.sw-filter-tabs）内
// 且该容器确实需要横滚时，把 deltaY 折算进 scrollLeft；横向 deltaX 意图仍交给原生。
// 渐隐/状态类挂在 scroll 事件上（如 xg.js updateFilterTabsFade），程序化滚动自动联动。
(function initFilterTabsWheelScroll() {
    'use strict';
    if (window.__filterTabsWheelBound) return;
    window.__filterTabsWheelBound = true;

    var TAB_STRIP_SELECTOR = '.filter-tabs, .xg-filter-tabs, .mp-filter-tabs, .sw-filter-tabs';

    document.addEventListener('wheel', function (e) {
        var el = e.target;
        if (!el || !el.closest) return;
        var strip = el.closest(TAB_STRIP_SELECTOR);
        if (!strip) return;
        var maxScroll = strip.scrollWidth - strip.clientWidth;
        if (maxScroll <= 1) return;               // 不需要横滚：不介入（含 PC 宽屏标准面板）
        if (Math.abs(e.deltaY) <= Math.abs(e.deltaX)) return;  // 横向意图：原生处理

        // deltaMode: 0=像素 1=行 2=页
        var delta = e.deltaY;
        if (e.deltaMode === 1) delta *= 40;
        else if (e.deltaMode === 2) delta *= strip.clientHeight || 300;

        var before = strip.scrollLeft;
        strip.scrollLeft = Math.max(0, Math.min(maxScroll, before + delta));
        if (strip.scrollLeft !== before) {
            // 确实滚动了：阻断面板内容区跟着滚（到头后不拦，放行给外层滚动）
            e.preventDefault();
        }
    }, { passive: false });
})();

function updateFilterToggle(key, value) {
    const settings = getFilterSettings();
    settings[key] = value;
    saveFilterSettings(settings);
    applyFilter(settings);
    // LUT/ACES 开关会影响 CST 组合提示
    updateCstHint();
}

// 下拉选择更新（如素材类型 CST）
function updateFilterSelect(key, value) {
    const settings = getFilterSettings();
    settings[key] = value;
    if (!settings.enabled) {
        settings.enabled = true;
        const enabledCheckbox = document.getElementById('filter-enabled');
        if (enabledCheckbox) enabledCheckbox.checked = true;
    }
    saveFilterSettings(settings);
    applyFilter(settings);
    currentPresetId = null;
    renderPresetsList();
    // 素材类型切换直接影响 CST 组合提示
    updateCstHint();
}

// ===== 素材类型：ffprobe 自动识别 =====
// 「基础校正 → 素材类型」不再由用户手选，改为后端 ffprobe 探测色彩元数据后自动填充。
// 只在切换视频时探测一次（按路径缓存）；用户点「重探」可强制刷新。
let _colorSpaceCache = {};      // { videoPath: result }
let _colorSpaceInflight = null; // 并发去重

function _setColorBadge(res) {
    const badge = document.getElementById('f-colorSpace-badge');
    const refresh = document.getElementById('f-colorSpace-refresh');
    if (badge) {
        const label = (res && res.label) || 'Rec.709 普通';
        badge.textContent = label;
        const conf = (res && res.confidence) || 'low';
        badge.className = 'xg-color-badge conf-' + conf;
        badge.dataset.space = (res && res.inputColorSpace) || 'rec709';
        // tooltip 给出判定依据 + 原始探测值，便于排查"为什么识别成这个"
        const raw = (res && res.raw) || {};
        const tip = [
            (res && res.reason) || '',
            '',
            '传输特性: ' + (raw.transfer || '-'),
            '色彩原色: ' + (raw.primaries || '-'),
            '矩阵系数: ' + (raw.matrix || '-'),
            '像素格式: ' + (raw.pix_fmt || '-') + ' (' + (raw.bit_depth || 8) + 'bit)',
            '编码: ' + (raw.codec || '-'),
        ].join('\n');
        badge.title = tip;
    }
    if (refresh) refresh.disabled = false;
}

/**
 * 探测当前视频的色彩类型并写入滤镜设置。
 * @param {boolean} force 忽略缓存强制重探
 */
function detectVideoColorSpace(force) {
    const badge = document.getElementById('f-colorSpace-badge');
    const refresh = document.getElementById('f-colorSpace-refresh');
    // 兼容各模板：PC/手机/刷视频页的视频路径变量名
    const videoPath = (typeof currentVideoPath !== 'undefined' && currentVideoPath)
        || window.currentVideoPath || '';

    if (!videoPath) {
        if (badge) { badge.textContent = '未知'; badge.className = 'xg-color-badge conf-low'; }
        return;
    }
    if (!force && _colorSpaceCache[videoPath]) {
        _applyColorSpace(_colorSpaceCache[videoPath]);
        return;
    }
    // 同一路径已有请求在飞：不重复发
    if (_colorSpaceInflight === videoPath) return;
    _colorSpaceInflight = videoPath;

    if (badge) { badge.textContent = '识别中…'; badge.className = 'xg-color-badge'; }
    if (refresh) refresh.disabled = true;

    fetch('/api/video/filter/color-info', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ video_path: videoPath })
    })
        .then(function (r) { return r.json(); })
        .then(function (data) {
            _colorSpaceInflight = null;
            if (!data || !data.success) {
                console.warn('[filter] 色彩类型探测失败:', data && data.error);
                _setColorBadge({ label: '探测失败', confidence: 'low', inputColorSpace: 'rec709',
                                 reason: (data && data.error) || '未知错误', raw: {} });
                return;
            }
            _colorSpaceCache[videoPath] = data;
            _applyColorSpace(data);
        })
        .catch(function (e) {
            _colorSpaceInflight = null;
            console.warn('[filter] 色彩类型探测异常:', e);
            _setColorBadge({ label: '探测失败', confidence: 'low', inputColorSpace: 'rec709',
                             reason: String(e), raw: {} });
        });
}

// 把探测结果落到设置（仅当与当前值不同才写，避免无谓的 applyFilter）
function _applyColorSpace(res) {
    _setColorBadge(res);
    const space = (res && res.inputColorSpace) || 'rec709';
    const settings = getFilterSettings();
    if (settings.inputColorSpace !== space) {
        settings.inputColorSpace = space;
        saveFilterSettings(settings);
        // 只在滤镜已启用时才重绘，避免探测动作意外"打开"滤镜
        if (settings.enabled) applyFilter(settings);
        // 自动识别结果变化也会影响 CST 组合提示（如识别成 LOG 而用户开着 LUT）
        updateCstHint();
    }
}

// 供各播放页在视频加载完成后调用
window.detectVideoColorSpace = detectVideoColorSpace;

function updateFilterValueDisplay(key, value) {
    const valEl = document.getElementById('f-' + key + '-val');
    if (!valEl) return;

    const param = FILTER_PARAMS.find(p => p.key === key);
    if (!param) return;

    const v = parseFloat(value);
    const unit = param.unit || '';
    // decimals：step<1 的字段（如 ACES 曝光 0.1 EV / gamma 0.05）按定义的小数位显示，
    // 否则 toFixed(0) 会把 2.4 gamma 吃成 2、-0.5 EV 吃成 0
    const dec = param.decimals || 0;

    if (param.signed) {
        valEl.textContent = (v > 0 ? '+' : '') + v.toFixed(dec) + unit;
    } else {
        valEl.textContent = v.toFixed(dec) + unit;
    }
}

function updateFilterUI(settings) {
    FILTER_PARAMS.forEach(p => {
        if (p.type === 'toggle') {
            const el = document.getElementById('f-' + p.key);
            if (el) el.checked = settings[p.key];
        } else if (p.type === 'select') {
            // inputColorSpace 已改为 ffprobe 自动识别的隐藏字段，无对应可见控件时跳过
            const sel = document.getElementById('f-' + p.key);
            if (sel && sel.tagName === 'SELECT' && sel.value !== String(settings[p.key])) {
                sel.value = settings[p.key];
            }
        } else {
            const slider = document.getElementById('f-' + p.key);
            if (slider) {
                slider.value = settings[p.key];
                updateFilterValueDisplay(p.key, settings[p.key]);
            }
        }
    });

    const enabledCheckbox = document.getElementById('filter-enabled');
    if (enabledCheckbox) enabledCheckbox.checked = settings.enabled;

    // 素材类型徽章：设置里有值时同步展示（探测结果可能早已写入 localStorage）
    const badge = document.getElementById('f-colorSpace-badge');
    if (badge && settings.inputColorSpace) {
        const labels = { rec709: 'Rec.709 普通', log: 'LOG 灰片', hlg: 'HLG (HDR)', hdr: 'HDR / PQ' };
        if (!badge.dataset.space || badge.dataset.space !== settings.inputColorSpace) {
            badge.dataset.space = settings.inputColorSpace;
            badge.textContent = labels[settings.inputColorSpace] || settings.inputColorSpace;
        }
    }

    // CST 组合提示随设置联动刷新（面板未渲染时内部自静默）
    updateCstHint();
}

// ===== CST 组合提示（P2，2026-09-29）：非 Rec.709 素材的两种常见误用提醒 =====
//   ① 素材为 LOG/HLG/PQ 时叠加风格 LUT —— LUT 通常按 Rec.709 输入设计，输入域不匹配
//      会过冲/偏色（LUT 是查表映射，喂进 LOG 灰片等于把灰片值域直接当 709 查）。
//   ② 「素材类型」(inputCST) 与 ACES「素材来源」(idtToAP0) 同时指定非 Rec.709 ——
//      两条输入变换串联=重复解码（inputCST 先把素材规范成 709，ACES IDT 又把 709
//      当 LOG/HLG 再解一次），画面会过暗/过亮。背景：inputCST v2 修复时确认的双链路风险。
//   展示位置：素材类型行下方（.filter-row / .xg-filter-row 都兼容）。
//   ⚠ 提示内容全部是静态字符串，不走用户输入，innerHTML 安全。
let _cstHintEl = null;

function _cstSpaceLabel(space) {
    return { log: 'LOG 灰片', hlg: 'HLG', hdr: 'HDR / PQ' }[space] || '';
}

function _ensureCstHintEl() {
    if (_cstHintEl && document.body.contains(_cstHintEl)) return _cstHintEl;
    const ctl = document.getElementById('f-inputColorSpace');
    if (!ctl) return null;   // 面板未渲染（或模板无此控件）→ 静默
    // 行类名全景（2026-09-29 实测 9 模板）：.filter-row(player_pc/player/mobile/swipe)、
    //   .xg-filter-row(pc_xg/source)、.mp-filter-row(mobile_xg/source_m)、.sw-filter-row(swipe_xg)。
    //   fallback parentElement 当前也正确，但显式列出更稳（防未来行内再套一层 div）。
    const row = ctl.closest('.filter-row, .xg-filter-row, .mp-filter-row, .sw-filter-row') || ctl.parentElement;
    if (!row || !row.parentElement) return null;
    const el = document.createElement('div');
    el.id = 'f-cst-hint';
    el.style.cssText = 'display:none;margin:4px 0 0;padding:6px 8px;font-size:12px;line-height:1.5;'
        + 'border-radius:6px;background:rgba(255,170,0,.12);color:#ffb84d;'
        + 'border:1px solid rgba(255,170,0,.35);white-space:normal;';
    row.parentElement.insertBefore(el, row.nextSibling);
    _cstHintEl = el;
    return el;
}

function updateCstHint() {
    const el = _ensureCstHintEl();
    if (!el) return;
    const settings = getFilterSettings();
    const space = settings.inputColorSpace || 'rec709';
    const msgs = [];
    if (space !== 'rec709') {
        if (settings.lutEnabled) {
            msgs.push('素材为' + _cstSpaceLabel(space) + '，而风格 LUT 通常按 Rec.709 输入设计——'
                + '建议先看还原后画面是否正常，再开 LUT（过冲/偏色时调低 LUT 强度）。');
        }
        if (settings.acesEnabled && settings.acesInput && settings.acesInput !== 'rec709') {
            msgs.push('「素材类型」与 ACES「素材来源」都指定了非 Rec.709 输入，会重复解码（画面过暗/过亮）。'
                + '建议二选一：若用上方转换，请把 ACES 素材来源设为「Rec.709 / sRGB 显示」。');
        }
    }
    if (msgs.length) {
        el.innerHTML = msgs.map(m => '⚠ ' + m).join('<br>');
        el.style.display = 'block';
    } else {
        el.style.display = 'none';
        el.innerHTML = '';
    }
}
window.updateCstHint = updateCstHint;   // 供模板/其他模块在面板打开后补刷

function toggleFilterEnabled() {
    const enabled = document.getElementById('filter-enabled').checked;
    const settings = getFilterSettings();
    settings.enabled = enabled;
    saveFilterSettings(settings);
    applyFilter(settings);
    // 取消勾选时清除当前预设高亮，让用户明确看到滤镜已关闭
    if (!enabled) {
        currentPresetId = null;
    }
    renderPresetsList();
}

function resetFilterSettings() {
    saveFilterSettings({ ...DEFAULT_FILTER_SETTINGS });
    const settings = getFilterSettings();
    applyFilter(settings);
    updateFilterUI(settings);
    currentPresetId = 'builtin_original';
    renderPresetsList();
}

// 清除当前预设高亮 (供智能滤镜调用)
function clearActivePreset() {
    currentPresetId = null;
    renderPresetsList();
}

// ===== 面板滚动穿透阻止 =====

function preventPanelScrollPenetration() {
    const filterBody = document.querySelector('.filter-body');
    if (!filterBody) return;

    let startY = 0;
    let startScrollTop = 0;

    filterBody.addEventListener('touchstart', function(e) {
        startY = e.touches[0].clientY;
        startScrollTop = this.scrollTop;
    }, { passive: true });

    filterBody.addEventListener('touchmove', function(e) {
        const deltaY = e.touches[0].clientY - startY;
        const scrollTop = this.scrollTop;
        const scrollHeight = this.scrollHeight;
        const clientHeight = this.clientHeight;

        if (scrollTop <= 0 && deltaY > 0) {
            e.preventDefault();
            return;
        }
        if (scrollTop + clientHeight >= scrollHeight && deltaY < 0) {
            e.preventDefault();
            return;
        }
    }, { passive: false });

    const tabContent = document.querySelector('.filter-tab-content');
    if (tabContent) {
        let tabStartY = 0;
        let tabStartScrollTop = 0;

        tabContent.addEventListener('touchstart', function(e) {
            tabStartY = e.touches[0].clientY;
            tabStartScrollTop = this.scrollTop;
        }, { passive: true });

        tabContent.addEventListener('touchmove', function(e) {
            const deltaY = e.touches[0].clientY - tabStartY;
            const scrollTop = this.scrollTop;
            const scrollHeight = this.scrollHeight;
            const clientHeight = this.clientHeight;

            if (scrollTop <= 0 && deltaY > 0) {
                e.preventDefault();
                return;
            }
            if (scrollTop + clientHeight >= scrollHeight && deltaY < 0) {
                e.preventDefault();
                return;
            }
            e.stopPropagation();
        }, { passive: false });
    }
}

// ===== 菜单开关 =====

function lockBodyScroll(lock) {
    if (lock) {
        const scrollY = window.scrollY || window.pageYOffset || 0;
        document.body.dataset._scrollY = scrollY;
        document.body.style.overflow = 'hidden';
        document.body.style.touchAction = 'none';
        document.body.style.position = 'fixed';
        document.body.style.top = `-${scrollY}px`;
        document.body.style.width = '100%';
    } else {
        const scrollY = parseInt(document.body.dataset._scrollY || '0', 10);
        document.body.style.overflow = '';
        document.body.style.touchAction = '';
        document.body.style.position = '';
        document.body.style.top = '';
        document.body.style.width = '';
        window.scrollTo(0, scrollY);
    }
}

function toggleFilterMenu() {
    if (window.SuperRes) window.SuperRes.inject();
    // ACES 面板动态装配：覆盖惰性创建的面板（静态面板已由 DOMContentLoaded 自动装配命中幂等）
    if (window.ACESUI && typeof window.ACESUI.ensurePanel === 'function') {
        try { window.ACESUI.ensurePanel(); } catch (e) { /* 装配失败不影响滤镜 */ }
    }
    const modal = document.getElementById('filter-modal');
    if (modal.classList.contains('active')) {
        closeFilterMenu();
    } else {
        const settings = getFilterSettings();
        updateFilterUI(settings);
        renderPresetsList();
        modal.classList.add('active');
        lockBodyScroll(true);
    }
}

function closeFilterMenu(e) {
    if (e && e.target !== document.getElementById('filter-modal')) return;
    document.getElementById('filter-modal').classList.remove('active');
    lockBodyScroll(false);
}

function toggleFilterMenuFromControlBar(btnEl) {
    if (window.SuperRes) window.SuperRes.inject();
    // ACES 面板动态装配（同 toggleFilterMenu）
    if (window.ACESUI && typeof window.ACESUI.ensurePanel === 'function') {
        try { window.ACESUI.ensurePanel(); } catch (e) { /* 装配失败不影响滤镜 */ }
    }
    if (typeof closeSubtitleMenu === 'function') {
        closeSubtitleMenu();
    }

    const modal = document.getElementById('filter-modal');
    if (!modal) return;

    if (modal.classList.contains('active')) {
        closeFilterMenu();
        return;
    }

    const player = window._playerInstance;
    if (player) {
        player.userActive(true);
        player.controlBar.show();
    }

    const settings = getFilterSettings();
    updateFilterUI(settings);
    renderPresetsList();
    modal.classList.add('active');
    lockBodyScroll(true);
}
