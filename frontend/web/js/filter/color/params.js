/**
 * filter/color/params.js - ACES 逐光源参数预计算（纯数值，无 WebGL / DOM）
 *
 * 职责（单一）：把 Python 权威实现（_aces20_tables_lib.py / _t_aces20_tonescale.py）
 * 的 JMh 与 TSParams 初始化**逐行移植**到 JS，供 pipeline.js 上传 uniform。
 *
 * ⚠ 为什么单独一个文件：
 *   1. 数值口径必须能被 _t_aces20_js_params.js 与 Python 对照（隔离便于测试）
 *   2. pipeline.js 会超 300 行上限（项目硬约束）
 *
 * ⚠ 矩阵方向约定（本项目最深的坑，留痕）：
 *   Python CTL：mult_f3_f33(v, M) = v · M（**行向量左乘**）
 *   GLSL：      mat3 * vec 是**列向量左乘**，等价于 v · Mᵀ
 *   ⇒ 要让 `u_M * rgb == vecmat(rgb, M)`，必须上传 `transpose(M)`。
 *   本文件返回的 Mc / cr / crInv / McInv **全部已是 GLSL 方向**，
 *   pipeline.js 直接 uniformMatrix3fv(..., false, rowMajor 展开) 即可。
 */
'use strict';

(function () {
    'use strict';

    if (window.ACESParams) return;

    // ---------- 常量（与 aces.js 的 GLSL 常量严格一致）----------
    var JMH_REF_LUM = 100.0;
    var JMH_LA = 100.0;
    var JMH_YB = 20.0;
    var CAM_NL_OFFSET = 0.2713 * JMH_REF_LUM;
    var CAM_NL_SCALE = 4.0 * JMH_REF_LUM;
    var SURROUND = [0.9, 0.59, 0.9];      // surround[1] 即 model_gamma 的系数

    var CAM16_PRI = { r: [0.8336, 0.1735], g: [2.3854, -1.4659], b: [0.087, -0.125], w: [0.333, 0.333] };
    var AP1 = { r: [0.713, 0.293], g: [0.165, 0.830], b: [0.128, 0.044], w: [0.32168, 0.33767] };

    var BASE_CR_TO_AAB = [
        [2.0, 1.0, 1.0 / 9.0],
        [1.0, -12.0 / 11.0, 1.0 / 9.0],
        [1.0 / 20.0, 1.0 / 11.0, -2.0 / 9.0]
    ];

    var IDENT = [[1, 0, 0], [0, 1, 0], [0, 0, 1]];

    // ============================================================
    // 线性代数（与 _aces20_tables_lib.py 逐函数对应）
    // ============================================================
    function matmul(A, B) {
        var out = [[0, 0, 0], [0, 0, 0], [0, 0, 0]];
        for (var i = 0; i < 3; i++) {
            for (var j = 0; j < 3; j++) {
                var s = 0;
                for (var k = 0; k < 3; k++) s += A[i][k] * B[k][j];
                out[i][j] = s;
            }
        }
        return out;
    }
    function matvec(M, v) {
        return [M[0][0] * v[0] + M[0][1] * v[1] + M[0][2] * v[2],
                M[1][0] * v[0] + M[1][1] * v[1] + M[1][2] * v[2],
                M[2][0] * v[0] + M[2][1] * v[1] + M[2][2] * v[2]];
    }
    function vecmat(v, M) {
        return [v[0] * M[0][0] + v[1] * M[1][0] + v[2] * M[2][0],
                v[0] * M[0][1] + v[1] * M[1][1] + v[2] * M[2][1],
                v[0] * M[0][2] + v[1] * M[1][2] + v[2] * M[2][2]];
    }
    function matinv(M) {
        var a = M[0][0], b = M[0][1], c = M[0][2],
            d = M[1][0], e = M[1][1], f = M[1][2],
            g = M[2][0], h = M[2][1], i = M[2][2];
        var A = e * i - f * h, B = -(d * i - f * g), C = d * h - e * g;
        var det = a * A + b * B + c * C;
        return [[A / det, -(b * i - c * h) / det, (b * f - c * e) / det],
                [B / det, (a * i - c * g) / det, -(a * f - c * d) / det],
                [C / det, -(a * h - b * g) / det, (a * e - b * d) / det]];
    }
    function transpose(M) {
        return [[M[0][0], M[1][0], M[2][0]],
                [M[0][1], M[1][1], M[2][1]],
                [M[0][2], M[1][2], M[2][2]]];
    }
    function scaleDiag(A, v) {
        var B = [A[0].slice(), A[1].slice(), A[2].slice()];
        for (var i = 0; i < 3; i++) B[i][i] = A[i][i] * v[i];
        return B;
    }
    function xyToXYZ(x, y) { return [x / y, 1.0, (1.0 - x - y) / y]; }

    function rgbToXYZCol(prims) {
        var xs = [xyToXYZ(prims.r[0], prims.r[1]),
                  xyToXYZ(prims.g[0], prims.g[1]),
                  xyToXYZ(prims.b[0], prims.b[1])];
        var Mc = [[xs[0][0], xs[1][0], xs[2][0]],
                  [xs[0][1], xs[1][1], xs[2][1]],
                  [xs[0][2], xs[1][2], xs[2][2]]];
        var W = xyToXYZ(prims.w[0], prims.w[1]);
        var S = matvec(matinv(Mc), W);
        return [[Mc[0][0] * S[0], Mc[0][1] * S[1], Mc[0][2] * S[2]],
                [Mc[1][0] * S[0], Mc[1][1] * S[1], Mc[1][2] * S[2]],
                [Mc[2][0] * S[0], Mc[2][1] * S[1], Mc[2][2] * S[2]]];
    }

    function paf(Rc) {
        Rc = Math.max(0.0, Rc);
        var f = Math.pow(Rc, 0.42);
        return f / (CAM_NL_OFFSET + f);
    }

    // ============================================================
    // JMh 逐光源参数（Python init_JMhParams 逐行移植）
    // ============================================================
    var _jmhCache = {};

    /**
     * @param {object} prims 色域主色坐标 {r,g,b,w}
     * @returns {{Mc, cr, crInv, McInv, cz, _raw}} 矩阵**已转 GLSL 方向**
     */
    function initJMhParams(prims) {
        // ── 本轮抓到的真 bug（留痕，v1 → v2）──
        // v1（错）：M16 = matinv(rgbToXYZCol(CAM16_PRI))
        //   **漏了 Python 的 transpose 外层**。Python 原文是：
        //     M16 = transpose(matinv(RGBtoXYZ_Col(CAM16_PRI)))
        //   漏掉后 _raw.Mc 整体被转置（实测 JS row0 = PY col0），
        //   于是 R/G/B hue 解成 17.5° / 180.2° / 342.4°
        //   —— 正确值是 24.752° / 147.313° / 268.767°。
        //   症状特征：**灰轴仍正常**（M=0、J=100），只有原色全错。
        //   这类"灰轴对、彩色错"的偏差极容易被漏掉，必须靠原色 hue 判据兜住。
        var M16 = transpose(matinv(rgbToXYZCol(CAM16_PRI)));
        var R2X = transpose(rgbToXYZCol(prims));

        var XYZ_w = vecmat([JMH_REF_LUM, JMH_REF_LUM, JMH_REF_LUM], R2X);
        var Y_w = XYZ_w[1];
        var RGB_w = vecmat(XYZ_w, M16);

        var k = 1.0 / (5.0 * JMH_LA + 1.0);
        var k4 = Math.pow(k, 4);
        var F_L = 0.2 * k4 * (5.0 * JMH_LA) +
                  0.1 * Math.pow(1.0 - k4, 2) * Math.pow(5.0 * JMH_LA, 1.0 / 3.0);
        var F_L_n = F_L / JMH_REF_LUM;

        var D_RGB = [F_L_n * Y_w / RGB_w[0],
                     F_L_n * Y_w / RGB_w[1],
                     F_L_n * Y_w / RGB_w[2]];
        var RGB_Aw = [paf(D_RGB[0] * RGB_w[0]), paf(D_RGB[1] * RGB_w[1]), paf(D_RGB[2] * RGB_w[2])];

        var crToAab = matmul(scaleDiag(IDENT, [CAM_NL_SCALE, CAM_NL_SCALE, CAM_NL_SCALE]), BASE_CR_TO_AAB);
        var A_w = vecmat(RGB_Aw, crToAab)[0];

        var M_RGB_to_CAM16 = matmul(matmul(R2X, M16),
                                    scaleDiag(IDENT, [JMH_REF_LUM, JMH_REF_LUM, JMH_REF_LUM]));
        var Mc = matmul(M_RGB_to_CAM16, scaleDiag(IDENT, D_RGB));

        var fac = 43.0 * SURROUND[2];
        var cr = [[crToAab[0][0] / A_w, crToAab[0][1] * fac, crToAab[0][2] * fac],
                  [crToAab[1][0] / A_w, crToAab[1][1] * fac, crToAab[1][2] * fac],
                  [crToAab[2][0] / A_w, crToAab[2][1] * fac, crToAab[2][2] * fac]];

        var model_gamma = SURROUND[1] * (1.48 + Math.sqrt(JMH_YB / JMH_REF_LUM));

        // ── 输出方向定案（v1 判错 3 处，留痕）──
        //
        // 「转置」不是统一加一层就完事的：要看该矩阵在 GLSL 里**被谁乘**。
        // GLSL `m * v` == Python `vecmat(v, transpose(m))`，所以：
        //   · 若 Python 是 `vecmat(x, M)`（x 在左）⇒ GLSL 要 `transpose(M) * x` ⇒ 传 transpose(M)
        //   · 若 Python 是 `matvec(M, x)`（M 在左）⇒ GLSL 要 `M * x`         ⇒ 传 **M 原样**
        //
        // v1 的错误：
        //   cr 传了 transpose(cr)，但 GLSL 的 jmhToRgb 里写的是 `u_crInv * Aab`，
        //   即 ra = crInv_gl * Aab = vecmat(Aab, transpose(crInv_gl))，
        //   要它等于 Python 的 vecmat(Aab, matinv(cr)) ⇒
        //        transpose(crInv_gl) = matinv(cr)  ⇒  crInv_gl = transpose(matinv(cr))
        //   实测症状：纯绿往返 Δ=0.375（paf/pai 是逐通道标量，无法纠正跨通道混叠）。
        //
        // 定案（实测 _t_aces20_js_params.js 全绿）：
        //   u_jmh_Mc    : 被 `u_Mc * rgb` 乘 ⇒ Python vecmat(rgb, Mc) ⇒ transpose(Mc)
        //   u_jmh_cr    : 被 `u_cr * ra`  乘 ⇒ Python vecmat(ra,  cr) ⇒ transpose(cr)
        //   u_jmh_crInv : 被 `u_crInv * Aab` 乘 ⇒ 需 transpose(matinv(cr))
        //   u_jmh_McInv : 被 `u_McInv * cr`  乘 ⇒ 需 transpose(matinv(Mc))
        return {
            Mc: transpose(Mc),
            cr: transpose(cr),
            crInv: transpose(matinv(cr)),
            McInv: transpose(matinv(Mc)),
            cz: model_gamma,
            _raw: { Mc: Mc, cr: cr, M16: M16, R2X: R2X, D_RGB: D_RGB, A_w: A_w }
        };
    }

    function getJMhParams(prims, key) {
        key = key || 'ap1';
        if (!Object.prototype.hasOwnProperty.call(_jmhCache, key)) {
            _jmhCache[key] = initJMhParams(prims || AP1);
        }
        return _jmhCache[key];
    }

    /** 缓存命中判据（供测试与调试；业务侧不需要）。 */
    function hasJMhCache(key) {
        return Object.prototype.hasOwnProperty.call(_jmhCache, key);
    }

    // ============================================================
    // TSParams（Python init_TSParams 逐行移植）
    // ============================================================
    var _tsCache = {};

    function initTSParams(peakLuminance) {
        var n = Math.max(peakLuminance, 1e-6);
        var n_r = 100.0, g = 1.15, c = 0.18, c_d = 10.013, w_g = 0.14, t_1 = 0.04;
        var r_hit_min = 128.0, r_hit_max = 896.0;
        var LOG_100 = Math.log(10000.0 / 100.0);

        var r_hit = r_hit_min + (r_hit_max - r_hit_min) * (Math.log(n / n_r) / LOG_100);
        var m_0 = n / n_r;
        var m_1 = 0.5 * (m_0 + Math.sqrt(m_0 * (m_0 + 4.0 * t_1)));
        var u = Math.pow((r_hit / m_1) / ((r_hit / m_1) + 1.0), g);
        var m = m_1 / u;
        var w_i = Math.log(n / 100.0) / Math.log(2.0);
        var c_t = c_d / n_r * (1.0 + w_i * w_g);
        var g_ip = 0.5 * (c_t + Math.sqrt(c_t * (c_t + 4.0 * t_1)));
        var g_ipp2 = -(m_1 * Math.pow(g_ip / m, 1.0 / g)) / (Math.pow(g_ip / m, 1.0 / g) - 1.0);
        var w_2 = c / g_ipp2;
        var s_2 = w_2 * m_1;
        var u_2 = Math.pow((r_hit / m_1) / ((r_hit / m_1) + w_2), g);
        var m_2 = m_1 / u_2;

        return {
            n: n, n_r: n_r, g: g, c: c, c_d: c_d, w_g: w_g, t_1: t_1,
            m_0: m_0, m_1: m_1, m_2: m_2, u: u, u_2: u_2, s_2: s_2,
            w_2: w_2, g_ip: g_ip, g_ipp2: g_ipp2,
            forward_limit: 8.0 * r_hit,
            inverse_limit: n / (u_2 * n_r),
            log_peak: Math.log10(n / n_r),
            r_hit: r_hit
        };
    }

    function getTSParams(peak) {
        var key = String(peak);
        if (!_tsCache[key]) _tsCache[key] = initTSParams(peak);
        return _tsCache[key];
    }

    /** 字段顺序必须与 aces.js 的 GLSL struct TSParams **逐字段一致**。 */
    var TS_FIELD_ORDER = [
        'n_r', 'g', 'c', 'c_d', 'w_g', 't_1', 'm_0', 'm_1', 'm_2',
        'u', 'u_2', 's_2', 'w_2', 'g_ip', 'g_ipp2', 'n', 'log_peak',
        'forward_limit', 'inverse_limit'
    ];

    /** 打包成 20 个 float（5 个 vec4），末尾补零以对齐 uniform4fv。 */
    function packTSParams(p) {
        var out = [];
        for (var i = 0; i < TS_FIELD_ORDER.length; i++) out.push(p[TS_FIELD_ORDER[i]]);
        while (out.length < 20) out.push(0);
        return out;
    }

    /** 前向 tone scale（JS 侧镜像，供对照脚本用，不参与渲染）。 */
    function tonescaleFwd(x, p) {
        var f = p.m_2 * Math.pow(Math.max(0.0, x) / (x + p.s_2), p.g);
        var h = Math.max(0.0, f * f / (f + p.t_1));
        return h * p.n_r;
    }

    window.ACESParams = {
        version: '1.0.0',
        AP1: AP1,
        CAM16_PRI: CAM16_PRI,
        TS_FIELD_ORDER: TS_FIELD_ORDER,
        initJMhParams: initJMhParams,
        getJMhParams: getJMhParams,
        hasJMhCache: hasJMhCache,
        initTSParams: initTSParams,
        getTSParams: getTSParams,
        packTSParams: packTSParams,
        tonescaleFwd: tonescaleFwd,
        _internal: {
            matmul: matmul, matvec: matvec, vecmat: vecmat, matinv: matinv,
            transpose: transpose, scaleDiag: scaleDiag, rgbToXYZCol: rgbToXYZCol,
            paf: paf, IDENT: IDENT, BASE_CR_TO_AAB: BASE_CR_TO_AAB
        }
    };
})();
