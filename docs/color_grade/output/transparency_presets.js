// ===== 通透光影滤镜包（由 docs/color_grade/build_presets.py 生成）=====
// 一级定调：与 docs/color_grade/grade_engine.py::T_lut 逐式等价（线性光 WB/曝光/去纱/肩部/趾部
//   → 显示域 gamma/S 曲线/分离色调/饱和度纪律/肤色二级）。size=33 三线性插值，天然平滑。
// 用法：把 __MK_LUT / TRANSPARENCY_LUTS 合并进 advanced.js 的 BUILTIN_LUTS，
//       把 TRANSPARENCY_PRESETS 的元素追加到 presets.js 的 BUILTIN_PRESETS。
(function () {
'use strict';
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
var TRANSPARENCY_LUTS = {
    tg_clear: { name: "通透自然 Clear", size: 33, fn: __tgProfile({"temp": 0, "tint": 0, "exposure": 0, "veil": 0.018, "shoulder_t": 0.78, "shoulder_k": 3.0, "black_lift": 0.004, "mid_gamma": 1.0, "s_curve": 0.22, "hi_hue": 42, "hi_sat": 0.05, "sh_hue": 210, "sh_sat": 0.05, "sat_scale": 1.0, "vib": 0.2, "skin": {"lift": 0.025, "warm": 0.02, "desat": 0.03, "mask": 0.9}}) },
    tg_cream: { name: "奶油柔光 Cream", size: 33, fn: __tgProfile({"temp": 6, "tint": 4, "exposure": 3, "veil": 0.012, "shoulder_t": 0.72, "shoulder_k": 2.6, "black_lift": 0.007, "mid_gamma": 1.08, "s_curve": 0.16, "hi_hue": 35, "hi_sat": 0.075, "sh_hue": 25, "sh_sat": 0.03, "sat_scale": 0.96, "vib": 0.22, "skin": {"lift": 0.05, "warm": 0.03, "desat": 0.08, "mask": 1.0}}) },
    tg_jp: { name: "日系清透 Japanese", size: 33, fn: __tgProfile({"temp": -5, "tint": 0, "exposure": 2, "veil": 0.018, "shoulder_t": 0.8, "shoulder_k": 3.4, "black_lift": 0.01, "mid_gamma": 1.06, "s_curve": 0.2, "hi_hue": 45, "hi_sat": 0.03, "sh_hue": 215, "sh_sat": 0.09, "sat_scale": 0.97, "vib": 0.2, "skin": {"lift": 0.04, "warm": 0.015, "desat": 0.05, "mask": 0.9}}) },
    tg_night: { name: "暗部透亮 Night", size: 33, fn: __tgProfile({"temp": 2, "tint": 0, "exposure": 4, "veil": 0.026, "shoulder_t": 0.74, "shoulder_k": 2.8, "black_lift": 0.006, "mid_gamma": 1.14, "s_curve": 0.24, "hi_hue": 38, "hi_sat": 0.06, "sh_hue": 212, "sh_sat": 0.12, "sat_scale": 0.98, "vib": 0.22, "skin": {"lift": 0.04, "warm": 0.02, "desat": 0.06, "mask": 1.0}}) }
};
var TRANSPARENCY_PRESETS = [
    {
        "id": "tg_clear",
        "name": "通透自然",
        "builtin": true,
        "desc": "通用：双端保住细节、中调上提、肤色微暖，任何素材都不会翻车",
        "params": {
            "lut": "tg_clear",
            "lutStrength": 100,
            "exposure": 2,
            "contrast": 3,
            "highlights": -8,
            "shadows": 6,
            "whites": -4,
            "blacks": -4,
            "saturation": 0,
            "vibrance": 12,
            "clarity": -3,
            "localContrast": 30,
            "localContrastRadius": 0.012,
            "dehaze": 22,
            "dehazeRadius": 0.02,
            "bloom": 8,
            "skinSmooth": 20,
            "sharpen": 10,
            "usmRadius": 5,
            "usmThreshold": 8,
            "vignette": 8,
            "grain": 0
        }
    },
    {
        "id": "tg_cream",
        "name": "奶油柔光",
        "builtin": true,
        "desc": "室内/人像特写：中高调抬亮、柔光扩散、皮肤白皙自带光感",
        "params": {
            "lut": "tg_cream",
            "lutStrength": 100,
            "exposure": 3,
            "contrast": -2,
            "highlights": -6,
            "shadows": 8,
            "whites": -2,
            "blacks": 3,
            "saturation": -2,
            "vibrance": 16,
            "clarity": -6,
            "localContrast": 8,
            "localContrastRadius": 0.016,
            "dehaze": 6,
            "dehazeRadius": 0.024,
            "bloom": 14,
            "skinSmooth": 35,
            "sharpen": 6,
            "usmRadius": 4,
            "usmThreshold": 10,
            "vignette": 10,
            "grain": 5
        }
    },
    {
        "id": "tg_jp",
        "name": "日系清透",
        "builtin": true,
        "desc": "户外日光：冷青暗部 + 干净高光，通透感最强",
        "params": {
            "lut": "tg_jp",
            "lutStrength": 100,
            "exposure": 4,
            "contrast": 2,
            "highlights": -6,
            "shadows": 8,
            "whites": 2,
            "blacks": 4,
            "saturation": 0,
            "vibrance": 14,
            "clarity": -2,
            "localContrast": 16,
            "localContrastRadius": 0.012,
            "dehaze": 18,
            "dehazeRadius": 0.02,
            "bloom": 10,
            "skinSmooth": 28,
            "sharpen": 12,
            "usmRadius": 5,
            "usmThreshold": 8,
            "vignette": 6,
            "grain": 0
        }
    },
    {
        "id": "tg_night",
        "name": "暗部透亮",
        "builtin": true,
        "desc": "暗光/室内：强去纱 + 暗部抬亮但保留黑密度，闷片救回",
        "params": {
            "lut": "tg_night",
            "lutStrength": 100,
            "exposure": 5,
            "contrast": 6,
            "highlights": -10,
            "shadows": 10,
            "whites": -6,
            "blacks": -6,
            "saturation": 2,
            "vibrance": 16,
            "clarity": 2,
            "localContrast": 24,
            "localContrastRadius": 0.014,
            "dehaze": 24,
            "dehazeRadius": 0.022,
            "bloom": 12,
            "skinSmooth": 18,
            "sharpen": 8,
            "usmRadius": 4,
            "usmThreshold": 12,
            "vignette": 6,
            "grain": 8
        }
    }
];
if (typeof window !== 'undefined') {
    window.TRANSPARENCY_LUTS = TRANSPARENCY_LUTS;
    window.TRANSPARENCY_PRESETS = TRANSPARENCY_PRESETS;
}
})();
