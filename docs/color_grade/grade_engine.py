# -*- coding: utf-8 -*-
"""通透光影调色引擎 —— 与 frontend/web/js/filter/runtime.js 的 GLSL 管线逐式对齐。

两条通路：
1) T_lut(rgb, profile)  —— 一级定调（白平衡/影调/分离色/肤色二级），**逐像素可烘焙**为 .cube
2) engine_grade / engine_spatial —— 镜像 GLSL grade()/main() 的滑块管线（含新增算子），
   用于验证「预设参数 + LUT」在浏览器里的真实叠加效果。

所有函数输入/输出均为 sRGB 编码域 0..1 的 float32 数组，形状 (H,W,3)。
"""
import colorsys

import numpy as np

LUMA = np.array([0.2126, 0.7152, 0.0722], dtype=np.float32)


# ===================== 基础工具 =====================
def srgb_to_linear(c):
    c = np.clip(c, 0.0, 1.0)
    return np.where(c <= 0.04045, c / 12.92, ((c + 0.055) / 1.055) ** 2.4).astype(np.float32)


def linear_to_srgb(c):
    c = np.clip(c, 0.0, 1.0)
    return np.where(c <= 0.0031308, c * 12.92,
                    1.055 * np.power(np.maximum(c, 1e-8), 1.0 / 2.4) - 0.055).astype(np.float32)


def luma(c):
    return (c * LUMA).sum(-1)


def smoothstep(e0, e1, x):
    t = np.clip((x - e0) / (e1 - e0 + 1e-9), 0.0, 1.0)
    return t * t * (3.0 - 2.0 * t)


def mix(a, b, t):
    return a + (b - a) * t


def bump(x, a, b, c, d):
    """[a,b] 上升、[c,d] 下降的软窗（用于肤色选区，避免硬边造成色带）"""
    return smoothstep(a, b, x) * (1.0 - smoothstep(c, d, x))


def hue_rgb(deg):
    return np.array(colorsys.hsv_to_rgb((deg % 360) / 360.0, 1.0, 1.0), dtype=np.float32)


# ===================== 一级定调（可烘焙 LUT 的部分） =====================
# profile 键：
#   temp/tint        白平衡（-100..100 / -50..50，语义同前端滑块）
#   exposure         线性光增益（近似 2^(ev/100)）
#   veil             去雾：扣除合成纱光(airlight)，0..0.06
#   shoulder_t/k     高光肩部：t 以上用指数软压，白点落在 ~1-(1-t)/k
#   black_lift       胶片趾部：黑点抬升 0..0.03
#   mid_gamma        中调提亮（>1 提亮中调）
#   s_curve          S 曲线强度 0..0.35（smoothstep 混合，不裁切）
#   hi_hue/hi_sat    高光分离色（色相°/强度 0..1）
#   sh_hue/sh_sat    暗部分离色
#   sat_scale        全局饱和度倍数
#   vib              自然饱和度：对低饱和像素额外增益
#   skin             {'lift','warm','desat','mask','lo','hi'} 肤色二级（逐像素选区，可烘焙）
def T_lut(rgb, p):
    c = np.asarray(rgb, dtype=np.float32)
    lin = srgb_to_linear(c)

    # 1. 白平衡（线性光域增益，等价于色温/色调的物理含义）
    t = p.get('temp', 0) / 100.0
    ti = p.get('tint', 0) / 50.0
    lin = lin * np.array([1.0 + 0.22 * t - 0.05 * ti,
                          1.0 + 0.10 * ti,
                          1.0 - 0.22 * t + 0.05 * ti], dtype=np.float32)

    # 2. 曝光（线性光）
    lin = lin * (2.0 ** (p.get('exposure', 0) / 100.0))

    # 3. 去雾：扣除纱光并按比例回扩，恢复黑点浓度（"通透"的物理来源）
    veil = float(p.get('veil', 0.0))
    if veil > 0:
        lin = np.maximum(lin - veil, 0.0) / (1.0 - veil)

    # 4. 高光肩部：把 t 以上压成渐近线，白点永不触及裁切（高光保留层次）
    st, sk = float(p.get('shoulder_t', 0.75)), float(p.get('shoulder_k', 3.0))
    if sk > 0 and st < 1.0:
        over = lin > st
        span = 1.0 - st
        comp = st + span * (1.0 - np.exp(-(lin - st) / span * sk)) / (1.0 - np.exp(-sk))
        lin = np.where(over, comp, lin)

    # 5. 胶片趾部：黑点抬升，暗部不死黑
    bl = float(p.get('black_lift', 0.0))
    if bl > 0:
        lin = lin * (1.0 - bl) + bl

    out = linear_to_srgb(np.clip(lin, 0.0, 1.0))

    # 6. 中调提亮（显示域 gamma）
    g = float(p.get('mid_gamma', 1.0))
    if abs(g - 1.0) > 1e-4:
        out = np.power(np.clip(out, 0, 1), 1.0 / g)

    # 7. S 曲线（smoothstep 混合，端点不动，不产生裁切）
    sc = float(p.get('s_curve', 0.0))
    if sc > 0:
        x = np.clip(out, 0, 1)
        out = mix(x, x * x * (3.0 - 2.0 * x), sc)

    # 8. 分离色调：高光暖 / 暗部冷，按亮度加权
    lum = luma(out)
    hi_sat, sh_sat = float(p.get('hi_sat', 0)), float(p.get('sh_sat', 0))
    if hi_sat > 0:
        hm = smoothstep(0.45, 0.95, lum)[..., None]
        hc = hue_rgb(p.get('hi_hue', 40)) * lum[..., None]
        out = mix(out, mix(out, hc, hi_sat), hm)
    if sh_sat > 0:
        sm = 1.0 - smoothstep(0.05, 0.55, lum)
        sc_ = hue_rgb(p.get('sh_hue', 210)) * lum[..., None]
        out = mix(out, mix(out, sc_, sh_sat), sm[..., None])

    # 9. 饱和度纪律：全局微降 + 对低饱和像素回补（保留强调色，去掉"艳俗"）
    lum = luma(out)
    out = mix(lum[..., None], out, float(p.get('sat_scale', 1.0)))
    vib = float(p.get('vib', 0.0))
    if vib != 0:
        mx, mn = out.max(-1), out.min(-1)
        cur = (mx - mn) / np.maximum(mx, 1e-4)
        out = mix(luma(out)[..., None], out, (1.0 + vib * (1.0 - cur))[..., None])
    out = np.clip(out, 0.0, 1.0)

    # 10. 肤色二级（逐像素黄橙选区）：提亮 + 微暖 + 微降饱和，是"舒服"的关键
    sk = p.get('skin')
    if sk:
        y = luma(out)
        cb = 0.5 + (out[..., 2] - y) * 0.564
        cr = 0.5 + (out[..., 0] - y) * 0.713
        m = bump(cb, sk.get('cb0', 0.33), sk.get('cb1', 0.40), sk.get('cb2', 0.50), sk.get('cb3', 0.56))
        m = m * bump(cr, sk.get('cr0', 0.50), sk.get('cr1', 0.54), sk.get('cr2', 0.64), sk.get('cr3', 0.70))
        m = m * smoothstep(sk.get('y0', 0.14), sk.get('y1', 0.26), y)
        m = (m * sk.get('mask', 1.0))[..., None]
        adj = out * np.array([1.0 + sk.get('warm', 0.0), 1.0 - sk.get('warm', 0.0) * 0.35,
                              1.0 - sk.get('warm', 0.0) * 0.9], dtype=np.float32)
        adj = adj + sk.get('lift', 0.0) * smoothstep(0.2, 0.75, y)[..., None]
        adj = mix(luma(adj)[..., None], adj, 1.0 - sk.get('desat', 0.0))
        out = mix(out, np.clip(adj, 0, 1), m)
    return np.clip(out, 0.0, 1.0)


def export_cube(p, title, size=33, gamma_aware=False):
    """把 T_lut 烘焙成 Adobe/IRIDAS .cube 文本（r 变化最快，与 ffmpeg lut3d 一致）。"""
    n = size
    idx = np.arange(n, dtype=np.float32) / (n - 1)
    b, g, r = np.meshgrid(idx, idx, idx, indexing='ij')
    grid = np.stack([r, g, b], -1).reshape(-1, 3)
    out = T_lut(grid.reshape(-1, 1, 3), p).reshape(-1, 3)
    lines = [f'TITLE "{title}"', f'LUT_3D_SIZE {n}', f'DOMAIN_MIN 0.0 0.0 0.0',
             f'DOMAIN_MAX 1.0 1.0 1.0', '']
    lines += ['%.6f %.6f %.6f' % tuple(v) for v in out]
    return '\n'.join(lines) + '\n'


# ===================== GLSL 滑块管线镜像（runtime.js grade()） =====================
def engine_grade(rgb, s):
    c = np.array(rgb, dtype=np.float32, copy=True)
    c = np.clip(c, 0, 1)

    def lum_w(x):
        return luma(x)[..., None]

    if s.get('exposure'):
        c = c * (2.0 ** (s['exposure'] / 100.0))
    if s.get('contrast'):
        c = (c - 0.5) * (1.0 + s['contrast'] / 100.0) + 0.5
    c = np.clip(c, 0, 1)
    if s.get('curve'):
        cv = np.array(s['curve'], dtype=np.float32)
        for ch in range(3):
            c[..., ch] = _curve_eval(cv, c[..., ch])
    for key, mask in (('highlights', None), ('shadows', None)):
        if s.get(key):
            L = luma(c)
            if key == 'highlights':
                m = smoothstep(0.4, 1.0, L)
            else:
                m = 1.0 - smoothstep(0.0, 0.6, L)
            adj = c + (c - lum_w(c)) * (s[key] / 100.0 * 0.8) * m[..., None]
            c = np.clip(mix(c, adj, 1.0), 0, 1)
    for key, e0, e1, k in (('whites', 0.6, 1.0, 0.5), ('blacks', 0.0, 0.4, -0.5)):
        if s.get(key):
            L = luma(c)
            m = smoothstep(e0, e1, L) if key == 'whites' else 1.0 - smoothstep(e0, e1, L)
            f = 1.0 + s[key] / 100.0 * 0.5
            c = np.clip(mix(c, c * f, m[..., None]), 0, 1)
    if s.get('temperature'):
        a = s['temperature'] / 100.0
        c = c + np.array([a * 0.15, 0, -a * 0.15], dtype=np.float32)
    if s.get('tint'):
        a = s['tint'] / 50.0
        c = c + np.array([-a * 0.05, a * 0.1, a * 0.05], dtype=np.float32)
    c = np.clip(c, 0, 1)
    L_pre = luma(c)                       # 注意：GLSL 在此处定格的 lum 用于颜色平衡掩膜
    if s.get('saturation'):
        c = np.clip(mix(lum_w(c), c, 1.0 + s['saturation'] / 100.0), 0, 1)
    if s.get('vibrance'):
        mx, mn = c.max(-1), c.min(-1)
        cur = mx - mn
        c = np.clip(mix(lum_w(c), c, (1.0 + s['vibrance'] / 100.0 * (1.0 - cur))[..., None]), 0, 1)
    bal = [s.get('shadowR', 0), s.get('shadowG', 0), s.get('shadowB', 0),
           s.get('midtoneR', 0), s.get('midtoneG', 0), s.get('midtoneB', 0),
           s.get('highlightR', 0), s.get('highlightG', 0), s.get('highlightB', 0)]
    if any(bal):
        orig_L = luma(c)
        sh = np.array(bal[0:3], dtype=np.float32) / 100.0 * 0.3
        mid = np.array(bal[3:6], dtype=np.float32) / 100.0 * 0.3
        hi = np.array(bal[6:9], dtype=np.float32) / 100.0 * 0.3
        m_sh = (1.0 - smoothstep(0.0, 0.5, L_pre))[..., None]
        m_mid = (smoothstep(0.15, 0.5, L_pre) * (1.0 - smoothstep(0.5, 0.85, L_pre)))[..., None]
        m_hi = smoothstep(0.5, 1.0, L_pre)[..., None]
        c = np.clip(c + sh * m_sh + mid * m_mid + hi * m_hi, 0, 1)
        if s.get('preserveLuminance', True):
            c = np.clip(c * (orig_L / np.maximum(luma(c), 0.001))[..., None], 0, 1)
    if s.get('clarity'):
        L = luma(c)
        m = (smoothstep(0.1, 0.5, L) * (1.0 - smoothstep(0.5, 0.9, L)))[..., None]
        c = np.clip(mix(c, c + (c - lum_w(c)) * (s['clarity'] / 100.0 * 0.6), m), 0, 1)
    if s.get('fadedFilm'):
        f = s['fadedFilm'] / 100.0
        c = np.clip((c - 0.5) * (1.0 - f * 0.4) + 0.5 + f * 0.08, 0, 1)
        c = np.clip(mix(lum_w(c), c, 1.0 - f * 0.3), 0, 1)
    hsat, ssat = s.get('splitToneHighlightSat', 0), s.get('splitToneShadowSat', 0)
    if hsat > 0 or ssat > 0:
        L = luma(c)
        if hsat > 0:
            hc = hue_rgb(s.get('splitToneHighlightHue', 0)) * L[..., None]
            c = mix(c, mix(c, hc, hsat / 100.0), smoothstep(0.5, 1.0, L)[..., None])
        if ssat > 0:
            sc_ = hue_rgb(s.get('splitToneShadowHue', 0)) * L[..., None]
            c = mix(c, mix(c, sc_, ssat / 100.0), (1.0 - smoothstep(0.0, 0.5, L))[..., None])
    return np.clip(c, 0, 1)


def _curve_eval(flat8, v):
    """镜像 JS curveEval：4 控制点等距、仅 y 可变、分段线性。"""
    n = len(flat8) // 2
    out = np.full_like(v, flat8[-1])
    for i in range(n - 1):
        x0, y0 = flat8[i * 2], flat8[i * 2 + 1]
        x1, y1 = flat8[(i + 1) * 2], flat8[(i + 1) * 2 + 1]
        t = np.clip((v - x0) / (x1 - x0 + 1e-9), 0.0, 1.0)
        m = (v >= x0) & (v <= x1)
        out = np.where(m, y0 + (y1 - y0) * t, out)
    return np.where(v <= flat8[0], flat8[1], out)


# ===================== 空间算子（镜像 main() + 新增） =====================
def _blur9(img, radius):
    """GLSL 里 USM/局部计算用的 9 点盒式模糊（mirror 邻域采样）。"""
    r = max(int(round(radius)), 1)
    out = np.zeros_like(img)
    n = 0
    for dy in (-r, 0, r):
        for dx in (-r, 0, r):
            out += np.roll(np.roll(img, dy, 0), dx, 1)
            n += 1
    return out / n


def engine_spatial(img, s, raw=None):
    """镜像 GLSL main()：USM → 新增四算子 → 晕影。

    新增算子全部基于**原始帧的低频分量**（GPU 上只花 9 次纹理采样，不重复跑 grade()），
    低频分量按当前色调做亮度搬移后再用于差值，避免 tone 不匹配产生硬边。
    """
    c = np.array(img, dtype=np.float32, copy=True)
    src = np.array(img if raw is None else raw, dtype=np.float32, copy=True)
    h, w = c.shape[:2]

    def low(radius_px, ref):
        b = _blur9(src, radius_px)
        lb = np.maximum(luma(b), 0.02)[..., None]
        return b * (luma(ref)[..., None] / lb)

    # --- 镜像 main(): USM 锐化（radius 上限放宽到 24 即"清晰度"档位）
    if s.get('sharpen'):
        radius = max(float(s.get('usmRadius', 2)), 0.5)
        detail = c - low(radius, c)
        thr = s.get('usmThreshold', 10) / 100.0 * 0.3
        gate = smoothstep(thr, thr + 0.04, np.abs(detail).max(-1))[..., None]
        c = np.clip(c + detail * (s['sharpen'] / 100.0) * gate, 0, 1)

    # --- 新增 1：局部对比 → "通透"的实感
    lc = s.get('localContrast', 0)
    if lc:
        detail = c - low(max(h, w) * 0.012, c)
        gate = smoothstep(0.0, 0.35, np.abs(detail).max(-1))[..., None]
        c = np.clip(c + detail * (lc / 100.0 * 1.6) * gate, 0, 1)

    # --- 新增 2：去雾 → 扣除局部纱光（"通透"的物理来源）
    dh = s.get('dehaze', 0)
    if dh:
        k = dh / 100.0 * 0.55
        veil = _blur9(src, max(h, w) * 0.02)
        veil = np.minimum(veil, veil.max(-1, keepdims=True))
        c = np.clip((c - veil * k) / (1.0 - k * 0.6), 0, 1)

    # --- 新增 3：柔光/光晕 → "舒服"的光（暗部门控，避免洗灰黑位）
    bl = s.get('bloom', 0)
    if bl:
        L = luma(c)
        glow = _blur9(src, max(h, w) * 0.02) * smoothstep(0.60, 0.95, L)[..., None]
        gate = smoothstep(0.30, 0.78, L)[..., None]
        c = np.clip(1.0 - (1.0 - c) * (1.0 - glow * (bl / 100.0 * 0.75) * gate), 0, 1)

    # --- 新增 4：肤色柔化（chroma 选区 + 低频混合）→ 干净的皮肤
    ss = s.get('skinSmooth', 0)
    if ss:
        y = luma(c)
        cb = 0.5 + (c[..., 2] - y) * 0.564
        cr = 0.5 + (c[..., 0] - y) * 0.713
        m = bump(cb, 0.33, 0.40, 0.50, 0.56) * bump(cr, 0.50, 0.54, 0.64, 0.70)
        m = (m * smoothstep(0.14, 0.26, y) * (ss / 100.0))[..., None]
        c = np.clip(mix(c, low(max(h, w) * 0.004, c), m), 0, 1)

    # --- 镜像 main(): 晕影
    vg = s.get('vignette', 0)
    if vg:
        a = vg / 100.0
        yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
        dist = np.sqrt(((xx / w - 0.5)) ** 2 + ((yy / h - 0.5)) ** 2)
        radius = 0.5 + a * 0.3
        soft = 0.4 + a * 0.3
        v = 1.0 - smoothstep(radius - soft, radius + soft, dist)
        c = np.clip(c * mix(1.0, v, a)[..., None], 0, 1)
    return c


def render(img, s, profile=None):
    """完整链路：一级定调 LUT → 滑块管线 → 空间算子（浏览器实际顺序为 滑块→LUT，见报告）"""
    out = np.array(img, dtype=np.float32, copy=True)
    if profile:
        lut = T_lut(out, profile)
        k = s.get('lutStrength', 100) / 100.0
        out = mix(out, lut, k)
    lifted = engine_grade(out, s)
    return engine_spatial(lifted, s, raw=out)
