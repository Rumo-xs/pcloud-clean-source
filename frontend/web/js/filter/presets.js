/**
 * filter/presets.js - 预设管理 + 初始化
 * 职责：预设 CRUD/列表渲染/模块初始化
 * 加载顺序：第 4 个加载（最后加载：runtime → apply → ui → presets）
 */
'use strict';

// ===== 内置预设 =====
const BUILTIN_PRESETS = [
    {
        id: 'builtin_original',
        name: '原始',
        builtin: true,
        params: { ...DEFAULT_FILTER_SETTINGS }
    },
    // ===== 专业调色：输入色彩空间还原（CST）=====
    // 按素材类型一键把 LOG/HLG/HDR 还原到 Rec709 标准显示空间
    {
        id: 'builtin_cst_log',
        name: 'LOG 还原',
        builtin: true,
        desc: '灰片一键还原',
        params: {
            ...DEFAULT_FILTER_SETTINGS,
            inputColorSpace: 'log',
            cstStrength: 100
        }
    },
    {
        id: 'builtin_cst_hlg',
        name: 'HLG 还原',
        builtin: true,
        desc: 'HLG HDR → SDR',
        params: {
            ...DEFAULT_FILTER_SETTINGS,
            inputColorSpace: 'hlg',
            cstStrength: 100
        }
    },
    {
        id: 'builtin_cst_hdr',
        name: 'HDR 还原',
        builtin: true,
        desc: 'PQ HDR → SDR',
        params: {
            ...DEFAULT_FILTER_SETTINGS,
            inputColorSpace: 'hdr',
            cstStrength: 100
        }
    },
    {
        id: 'builtin_rec709',
        name: 'Rec.709 直通',
        builtin: true,
        desc: '标准素材不转换',
        params: {
            ...DEFAULT_FILTER_SETTINGS,
            inputColorSpace: 'rec709',
            cstStrength: 100
        }
    },
    {
        id: 'builtin_cinema',
        name: '电影感',
        builtin: true,
        params: {
            ...DEFAULT_FILTER_SETTINGS,
            contrast: 20,
            saturation: -25,
            temperature: 10,
            highlights: -10,
            shadows: 8,
            vignette: 25,
            fadedFilm: 10,
            splitToneHighlightHue: 30,
            splitToneHighlightSat: 15,
            splitToneShadowHue: 200,
            splitToneShadowSat: 10
        }
    },
    {
        id: 'builtin_japanese',
        name: '日系清新',
        builtin: true,
        params: {
            ...DEFAULT_FILTER_SETTINGS,
            contrast: -10,
            exposure: 8,
            temperature: -8,
            saturation: -15,
            vibrance: -10,
            highlights: 10,
            blacks: 5,
            fadedFilm: 15
        }
    },
    {
        id: 'builtin_warm',
        name: '暖色调',
        builtin: true,
        params: {
            ...DEFAULT_FILTER_SETTINGS,
            temperature: 25,
            tint: 8,
            exposure: 5,
            saturation: 10,
            vibrance: 10,
            midtoneR: 8,
            midtoneG: 3
        }
    },
    {
        id: 'builtin_cool',
        name: '冷色调',
        builtin: true,
        params: {
            ...DEFAULT_FILTER_SETTINGS,
            temperature: -20,
            tint: -5,
            saturation: -5,
            vibrance: -5,
            midtoneB: 10,
            shadowB: 5
        }
    },
    {
        id: 'builtin_bw',
        name: '黑白电影',
        builtin: true,
        params: {
            ...DEFAULT_FILTER_SETTINGS,
            saturation: -100,
            contrast: 25,
            exposure: 3,
            grain: 30,
            vignette: 35,
            fadedFilm: 20,
            highlights: -8,
            shadows: 5
        }
    },
    {
        id: 'builtin_hdr',
        name: 'HDR效果',
        builtin: true,
        params: {
            ...DEFAULT_FILTER_SETTINGS,
            exposure: 10,
            contrast: -15,
            highlights: -20,
            shadows: 15,
            whites: -10,
            blacks: 10,
            vibrance: 15,
            clarity: 10
        }
    },
    {
        id: 'builtin_vintage',
        name: '复古胶片',
        builtin: true,
        params: {
            ...DEFAULT_FILTER_SETTINGS,
            saturation: -30,
            temperature: 15,
            contrast: -8,
            fadedFilm: 40,
            grain: 25,
            vignette: 20,
            splitToneHighlightHue: 45,
            splitToneHighlightSat: 10,
            splitToneShadowHue: 20,
            splitToneShadowSat: 5
        }
    },
    {
        id: 'builtin_portrait',
        name: '人物美颜',
        builtin: true,
        params: {
            ...DEFAULT_FILTER_SETTINGS,
            // 基础：整体提亮、略降对比柔化瑕疵、压高光防过曝、提阴影更奶油
            exposure: 6,
            contrast: -6,
            highlights: -12,
            shadows: 10,
            whites: -4,
            blacks: 6,
            // 色彩：微冷偏冷白皮、一点品红让肤色粉嫩、全局略降饱和让皮肤不抢戏、自然饱和保衣服背景
            temperature: -6,
            tint: 4,
            saturation: -8,
            vibrance: 14,
            // 创意：负清晰度=柔光磨皮感、轻锐化保眼睛睫毛、轻微暗角聚焦人物
            clarity: -8,
            sharpen: 10,
            vignette: 16,
            grain: 0,
            // 颜色平衡：中间调偏冷（冷白皮核心），高光微暖让皮肤高光自然
            midtoneR: 3,
            midtoneB: 6,
            highlightR: 4,
            preserveLuminance: true,
            // HSL 二级（人像灵魂）：锁定肤色色相去红血丝/色斑 + 提亮美白 + 微冷旋转
            hslEnabled: true,
            hslHue: 25,
            hslHueRange: 40,
            hslSat: -16,
            hslLight: 12,
            hslHueRotate: -6
        }
    },
    {
        id: 'tg_clear',
        name: '通透自然',
        builtin: true,
        desc: '通用：双端保住细节、中调上提、肤色微暖，任何素材都不会翻车',
        // 通透光影：LUT 一级定调 + 四算子质感（通透光影）
        params: {
            ...DEFAULT_FILTER_SETTINGS,
            lut: "tg_clear",
            lutStrength: 100,
            exposure: 2,
            contrast: 3,
            highlights: -8,
            shadows: 6,
            whites: -4,
            blacks: -4,
            saturation: 0,
            vibrance: 12,
            clarity: -3,
            localContrast: 30,
            dehaze: 22,
            bloom: 8,
            skinSmooth: 20,
            sharpen: 10,
            usmRadius: 5,
            usmThreshold: 8,
            vignette: 8,
            grain: 0
        }
    },
    {
        id: 'tg_cream',
        name: '奶油柔光',
        builtin: true,
        desc: '室内/人像特写：中高调抬亮、柔光扩散、皮肤白皙自带光感',
        // 通透光影：LUT 一级定调 + 四算子质感（通透光影）
        params: {
            ...DEFAULT_FILTER_SETTINGS,
            lut: "tg_cream",
            lutStrength: 100,
            exposure: 3,
            contrast: -2,
            highlights: -6,
            shadows: 8,
            whites: -2,
            blacks: 3,
            saturation: -2,
            vibrance: 16,
            clarity: -6,
            localContrast: 8,
            dehaze: 6,
            bloom: 14,
            skinSmooth: 35,
            sharpen: 6,
            usmRadius: 4,
            usmThreshold: 10,
            vignette: 10,
            grain: 5
        }
    },
    {
        id: 'tg_jp',
        name: '日系清透',
        builtin: true,
        desc: '户外日光：冷青暗部 + 干净高光，通透感最强',
        // 通透光影：LUT 一级定调 + 四算子质感（通透光影）
        params: {
            ...DEFAULT_FILTER_SETTINGS,
            lut: "tg_jp",
            lutStrength: 100,
            exposure: 4,
            contrast: 2,
            highlights: -6,
            shadows: 8,
            whites: 2,
            blacks: 4,
            saturation: 0,
            vibrance: 14,
            clarity: -2,
            localContrast: 16,
            dehaze: 18,
            bloom: 10,
            skinSmooth: 28,
            sharpen: 12,
            usmRadius: 5,
            usmThreshold: 8,
            vignette: 6,
            grain: 0
        }
    },
    {
        id: 'tg_night',
        name: '暗部透亮',
        builtin: true,
        desc: '暗光/室内：强去纱 + 暗部抬亮但保留黑密度，闷片救回',
        // 通透光影：LUT 一级定调 + 四算子质感（通透光影）
        params: {
            ...DEFAULT_FILTER_SETTINGS,
            lut: "tg_night",
            lutStrength: 100,
            exposure: 5,
            contrast: 6,
            highlights: -10,
            shadows: 10,
            whites: -6,
            blacks: -6,
            saturation: 2,
            vibrance: 16,
            clarity: 2,
            localContrast: 24,
            dehaze: 24,
            bloom: 12,
            skinSmooth: 18,
            sharpen: 8,
            usmRadius: 4,
            usmThreshold: 12,
            vignette: 6,
            grain: 8
        }
    }

];

// ===== 预设系统 =====

function getCustomPresets() {
    try {
        const saved = localStorage.getItem(CUSTOM_PRESETS_KEY);
        if (saved) return JSON.parse(saved);
    } catch(e) { console.warn('[filter] disableFilter清理WebGL', e.message || e); }
    return [];
}

function saveCustomPresets(presets) {
    try {
        localStorage.setItem(CUSTOM_PRESETS_KEY, JSON.stringify(presets));
    } catch (e) {}
    // 异步保存到服务端
    fetch('/api/user/filter/presets', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(presets)
    }).catch(function() {});
}

async function fetchServerPresets() {
    try {
        const res = await fetch('/api/video/filter/presets');
        if (res.ok) {
            const data = await res.json();
            serverPresetsCache = (data.presets || []).map(p => ({
                ...p,
                params: p.settings || p.params || {},
                builtin: false,
                custom: true
            }));
            serverPresetsLoaded = true;
            saveCustomPresets(serverPresetsCache);
            return serverPresetsCache;
        }
    } catch(e) { console.warn('[filter] 服务端预设加载失败', e.message || e); }
    serverPresetsCache = getCustomPresets();
    serverPresetsLoaded = true;
    return serverPresetsCache;
}

async function savePresetToServer(name, settings) {
    try {
        const res = await fetch('/api/video/filter/presets', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ name: name, settings: settings })
        });
        if (res.ok) {
            const data = await res.json();
            await fetchServerPresets();
            return data.preset;
        }
    } catch (e) {}
    return null;
}

async function updatePresetOnServer(id, updates) {
    try {
        const res = await fetch(`/api/video/filter/presets/${id}`, {
            method: 'PUT',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(updates)
        });
        if (res.ok) {
            await fetchServerPresets();
            return true;
        }
    } catch(e) { console.warn('[filter] 服务端预设更新失败', e.message || e); }
    return false;
}

async function deletePresetFromServer(id) {
    try {
        const res = await fetch(`/api/video/filter/presets/${id}`, {
            method: 'DELETE'
        });
        if (res.ok) {
            await fetchServerPresets();
            return true;
        }
    } catch (e) {}
    return false;
}

function getAllPresets() {
    const custom = serverPresetsLoaded ? serverPresetsCache : getCustomPresets();
    const customFormatted = custom.map(p => ({
        ...p,
        params: p.settings || p.params || {},
        builtin: false,
        custom: true
    }));
    const morePresets = (typeof MORE_FILTER_PRESETS !== 'undefined') ? MORE_FILTER_PRESETS : [];
    return [...BUILTIN_PRESETS, ...morePresets, ...customFormatted];
}

function applyPreset(presetId) {
    const presets = getAllPresets();
    const preset = presets.find(p => p.id === presetId);
    if (!preset) return;

    // 互斥：选择预设时关闭自适应调色
    if (window.AdaptiveFilter && AdaptiveFilter.isActive()) {
        AdaptiveFilter.onPresetActivated();
    }

    const settings = getFilterSettings();

    // 切换逻辑：再次点击当前已激活的预设则关闭滤镜
    if (currentPresetId === presetId && settings.enabled) {
        settings.enabled = false;
        saveFilterSettings(settings);
        applyFilter(settings);
        const enabledCheckbox = document.getElementById('filter-enabled');
        if (enabledCheckbox) enabledCheckbox.checked = false;
        currentPresetId = null;
        renderPresetsList();
        return;
    }

    Object.keys(preset.params).forEach(key => {
        settings[key] = preset.params[key];
    });
    settings.enabled = true;

    // 预设内嵌的 RGB 曲线 / LUT（与 applyMorePreset 保持一致，确保从浮窗等任意入口应用时曲线/LUT 均生效）
    const pparams = preset.params;
    if (pparams.curve && window.FilterAdvanced && FilterAdvanced.applyPresetCurve) {
        FilterAdvanced.applyPresetCurve(pparams.curve);
        settings.curveEnabled = true;
    }
    if (pparams.lut && window.FilterAdvanced && FilterAdvanced.applyBuiltinLut) {
        const lutStrength = (typeof pparams.lutStrength === 'number') ? pparams.lutStrength : undefined;
        FilterAdvanced.applyBuiltinLut(pparams.lut, lutStrength);
        settings.lutEnabled = true;
        settings.lutId = pparams.lut;
        settings.lutBuiltin = true;
        if (typeof pparams.lutStrength === 'number') settings.lutStrength = pparams.lutStrength;
    } else if (pparams.lutId && window.FilterAdvanced && FilterAdvanced.applyLutById) {
        FilterAdvanced.applyLutById(pparams.lutId);
        settings.lutEnabled = true;
        settings.lutId = pparams.lutId;
        settings.lutBuiltin = false;
        if (typeof pparams.lutStrength === 'number') settings.lutStrength = pparams.lutStrength;
    }

    saveFilterSettings(settings);
    applyFilter(settings);
    updateFilterUI(settings);

    currentPresetId = presetId;
    renderPresetsList();

    const enabledCheckbox = document.getElementById('filter-enabled');
    if (enabledCheckbox) enabledCheckbox.checked = true;
}

async function saveCurrentAsPreset() {
    showPrompt('请输入预设名称：', async function(name) {
        if (!name || !name.trim()) return;

        const settings = getFilterSettings();
        const presets = getAllPresets();

        const existing = presets.find(p => p.custom && p.name === name.trim());
        if (existing) {
            showConfirm('已存在同名预设，是否覆盖？', async function() {
                await updatePresetOnServer(existing.id, { settings: { ...settings } });
                renderPresetsList();
            });
        } else {
            await savePresetToServer(name.trim(), { ...settings });
            renderPresetsList();
        }
    });
}

async function renameCustomPreset(id, event) {
    event.stopPropagation();
    const presets = getAllPresets();
    const preset = presets.find(p => p.id === id);
    if (!preset) return;

    showPrompt('请输入新名称：', async function(newName) {
        if (!newName || !newName.trim()) return;

        await updatePresetOnServer(id, { name: newName.trim() });
        renderPresetsList();
    }, preset.name);
}

async function deleteCustomPreset(id, event) {
    event.stopPropagation();
    showConfirm('确定删除此预设？', async function() {
        await deletePresetFromServer(id);

        if (currentPresetId === id) {
            currentPresetId = null;
        }
        renderPresetsList();
    });
}

function renderPresetsList() {
    const presets = getAllPresets();

    const listContainer = document.getElementById('filter-presets-list');
    if (listContainer) {
        listContainer.innerHTML = presets.map(preset => {
            const isActive = preset.id === currentPresetId;
            const typeClass = preset.builtin ? 'builtin' : 'custom';
            let actionsHtml = '';
            if (preset.custom) {
                actionsHtml = `
                    <div class="preset-actions">
                        <button class="preset-action-btn" onclick="renameCustomPreset('${preset.id}', event)" title="重命名"><img src="/icons/ic_edit.svg" alt="" class="icon-sm"></button>
                        <button class="preset-action-btn delete" onclick="deleteCustomPreset('${preset.id}', event)" title="删除"><img src="/icons/ic_close.svg" alt="" class="icon-sm"></button>
                    </div>
                `;
            }
            return `
                <div class="preset-item ${typeClass} ${isActive ? 'active' : ''}" onclick="applyPreset('${preset.id}')">
                    <span>${preset.name}</span>
                    ${actionsHtml}
                </div>
            `;
        }).join('');
    }

    const barContainer = document.getElementById('filter-presets-bar');
    if (barContainer) {
        const customPresets = presets.filter(p => p.custom);
        let html = '<span style="font-size:11px;color:var(--text3);flex-shrink:0;">预设：</span>';
        if (customPresets.length === 0) {
            html += '<span style="font-size:11px;color:var(--text3);">无（保存后显示在此处）</span>';
        }
        for (let i = 0; i < customPresets.length; i++) {
            const preset = customPresets[i];
            const isActive = preset.id === currentPresetId;
            html += '<div class="preset-chip ' + (isActive ? 'active' : '') + '" onclick="applyPreset(\'' + preset.id + '\')" title="' + preset.name + '">' + preset.name + '</div>';
        }
        barContainer.innerHTML = html;
    }
}

// ===== 初始化 =====

function initFilterModule() {
    let filterSliderRaf = null;

    FILTER_PARAMS.forEach(p => {
        if (p.type === 'toggle') return;

        if (p.type === 'select') {
            const sel = document.getElementById('f-' + p.key);
            if (sel && !sel._boundSelect) {
                sel._boundSelect = true;
                sel.addEventListener('change', function() {
                    updateFilterSelect(p.key, this.value);
                });
            }
            return;
        }

        const slider = document.getElementById('f-' + p.key);
        if (slider) {
            slider.addEventListener('input', function() {
                const value = parseFloat(this.value);
                if (filterSliderRaf) cancelAnimationFrame(filterSliderRaf);
                filterSliderRaf = requestAnimationFrame(() => {
                    updateFilterSlider(p.key, value);
                });
            });
        }
    });

    const settings = getFilterSettings();
    applyFilter(settings);
    renderPresetsList();
    preventPanelScrollPenetration();

    // 从服务器加载用户预设
    fetchServerPresets().then(() => {
        renderPresetsList();
    });

    // 导出到全局，供视频切换时调用
    window.applyFilterAfterVideoSwitch = function() {
        const s = getFilterSettings();
        if (s.enabled) {
            enableFilter();
        }
    };
}

// ===== 导出公共 API =====

const FilterModule = {
    // 常量
    FILTER_PARAMS,
    DEFAULT_FILTER_SETTINGS,
    BUILTIN_PRESETS,

    // 核心函数
    getFilterSettings,
    saveFilterSettings,
    applyFilter,
    enableFilter,
    disableFilter,
    resetFilterSettings,
    clearActivePreset,

    // UI控制
    updateFilterUI,
    updateFilterSlider,
    updateFilterToggle,
    updateFilterSelect,
    switchFilterTab,
    toggleFilterMenu,
    closeFilterMenu,
    toggleFilterMenuFromControlBar,
    toggleFilterEnabled,

    // 预设系统
    getAllPresets,
    applyPreset,
    saveCurrentAsPreset,
    renameCustomPreset,
    deleteCustomPreset,
    renderPresetsList,
    fetchServerPresets,

    // 工具函数
    getVideoElement,
    isFilterDefault,
    initFilterModule
};

// 挂载到全局
window.FilterModule = FilterModule;

// 同时将关键函数挂载到全局，供 HTML onclick 调用
window.switchFilterTab = switchFilterTab;
window.updateFilterToggle = updateFilterToggle;
window.resetFilterSettings = resetFilterSettings;
window.resetFilters = resetFilterSettings;
window.toggleFilterEnabled = toggleFilterEnabled;
window.saveCurrentAsPreset = saveCurrentAsPreset;
window.renameCustomPreset = renameCustomPreset;
window.deleteCustomPreset = deleteCustomPreset;
window.applyPreset = applyPreset;
window.toggleFilterMenu = toggleFilterMenu;
window.closeFilterMenu = closeFilterMenu;

// 页面加载时从服务端同步数据到 localStorage 缓存
loadFilterSettingsFromServer();
loadFilterPresetsFromServer();

// ===== 预设浏览器组件：按组折叠 + 搜索（更多预设弹窗 / 浮窗滤镜面板 复用）=====
window.FilterPresetExplorer = {
    CATEGORY_ORDER: ['内置预设', '场景通用', '人物风格', '皮肤专修', '电影灵感', '春', '夏', '秋', '冬', '暗夜专修', '其他'],

    _esc: function (s) {
        return String(s == null ? '' : s)
            .replace(/&/g, '&amp;').replace(/</g, '&lt;')
            .replace(/>/g, '&gt;').replace(/"/g, '&quot;');
    },

    buildHtml: function (presets, opts) {
        opts = opts || {};
        var self = this;
        var groups = {};
        (presets || []).forEach(function (p) {
            var cat = p.category || (p.builtin ? '内置预设' : '其他');
            if (!groups[cat]) groups[cat] = [];
            groups[cat].push(p);
        });
        var html = '';
        html += '<div class="pe-toolbar"><input type="text" class="pe-search" placeholder="搜索滤镜名称 / 描述…" /></div>';
        html += '<div class="pe-list">';
        if (opts.showOff) {
            html += '<div class="pe-item pe-off" data-preset="off"><span class="pe-name">关闭滤镜</span></div>';
        }
        this.CATEGORY_ORDER.forEach(function (cat) {
            if (groups[cat] && groups[cat].length) html += self._groupHtml(cat, groups[cat]);
        });
        Object.keys(groups).forEach(function (cat) {
            if (self.CATEGORY_ORDER.indexOf(cat) === -1 && groups[cat] && groups[cat].length) {
                html += self._groupHtml(cat, groups[cat]);
            }
        });
        html += '<div class="pe-empty" style="display:none;">未找到匹配的滤镜</div>';
        html += '</div>';
        return html;
    },

    _groupHtml: function (cat, items) {
        var self = this;
        var rows = items.map(function (p) {
            var name = p.name || p.id || '预设';
            var desc = p.desc || '';
            return '<div class="pe-item" data-preset="' + self._esc(p.id || '') + '" data-name="' + self._esc(name) +
                '" data-desc="' + self._esc(desc) + '" data-cat="' + self._esc(cat) + '">' +
                '<span class="pe-name">' + self._esc(name) + '</span>' +
                (desc ? '<span class="pe-desc">' + self._esc(desc) + '</span>' : '') +
                '</div>';
        }).join('');
        return '<div class="pe-group" data-cat="' + self._esc(cat) + '">' +
            '<div class="pe-group-header" data-cat="' + self._esc(cat) + '">' +
                '<span class="pe-chevron">▾</span>' +
                '<span class="pe-group-title">' + self._esc(cat) + '</span>' +
                '<span class="pe-group-count">' + items.length + '</span>' +
            '</div>' +
            '<div class="pe-group-body">' + rows + '</div>' +
        '</div>';
    },

    wire: function (container, onPick) {
        if (!container) return;
        var search = container.querySelector('.pe-search');
        if (search) {
            search.addEventListener('input', function () {
                var q = this.value.trim().toLowerCase();
                var anyVisible = false;
                container.querySelectorAll('.pe-group').forEach(function (g) {
                    var visible = 0;
                    g.querySelectorAll('.pe-item:not(.pe-off)').forEach(function (it) {
                        var hay = (it.getAttribute('data-name') + ' ' + it.getAttribute('data-desc') + ' ' + it.getAttribute('data-cat')).toLowerCase();
                        var show = !q || hay.indexOf(q) !== -1;
                        it.style.display = show ? '' : 'none';
                        if (show) visible++;
                    });
                    g.style.display = visible ? '' : 'none';
                    if (visible) anyVisible = true;
                });
                var empty = container.querySelector('.pe-empty');
                if (empty) empty.style.display = (q && !anyVisible) ? '' : 'none';
            });
        }
        container.addEventListener('click', function (e) {
            var header = e.target.closest('.pe-group-header');
            if (header) {
                var grp = header.closest('.pe-group');
                if (grp) grp.classList.toggle('collapsed');
                return;
            }
            var item = e.target.closest('.pe-item');
            if (item) {
                var id = item.getAttribute('data-preset');
                if (typeof onPick === 'function') onPick(id);
            }
        });
    }
};

// ===== 更多预设二级窗口（新设计：active class + CSS 过渡）=====
window.openFilterMorePresets = function() {
    var overlay = document.getElementById('more-presets-overlay');
    if (!overlay) return;
    overlay.classList.add('active');
    lockBodyScroll(true);

    var body = document.getElementById('more-presets-body');
    if (!body) return;

    var presets = typeof MORE_FILTER_PRESETS !== 'undefined' ? MORE_FILTER_PRESETS : [];
    if (presets.length === 0) {
        body.innerHTML = '<div style="text-align:center;padding:40px;color:var(--text3)">暂无预设数据</div>';
        return;
    }

    body.innerHTML = window.FilterPresetExplorer.buildHtml(presets, {});
    window.FilterPresetExplorer.wire(body, function (id) {
        window.applyMorePreset(id);
    });
};

window.closeFilterMorePresets = function(event) {
    var overlay = document.getElementById('more-presets-overlay');
    if (event) {
        if (event.target !== overlay) return;
    }
    if (overlay) overlay.classList.remove('active');
    lockBodyScroll(false);
};

window.applyMorePreset = function(presetId) {
    var presets = typeof MORE_FILTER_PRESETS !== 'undefined' ? MORE_FILTER_PRESETS : [];
    var preset;
    for (var i = 0; i < presets.length; i++) {
        if (presets[i].id === presetId) {
            preset = presets[i];
            break;
        }
    }
    if (!preset) return;

    var s = getDefaultFilterSettings();
    s.enabled = true;
    var p = preset.params || {};
    Object.keys(p).forEach(function(key) {
        if (key in s) s[key] = p[key];
    });

    // —— 预设内嵌的 RGB 曲线（独立于 settings 存储）——
    if (p.curve && window.FilterAdvanced && FilterAdvanced.applyPresetCurve) {
        FilterAdvanced.applyPresetCurve(p.curve);
        s.curveEnabled = true;
    }
    // —— 预设引用的 LUT（优先内置参数化 LUT，其次用户已导入的 .cube）——
    if (p.lut && window.FilterAdvanced && FilterAdvanced.applyBuiltinLut) {
        var lutStrength = (typeof p.lutStrength === 'number') ? p.lutStrength : undefined;
        FilterAdvanced.applyBuiltinLut(p.lut, lutStrength);
        s.lutEnabled = true;
        s.lutId = p.lut;
        s.lutBuiltin = true;
        if (typeof p.lutStrength === 'number') s.lutStrength = p.lutStrength;
    } else if (p.lutId && window.FilterAdvanced && FilterAdvanced.applyLutById) {
        FilterAdvanced.applyLutById(p.lutId);
        s.lutEnabled = true;
        s.lutId = p.lutId;
        s.lutBuiltin = false;
        if (typeof p.lutStrength === 'number') s.lutStrength = p.lutStrength;
    }

    saveFilterSettings(s);
    applyFilter(s);
    closeFilterMorePresets();
    // 将预设保存到本地存储以便在预设列表中显示
    var customPresets = [];
    try {
        var stored = localStorage.getItem(CUSTOM_PRESETS_KEY);
        if (stored) customPresets = JSON.parse(stored);
    } catch(e) { console.warn('[filter] 本地预设读取失败', e.message || e); }
    // 检查是否已存在同名预设
    var savedId;
    for (var j = 0; j < customPresets.length; j++) {
        if (customPresets[j].name === preset.name) {
            customPresets[j].settings = s;
            savedId = customPresets[j].id;
            break;
        }
    }
    if (!savedId) {
        savedId = 'custom_' + Date.now();
        customPresets.push({
            id: savedId,
            name: preset.name,
            settings: s
        });
    }
    localStorage.setItem(CUSTOM_PRESETS_KEY, JSON.stringify(customPresets));

    currentPresetId = savedId;
    updateFilterUI();
    renderPresetsList();
};

// DOMContentLoaded 后自动初始化（仅在播放器页面）
function autoInitFilter() {
    // 检测是否在播放器页面（有视频元素或滤镜面板）
    const hasFilterModal = !!document.getElementById('filter-modal');
    const hasVideoPlayer = !!document.getElementById('my-video') || !!document.querySelector('.video-js');
    if (!hasFilterModal && !hasVideoPlayer) return;
    initFilterModule();
}

if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', autoInitFilter);
} else {
    autoInitFilter();
}
