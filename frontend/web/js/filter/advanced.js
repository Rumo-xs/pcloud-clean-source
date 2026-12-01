/**
 * filter/advanced.js - 高级调色（RGB 曲线 / HSL 二级 / 3D LUT 导入）
 * 依赖：runtime.js（setCurveData/setLutData）、apply.js（getFilterSettings/saveFilterSettings/applyFilter）
 * 加载顺序：在 filter.js 的 MODULES 中排在 presets 之后，确保 window.FilterModule 已存在。
 */
'use strict';

(function () {
    // ===== RGB 曲线 =====
    const CURVE_CHANNELS = ['a', 'r', 'g', 'b'];
    function defaultCurve() {
        return {
            r: [0, 0, 0.33, 0.33, 0.66, 0.66, 1, 1],
            g: [0, 0, 0.33, 0.33, 0.66, 0.66, 1, 1],
            b: [0, 0, 0.33, 0.33, 0.66, 0.66, 1, 1],
            a: [0, 0, 0.33, 0.33, 0.66, 0.66, 1, 1]
        };
    }

    function isValidCurveChannel(arr) {
        if (!Array.isArray(arr) || arr.length !== 8) return false;
        for (let i = 0; i < 8; i++) {
            if (typeof arr[i] !== 'number' || isNaN(arr[i])) return false;
        }
        // 端点必须覆盖 0 与 1，x 单调不减，y 保持在合理范围
        if (arr[0] !== 0 || arr[6] !== 1) return false;
        for (let i = 0; i < 4; i++) {
            if (arr[i * 2] > arr[(i + 1) * 2] + 1e-6) return false;
            if (arr[i * 2 + 1] < -0.001 || arr[i * 2 + 1] > 1.001) return false;
        }
        return true;
    }

    function isValidCurve(c) {
        if (!c || typeof c !== 'object') return false;
        return ['a', 'r', 'g', 'b'].every(function (ch) { return isValidCurveChannel(c[ch]); });
    }

    function loadCurve() {
        try {
            const s = localStorage.getItem('lumetri_filter_curve');
            if (s) {
                const d = JSON.parse(s);
                if (isValidCurve(d)) return d;
            }
        } catch (e) {}
        return defaultCurve();
    }
    function saveCurve() {
        try { localStorage.setItem('lumetri_filter_curve', JSON.stringify(curveData)); } catch (e) {}
    }

    let curveData = loadCurve();
    let activeChannel = 'a';
    let curveEditorDraw = null;

    function clamp01(x) { return x < 0 ? 0 : x > 1 ? 1 : x; }

    // 分段线性求值（控制点 x 固定等距，仅 y 可动）
    function curveEval(ch, v) {
        const pts = curveData[ch];
        const n = pts.length / 2;
        if (v <= pts[0]) return pts[1];
        for (let i = 0; i < n - 1; i++) {
            const x0 = pts[i * 2], y0 = pts[i * 2 + 1];
            const x1 = pts[(i + 1) * 2], y1 = pts[(i + 1) * 2 + 1];
            if (v >= x0 && v <= x1) {
                const t = x1 === x0 ? 0 : (v - x0) / (x1 - x0);
                return y0 + (y1 - y0) * t;
            }
        }
        return pts[(n - 1) * 2 + 1];
    }

    function buildCurveTexture() {
        const arr = new Uint8Array(256 * 4);
        for (let i = 0; i < 256; i++) {
            const v = i / 255;
            const r = clamp01(curveEval('r', v));
            const g = clamp01(curveEval('g', v));
            const b = clamp01(curveEval('b', v));
            const ra = clamp01(curveEval('a', r));
            const ga = clamp01(curveEval('a', g));
            const ba = clamp01(curveEval('a', b));
            arr[i * 4] = Math.round(ra * 255);
            arr[i * 4 + 1] = Math.round(ga * 255);
            arr[i * 4 + 2] = Math.round(ba * 255);
            arr[i * 4 + 3] = 255;
        }
        return arr;
    }

    function channelColor(ch) {
        return ch === 'r' ? '#ff5a5a' : ch === 'g' ? '#5aff7a' : ch === 'b' ? '#5a9bff' : '#ffffff';
    }

    function initCurveEditor() {
        const canvas = document.getElementById('curve-editor-canvas');
        if (!canvas || canvas._curveBound) return;
        canvas._curveBound = true;
        const ctx = canvas.getContext('2d');
        let dragging = -1;

        function draw() {
            const W = canvas.width, H = canvas.height;
            // 背景：像素层显式填充深色，不依赖 CSS var(--bg)（防止某些主题/父容器覆盖时变白）
            ctx.fillStyle = '#0a0e14';
            ctx.fillRect(0, 0, W, H);
            // 网格
            ctx.strokeStyle = 'rgba(255,255,255,0.14)';
            ctx.lineWidth = 1;
            ctx.beginPath();
            ctx.moveTo(W / 2, 0); ctx.lineTo(W / 2, H);
            ctx.moveTo(0, H / 2); ctx.lineTo(W, H / 2);
            ctx.stroke();

            const dispCh = activeChannel === 'a' ? 'r' : activeChannel;
            ctx.strokeStyle = channelColor(activeChannel);
            ctx.lineWidth = 2;
            ctx.beginPath();
            for (let i = 0; i <= 64; i++) {
                const v = i / 64;
                const y = 1 - curveEval(dispCh, v);
                const px = v * W, py = y * H;
                if (i === 0) ctx.moveTo(px, py); else ctx.lineTo(px, py);
            }
            ctx.stroke();

            const pts = curveData[activeChannel];
            for (let i = 0; i < pts.length / 2; i++) {
                const px = pts[i * 2] * W, py = (1 - pts[i * 2 + 1]) * H;
                ctx.fillStyle = activeChannel === 'a' ? '#fff' : channelColor(activeChannel);
                ctx.beginPath(); ctx.arc(px, py, 5, 0, Math.PI * 2); ctx.fill();
            }
        }

        function nearestPoint(clientX, clientY) {
            const rect = canvas.getBoundingClientRect();
            const x = (clientX - rect.left) / rect.width;
            const y = 1 - (clientY - rect.top) / rect.height;
            const pts = curveData[activeChannel];
            let best = -1, bd = 1e9;
            for (let i = 0; i < pts.length / 2; i++) {
                const dx = pts[i * 2] - x, dy = pts[i * 2 + 1] - y;
                const d = dx * dx + dy * dy;
                if (d < bd) { bd = d; best = i; }
            }
            return best;
        }

        canvas.addEventListener('pointerdown', function (e) {
            dragging = nearestPoint(e.clientX, e.clientY);
            canvas.setPointerCapture && canvas.setPointerCapture(e.pointerId);
        });
        canvas.addEventListener('pointermove', function (e) {
            if (dragging < 0) return;
            const rect = canvas.getBoundingClientRect();
            const y = 1 - (e.clientY - rect.top) / rect.height;
            const pts = curveData[activeChannel];
            const ny = Math.max(0, Math.min(1, y));
            pts[dragging * 2 + 1] = ny;
            if (activeChannel === 'a') {
                curveData.r[dragging * 2 + 1] = ny;
                curveData.g[dragging * 2 + 1] = ny;
                curveData.b[dragging * 2 + 1] = ny;
            }
            saveCurve();
            updateCurveTexture();
            draw();
        });
        canvas.addEventListener('pointerup', function () { dragging = -1; });

        curveEditorDraw = draw;
        draw();
    }

    function updateCurveTexture() {
        const arr = buildCurveTexture();
        if (typeof setCurveData === 'function') setCurveData(arr);
        const s = getFilterSettings();
        s.curveEnabled = true;
        if (!s.enabled) s.enabled = true;
        saveFilterSettings(s);
        applyFilter(s);
        const t = document.getElementById('f-curveEnabled');
        if (t) t.checked = true;
    }

    function setCurveChannel(ch) {
        activeChannel = ch;
        document.querySelectorAll('.xg-curve-channel').forEach(function (b) {
            b.classList.toggle('active', b.dataset.ch === ch);
        });
        if (curveEditorDraw) curveEditorDraw();
    }

    function resetCurve() {
        curveData = defaultCurve();
        saveCurve();
        updateCurveTexture();
        if (curveEditorDraw) curveEditorDraw();
    }

    // ===== 3D LUT（.cube）导入 =====
    let lutAtlasW = 0, lutAtlasH = 0;

    function clamp255(x) { x = x < 0 ? 0 : x > 255 ? 255 : x; return Math.round(x); }

    function buildLutAtlas(data, N) {
        const tilesPerRow = Math.ceil(Math.sqrt(N));
        const rows = Math.ceil(N / tilesPerRow);
        const w = tilesPerRow * N, h = rows * N;
        lutAtlasW = w; lutAtlasH = h;
        const arr = new Uint8Array(w * h * 4);
        for (let b = 0; b < N; b++) {
            const tx = (b % tilesPerRow) * N;
            const ty = Math.floor(b / tilesPerRow) * N;
            for (let g = 0; g < N; g++) {
                for (let r = 0; r < N; r++) {
                    const src = (r + g * N + b * N * N) * 3;
                    const rr = data[src], gg = data[src + 1], bb = data[src + 2];
                    const px = (ty + r) * w + (tx + g);
                    const di = px * 4;
                    arr[di] = clamp255(rr * 255);
                    arr[di + 1] = clamp255(gg * 255);
                    arr[di + 2] = clamp255(bb * 255);
                    arr[di + 3] = 255;
                }
            }
        }
        return arr;
    }

    function escapeHtml(s) {
        return String(s).replace(/[&<>"']/g, function (c) {
            return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c];
        });
    }

    function renderLutList(luts) {
        const el = document.getElementById('lut-list');
        if (!el) return;
        if (!luts.length) {
            el.innerHTML = '<div style="color:var(--text3);font-size:12px;padding:6px 0;">暂无已导入的 LUT，点击“导入 .cube”添加</div>';
            return;
        }
        el.innerHTML = luts.map(function (l) {
            return '<div class="xg-lut-item" onclick="FilterAdvanced.applyLutById(\'' + l.id + '\')">' +
                '<span class="xg-lut-name">' + escapeHtml(l.name) + '</span>' +
                '<span class="xg-lut-size">' + l.size + '³</span>' +
                '<button class="xg-mini-btn" onclick="event.stopPropagation();FilterAdvanced.deleteLut(\'' + l.id + '\')">删</button>' +
                '</div>';
        }).join('');
    }

    function loadLutList() {
        fetch('/api/video/filter/luts').then(function (r) { return r.json(); }).then(function (d) {
            if (d.success) renderLutList(d.luts || []);
        }).catch(function () {});
    }

    function applyLutById(id) {
        // v2（2026-09-29 P1）：data 接口改回二进制 tiled RGBA uint8（33³ 从 ~6.3MB
        // JSON 文本降到 153KB），尺寸在 X-Lut-Size/W/H 响应头；本函数按 Content-Type
        // 分支——octet-stream 直接 arrayBuffer→texImage2D 数据，不再走 buildLutAtlas；
        // JSON 只出现在错误响应（读 error 文本）。
        fetch('/api/video/filter/luts/' + id + '/data').then(function (r) {
            const ct = r.headers.get('Content-Type') || '';
            if (ct.indexOf('json') >= 0) {
                return r.json().then(function (d) {
                    if (!d.success) { alert('LUT 数据加载失败：' + (d.error || '')); return null; }
                    // 兜底（理论上不再出现）：旧 JSON 浮点数组路径
                    return { arr: buildLutAtlas(d.data, d.size), size: d.size, w: lutAtlasW, h: lutAtlasH };
                });
            }
            const size = parseInt(r.headers.get('X-Lut-Size'), 10);
            const w = parseInt(r.headers.get('X-Lut-W'), 10);
            const h = parseInt(r.headers.get('X-Lut-H'), 10);
            if (!size || !w || !h) throw new Error('LUT 二进制响应头缺失');
            return r.arrayBuffer().then(function (buf) {
                if (buf.byteLength !== w * h * 4) {
                    throw new Error('LUT 二进制长度不符：' + buf.byteLength + ' ≠ ' + (w * h * 4));
                }
                lutAtlasW = w; lutAtlasH = h;
                return { arr: new Uint8Array(buf), size: size, w: w, h: h };
            });
        }).then(function (o) {
            if (!o) return;
            if (typeof setLutData === 'function') setLutData(o.arr, o.w, o.h, o.size);
            const s = getFilterSettings();
            s.lutEnabled = true;
            s.lutId = id;
            s.lutBuiltin = false;
            if (!s.enabled) s.enabled = true;
            saveFilterSettings(s);
            applyFilter(s);
            const t = document.getElementById('f-lutEnabled');
            if (t) t.checked = true;
            // 清除内置 LUT 选中高亮
            updateActiveBuiltinLutHighlight();
        }).catch(function (e) { console.error(e); });
    }

    function handleLutFile(file) {
        if (!file) return;
        const fd = new FormData();
        fd.append('file', file);
        fetch('/api/video/filter/luts', { method: 'POST', body: fd })
            .then(function (r) { return r.json(); })
            .then(function (d) {
                if (!d.success) { alert('LUT 上传失败：' + (d.error || '')); return; }
                loadLutList();
                applyLutById(d.lut.id);
            })
            .catch(function (e) { console.error(e); alert('LUT 上传出错'); });
    }

    function deleteLut(id) {
        fetch('/api/video/filter/luts/' + id, { method: 'DELETE' })
            .then(function (r) { return r.json(); })
            .then(function (d) {
                if (d.success) renderLutList(d.luts || []);
                const s = getFilterSettings();
                if (s.lutId === id) {
                    s.lutEnabled = false;
                    s.lutId = null;
                    saveFilterSettings(s);
                    applyFilter(s);
                    const t = document.getElementById('f-lutEnabled');
                    if (t) t.checked = false;
                }
            }).catch(function () {});
    }

    function clearActiveLutTexture() {
        if (typeof clearLut === 'function') clearLut();
    }

    // ===== 内置参数化 LUT（预设可直接引用，无需用户导入 .cube）=====
    // 每个 LUT 由一组颜色变换函数定义；应用时在 N×N×N 网格上采样生成 3D LUT 图集并上传。
    function lutClamp(x) { return x < 0 ? 0 : x > 1 ? 1 : x; }
    function lutLum(r, g, b) { return 0.299 * r + 0.587 * g + 0.114 * b; }
    function lutMix(a, b, t) { return a + (b - a) * t; }
    function lutSmooth(e0, e1, x) {
        var t = (x - e0) / (e1 - e0);
        t = t < 0 ? 0 : t > 1 ? 1 : t;
        return t * t * (3 - 2 * t);
    }

    // ===== 通透光影：一级定调 LUT =====
    function __tgProfile(p) {
        var LUMA = [0.2126, 0.7152, 0.0722];
        function s2l(x) { return x <= 0.04045 ? x / 12.92 : Math.pow((x + 0.055) / 1.055, 2.4); }
        function l2s(x) { x = x < 0 ? 0 : x > 1 ? 1 : x;
            return x <= 0.0031308 ? x * 12.92 : 1.055 * Math.pow(x, 1 / 2.4) - 0.055; }
        function ss(e0, e1, x) { var t = (x - e0) / (e1 - e0 + 1e-9); t = t < 0 ? 0 : t > 1 ? 1 : t;
            return t * t * (3 - 2 * t); }
        function mix(a, b, t) { return a + (b - a) * t; }
        function bump(x, a, b, c, d) { return ss(a, b, x) * (1 - ss(c, d, x)); }
        function hrgb(h) { h = (((h % 360) + 360) % 360) / 360; var i = Math.floor(h * 6), f = h * 6 - i;
            var q = 1 - f, t = f;
            switch (i % 6) { case 0: return [1, t, 0]; case 1: return [q, 1, 0]; case 2: return [0, 1, t];
                case 3: return [0, q, 1]; case 4: return [t, 0, 1]; default: return [1, 0, q]; } }
        var t = (p.temp || 0) / 100, ti = (p.tint || 0) / 50;
        var wb = [1 + 0.22 * t - 0.05 * ti, 1 + 0.10 * ti, 1 - 0.22 * t + 0.05 * ti];
        var ev = Math.pow(2, (p.exposure || 0) / 100), veil = p.veil || 0;
        var st = p.shoulder_t, sk = p.shoulder_k, span = 1 - st, kn = 1 - Math.exp(-sk);
        var bl = p.black_lift || 0, g = p.mid_gamma || 1, sc = p.s_curve || 0;
        var hiC = hrgb(p.hi_hue || 0), shC = hrgb(p.sh_hue || 0);
        var hiS = p.hi_sat || 0, shS = p.sh_sat || 0, satS = p.sat_scale, vib = p.vib || 0;
        var k = p.skin || null;
        return function (r, gg, b) {
            var c = [s2l(r), s2l(gg), s2l(b)];
            for (var i = 0; i < 3; i++) c[i] *= wb[i] * ev;
            if (veil > 0) for (i = 0; i < 3; i++) c[i] = Math.max(c[i] - veil, 0) / (1 - veil);
            for (i = 0; i < 3; i++) if (c[i] > st) c[i] = st + span * (1 - Math.exp(-(c[i] - st) / span * sk)) / kn;
            if (bl > 0) for (i = 0; i < 3; i++) c[i] = c[i] * (1 - bl) + bl;
            for (i = 0; i < 3; i++) c[i] = l2s(c[i]);
            if (g !== 1) for (i = 0; i < 3; i++) c[i] = Math.pow(c[i], 1 / g);
            if (sc > 0) for (i = 0; i < 3; i++) c[i] = mix(c[i], c[i] * c[i] * (3 - 2 * c[i]), sc);
            var lum = c[0] * LUMA[0] + c[1] * LUMA[1] + c[2] * LUMA[2], m, tmp;
            if (hiS > 0) { m = ss(0.45, 0.95, lum);
                for (i = 0; i < 3; i++) c[i] = mix(c[i], mix(c[i], hiC[i] * lum, hiS), m); }
            if (shS > 0) { m = 1 - ss(0.05, 0.55, lum);
                for (i = 0; i < 3; i++) c[i] = mix(c[i], mix(c[i], shC[i] * lum, shS), m); }
            lum = c[0] * LUMA[0] + c[1] * LUMA[1] + c[2] * LUMA[2];
            for (i = 0; i < 3; i++) c[i] = mix(lum, c[i], satS);
            if (vib) { var mx = Math.max(c[0], c[1], c[2]), mn = Math.min(c[0], c[1], c[2]);
                var cur = (mx - mn) / Math.max(mx, 1e-4);
                tmp = c[0] * LUMA[0] + c[1] * LUMA[1] + c[2] * LUMA[2];
                for (i = 0; i < 3; i++) c[i] = mix(tmp, c[i], 1 + vib * (1 - cur)); }
            for (i = 0; i < 3; i++) c[i] = c[i] < 0 ? 0 : c[i] > 1 ? 1 : c[i];
            if (k) {
                var y = c[0] * LUMA[0] + c[1] * LUMA[1] + c[2] * LUMA[2];
                var cb = 0.5 + (c[2] - y) * 0.564, cr = 0.5 + (c[0] - y) * 0.713;
                var mk = bump(cb, k.cb0 || 0.33, k.cb1 || 0.40, k.cb2 || 0.50, k.cb3 || 0.56)
                       * bump(cr, k.cr0 || 0.50, k.cr1 || 0.54, k.cr2 || 0.64, k.cr3 || 0.70)
                       * ss(0.14, 0.26, y) * k.mask;
                var wgt = [1 + k.warm, 1 - k.warm * 0.35, 1 - k.warm * 0.9];
                var adj = [c[0] * wgt[0], c[1] * wgt[1], c[2] * wgt[2]];
                var lf = k.lift * ss(0.2, 0.75, y);
                for (i = 0; i < 3; i++) adj[i] += lf;
                var al = adj[0] * LUMA[0] + adj[1] * LUMA[1] + adj[2] * LUMA[2];
                for (i = 0; i < 3; i++) {
                    adj[i] = mix(al, adj[i], 1 - k.desat);
                    adj[i] = adj[i] < 0 ? 0 : adj[i] > 1 ? 1 : adj[i];
                    c[i] = mix(c[i], adj[i], mk);
                }
            }
            for (i = 0; i < 3; i++) c[i] = c[i] < 0 ? 0 : c[i] > 1 ? 1 : c[i];
            return c;
        };
    }

    const BUILTIN_LUTS = {
        tg_clear: {          // 通透光影
            name: '通透自然 Clear', size: 33,
            fn: __tgProfile({"temp": 0, "tint": 0, "exposure": 0, "veil": 0.018, "shoulder_t": 0.78, "shoulder_k": 3.0, "black_lift": 0.004, "mid_gamma": 1.0, "s_curve": 0.22, "hi_hue": 42, "hi_sat": 0.05, "sh_hue": 210, "sh_sat": 0.05, "sat_scale": 1.0, "vib": 0.2, "skin": {"lift": 0.025, "warm": 0.02, "desat": 0.03, "mask": 0.9}})
        },
        tg_cream: {          // 通透光影
            name: '奶油柔光 Cream', size: 33,
            fn: __tgProfile({"temp": 6, "tint": 4, "exposure": 3, "veil": 0.012, "shoulder_t": 0.72, "shoulder_k": 2.6, "black_lift": 0.007, "mid_gamma": 1.08, "s_curve": 0.16, "hi_hue": 35, "hi_sat": 0.075, "sh_hue": 25, "sh_sat": 0.03, "sat_scale": 0.96, "vib": 0.22, "skin": {"lift": 0.05, "warm": 0.03, "desat": 0.08, "mask": 1.0}})
        },
        tg_jp: {          // 通透光影
            name: '日系清透 Japanese', size: 33,
            fn: __tgProfile({"temp": -5, "tint": 0, "exposure": 2, "veil": 0.018, "shoulder_t": 0.8, "shoulder_k": 3.4, "black_lift": 0.01, "mid_gamma": 1.06, "s_curve": 0.2, "hi_hue": 45, "hi_sat": 0.03, "sh_hue": 215, "sh_sat": 0.09, "sat_scale": 0.97, "vib": 0.2, "skin": {"lift": 0.04, "warm": 0.015, "desat": 0.05, "mask": 0.9}})
        },
        tg_night: {          // 通透光影
            name: '暗部透亮 Night', size: 33,
            fn: __tgProfile({"temp": 2, "tint": 0, "exposure": 4, "veil": 0.026, "shoulder_t": 0.74, "shoulder_k": 2.8, "black_lift": 0.006, "mid_gamma": 1.14, "s_curve": 0.24, "hi_hue": 38, "hi_sat": 0.06, "sh_hue": 212, "sh_sat": 0.12, "sat_scale": 0.98, "vib": 0.22, "skin": {"lift": 0.04, "warm": 0.02, "desat": 0.06, "mask": 1.0}})
        },
        warm_film: {
            name: '暖调胶片', size: 33,
            fn: function (r, g, b) {
                return [lutClamp(r * 1.05 + 0.015), lutClamp(g * 1.0 + 0.004), lutClamp(b * 0.92 - 0.012)];
            }
        },
        cool_beauty: {
            name: '冷调透亮', size: 33,
            fn: function (r, g, b) {
                return [lutClamp(r * 0.95), lutClamp(g * 1.0 + 0.006), lutClamp(b * 1.05 + 0.012)];
            }
        },
        vintage_faded: {
            name: '复古褪色', size: 33,
            fn: function (r, g, b) {
                var l = lutLum(r, g, b);
                r = lutMix(r, l, 0.18); g = lutMix(g, l, 0.18); b = lutMix(b, l, 0.18);
                return [lutClamp(r * 1.03 + 0.022), lutClamp(g * 1.0 + 0.008), lutClamp(b * 0.95 - 0.004)];
            }
        },
        teal_orange: {
            name: '青橙电影', size: 33,
            fn: function (r, g, b) {
                var l = lutLum(r, g, b);
                var sh = 1 - lutSmooth(0.0, 0.5, l);
                var hi = lutSmooth(0.5, 1.0, l);
                r = r * (1 + 0.08 * hi - 0.06 * sh);
                g = g * (1 + 0.02 * hi + 0.02 * sh);
                b = b * (1 - 0.06 * hi + 0.08 * sh);
                return [lutClamp(r), lutClamp(g), lutClamp(b)];
            }
        },
        peach: {
            name: '蜜桃粉嫩', size: 33,
            fn: function (r, g, b) {
                var l = lutLum(r, g, b);
                var mid = 1 - Math.abs(l - 0.5) * 2;
                return [lutClamp(r * 1.04 + 0.02 + 0.03 * mid), lutClamp(g * 1.0 + 0.008), lutClamp(b * 0.96 - 0.012)];
            }
        },
        cool_mint: {
            name: '薄荷冷调', size: 33,
            fn: function (r, g, b) {
                return [lutClamp(r * 0.96), lutClamp(g * 1.02 + 0.006), lutClamp(b * 1.04 + 0.004)];
            }
        },
        neutral_contrast: {
            name: '中性硬调', size: 33,
            fn: function (r, g, b) {
                function f(x) { return lutClamp((x - 0.5) * 1.12 + 0.5); }
                return [lutClamp(f(r) * 1.02), lutClamp(f(g)), lutClamp(f(b) * 0.98)];
            }
        },
        matte: {
            name: '哑光柔化', size: 33,
            fn: function (r, g, b) {
                function f(x) { return x < 0.5 ? x + 0.03 : x * 0.92 + 0.02; }
                return [lutClamp(f(r) + 0.01), lutClamp(f(g)), lutClamp(f(b))];
            }
        },
        soft_portrait: {
            name: '柔肤暖调', size: 33,
            fn: function (r, g, b) {
                // 奶油白肤：暗部微微提亮、整体暖调偏移、高光柔和
                var l = lutLum(r, g, b);
                var lift = (1 - l) * 0.04;
                return [lutClamp(r + lift + 0.014), lutClamp(g + lift + 0.005), lutClamp(b + lift - 0.010)];
            }
        },
        // ===== 新增 LUT（2026-08-14）=====
        hollywood: {
            name: '好莱坞大片', size: 33,
            fn: function (r, g, b) {
                // 强对比 + 青橙分区：冷阴影 + 暖高光
                var l = lutLum(r, g, b);
                var sh = 1 - lutSmooth(0.0, 0.4, l);
                var hi = lutSmooth(0.5, 1.0, l);
                var f = function (x) { return (x - 0.5) * 1.15 + 0.5; };
                return [lutClamp(f(r) * (1 + 0.06 * hi) - 0.02 * sh), lutClamp(f(g) * 0.96), lutClamp(f(b) * (1 - 0.08 * hi) + 0.02 * sh)];
            }
        },
        bleach_bypass: {
            name: '漂白过曝', size: 33,
            fn: function (r, g, b) {
                // 高对比、低饱和度、金属质感
                var l = lutLum(r, g, b);
                var f = function (x) { return (x - 0.5) * 1.25 + 0.5; };
                return [lutClamp(lutMix(f(r), l, 0.35)), lutClamp(lutMix(f(g), l, 0.35)), lutClamp(lutMix(f(b), l, 0.35))];
            }
        },
        golden_hour: {
            name: '黄金时刻', size: 33,
            fn: function (r, g, b) {
                // 暖金色高光、琥珀阴影
                var l = lutLum(r, g, b);
                var hi = lutSmooth(0.4, 1.0, l);
                return [lutClamp(r * 1.06 + 0.025 + 0.03 * hi), lutClamp(g * 1.02 + 0.006), lutClamp(b * 0.88 - 0.008)];
            }
        },
        cinematic_cold: {
            name: '冷调电影', size: 33,
            fn: function (r, g, b) {
                // 冷蓝调、去暖、暗部偏蓝
                var l = lutLum(r, g, b);
                var sh = 1 - lutSmooth(0.0, 0.5, l);
                return [lutClamp(r * 0.92 - 0.005), lutClamp(g * 0.97 + 0.002), lutClamp(b * 1.08 + 0.015 + 0.02 * sh)];
            }
        },
        forest_green: {
            name: '森系绿调', size: 33,
            fn: function (r, g, b) {
                // 绿色暗部、暖棕高光、自然大地
                var l = lutLum(r, g, b);
                var hi = lutSmooth(0.5, 1.0, l);
                return [lutClamp(r * 0.98 + 0.01 * hi), lutClamp(g * 1.06 + 0.005), lutClamp(b * 0.92 + 0.008)];
            }
        },
        pastel_dream: {
            name: '梦幻粉彩', size: 33,
            fn: function (r, g, b) {
                // 低对比、柔和粉彩、高光泛白
                var l = lutLum(r, g, b);
                var fade = 0.12;
                return [lutClamp(lutMix(r, 0.5, fade) * 1.02 + 0.015), lutClamp(lutMix(g, 0.5, fade) * 1.0 + 0.005), lutClamp(lutMix(b, 0.5, fade) * 0.98)];
            }
        },
        moody_dark: {
            name: '暗调情绪', size: 33,
            fn: function (r, g, b) {
                // 压暗、冷阴影、高光保留
                var l = lutLum(r, g, b);
                var f = function (x) { return x < 0.5 ? x * 0.82 : x * 0.92 + 0.035; };
                return [lutClamp(f(r) - 0.01), lutClamp(f(g) - 0.005), lutClamp(f(b) + 0.015)];
            }
        },
        vintage_kodachrome: {
            name: '复古柯达', size: 33,
            fn: function (r, g, b) {
                // 暖红偏色、暗部青绿、经典胶片
                var l = lutLum(r, g, b);
                var sh = 1 - lutSmooth(0.0, 0.45, l);
                return [lutClamp(r * 1.08 + 0.02 + 0.01 * sh), lutClamp(g * 1.0 - 0.005), lutClamp(b * 0.90 - 0.015 + 0.02 * sh)];
            }
        },
        fuji_pro: {
            name: '富士胶片', size: 33,
            fn: function (r, g, b) {
                // 肤色柔和、暗部青绿、日系胶片
                var l = lutLum(r, g, b);
                var sh = 1 - lutSmooth(0.0, 0.4, l);
                return [lutClamp(r * 1.02 + 0.008), lutClamp(g * 1.01 + 0.004), lutClamp(b * 0.96 + 0.012 + 0.015 * sh)];
            }
        },
        cross_process: {
            name: '交叉冲印', size: 33,
            fn: function (r, g, b) {
                // 高对比、偏色（红/黄高光、蓝阴影）
                var l = lutLum(r, g, b);
                var hi = lutSmooth(0.5, 1.0, l);
                var sh = 1 - lutSmooth(0.0, 0.45, l);
                return [lutClamp(r * 1.12 + 0.015 * hi), lutClamp(g * 0.96 + 0.005 * hi - 0.01 * sh), lutClamp(b * 0.88 + 0.025 * sh)];
            }
        },
        summer_vibes: {
            name: '夏日活力', size: 33,
            fn: function (r, g, b) {
                // 暖调鲜艳、对比适中、适合户外
                return [lutClamp(r * 1.06 + 0.008), lutClamp(g * 1.02 + 0.004), lutClamp(b * 0.94)];
            }
        },
        noir: {
            name: '黑白电影', size: 33,
            fn: function (r, g, b) {
                // 经典黑白 + 轻微暖调
                var l = lutLum(r, g, b);
                var f = function (x) { return (x - 0.5) * 1.1 + 0.5; };
                return [lutClamp(f(l) * 1.01), lutClamp(f(l) * 0.99), lutClamp(f(l) * 0.97)];
            }
        },
        // ===== 第二批次：电影感与胶片质感 =====
        cinematic_contrast: {
            name: '电影级对比', size: 33,
            fn: function (r, g, b) {
                // S 曲线对比度 + 暗部偏青、高光偏暖
                var l = lutLum(r, g, b);
                var f = function (x) {
                    x = lutClamp(x);
                    if (x < 0.5) return 0.5 * Math.pow(2 * x, 1.25);
                    return 1 - 0.5 * Math.pow(2 * (1 - x), 1.25);
                };
                var sh = 1 - lutSmooth(0.0, 0.35, l);
                var hi = lutSmooth(0.65, 1.0, l);
                return [
                    lutClamp(f(r) * (1 + 0.05 * hi) + 0.005 * sh),
                    lutClamp(f(g) * 0.985),
                    lutClamp(f(b) * (1 - 0.04 * hi) + 0.015 * sh)
                ];
            }
        },
        film_stock: {
            name: '胶片质感', size: 33,
            fn: function (r, g, b) {
                // 经典胶片：柔和肩、暗部泛色、轻微饱和度下降
                var l = lutLum(r, g, b);
                // 高光滚降（肩部）
                var shoulder = lutSmooth(0.75, 1.0, l);
                var lift = (1 - l) * 0.025; // 暗部提亮
                var sat = 0.92; // 略降饱和
                r = lutMix(r, l, 1 - sat) * (1 - 0.04 * shoulder) + lift + 0.012;
                g = lutMix(g, l, 1 - sat) * (1 - 0.02 * shoulder) + lift + 0.004;
                b = lutMix(b, l, 1 - sat) * (1 - 0.06 * shoulder) + lift - 0.008;
                // 暗部偏青绿
                var sh = 1 - lutSmooth(0.0, 0.3, l);
                g += 0.008 * sh;
                b += 0.012 * sh;
                return [lutClamp(r), lutClamp(g), lutClamp(b)];
            }
        },
        davinci_teal: {
            name: '达芬奇青橙', size: 33,
            fn: function (r, g, b) {
                // 专业级青橙调色：阴影青色、高光暖色、皮肤保留
                var l = lutLum(r, g, b);
                var sh = 1 - lutSmooth(0.0, 0.45, l);
                var hi = lutSmooth(0.55, 1.0, l);
                var mid = lutSmooth(0.25, 0.75, l);
                // 对比曲线
                var f = function (x) {
                    x = lutClamp(x);
                    if (x < 0.5) return 0.5 * Math.pow(2 * x, 1.15);
                    return 1 - 0.5 * Math.pow(2 * (1 - x), 1.15);
                };
                var rr = f(r), gg = f(g), bb = f(b);
                // 阴影偏青蓝
                rr -= 0.035 * sh;
                gg += 0.01 * sh;
                bb += 0.04 * sh;
                // 高光偏暖橙
                rr += 0.04 * hi;
                gg += 0.01 * hi;
                bb -= 0.03 * hi;
                // 中间调微增饱和
                var lum2 = lutLum(rr, gg, bb);
                var satBoost = 0.08 * mid;
                rr = lutMix(lum2, rr, 1 + satBoost);
                gg = lutMix(lum2, gg, 1 + satBoost);
                bb = lutMix(lum2, bb, 1 + satBoost);
                return [lutClamp(rr), lutClamp(gg), lutClamp(bb)];
            }
        },
        anamorphic: {
            name: '变形宽银幕', size: 33,
            fn: function (r, g, b) {
                // 宽银幕电影感：暖高光、冷阴影、柔焦高光、高对比
                var l = lutLum(r, g, b);
                var hi = lutSmooth(0.6, 1.0, l);
                var sh = 1 - lutSmooth(0.0, 0.35, l);
                // 强对比
                var f = function (x) {
                    x = lutClamp(x);
                    if (x < 0.5) return 0.5 * Math.pow(2 * x, 1.3);
                    return 1 - 0.5 * Math.pow(2 * (1 - x), 1.3);
                };
                var rr = f(r), gg = f(g), bb = f(b);
                // 高光偏暖金
                rr += 0.06 * hi;
                gg += 0.03 * hi;
                bb -= 0.02 * hi;
                // 阴影偏蓝紫
                rr -= 0.015 * sh;
                gg -= 0.01 * sh;
                bb += 0.035 * sh;
                // 高光柔化（轻微滚降）
                var hl = lutSmooth(0.85, 1.0, l);
                rr = lutMix(rr, rr * 0.92 + 0.05, hl * 0.5);
                gg = lutMix(gg, gg * 0.95 + 0.03, hl * 0.5);
                bb = lutMix(bb, bb * 0.97 + 0.02, hl * 0.5);
                return [lutClamp(rr), lutClamp(gg), lutClamp(bb)];
            }
        },
        // ===== 人像美肤系列 =====
        beauty_glow: {
            name: '美颜柔光', size: 33,
            fn: function (r, g, b) {
                // 奶油肌：整体提亮、柔化对比、暖粉调、高光发光
                var l = lutLum(r, g, b);
                // 低对比 + 暗部提亮（暗部提得更多）
                var lift = (1 - l) * 0.06 + 0.02;
                var f = function (x) { return x * 0.88 + lift; };
                var rr = f(r), gg = f(g), bb = f(b);
                // 暖粉肤色偏移
                rr += 0.018;
                gg += 0.004;
                bb -= 0.01;
                // 高光柔和发光（milky highlights）
                var hi = lutSmooth(0.7, 1.0, l);
                rr = lutMix(rr, 0.95, hi * 0.15);
                gg = lutMix(gg, 0.92, hi * 0.12);
                bb = lutMix(bb, 0.9, hi * 0.1);
                // 中间调微提饱和保肤色
                var mid = lutSmooth(0.2, 0.7, l);
                var lum2 = lutLum(rr, gg, bb);
                rr = lutMix(lum2, rr, 1 + 0.05 * mid);
                gg = lutMix(lum2, gg, 1 + 0.05 * mid);
                bb = lutMix(lum2, bb, 1 + 0.05 * mid);
                return [lutClamp(rr), lutClamp(gg), lutClamp(bb)];
            }
        },
        fair_skin: {
            name: '冷白肌肤', size: 33,
            fn: function (r, g, b) {
                // 冷白皮：整体偏冷、降低红色、提亮、轻微去饱和
                var l = lutLum(r, g, b);
                var lift = (1 - l) * 0.035 + 0.015;
                var rr = r * 0.96 + lift;
                var gg = g * 0.99 + lift;
                var bb = b * 1.02 + lift + 0.008;
                // 降低红色通道的饱和度（去红血丝）
                var redBoost = lutSmooth(0.3, 0.75, r) * lutSmooth(0.1, 0.6, l);
                rr -= 0.03 * redBoost;
                gg += 0.008 * redBoost;
                bb += 0.012 * redBoost;
                // 轻微整体去饱和
                var lum2 = lutLum(rr, gg, bb);
                rr = lutMix(rr, lum2, 0.1);
                gg = lutMix(gg, lum2, 0.1);
                bb = lutMix(bb, lum2, 0.1);
                return [lutClamp(rr), lutClamp(gg), lutClamp(bb)];
            }
        },
        warm_portrait: {
            name: '暖调人像', size: 33,
            fn: function (r, g, b) {
                // 温暖人像：琥珀色调、柔和对比、奶油高光
                var l = lutLum(r, g, b);
                var f = function (x) {
                    x = lutClamp(x);
                    if (x < 0.5) return 0.5 * Math.pow(2 * x, 0.9);
                    return 1 - 0.5 * Math.pow(2 * (1 - x), 1.1);
                };
                var rr = f(r), gg = f(g), bb = f(b);
                // 整体暖调
                rr += 0.025;
                gg += 0.008;
                bb -= 0.02;
                // 高光奶油金
                var hi = lutSmooth(0.65, 1.0, l);
                rr += 0.035 * hi;
                gg += 0.02 * hi;
                bb += 0.005 * hi;
                // 暗部微暖
                var sh = 1 - lutSmooth(0.0, 0.3, l);
                rr += 0.01 * sh;
                return [lutClamp(rr), lutClamp(gg), lutClamp(bb)];
            }
        },
        // ===== 季节与氛围 =====
        autumn_leaves: {
            name: '秋叶金黄', size: 33,
            fn: function (r, g, b) {
                // 秋天：金黄橙红、暖调浓郁、暗部加深
                var l = lutLum(r, g, b);
                var f = function (x) {
                    x = lutClamp(x);
                    if (x < 0.5) return 0.5 * Math.pow(2 * x, 1.1);
                    return 1 - 0.5 * Math.pow(2 * (1 - x), 0.9);
                };
                var rr = f(r) * 1.08 + 0.02;
                var gg = f(g) * 1.02 + 0.01;
                var bb = f(b) * 0.85 - 0.015;
                // 绿色向黄色偏移（秋叶效果）
                var greenArea = lutSmooth(0.2, 0.7, g) * (1 - lutSmooth(0.5, 0.9, r));
                rr += 0.04 * greenArea;
                gg -= 0.01 * greenArea;
                return [lutClamp(rr), lutClamp(gg), lutClamp(bb)];
            }
        },
        winter_cool: {
            name: '冬日冷调', size: 33,
            fn: function (r, g, b) {
                // 冬天：冷蓝冰调、高对比、轻微去饱和
                var l = lutLum(r, g, b);
                var f = function (x) {
                    x = lutClamp(x);
                    if (x < 0.5) return 0.5 * Math.pow(2 * x, 1.2);
                    return 1 - 0.5 * Math.pow(2 * (1 - x), 1.2);
                };
                var rr = f(r) * 0.9 - 0.01;
                var gg = f(g) * 0.96;
                var bb = f(b) * 1.08 + 0.02;
                // 阴影偏蓝
                var sh = 1 - lutSmooth(0.0, 0.4, l);
                bb += 0.025 * sh;
                // 整体去饱和
                var lum2 = lutLum(rr, gg, bb);
                rr = lutMix(rr, lum2, 0.15);
                gg = lutMix(gg, lum2, 0.15);
                bb = lutMix(bb, lum2, 0.15);
                return [lutClamp(rr), lutClamp(gg), lutClamp(bb)];
            }
        },
        spring_fresh: {
            name: '春日清新', size: 33,
            fn: function (r, g, b) {
                // 春天：嫩绿粉花、明亮通透、低对比
                var l = lutLum(r, g, b);
                var lift = (1 - l) * 0.05;
                var rr = r * 0.98 + lift + 0.01;
                var gg = g * 1.04 + lift + 0.005;
                var bb = b * 1.0 + lift + 0.01;
                // 绿色更鲜嫩
                var greenArea = lutSmooth(0.25, 0.7, g) * (1 - lutSmooth(0.4, 0.8, r));
                gg += 0.03 * greenArea;
                bb += 0.015 * greenArea;
                // 粉色点缀（红色偏粉）
                var pinkArea = lutSmooth(0.3, 0.7, r) * lutSmooth(0.2, 0.6, l);
                bb += 0.02 * pinkArea;
                // 低对比、提亮
                var f = function (x) { return x * 0.9 + 0.05; };
                return [lutClamp(f(rr)), lutClamp(f(gg)), lutClamp(f(bb))];
            }
        },
        sunset_glow: {
            name: '日落余晖', size: 33,
            fn: function (r, g, b) {
                // 日落：橙红金、温暖浓郁、长阴影
                var l = lutLum(r, g, b);
                var f = function (x) {
                    x = lutClamp(x);
                    if (x < 0.5) return 0.5 * Math.pow(2 * x, 1.15);
                    return 1 - 0.5 * Math.pow(2 * (1 - x), 0.85);
                };
                var rr = f(r) * 1.12 + 0.03;
                var gg = f(g) * 1.0 + 0.015;
                var bb = f(b) * 0.82 - 0.02;
                // 高光偏金
                var hi = lutSmooth(0.6, 1.0, l);
                rr += 0.04 * hi;
                gg += 0.03 * hi;
                // 阴影偏深红
                var sh = 1 - lutSmooth(0.0, 0.35, l);
                rr += 0.015 * sh;
                bb -= 0.01 * sh;
                return [lutClamp(rr), lutClamp(gg), lutClamp(bb)];
            }
        },
        // ===== 创意风格 =====
        dreamy_glow: {
            name: '梦幻光晕', size: 33,
            fn: function (r, g, b) {
                // 梦幻：柔焦高光、低对比、粉紫调、发光感
                var l = lutLum(r, g, b);
                // 低对比 + 整体提亮
                var f = function (x) { return x * 0.82 + 0.08; };
                var rr = f(r), gg = f(g), bb = f(b);
                // 粉紫调
                rr += 0.02;
                gg += 0.005;
                bb += 0.02;
                // 高光柔化发光
                var hi = lutSmooth(0.6, 1.0, l);
                var glow = 0.85 + 0.15 * l;
                rr = lutMix(rr, glow, hi * 0.35);
                gg = lutMix(gg, glow * 0.95, hi * 0.3);
                bb = lutMix(bb, glow * 0.9, hi * 0.35);
                // 整体去饱和
                var lum2 = lutLum(rr, gg, bb);
                rr = lutMix(rr, lum2, 0.12);
                gg = lutMix(gg, lum2, 0.12);
                bb = lutMix(bb, lum2, 0.12);
                return [lutClamp(rr), lutClamp(gg), lutClamp(bb)];
            }
        },
        high_key: {
            name: '高调明亮', size: 33,
            fn: function (r, g, b) {
                // 高调：整体提亮、低对比、干净通透
                var l = lutLum(r, g, b);
                var f = function (x) {
                    x = lutClamp(x);
                    return Math.pow(x, 0.75) * 0.9 + 0.06;
                };
                var rr = f(r), gg = f(g), bb = f(b);
                // 阴影偏冷
                var sh = 1 - lutSmooth(0.0, 0.35, l);
                bb += 0.015 * sh;
                // 极亮区柔化
                var hi = lutSmooth(0.85, 1.0, l);
                rr = lutMix(rr, 0.98, hi * 0.4);
                gg = lutMix(gg, 0.98, hi * 0.4);
                bb = lutMix(bb, 0.98, hi * 0.4);
                return [lutClamp(rr), lutClamp(gg), lutClamp(bb)];
            }
        },
        low_key: {
            name: '低调暗调', size: 33,
            fn: function (r, g, b) {
                // 低调：压暗、高对比、聚光感
                var l = lutLum(r, g, b);
                var f = function (x) {
                    x = lutClamp(x);
                    return Math.pow(x, 1.4) * 0.95;
                };
                var rr = f(r), gg = f(g), bb = f(b);
                // 暗部偏冷蓝
                var sh = 1 - lutSmooth(0.0, 0.4, l);
                rr -= 0.015 * sh;
                bb += 0.02 * sh;
                // 中间调微暖
                var mid = lutSmooth(0.3, 0.7, l);
                rr += 0.01 * mid;
                return [lutClamp(rr), lutClamp(gg), lutClamp(bb)];
            }
        },
        polaroid: {
            name: '宝丽来', size: 33,
            fn: function (r, g, b) {
                // 宝丽来：偏绿黄、低对比、暗部偏紫、复古拍立得
                var l = lutLum(r, g, b);
                // 低对比
                var f = function (x) { return x * 0.85 + 0.07; };
                var rr = f(r), gg = f(g), bb = f(b);
                // 整体偏黄绿
                rr *= 0.98;
                gg *= 1.02;
                bb *= 0.94;
                // 暗部偏紫
                var sh = 1 - lutSmooth(0.0, 0.4, l);
                rr += 0.015 * sh;
                bb += 0.02 * sh;
                gg -= 0.008 * sh;
                // 高光偏黄
                var hi = lutSmooth(0.7, 1.0, l);
                rr += 0.02 * hi;
                gg += 0.015 * hi;
                // 去饱和
                var lum2 = lutLum(rr, gg, bb);
                rr = lutMix(rr, lum2, 0.2);
                gg = lutMix(gg, lum2, 0.2);
                bb = lutMix(bb, lum2, 0.2);
                return [lutClamp(rr), lutClamp(gg), lutClamp(bb)];
            }
        },
        infrared: {
            name: '红外效果', size: 33,
            fn: function (r, g, b) {
                // 红外摄影：植物变白、天空深蓝、梦幻感
                var l = lutLum(r, g, b);
                // 绿色通道映射到亮度（模拟红外对植物的响应）
                var ir = g * 0.6 + r * 0.3 + b * 0.1;
                // 植物（高绿区域）变白
                var plant = lutSmooth(0.25, 0.75, g) * (1 - lutSmooth(0.5, 0.85, r));
                // 天空（高蓝低绿）变深蓝
                var sky = lutSmooth(0.3, 0.8, b) * (1 - lutSmooth(0.3, 0.7, g));
                var rr = ir * 0.9 + 0.05;
                var gg = ir * 0.85 + 0.03;
                var bb = ir * 0.95 + 0.04;
                // 植物区域提亮变白
                rr += 0.25 * plant;
                gg += 0.22 * plant;
                bb += 0.18 * plant;
                // 天空区域加深变蓝
                rr -= 0.15 * sky;
                gg -= 0.1 * sky;
                bb += 0.1 * sky;
                // 整体轻微洋红调
                rr += 0.015;
                bb += 0.015;
                return [lutClamp(rr), lutClamp(gg), lutClamp(bb)];
            }
        },
        // ===== 增强风格 =====
        contrast_pop: {
            name: '对比增强', size: 33,
            fn: function (r, g, b) {
                // 强对比：S 曲线、色彩更浓郁
                var f = function (x) {
                    x = lutClamp(x);
                    if (x < 0.5) return 0.5 * Math.pow(2 * x, 1.35);
                    return 1 - 0.5 * Math.pow(2 * (1 - x), 1.35);
                };
                var l = lutLum(r, g, b);
                var rr = f(r), gg = f(g), bb = f(b);
                // 微提饱和
                rr = lutMix(l, rr, 1.1);
                gg = lutMix(l, gg, 1.1);
                bb = lutMix(l, bb, 1.1);
                return [lutClamp(rr), lutClamp(gg), lutClamp(bb)];
            }
        },
        saturated_vivid: {
            name: '鲜艳浓郁', size: 33,
            fn: function (r, g, b) {
                // 高饱和：色彩浓郁但不过曝、轻微对比
                var l = lutLum(r, g, b);
                var f = function (x) {
                    x = lutClamp(x);
                    if (x < 0.5) return 0.5 * Math.pow(2 * x, 1.08);
                    return 1 - 0.5 * Math.pow(2 * (1 - x), 1.08);
                };
                var rr = f(r), gg = f(g), bb = f(b);
                // 提高饱和度（保持亮度）
                var satBoost = 1.25;
                rr = lutMix(l, rr, satBoost);
                gg = lutMix(l, gg, satBoost);
                bb = lutMix(l, bb, satBoost);
                // 高亮度区轻微压回防止过饱和
                var hi = lutSmooth(0.75, 1.0, l);
                rr = lutMix(rr, l, hi * 0.2);
                gg = lutMix(gg, l, hi * 0.2);
                bb = lutMix(bb, l, hi * 0.2);
                return [lutClamp(rr), lutClamp(gg), lutClamp(bb)];
            }
        },
        cyberpunk: {
            name: '赛博朋克', size: 33,
            fn: function (r, g, b) {
                // 赛博朋克：霓虹紫青、高对比、暗部深
                var l = lutLum(r, g, b);
                var f = function (x) {
                    x = lutClamp(x);
                    if (x < 0.5) return 0.5 * Math.pow(2 * x, 1.3);
                    return 1 - 0.5 * Math.pow(2 * (1 - x), 1.15);
                };
                var rr = f(r), gg = f(g), bb = f(b);
                // 阴影偏洋红紫
                var sh = 1 - lutSmooth(0.0, 0.4, l);
                rr += 0.03 * sh;
                bb += 0.04 * sh;
                gg -= 0.015 * sh;
                // 高光偏青
                var hi = lutSmooth(0.6, 1.0, l);
                rr -= 0.02 * hi;
                gg += 0.015 * hi;
                bb += 0.025 * hi;
                // 中高亮度区提饱和
                var midHi = lutSmooth(0.3, 0.85, l);
                var lum2 = lutLum(rr, gg, bb);
                rr = lutMix(lum2, rr, 1 + 0.15 * midHi);
                gg = lutMix(lum2, gg, 1 + 0.15 * midHi);
                bb = lutMix(lum2, bb, 1 + 0.15 * midHi);
                return [lutClamp(rr), lutClamp(gg), lutClamp(bb)];
            }
        },
        wes_anderson: {
            name: '韦斯安德森', size: 33,
            fn: function (r, g, b) {
                // 韦斯安德森风格：柔和粉彩、对称构图色调、暖粉 + 浅蓝
                var l = lutLum(r, g, b);
                // 低对比 + 柔和
                var f = function (x) {
                    x = lutClamp(x);
                    return x * 0.82 + 0.08;
                };
                var rr = f(r), gg = f(g), bb = f(b);
                // 暖粉调
                rr += 0.025;
                gg += 0.008;
                bb += 0.005;
                // 蓝色区域变柔和浅蓝
                var blueArea = lutSmooth(0.3, 0.7, b) * (1 - lutSmooth(0.4, 0.7, r));
                rr -= 0.02 * blueArea;
                gg += 0.01 * blueArea;
                bb += 0.015 * blueArea;
                // 绿色偏黄（橄榄绿）
                var greenArea = lutSmooth(0.25, 0.65, g) * (1 - lutSmooth(0.4, 0.75, r));
                rr += 0.02 * greenArea;
                gg -= 0.01 * greenArea;
                // 去饱和
                var lum2 = lutLum(rr, gg, bb);
                rr = lutMix(rr, lum2, 0.15);
                gg = lutMix(gg, lum2, 0.15);
                bb = lutMix(bb, lum2, 0.15);
                return [lutClamp(rr), lutClamp(gg), lutClamp(bb)];
            }
        },
        night_city: {
            name: '夜景都市', size: 33,
            fn: function (r, g, b) {
                // 夜景：压暗暗部、保留高光、霓虹感、冷调
                var l = lutLum(r, g, b);
                var f = function (x) {
                    x = lutClamp(x);
                    return Math.pow(x, 1.2);
                };
                var rr = f(r), gg = f(g), bb = f(b);
                // 暗部偏深蓝
                var sh = 1 - lutSmooth(0.0, 0.5, l);
                rr -= 0.02 * sh;
                gg -= 0.01 * sh;
                bb += 0.03 * sh;
                // 光源（高光）偏暖
                var hi = lutSmooth(0.7, 1.0, l);
                rr += 0.02 * hi;
                gg += 0.008 * hi;
                // 高光区饱和
                var lum2 = lutLum(rr, gg, bb);
                rr = lutMix(lum2, rr, 1 + 0.1 * hi);
                gg = lutMix(lum2, gg, 1 + 0.1 * hi);
                bb = lutMix(lum2, bb, 1 + 0.1 * hi);
                return [lutClamp(rr), lutClamp(gg), lutClamp(bb)];
            }
        },
        ocean_deep: {
            name: '深海蓝调', size: 33,
            fn: function (r, g, b) {
                // 深海：浓郁蓝绿、暗调、神秘
                var l = lutLum(r, g, b);
                var f = function (x) {
                    x = lutClamp(x);
                    if (x < 0.5) return 0.5 * Math.pow(2 * x, 1.2);
                    return 1 - 0.5 * Math.pow(2 * (1 - x), 1.1);
                };
                var rr = f(r) * 0.85;
                var gg = f(g) * 0.95;
                var bb = f(b) * 1.12 + 0.01;
                // 暗部更深
                var sh = 1 - lutSmooth(0.0, 0.35, l);
                rr -= 0.015 * sh;
                gg -= 0.005 * sh;
                bb += 0.02 * sh;
                // 绿色偏青
                var greenArea = lutSmooth(0.2, 0.6, g);
                bb += 0.02 * greenArea;
                return [lutClamp(rr), lutClamp(gg), lutClamp(bb)];
            }
        }
    };

    // ===== 内置 LUT 分类（用于 UI 分组展示）=====
    const BUILTIN_LUT_CATEGORIES = [
        {
            id: 'transparency',
            name: '通透光影',
            luts: ['tg_clear', 'tg_cream', 'tg_jp', 'tg_night']
        },
        {
            id: 'cinema',
            name: '电影感',
            luts: ['cinematic_contrast', 'davinci_teal', 'anamorphic', 'film_stock', 'hollywood', 'teal_orange']
        },
        {
            id: 'portrait',
            name: '人像美肤',
            luts: ['beauty_glow', 'fair_skin', 'warm_portrait', 'soft_portrait', 'peach', 'cool_beauty']
        },
        {
            id: 'season',
            name: '季节氛围',
            luts: ['autumn_leaves', 'winter_cool', 'spring_fresh', 'summer_vibes', 'sunset_glow', 'golden_hour']
        },
        {
            id: 'vintage',
            name: '复古胶片',
            luts: ['vintage_faded', 'vintage_kodachrome', 'fuji_pro', 'cross_process', 'polaroid', 'bleach_bypass']
        },
        {
            id: 'creative',
            name: '创意风格',
            luts: ['dreamy_glow', 'cyberpunk', 'wes_anderson', 'infrared', 'noir', 'matte']
        },
        {
            id: 'mood',
            name: '情绪影调',
            luts: ['moody_dark', 'low_key', 'high_key', 'night_city', 'ocean_deep', 'cinematic_cold']
        },
        {
            id: 'enhance',
            name: '增强基础',
            luts: ['contrast_pop', 'saturated_vivid', 'neutral_contrast', 'warm_film', 'cool_mint', 'forest_green', 'pastel_dream']
        }
    ];

    function renderBuiltinLuts() {
        const el = document.getElementById('builtin-lut-list');
        if (!el) return;
        var html = '';
        BUILTIN_LUT_CATEGORIES.forEach(function (cat) {
            var items = cat.luts.filter(function (id) { return BUILTIN_LUTS[id]; });
            if (!items.length) return;
            html += '<div class="builtin-lut-group">';
            html += '<div class="builtin-lut-group-title">' + escapeHtml(cat.name) + '<span class="builtin-lut-group-count">' + items.length + '</span></div>';
            html += '<div class="builtin-lut-grid">';
            items.forEach(function (id) {
                var def = BUILTIN_LUTS[id];
                html += '<div class="builtin-lut-item" data-lut="' + escapeHtml(id) + '" onclick="FilterAdvanced.applyBuiltinLut(\'' + escapeHtml(id) + '\')">';
                html += '<div class="builtin-lut-preview" data-lut-preview="' + escapeHtml(id) + '"></div>';
                html += '<span class="builtin-lut-name">' + escapeHtml(def.name) + '</span>';
                html += '</div>';
            });
            html += '</div>';
            html += '</div>';
        });
        el.innerHTML = html;

        // 用 Canvas 生成缩略图预览（延迟到下一帧避免阻塞）
        requestAnimationFrame(function () {
            var previews = el.querySelectorAll('[data-lut-preview]');
            previews.forEach(function (div, idx) {
                setTimeout(function () {
                    var lutId = div.getAttribute('data-lut-preview');
                    var def = BUILTIN_LUTS[lutId];
                    if (!def) return;
                    generateLutThumbnail(div, def.fn, def.size || 33);
                }, idx * 8);
            });
        });
    }

    // 生成 LUT 预览缩略图（用 8×8 渐变条采样显示效果）
    function generateLutThumbnail(container, fn, N) {
        var canvas = document.createElement('canvas');
        canvas.width = 48;
        canvas.height = 32;
        canvas.style.width = '100%';
        canvas.style.height = '100%';
        canvas.style.display = 'block';
        var ctx = canvas.getContext('2d');
        var imgData = ctx.createImageData(48, 32);
        var data = imgData.data;
        // 用一个渐变色带 + 肤色参考来展示 LUT 效果
        for (var y = 0; y < 32; y++) {
            for (var x = 0; x < 48; x++) {
                var idx = (y * 48 + x) * 4;
                // 上半部分：灰阶渐变（看对比）
                // 下半部分：彩色渐变（看色彩偏移）
                var t = x / 47;
                var r, g, b;
                if (y < 16) {
                    // 灰阶
                    r = g = b = t;
                } else {
                    // 彩色：从暖到冷的渐变
                    var ty = (y - 16) / 15;
                    r = t;
                    g = 0.3 + 0.4 * ty;
                    b = 1 - t;
                }
                var out = fn(r, g, b);
                data[idx] = Math.round(lutClamp(out[0]) * 255);
                data[idx + 1] = Math.round(lutClamp(out[1]) * 255);
                data[idx + 2] = Math.round(lutClamp(out[2]) * 255);
                data[idx + 3] = 255;
            }
        }
        ctx.putImageData(imgData, 0, 0);
        container.innerHTML = '';
        container.appendChild(canvas);
    }

    function generateLutData(fn, N) {
        const data = new Float32Array(N * N * N * 3);
        let idx = 0;
        for (let b = 0; b < N; b++) {
            const bn = b / (N - 1);
            for (let g = 0; g < N; g++) {
                const gn = g / (N - 1);
                for (let r = 0; r < N; r++) {
                    const rn = r / (N - 1);
                    const out = fn(rn, gn, bn);
                    data[idx++] = out[0];
                    data[idx++] = out[1];
                    data[idx++] = out[2];
                }
            }
        }
        return data;
    }

    // 应用内置参数化 LUT（无需服务端往返）
    function applyBuiltinLut(id, strength) {
        const def = BUILTIN_LUTS[id];
        if (!def) { console.warn('[filter] 未知内置 LUT:', id); return false; }
        const N = def.size || 33;
        const data = generateLutData(def.fn, N);
        const arr = buildLutAtlas(data, N);
        if (typeof setLutData === 'function') setLutData(arr, lutAtlasW, lutAtlasH, N);
        const s = getFilterSettings();
        s.lutEnabled = true;
        s.lutId = id;
        s.lutBuiltin = true;
        if (typeof strength === 'number') s.lutStrength = strength;
        if (!s.enabled) s.enabled = true;
        saveFilterSettings(s);
        applyFilter(s);
        const t = document.getElementById('f-lutEnabled');
        if (t) t.checked = true;
        // 更新内置 LUT 选中高亮
        updateActiveBuiltinLutHighlight();
        return true;
    }

    // 应用预设内嵌的 RGB 曲线（写入独立存储并重建曲线纹理）
    function applyPresetCurve(curveObj) {
        if (!isValidCurve(curveObj)) { console.warn('[filter] 预设曲线无效，已忽略'); return false; }
        curveData = {
            a: curveObj.a.slice(),
            r: curveObj.r.slice(),
            g: curveObj.g.slice(),
            b: curveObj.b.slice()
        };
        saveCurve();
        updateCurveTexture();
        return true;
    }

    // ===== 初始化（事件绑定，幂等） =====
    function initAdvanced() {
        // 曲线通道按钮
        document.querySelectorAll('.xg-curve-channel').forEach(function (btn) {
            if (btn._bound) return;
            btn._bound = true;
            btn.addEventListener('click', function () { setCurveChannel(btn.dataset.ch); });
        });
        // 重置曲线
        const resetBtn = document.getElementById('curve-reset-btn');
        if (resetBtn && !resetBtn._bound) {
            resetBtn._bound = true;
            resetBtn.addEventListener('click', resetCurve);
        }
        // LUT 文件导入
        const fileInput = document.getElementById('lut-file-input');
        if (fileInput && !fileInput._bound) {
            fileInput._bound = true;
            fileInput.addEventListener('change', function () {
                if (fileInput.files && fileInput.files[0]) handleLutFile(fileInput.files[0]);
                fileInput.value = '';
            });
        }
        // 曲线画布（隐藏时也可初始化）
        initCurveEditor();
        // 预上传一份当前曲线（默认身份映射）到纹理，保证开关切到“启用”即时生效
        if (typeof setCurveData === 'function') setCurveData(buildCurveTexture());
        // 若设置中已启用某 LUT，重新拉取并应用（跨刷新保持）
        const saved = getFilterSettings();
        if (saved && saved.lutEnabled && saved.lutId) {
            if (saved.lutBuiltin && BUILTIN_LUTS[saved.lutId]) {
                applyBuiltinLut(saved.lutId);
            } else {
                applyLutById(saved.lutId);
            }
        }
        // 加载已导入 LUT 列表
        loadLutList();
        // 渲染内置 LUT 列表
        renderBuiltinLuts();
        // 高亮当前选中的内置 LUT
        updateActiveBuiltinLutHighlight();
        // LUT 开关切换时同步更新高亮
        const lutToggle = document.getElementById('f-lutEnabled');
        if (lutToggle && !lutToggle._builtinBound) {
            lutToggle._builtinBound = true;
            lutToggle.addEventListener('change', updateActiveBuiltinLutHighlight);
        }
    }

    // 高亮当前选中的内置 LUT
    function updateActiveBuiltinLutHighlight() {
        const list = document.getElementById('builtin-lut-list');
        if (!list) return;
        const s = getFilterSettings();
        list.querySelectorAll('.builtin-lut-item').forEach(function (item) {
            var isActive = s && s.lutEnabled && s.lutBuiltin && s.lutId === item.getAttribute('data-lut');
            item.classList.toggle('active', isActive);
        });
    }

    // 暴露 API
    window.FilterAdvanced = {
        init: initAdvanced,
        initCurveEditor: initCurveEditor,
        setCurveChannel: setCurveChannel,
        resetCurve: resetCurve,
        handleLutFile: handleLutFile,
        applyLutById: applyLutById,
        applyBuiltinLut: applyBuiltinLut,
        applyPresetCurve: applyPresetCurve,
        getBuiltinLuts: function () { return BUILTIN_LUTS; },
        getBuiltinLutCategories: function () { return BUILTIN_LUT_CATEGORIES; },
        renderBuiltinLuts: renderBuiltinLuts,
        updateActiveBuiltinLutHighlight: updateActiveBuiltinLutHighlight,
        deleteLut: deleteLut,
        loadLutList: loadLutList,
        clearActiveLutTexture: clearActiveLutTexture
    };
    if (window.FilterModule) window.FilterModule.FilterAdvanced = window.FilterAdvanced;

    if (document.readyState === 'loading') {
        document.addEventListener('DOMContentLoaded', initAdvanced);
    } else {
        initAdvanced();
    }
})();
