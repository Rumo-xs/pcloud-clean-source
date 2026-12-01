# -*- coding: utf-8 -*-
"""渲染「通透光影」预设预览 + 导出 .cube + 生成前端可直接合并的 JS 片段 + 量化验证。

用法: .venv/Scripts/python.exe docs/color_grade/build_presets.py
"""
import json
import os
import sys

import numpy as np
from PIL import Image

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import analyze_refs as A                     # noqa: E402
import grade_engine as G                     # noqa: E402
from presets_def import PROFILES, PRESETS, degrade_flat   # noqa: E402

OUT = os.path.join(HERE, "output")
PREVIEW_W = 760


def load(path, width=PREVIEW_W):
    im = Image.open(path).convert("RGB")
    if im.width > width:
        im = im.resize((width, round(im.height * width / im.width)), Image.LANCZOS)
    return np.asarray(im, dtype=np.float32) / 255.0


def save(arr, name):
    p = os.path.join(OUT, name)
    Image.fromarray((np.clip(arr, 0, 1) * 255).round().astype(np.uint8)).save(p, quality=92)
    return p


def side_by_side(a, b, name, label_h=0):
    """左右拼图，便于报告里直观看差异。"""
    h = min(a.shape[0], b.shape[0])
    gap = np.ones((h, 6, 3), dtype=np.float32) * 0.15
    return save(np.concatenate([a[:h], gap, b[:h]], 1), name)


def diff_error(st_a, st_b):
    """两组统计之间的偏差（越小越接近）：L 百分位 + 饱和度 + 肤色。"""
    lp = sum(abs(st_a['L_pct'][k] - st_b['L_pct'][k]) for k in st_a['L_pct']) / len(st_a['L_pct'])
    parts = [lp, abs(st_a['sat_mean'] - st_b['sat_mean']) * 100]
    if 'skin_L' in st_a and 'skin_L' in st_b:
        parts += [abs(st_a['skin_L'] - st_b['skin_L']) / 2,
                  abs(st_a['skin_chroma'] - st_b['skin_chroma']) / 2]
    return round(sum(parts), 2)


# 关键维度（用于"平片 → 滤镜 → 参考图"的分维度达标表）
GAP_KEYS = ['L_p1', 'L_p50', 'L_p95', 'L_span_p5_p95', 'crushed_pct', 'blown_pct',
            'sat_mean', 'chroma_mean', 'local_contrast', 'skin_L', 'skin_chroma',
            'shadow_cast_b', 'highlight_cast_b']


def gap(st, ref):
    """逐维度与参考图的差值（带符号，正=比参考图更高）。"""
    def g(k):
        if k.startswith('L_p') and 'L_pct' in st:
            return round(st['L_pct']['p' + k[3:]] - ref['L_pct']['p' + k[3:]], 2)
        if k in ('shadow_cast_b', 'highlight_cast_b'):
            base = k.split('_')[0] + '_cast'
            return round(st[base][1] - ref[base][1], 2)
        return round(float(st.get(k, 0)) - float(ref.get(k, 0)), 2)
    return {k: g(k) for k in GAP_KEYS}


def js_lut(prof, key):
    p = {k: v for k, v in prof.items() if k not in ('title', 'desc')}
    return json.dumps(p, ensure_ascii=False)


JS_TEMPLATE = '''// ===== 通透光影滤镜包（由 docs/color_grade/build_presets.py 生成）=====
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
__LUTS__
};
var TRANSPARENCY_PRESETS = __PRESETS__;
if (typeof window !== 'undefined') {
    window.TRANSPARENCY_LUTS = TRANSPARENCY_LUTS;
    window.TRANSPARENCY_PRESETS = TRANSPARENCY_PRESETS;
}
})();
'''


def build_js():
    luts = []
    for key, prof in PROFILES.items():
        luts.append('    %s: { name: %s, size: 33, fn: __tgProfile(%s) },'
                    % (key, json.dumps(prof['title'], ensure_ascii=False), js_lut(prof, key)))
    luts = '\n'.join(luts).rstrip(',')
    presets = []
    for pid, P in PRESETS.items():
        params = {'lut': P['lutId'], 'lutStrength': P['lutStrength']}
        params.update(P['params'])
        presets.append({
            'id': pid, 'name': P['name'], 'builtin': True,
            'desc': PROFILES[P['lutId']]['desc'],
            'params': params,
        })
    return (JS_TEMPLATE.replace('__LUTS__', luts)
                     .replace('__PRESETS__', json.dumps(presets, ensure_ascii=False, indent=4)))


def main():
    os.makedirs(OUT, exist_ok=True)
    report = {'refs': {}, 'recovery': {}, 'presets': {}}

    for tag, path in A.REFS:
        orig = load(path)
        op = save(orig, f'src_{tag}.png')
        st_orig = A.analyze(tag, op)
        entry = {'orig': st_orig, 'presets': {}, 'flat': None, 'recovered': None}

        for pid, P in PRESETS.items():
            out = G.render(orig, dict(P['params'], lutStrength=P['lutStrength']), PROFILES[P['lutId']])
            pp = save(out, f'{tag}_{pid}.png')
            st = A.analyze(tag, pp)
            entry['presets'][pid] = {'stats': st, 'error_vs_ref': diff_error(st, st_orig),
                                     'gap': gap(st, st_orig)}
            side_by_side(orig, out, f'cmp_{tag}_{pid}.jpg')

        flat = degrade_flat(orig)
        fp = save(flat, f'{tag}_flat.png')
        st_flat = A.analyze(tag, fp)
        rec = G.render(flat, dict(PRESETS['tg_clear']['params'],
                                  lutStrength=100), PROFILES['tg_clear'])
        rp = save(rec, f'{tag}_recovered.png')
        st_rec = A.analyze(tag, rp)
        side_by_side(flat, rec, f'cmp_{tag}_recover.jpg')
        entry['flat'] = {'stats': st_flat, 'error_vs_ref': diff_error(st_flat, st_orig),
                         'gap': gap(st_flat, st_orig)}
        entry['recovered'] = {'stats': st_rec, 'error_vs_ref': diff_error(st_rec, st_orig),
                              'gap': gap(st_rec, st_orig)}
        gfl, grc = entry['flat']['gap'], entry['recovered']['gap']
        better = [k for k in GAP_KEYS if abs(grc[k]) < abs(gfl[k])]
        entry['metrics_improved'] = len(better)
        entry['metrics_total'] = len(GAP_KEYS)
        entry['gain_pct'] = round((1 - diff_error(st_rec, st_orig) /
                                   max(diff_error(st_flat, st_orig), 1e-6)) * 100, 1)
        report['refs'][tag] = entry
        print(f'{tag}: flat err {entry["flat"]["error_vs_ref"]} -> recovered '
              f'{entry["recovered"]["error_vs_ref"]}  维度达标 {entry["metrics_improved"]}/'
              f'{entry["metrics_total"]}')

    # .cube 导出（后端 ffmpeg lut3d 可直接烧录）
    for key, prof in PROFILES.items():
        cube = G.export_cube(prof, prof['title'])
        with open(os.path.join(OUT, f'{key}.cube'), 'w', encoding='utf-8') as f:
            f.write(cube)
        print('cube ->', f'{key}.cube', len(cube), 'bytes')

    # JS 片段
    with open(os.path.join(OUT, 'transparency_presets.js'), 'w', encoding='utf-8') as f:
        f.write(build_js())
    print('js -> transparency_presets.js')

    # 供 node 侧做数值一致性校验的网格
    idx = np.linspace(0, 1, 9, dtype=np.float32)
    grid = np.array([[r, g, b] for b in idx for g in idx for r in idx], dtype=np.float32)
    checks = {k: G.T_lut(grid.reshape(-1, 1, 3), p).reshape(-1, 3).round(6).tolist()
              for k, p in PROFILES.items()}
    with open(os.path.join(OUT, 'lut_grid.json'), 'w') as f:
        json.dump({'grid': np.round(grid, 6).tolist(), 'expected': checks}, f)

    report['presets'] = {k: {kk: vv for kk, vv in v.items()} for k, v in PRESETS.items()}
    with open(os.path.join(OUT, 'build_report.json'), 'w', encoding='utf-8') as f:
        json.dump(report, f, ensure_ascii=False, indent=2)


if __name__ == '__main__':
    main()
