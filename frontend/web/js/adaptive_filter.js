/**
 * adaptive_filter.js - 实时自适应调色（新架构，替代 smart_filter 的逐帧化）
 * 目标：点击即启用 / 关闭即恢复 / 分场景自适应 / 低功耗 / 算力全在前端。
 * 与旧实现差别：
 *   ❌ 不再基于 video.duration 跨全片采样 —— WebRTC MediaStream 的 duration===Infinity，
 *      旧实现在此必然 20×3s 超时后抛错，且跨全片 seek 会打断播放。
 *   ✅ 只看当前帧 + 滚动窗口；点击瞬间快照并立即出图；关闭整份还原。
 *   ✅ 输出仍走既有参数体系（不改渲染层 / LUT / 存取恢复），避免第二个色彩事实源；
 *      决策全部连续化（smoothstep），无符号函数；加 EMA + 死区 + 变化率限速 ⇒ 不闪。
 * 功耗：96×54 的 2D 画布统计，2.5 Hz；暂停 / 切后台 / 画面静止时自动降频或停。
 */
(function (window) {
    'use strict';
    if (window.AdaptiveFilter) return;
    // ===== 配置 =====
    var CFG = {
        sampleMs: 400,      // 统计间隔（≈2.5 Hz）
        tauMs: 1200,        // EMA 时间常数（越大越稳，越小越跟手）
        maxRate: 30,        // 每秒每参数最大变化量（0-100 刻度）⇒ 变化率限速
        deadband: 1.2,      // 死区：目标与当前差小于此值不动作
        canvasW: 96,
        canvasH: 54,
        roi: 0.8,           // 中央 80% 参与统计（剔除视频像素自带的上下黑边/边角暗角）
        sceneJump: 22,      // meanL 突变阈值 ⇒ 判定场景切换
        stillMs: 6000,      // 画面静止多久后降频
        stillSampleMs: 2000,// 降频后的统计间隔
        strength: 1.0       // 总强度（0~1）
    };
    // 自适应拥有的参数（其余参数永不改写；范围来自 filter/runtime.js 的 FILTER_PARAMS）
    var OWNED = ['exposure', 'contrast', 'shadows', 'highlights', 'whites', 'blacks',
                 'temperature', 'tint', 'saturation', 'vibrance'];
    var RANGES = { exposure: [-100, 100], contrast: [-100, 100], shadows: [-100, 100],
        highlights: [-100, 100], whites: [-100, 100], blacks: [-100, 100],
        temperature: [-100, 100], tint: [-50, 50], saturation: [-100, 100], vibrance: [-100, 100] };
    // ===== 状态 =====
    var _active = false, _video = null, _snapshot = null;
    var _cv = null, _ctx = null;
    var _rafId = null, _lastSample = 0, _lastChange = 0;
    var _prevMeanL = null, _sceneBoost = false, _lastMeanL = null;
    var _lastStep = 0, _lastMetrics = null;
    var _applied = {};      // 当前已应用的参数（EMA 状态）
    var _written = {};      // 上次写入 localStorage 的值（避免无谓重绘）
    var _secErr = false;
    function settingsKey() {
        try { if (typeof FILTER_SETTINGS_KEY !== 'undefined') return FILTER_SETTINGS_KEY; }
        catch (e) {}
        return 'lumetri_filter_settings';
    }
    function readSettings() {
        try { return JSON.parse(localStorage.getItem(settingsKey()) || '{}') || {}; }
        catch (e) { return {}; }
    }
    function writeSettingsLocal(s) {
        try { localStorage.setItem(settingsKey(), JSON.stringify(s)); } catch (e) {}
    }
    function fm() { return window.FilterModule || null; }
    function clamp(v, r) { return v < r[0] ? r[0] : (v > r[1] ? r[1] : v); }
    function sstep(a, b, x) {
        var t = (x - a) / (b - a);
        t = t < 0 ? 0 : (t > 1 ? 1 : t);
        return t * t * (3 - 2 * t);
    }
    // ===== 采样（当前帧，绝不 seek）=====
    function ensureCanvas() {
        if (!_cv) {
            _cv = document.createElement('canvas');
            _cv.width = CFG.canvasW; _cv.height = CFG.canvasH;
            _ctx = _cv.getContext('2d', { willReadFrequently: true });
        }
        return _ctx;
    }
    function srgbLin(c) { return c <= 0.04045 ? c / 12.92 : Math.pow((c + 0.055) / 1.055, 2.4); }
    function rgbToLab(r, g, b) {
        // sRGB → 线性 → XYZ(D65) → Lab（与 smart_filter 同一套数学，保持口径一致）
        var rl = srgbLin(r), gl = srgbLin(g), bl = srgbLin(b);
        var x = 0.4124564 * rl + 0.3575761 * gl + 0.1804375 * bl;
        var y = 0.2126729 * rl + 0.7151522 * gl + 0.0721750 * bl;
        var z = 0.0193339 * rl + 0.1191920 * gl + 0.9503041 * bl;
        x /= 0.95047; z /= 1.08883;
        var f = function (t) { return t > 0.008856 ? Math.cbrt(t) : (7.787 * t + 16 / 116); };
        var fx = f(x), fy = f(y), fz = f(z);
        return [116 * fy - 16, 500 * (fx - fy), 200 * (fy - fz)];
    }
    /** 统计当前帧：Lab 一二阶矩 + L 直方图分位 + 色相占比（白平衡门控用） */
    function analyze(data, w, h) {
        var x0 = Math.floor(w * (1 - CFG.roi) / 2), x1 = w - x0;
        var y0 = Math.floor(h * (1 - CFG.roi) / 2), y1 = h - y0;
        var Lh = new Array(256); for (var i = 0; i < 256; i++) Lh[i] = 0;
        var Hue = new Array(36); for (i = 0; i < 36; i++) Hue[i] = 0;
        var sL = 0, sA = 0, sB = 0, sL2 = 0, sA2 = 0, sB2 = 0, n = 0, nChroma = 0;
        for (var y = y0; y < y1; y++) {
            for (var x = x0; x < x1; x++) {
                var i4 = (y * w + x) * 4;
                var lab = rgbToLab(data[i4] / 255, data[i4 + 1] / 255, data[i4 + 2] / 255);
                var L = lab[0], a = lab[1], b = lab[2];
                sL += L; sA += a; sB += b; sL2 += L * L; sA2 += a * a; sB2 += b * b;
                Lh[Math.min(255, Math.max(0, Math.round(L * 2.55)))]++;
                var chroma = Math.sqrt(a * a + b * b);
                if (chroma > 5) {
                    var hue = Math.atan2(b, a) * 180 / Math.PI;   // -180..180
                    Hue[Math.floor((hue + 180) / 360 * 36) % 36]++;
                    nChroma++;
                }
                n++;
            }
        }
        if (n < 32) return null;
        var meanL = sL / n, meanA = sA / n, meanB = sB / n;
        var stdL = Math.sqrt(Math.max(0, sL2 / n - meanL * meanL));
        var stdA = Math.sqrt(Math.max(0, sA2 / n - meanA * meanA));
        var stdB = Math.sqrt(Math.max(0, sB2 / n - meanB * meanB));
        var total = n, acc = 0, p = {};
        [1, 5, 50, 95, 99].forEach(function (q) {
            var want = total * q / 100, v = 0;
            for (var bin = 0; bin < 256; bin++) { acc += Lh[bin]; if (acc >= want) { v = bin / 2.55; break; } }
            p['p' + q] = v;
        });
        var dom = 0;
        for (i = 0; i < 36; i++) if (Hue[i] > dom) dom = Hue[i];
        return { meanL: meanL, stdL: stdL, meanA: meanA, meanB: meanB,
                 stdA: stdA, stdB: stdB, chromaStd: Math.sqrt(stdA * stdA + stdB * stdB),
                 hueDominance: nChroma > 0 ? dom / nChroma : 0,
                 p1: p.p1, p5: p.p5, p50: p.p50, p95: p.p95, p99: p.p99 };
    }
    /** 取当前帧 → 缩到 96×54 → 统计。绝不 seek，绝不依赖 duration。 */
    function sampleFrame() {
        if (!_video || _video.readyState < 2 || !_video.videoWidth) return null;
        ensureCanvas();
        _ctx.drawImage(_video, 0, 0, CFG.canvasW, CFG.canvasH);
        try { return analyze(_ctx.getImageData(0, 0, CFG.canvasW, CFG.canvasH).data,
                             CFG.canvasW, CFG.canvasH); }
        catch (e) {   // 跨域源：画布被污染 ⇒ 退避而不是阻塞播放
            if (!_secErr) { _secErr = true; console.warn('[AdaptiveFilter] 画布被跨域污染，已停用自适应'); }
            disable(); return null;
        }
    }

    // ===== 决策：连续权重（无硬阈值、无符号函数）=====
    function computeTargets(m) {
        var dyn = m.p95 - m.p1;
        var wDark = 1 - sstep(40, 62, m.meanL);      // 偏暗 → 1
        var wBright = sstep(58, 80, m.meanL);        // 偏亮 → 1
        var chromaLow = 1 - sstep(10, 26, m.chromaStd);
        var chromaHigh = sstep(30, 46, m.chromaStd);
        var t = {};
        t.contrast = 26 * (1 - sstep(52, 86, dyn)) - 12 * sstep(88, 110, dyn);
        t.exposure = 13 * wDark - 11 * wBright;
        t.shadows = 16 * wDark - 5 * wBright;
        t.blacks = 6 * wDark;
        t.highlights = -14 * wBright;
        t.whites = -7 * wBright;
        // 高光保护：p99 逼近满刻度 ⇒ 压高光（优先级最高）
        var hl = sstep(96.5, 100, m.p99);
        t.highlights -= 12 * hl;
        t.whites -= 6 * hl;
        // 白平衡：gray-world + 门控 + 只往中性拉一部分（保留创作意图）
        var conf = (1 - sstep(0.45, 0.70, m.hueDominance)) * sstep(3, 10, m.chromaStd);
        t.temperature = clamp(-m.meanB * 0.30 * conf, -22, 22) * (Math.abs(m.meanB) > 3.5 ? 1 : 0);
        t.tint = clamp(-m.meanA * 0.35 * conf, -16, 16) * (Math.abs(m.meanA) > 2.5 ? 1 : 0);
        // 色彩丰富度
        t.vibrance = 16 * chromaLow - 8 * chromaHigh;
        t.saturation = 8 * chromaLow - 6 * chromaHigh;
        for (var k in t) t[k] = clamp(t[k] * CFG.strength, RANGES[k]);
        return t;
    }
    // ===== 决策步进：EMA + 死区 + 变化率限速（不闪的关键）=====
    function stepTargets(dtMs, targets) {
        var a = 1 - Math.exp(-dtMs / CFG.tauMs);
        if (_sceneBoost) a = Math.min(0.9, a * 2.5);
        var maxStep = CFG.maxRate * dtMs / 1000;
        var moved = 0;
        for (var k in targets) {
            var cur = _applied[k] || 0, want = targets[k];
            if (Math.abs(want - cur) < CFG.deadband) continue;
            var next = cur + (want - cur) * a;
            var d = next - cur;
            if (d > maxStep) next = cur + maxStep;
            else if (d < -maxStep) next = cur - maxStep;
            next = Math.round(next * 10) / 10;
            if (next !== cur) { _applied[k] = next; moved++; }
        }
        return moved;
    }
    // ===== 应用：只写自适应拥有的参数，其余设置原样保留 =====
    function applyOwned() {
        var s = readSettings();
        var changed = false;
        for (var k in _applied) {
            if (_written[k] !== _applied[k]) { s[k] = _applied[k]; _written[k] = _applied[k]; changed = true; }
        }
        if (!changed) return;
        s.enabled = true;
        writeSettingsLocal(s);       // 渲染循环每帧 getFilterSettings() ⇒ 下一帧即生效
        var f = fm();
        if (f && typeof f.applyFilter === 'function') f.applyFilter(s);   // 处理 enable 开关/按钮态
    }
    function loop() {
        if (!_active) return;
        _rafId = requestAnimationFrame(loop);
        var now = performance.now();
        var still = (now - _lastChange) > CFG.stillMs;
        var gap = still ? CFG.stillSampleMs : CFG.sampleMs;   // 画面静止 ⇒ 自动降频
        if (now - _lastSample < gap) return;
        if (document.hidden || !_video || _video.paused || _video.readyState < 2) return;
        _lastSample = now;
        var m = sampleFrame();
        if (!m) return;
        if (_prevMeanL !== null && Math.abs(m.meanL - _prevMeanL) > CFG.sceneJump) _sceneBoost = true;
        else _sceneBoost = false;
        _prevMeanL = m.meanL;
        if (Math.abs(m.meanL - (_lastMeanL || m.meanL)) > 1) _lastChange = now;
        _lastMeanL = m.meanL;
        var dt = _lastStep ? (now - _lastStep) : CFG.sampleMs;
        _lastStep = now;
        var moved = stepTargets(Math.max(50, Math.min(2000, dt)), computeTargets(m));
        _lastMetrics = m;
        if (moved > 0) applyOwned();
    }
    function _startLoop() {
        if (_rafId) cancelAnimationFrame(_rafId);
        _rafId = requestAnimationFrame(loop);
    }
    function _stopLoop() { if (_rafId) cancelAnimationFrame(_rafId); _rafId = null; }
    // ===== 对外 API =====
    function enable() {
        if (_active) return true;
        var f = fm();
        if (!f || typeof f.getFilterSettings !== 'function') {
            console.warn('[AdaptiveFilter] 滤镜模块未就绪'); return false;
        }
        _video = (typeof f.getVideoElement === 'function') ? f.getVideoElement() : null;
        if (!_video) { console.warn('[AdaptiveFilter] 未找到视频元素'); return false; }
        _snapshot = f.getFilterSettings();          // 🔴 点击瞬间快照（保证「关闭就恢复」）
        try {                                                                       // 互斥：预设
            if (f.clearActivePreset) f.clearActivePreset();
            else if (typeof clearActivePreset === 'function') clearActivePreset();
        } catch (e) {}
        _active = true;
        _applied = {}; _written = {}; _prevMeanL = null; _lastMeanL = null;
        _lastSample = 0; _lastStep = 0; _lastChange = performance.now(); _secErr = false;
        ensureCanvas();
        sampleAndApply();                            // 点击即生效（首帧就有结果）
        _startLoop();
        document.addEventListener('visibilitychange', _startLoop);
        _video.addEventListener('play', _startLoop);
        try {
            var s = readSettings(); s.enabled = true; writeSettingsLocal(s);
            if (typeof f.saveFilterSettings === 'function') f.saveFilterSettings(s);  // 只在启停时落库
        } catch (e) {}
        return true;
    }
    function sampleAndApply() {
        var m = sampleFrame();
        if (!m) return;
        _prevMeanL = m.meanL; _lastMeanL = m.meanL; _lastMetrics = m;
        _applied = {};                                // 首次：直接到目标值（不等 EMA）
        var t = computeTargets(m);
        for (var k in t) _applied[k] = t[k];
        _lastStep = performance.now(); _lastChange = _lastStep;
        applyOwned();
    }
    function disable() {
        if (!_active) return;
        _active = false;
        _stopLoop();
        document.removeEventListener('visibilitychange', _startLoop);
        if (_video) _video.removeEventListener('play', _startLoop);
        var f = fm();
        if (_snapshot && f) {                         // 🔴 整份还原（即使上面出过错）
            try {
                writeSettingsLocal(_snapshot);
                f.applyFilter(_snapshot);
                if (typeof f.updateFilterUI === 'function') f.updateFilterUI(_snapshot);
                if (typeof f.saveFilterSettings === 'function') f.saveFilterSettings(_snapshot);
            } catch (e) {}
        }
        _snapshot = null; _applied = {}; _written = {};
        var btn = document.getElementById('adaptive-filter-btn') ||
                  document.getElementById('smart-filter-btn');
        if (btn) btn.classList.remove('active');
    }
    function recalibrate() {                          // 供「重新匹配」按钮：强制重新采样一次
        if (!_active) { enable(); return; }
        _applied = {}; _prevMeanL = null;
        sampleAndApply();
    }
    function toggle() { if (_active) disable(); else enable(); return isActive(); }
    function isActive() { return _active; }
    function getStatus() {
        return { active: _active, params: _applied ? JSON.parse(JSON.stringify(_applied)) : {},
                 metrics: _lastMetrics, sampleMs: CFG.sampleMs, strength: CFG.strength };
    }
    function onPresetActivated() { disable(); }       // 与预设互斥
    window.AdaptiveFilter = {
        enable: enable, disable: disable, toggle: toggle, recalibrate: recalibrate,
        isActive: isActive, getStatus: getStatus,
        onPresetActivated: onPresetActivated
    };
})(window);