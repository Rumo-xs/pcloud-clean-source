/**
 * filter/color/ui.js - ACES 色彩管理的 UI 契约层
 * 职责：
 *   1) 提供 ACES 控件字段定义（单一来源）→ runtime.js 的 FILTER_PARAMS 直接消费
 *   2) 提供控件 HTML 渲染器（模板可用，也可由 JS 动态插入）
 *   3) 提供运行时能力自检 → 不支持时给出人话提示，而不是静默黑屏
 * 加载顺序：color 系列第 5 个（最后），依赖 aces.js / params.js / pipeline.js 的枚举
 *
 * ⚠ 设计约束（不可违反）：
 *   - 本文件在**页面解析期**同步执行，DOM 可能尚不存在 ⇒ 顶层不得触碰 document
 *   - 字段定义必须与 aces.js 的 IDT_SOURCE / ODT_SPACE / ACES_VERSION **同源**
 *     （选项 value 直接取自 aces.js，避免两处硬编码漂移）
 */
(function () {
    'use strict';

    if (window.ACESUI) return;

    // ============================================================
    // 字段定义（单一来源）
    // ============================================================
    // 与 runtime.js 的 FILTER_PARAMS 同构：{ key, tab, label, ... }
    // tab 统一为 'aces'，由 runtime.js 决定是否注册进 FILTER_PARAMS。
    // 注意：本函数的**返回值**才是字段表（延迟求值），因为它依赖 aces.js 已加载。

    function _C() { return window.ACESColor || {}; }

    /** 从 aces.js 的 label 表生成 options 数组；缺失时退回硬编码，保证不会空下拉。 */
    function _opts(enumObj, labelObj, fallback) {
        if (!enumObj) return fallback || [];
        var out = [];
        var labels = labelObj || {};
        Object.keys(enumObj).forEach(function (k) {
            out.push({ value: k, label: labels[k] || k });
        });
        return out;
    }

    /**
     * ACES 控件字段（tab = 'aces'）。
     * ⚠ 这里只描述**控件**；真正读写 settings 的是 runtime.js 的 FILTER_PARAMS，
     *   故新增字段时须两处同增（本文件是定义来源，runtime.js 是消费方）。
     *   为降低漂移风险，runtime.js 直接 `ACESUI.fields()` 展开，而非手抄。
     */
    function fields() {
        var C = _C();
        return [
            // ---- 总开关与强度 ----
            { key: 'acesEnabled', tab: 'aces', type: 'toggle', label: 'ACES 色彩管理', default: false },
            { key: 'acesStrength', tab: 'aces', label: 'ACES 强度', min: 0, max: 100, default: 100, signed: false },
            // ---- 版本（1.3 / 2.0 双实现可切换）----
            { key: 'acesVersion', tab: 'aces', type: 'select', label: 'ACES 版本', default: '2.0', options: [
                { value: '1.3', label: 'ACES 1.3 (RRT+ODT)' },
                { value: '2.0', label: 'ACES 2.0 (统一输出变换)' }
            ]},
            // ---- 输入变换（IDT）----
            { key: 'acesInput', tab: 'aces', type: 'select', label: '输入素材类型', default: 'rec709',
              options: _opts(C.IDT_SOURCE, C.IDT_LABELS, [
                  { value: 'rec709', label: 'Rec.709 / sRGB 显示' }
              ]) },
            // ---- 输出变换（ODT）----
            { key: 'acesOutput', tab: 'aces', type: 'select', label: '输出色域', default: 'rec709',
              options: _opts(C.ODT_SPACE, C.ODT_LABELS, [
                  { value: 'rec709', label: 'Rec.709 (SDR)' }
              ]) },
            { key: 'acesPeakNits', tab: 'aces', label: '峰值亮度', min: 100, max: 4000, step: 50,
              default: 100, signed: false, unit: 'nit' },
            // ---- 线性域调整（在 ACES 管线内部、ODT 之前生效）----
            // decimals：小数位提示，消费方是 filter/ui.js 的 updateFilterValueDisplay
            // （step<1 的字段必须配，否则数值显示被 toFixed(0) 吃掉，如 2.4 gamma 显示成 2）
            { key: 'acesExposure', tab: 'aces', label: '线性曝光', min: -6, max: 6, step: 0.1,
              default: 0, signed: true, unit: 'EV', decimals: 1 },
            { key: 'acesTemp', tab: 'aces', label: '线性色温', min: -100, max: 100, default: 0, signed: true },
            { key: 'acesTint', tab: 'aces', label: '线性色调', min: -100, max: 100, default: 0, signed: true },
            // ---- SDR 显示 gamma（仅 SDR 输出生效）----
            { key: 'acesSdrGamma', tab: 'aces', label: 'SDR 显示 Gamma', min: 2.0, max: 2.8, step: 0.05,
              default: 2.4, signed: false, decimals: 2 }
        ];
    }

    /** 便捷：取默认值对象（给 getFilterSettings 合并用）。 */
    function defaults() {
        var d = {};
        fields().forEach(function (f) { d[f.key] = f.default; });
        return d;
    }

    // ============================================================
    // 控件 HTML 渲染（供模板或动态插入使用）
    // ============================================================
    // 约定与既有面板一致：id="f-<key>"，ui.js 的事件委托按 id 反查 FILTER_PARAMS 分派。
    // 因此这里**不写 oninput**（写了反而会被 ui.js 跳过——见 hasInlineHandler）。

    function _esc(s) {
        return String(s == null ? '' : s)
            .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
            .replace(/"/g, '&quot;');
    }

    /** 数值显示格式：decimals 控制小数位（step<1 的字段必须配，否则 2.4 gamma 显示成 2）。 */
    function _fmtVal(v, f) {
        var n = Number(v);
        if (isNaN(n)) return String(v == null ? '' : v);
        return n.toFixed((f && f.decimals) || 0) + ((f && f.unit) || '');
    }

    /**
     * 单字段 → HTML。
     * @param {object} f    字段定义（fields() 的元素）
     * @param {*}      value 当前值（缺省用字段默认值）
     * @param {object} [cls] 行/值类名映射 { row, val }，由 ensurePanel 按面板体系前缀生成；
     *                       缺省 xg- 前缀。行结构与模板实证一致：label + 控件 + 值 span 平铺。
     * ⚠ 值 span 的 id 必须是 f-<key>-val：filter/ui.js 的 updateFilterValueDisplay 按这个约定回写。
     * ⚠ 不写 oninput/onchange（写了会被 ui.js 的事件委托跳过——见 hasInlineHandler）。
     */
    function renderField(f, value, cls) {
        cls = cls || {};
        var rowCls = cls.row || 'xg-filter-row';
        var valCls = cls.val || 'xg-filter-val';
        var v = (value === undefined || value === null) ? f.default : value;
        var id = 'f-' + f.key;
        if (f.type === 'toggle') {
            // label 包裹式：点击文字可切换；内联 flex 保证四套面板体系下都不散架
            return '<div class="' + rowCls + '">' +
                   '<label style="display:flex;align-items:center;gap:6px;cursor:pointer;">' +
                   '<input type="checkbox" id="' + id + '"' + (v ? ' checked' : '') + '>' +
                   '<span>' + _esc(f.label) + '</span></label></div>';
        }
        if (f.type === 'select') {
            var opts = (f.options || []).map(function (o) {
                return '<option value="' + _esc(o.value) + '"' +
                    (String(o.value) === String(v) ? ' selected' : '') + '>' +
                    _esc(o.label) + '</option>';
            }).join('');
            // select 各模板均无专属类，内联兜底样式跟随 sw 模板实证的变量链（含 fallback）
            return '<div class="' + rowCls + '"><label>' + _esc(f.label) + '</label>' +
                   '<select id="' + id + '" style="min-width:0;max-width:60%;' +
                   'background:var(--bg2,#222);color:var(--text,#eee);' +
                   'border:1px solid var(--border,#333);border-radius:6px;' +
                   'padding:4px 6px;font-size:13px;">' + opts + '</select></div>';
        }
        var step = f.step || 1;
        return '<div class="' + rowCls + '"><label>' + _esc(f.label) + '</label>' +
               '<input type="range" id="' + id + '" min="' + f.min + '" max="' + f.max +
               '" step="' + step + '" value="' + _esc(v) + '">' +
               '<span class="' + valCls + '" id="' + id + '-val">' + _esc(_fmtVal(v, f)) + '</span></div>';
    }

    /**
     * ACES 面板内容 → HTML（不含 pane 外壳，外壳由模板或 ensurePanel 负责）。
     * @param {object} [opts] { cls: {row,val}, diag: false 关闭诊断区 }
     * 布局类（note/hint/diag）是 ACES 专属命名空间，由 ensurePanel 注入的一次性 CSS 定义，
     * 不依赖任何模板类——四套面板体系下观感一致。
     */
    function renderPanel(settings, opts) {
        opts = opts || {};
        var s = settings || {};
        var body = fields().map(function (f) { return renderField(f, s[f.key], opts.cls); }).join('\n');
        var note = '<div class="xg-aces-note">以 ACES 为工作空间，先线性化再渲染，' +
                   '超出显示色域的颜色按 ACES 官方思路做色域压缩（非裁剪）。</div>';
        var hint = '<div class="xg-aces-hint" id="aces-hint"></div>';
        var diag = opts.diag === false ? '' : '<div class="xg-aces-diag" id="aces-diag"></div>';
        return note + '\n' + body + '\n' + hint + diag;
    }

    /**
     * 面板 tab 按钮（filter 体系写法，仅供模板静态引用参考）。
     * 动态注入请勿使用本函数：四套面板体系的按钮类名与切换函数各不相同，
     * ensurePanel 会从各面板现有按钮「跟风」提取，比这里写死的更可靠。
     */
    function renderTabButton() {
        return '<button class="filter-tab" data-tab="aces" onclick="switchFilterTab(\'aces\')">ACES</button>';
    }

    // ============================================================
    // 运行时能力自检 → 人话提示
    // ============================================================

    /** 检查三个 color 模块是否就绪。返回 { ok, missing[] }。 */
    function moduleStatus() {
        var missing = [];
        if (!window.ACESColor) missing.push('aces.js');
        if (!window.ACESParams) missing.push('params.js');
        if (!window.ACESTables) missing.push('aces_tables.js');
        if (!window.ACESPipeline) missing.push('pipeline.js');
        return { ok: missing.length === 0, missing: missing };
    }

    /**
     * 生成可读的诊断文本。
     * @param {WebGLRenderingContext|null} gl 传 null 则跳过 GPU 侧探测
     * @returns {string} 空串表示一切正常（UI 不显示提示）
     */
    function diagnose(gl) {
        // 防御：只认真 WebGL 上下文。调用方若误传 runtime 的包装对象
        // { gl, program, … }（v1 实锤：refreshDiag(filterGlContext) ⇒ capability 内
        // gl.getExtension 炸 TypeError，被下方 catch 显示成「诊断失败：… is not a
        // function」吓用户），一律按 null 处理（跳过 GPU 探测），错误走 console.warn
        // 给开发者留线索，不炸用户 UI。
        if (gl && typeof gl.getExtension !== 'function') {
            console.warn('[aces] diagnose 收到非 WebGL 上下文，跳过 GPU 侧探测：', gl);
            gl = null;
        }
        var st = moduleStatus();
        if (!st.ok) return '色彩模块未加载：' + st.missing.join('、');
        var lines = [];
        try {
            if (gl) {
                var cap = window.ACESPipeline.capability(gl);
                if (!cap.floatTex) {
                    lines.push('当前环境不支持浮点纹理，ACES 已自动停用（色域边界表无法上传）。');
                }
                if (cap.missing && cap.missing.length) {
                    lines.push('色域边界表缺失：' + cap.missing.join('、') + '（该输出色域不可用）。');
                }
            }
            var T = window.ACESTables;
            var have = T ? T.gamuts : [];
            if (have && have.length < 3) {
                lines.push('内置色域表仅 ' + have.join('/') + '。');
            }
        } catch (e) {
            lines.push('诊断失败：' + (e && e.message ? e.message : String(e)));
        }
        return lines.join('\n');
    }

    /** 把诊断结果写进面板（有 #aces-diag 才写）。 */
    function refreshDiag(gl) {
        var el = document.getElementById('aces-diag');
        if (!el) return '';
        var text = diagnose(gl);
        el.textContent = text;
        el.style.display = text ? '' : 'none';
        el.classList.toggle('is-warn', !!text);
        return text;
    }

    // ============================================================
    // 输出色域 → 显示后端能力提示（HDR 输出需要显示器/浏览器支持）
    // ============================================================
    /** BT.2020(HDR) 输出时给出提示：本软件是播放期滤镜，HDR 输出需链路支持。 */
    function outputHint(settings) {
        var s = settings || {};
        if (!s.acesEnabled) return '';
        if (s.acesOutput === 'bt2020') {
            return '已选 BT.2020 (HDR) 输出：需显示器与浏览器支持 HDR 才能看到真实高光，' +
                   '否则会表现为整体偏暗。只看 SDR 效果请选 Rec.709。';
        }
        if (s.acesOutput === 'p3') {
            return '已选 Display-P3 输出：若显示器为 sRGB，超出部分会被系统再次压缩，属正常现象。';
        }
        return '';
    }

    // ============================================================
    // 面板装配（把 ACES tab 动态注入各播放页的滤镜面板）
    // ============================================================
    // 背景：10 个 player 模板没有一个自带 ACES tab，逐模板手改必漏且难维护。
    // 做法：与 filter/superres.js 的 inject() 同款「跟风注入」——从面板现有按钮/pane
    // 推断类名、切换函数、id 前缀，ACES 面板自然融入该模板自己的样式与切换体系。
    // 四套体系（2026-09-29 实测）：
    //   filter 模板 (player/player_pc/player_mobile/player_swipe)
    //           -> .filter-tab / .filter-tab-pane / switchFilterTab  / id 前缀 tab-
    //   mp 模板 (player_mobile_xg/player_source_m)
    //           -> .mp-filter-tab / .mp-filter-pane / switchFilterTab(覆盖) / tab-
    //   xg 模板 (player_pc_xg/player_source)
    //           -> .xg-filter-tab / .xg-filter-pane / switchXgFilterTab / tab-
    //   sw 模板 (player_swipe_xg)   -> .sw-filter-tab / .sw-filter-pane / switchSwFilterTab / sw-tab-
    //   （player_xg.html 不加载 filter.js，无滤镜面板，自然跳过）

    /** 一次性兜底样式：note/hint/diag 三个 ACES 专属类各模板均无定义。 */
    function _ensureCss() {
        if (document.getElementById('aces-panel-css')) return;
        var st = document.createElement('style');
        st.id = 'aces-panel-css';
        st.textContent =
            '.xg-aces-note{font-size:12px;line-height:1.5;opacity:.65;margin:2px 0 10px;}' +
            '.xg-aces-diag,.xg-aces-hint{font-size:12px;line-height:1.5;margin-top:8px;' +
            'padding:6px 8px;border-radius:6px;display:none;}' +
            '.xg-aces-diag.is-warn{display:block;color:#ffb86b;background:rgba(255,184,107,.08);' +
            'border:1px solid rgba(255,184,107,.3);}' +
            '.xg-aces-hint.is-warn{display:block;color:#7cc4ff;background:rgba(124,196,255,.08);' +
            'border:1px solid rgba(124,196,255,.3);}';
        document.head.appendChild(st);
    }

    /** 按当前 settings 刷新输出色域提示（#aces-hint）。 */
    function _refreshHint() {
        var hint = document.getElementById('aces-hint');
        if (!hint) return;
        var s = {};
        try { s = (typeof getFilterSettings === 'function') ? getFilterSettings() : {}; } catch (e) { /* 面板体系未就绪 */ }
        var text = outputHint(s || {});
        hint.textContent = text;
        hint.classList.toggle('is-warn', !!text);
    }

    /** acesOutput / acesEnabled 变化 → 刷新提示。 */
    function _wireHint(pane) {
        // setTimeout 延后一拍：ui.js 的委托（document capture）已把新值写进 settings 后再读，
        // 不赌两个 capture 监听器之间的注册顺序
        pane.addEventListener('change', function (e) {
            var t = e.target;
            if (!t || (t.id !== 'f-acesOutput' && t.id !== 'f-acesEnabled')) return;
            setTimeout(_refreshHint, 0);
        });
    }

    /**
     * 把 ACES tab + pane 注入页面上的滤镜面板（幂等，可安全多次调用）。
     * 调用时机：① DOMContentLoaded 后自动一次（静态面板）；② filter/ui.js 的两个
     * 面板打开钩子（覆盖惰性创建的面板）；③ 任何业务方在面板就绪后手动调用。
     * @returns {boolean} 是否发生了注入（幂等命中/无面板时为 false）
     */
    function ensurePanel() {
        if (typeof document === 'undefined') return false;
        var containers = document.querySelectorAll('[id="filter-tabs"], .mp-filter-tabs, .sw-filter-tabs');
        var injected = false;
        Array.prototype.forEach.call(containers, function (container) {
            if (container.dataset.acesInjected) return;
            var sampleBtn = container.querySelector('button[data-tab]');
            if (!sampleBtn) return;
            container.dataset.acesInjected = '1';

            var tabClass = sampleBtn.className.trim().split(/\s+/)[0] || 'filter-tab';
            // 切换函数名：直接取现有按钮 onclick 里的函数名——现有按钮能工作，
            // 说明这个名字在该模板体系下正确（比 superres 的 typeof 探测更可靠：
            // mp 页面若同时存在 switchXgFilterTab 会误选，跟风则永不误判）
            var oc = sampleBtn.getAttribute('onclick') || '';
            var m = oc.match(/([A-Za-z_$][\w$]*)\s*\(\s*['"]/);
            var switchFn = m ? m[1] : 'switchFilterTab';

            var root = container.closest('#filter-panel, #filter-modal, #filter-menu-modal, #sw-filter-popover')
                || container.closest('.filter-panel-overlay, .mp-popover, .sw-popover')
                || container.parentElement;
            var samplePane = root ? root.querySelector(
                '.xg-filter-pane, .filter-tab-pane, .mp-filter-pane, .sw-filter-pane') : null;
            var paneClass = samplePane ? samplePane.className.trim().split(/\s+/)[0] : 'filter-tab-pane';
            var paneParent = samplePane ? samplePane.parentElement : container.parentElement;
            var isSw = paneClass === 'sw-filter-pane' || container.classList.contains('sw-filter-tabs');
            var paneId = (isSw ? 'sw-tab-' : 'tab-') + 'aces';

            // 行类名前缀跟随 paneClass：命中该面板自己的样式表（superres.js 2026-09-29 同款约定）
            var pfx = paneClass === 'xg-filter-pane' ? 'xg-'
                : paneClass === 'mp-filter-pane' ? 'mp-'
                : paneClass === 'sw-filter-pane' ? 'sw-' : '';

            // 1) tab 按钮
            if (!container.querySelector('[data-tab="aces"]')) {
                var b = document.createElement('button');
                b.className = tabClass;
                b.dataset.tab = 'aces';
                b.textContent = 'ACES';
                b.setAttribute('onclick', switchFn + "('aces')");
                container.appendChild(b);
            }

            // 2) pane（不带 active → 默认隐藏，与模板 pane 行为一致）
            if (!document.getElementById(paneId) && paneParent) {
                var settings = {};
                try { settings = (typeof getFilterSettings === 'function') ? getFilterSettings() : {}; } catch (e) { /* 未就绪用空值，renderField 回落默认值 */ }
                var pane = document.createElement('div');
                pane.className = paneClass;
                pane.id = paneId;
                pane.innerHTML = renderPanel(settings, {
                    cls: { row: pfx + 'filter-row', val: pfx + 'filter-val' }
                });
                paneParent.appendChild(pane);
                _wireHint(pane);
                injected = true;
            }

            _ensureCss();
            refreshDiag(null);   // 面板未注入时内部自静默
            _refreshHint();
        });
        return injected;
    }

    // 自动装配：静态面板在 DOMContentLoaded 后必然就绪。注册监听本身不查询 DOM 元素，
    // 不违反本文件「页面解析期不得触碰 document」的约束（回调在解析完成后才执行）。
    // 惰性创建的面板由 filter/ui.js 的打开钩子补一次 ensurePanel。
    function _autoEnsure() {
        setTimeout(function () {
            try { ensurePanel(); } catch (e) { console.warn('[aces] 面板装配失败:', e); }
        }, 0);
    }
    if (typeof document !== 'undefined') {
        if (document.readyState === 'loading') {
            document.addEventListener('DOMContentLoaded', _autoEnsure);
        } else {
            _autoEnsure();
        }
    }

    window.ACESUI = {
        version: '1.0.1',
        TAB: 'aces',
        fields: fields,
        defaults: defaults,
        renderField: renderField,
        renderPanel: renderPanel,
        renderTabButton: renderTabButton,
        ensurePanel: ensurePanel,
        moduleStatus: moduleStatus,
        diagnose: diagnose,
        refreshDiag: refreshDiag,
        outputHint: outputHint
    };
})();
