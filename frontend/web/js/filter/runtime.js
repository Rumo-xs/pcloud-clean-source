/**
 * filter/runtime.js - WebGL 运行时
 * 职责：WebGL shader 编译/渲染循环/启停控制
 * 加载顺序：第 1 个加载（最先加载），声明全局常量与状态变量供后续模块使用
 */
'use strict';

// ===== 导出到全局的标识符 =====
const FILTER_API_SYMBOL = '__filterModule__';

// ===== 参数定义 =====
const FILTER_PARAMS = [
    { key: 'exposure', tab: 'basic', label: '曝光度', min: -100, max: 100, default: 0, signed: true },
    { key: 'contrast', tab: 'basic', label: '对比度', min: -100, max: 100, default: 0, signed: true },
    { key: 'highlights', tab: 'basic', label: '高光', min: -100, max: 100, default: 0, signed: true },
    { key: 'shadows', tab: 'basic', label: '阴影', min: -100, max: 100, default: 0, signed: true },
    { key: 'whites', tab: 'basic', label: '白色', min: -100, max: 100, default: 0, signed: true },
    { key: 'blacks', tab: 'basic', label: '黑色', min: -100, max: 100, default: 0, signed: true },
    { key: 'temperature', tab: 'color', label: '色温', min: -100, max: 100, default: 0, signed: true },
    { key: 'tint', tab: 'color', label: '色调', min: -50, max: 50, default: 0, signed: true },
    { key: 'saturation', tab: 'color', label: '饱和度', min: -100, max: 100, default: 0, signed: true },
    { key: 'vibrance', tab: 'color', label: '自然饱和度', min: -100, max: 100, default: 0, signed: true },
    { key: 'fadedFilm', tab: 'creative', label: '淡化胶片', min: 0, max: 100, default: 0, signed: false },
    { key: 'sharpen', tab: 'creative', label: '锐化', min: 0, max: 100, default: 0, signed: false },
    { key: 'usmRadius', tab: 'creative', label: '锐化/清晰度半径', min: 1, max: 24, default: 2, signed: false },
    { key: 'usmThreshold', tab: 'creative', label: '锐化阈值', min: 0, max: 100, default: 10, signed: false },
    { key: 'vignette', tab: 'creative', label: '晕影', min: 0, max: 100, default: 0, signed: false },
    { key: 'grain', tab: 'creative', label: '颗粒', min: 0, max: 100, default: 0, signed: false },
    { key: 'splitToneHighlightHue', tab: 'creative', label: '分离高光色相', min: 0, max: 360, default: 0, signed: false, unit: '°' },
    { key: 'splitToneHighlightSat', tab: 'creative', label: '分离高光饱和', min: 0, max: 100, default: 0, signed: false },
    { key: 'splitToneShadowHue', tab: 'creative', label: '分离阴影色相', min: 0, max: 360, default: 0, signed: false, unit: '°' },
    { key: 'splitToneShadowSat', tab: 'creative', label: '分离阴影饱和', min: 0, max: 100, default: 0, signed: false },
    { key: 'shadowR', tab: 'balance', label: '阴影红', min: -100, max: 100, default: 0, signed: true },
    { key: 'shadowG', tab: 'balance', label: '阴影绿', min: -100, max: 100, default: 0, signed: true },
    { key: 'shadowB', tab: 'balance', label: '阴影蓝', min: -100, max: 100, default: 0, signed: true },
    { key: 'midtoneR', tab: 'balance', label: '中间调红', min: -100, max: 100, default: 0, signed: true },
    { key: 'midtoneG', tab: 'balance', label: '中间调绿', min: -100, max: 100, default: 0, signed: true },
    { key: 'midtoneB', tab: 'balance', label: '中间调蓝', min: -100, max: 100, default: 0, signed: true },
    { key: 'highlightR', tab: 'balance', label: '高光红', min: -100, max: 100, default: 0, signed: true },
    { key: 'highlightG', tab: 'balance', label: '高光绿', min: -100, max: 100, default: 0, signed: true },
    { key: 'highlightB', tab: 'balance', label: '高光蓝', min: -100, max: 100, default: 0, signed: true },
    { key: 'preserveLuminance', tab: 'balance', type: 'toggle', default: true },
    { key: 'clarity', tab: 'effects', label: '清晰度', min: -100, max: 100, default: 0, signed: true },
    { key: 'localContrast', tab: 'effects', label: '局部对比(通透)', min: 0, max: 100, default: 0, signed: false },
    { key: 'dehaze', tab: 'effects', label: '去雾(通透)', min: 0, max: 100, default: 0, signed: false },
    { key: 'bloom', tab: 'effects', label: '柔光光晕', min: 0, max: 100, default: 0, signed: false },
    { key: 'skinSmooth', tab: 'effects', label: '肤色柔化', min: 0, max: 100, default: 0, signed: false },
    // ===== 新增：专业调色 - 输入色彩空间转换 (CST) =====
    // 任何素材（Rec709/LOG/HLG/HDR）先还原到 Rec709 再调色，避免灰片/过曝/偏色
    { key: 'inputColorSpace', tab: 'basic', type: 'select', label: '素材类型', default: 'rec709', options: [
        { value: 'rec709', label: 'Rec.709 普通' },
        { value: 'log', label: 'LOG 灰片' },
        { value: 'hlg', label: 'HLG (HDR)' },
        { value: 'hdr', label: 'HDR / PQ' }
    ]},
    { key: 'cstStrength', tab: 'basic', label: '还原强度', min: 0, max: 100, default: 100, signed: false },
    // ===== 新增：高级调色 =====
    { key: 'curveEnabled', tab: 'curve', type: 'toggle', default: false },
    { key: 'hslEnabled', tab: 'hsl', type: 'toggle', default: false },
    { key: 'hslHue', tab: 'hsl', label: '目标色相', min: 0, max: 360, default: 0, signed: false, unit: '°' },
    { key: 'hslHueRange', tab: 'hsl', label: '色相容差', min: 0, max: 180, default: 30, signed: false, unit: '°' },
    { key: 'hslSat', tab: 'hsl', label: '饱和度', min: -100, max: 100, default: 0, signed: true },
    { key: 'hslLight', tab: 'hsl', label: '亮度', min: -100, max: 100, default: 0, signed: true },
    { key: 'hslHueRotate', tab: 'hsl', label: '色相旋转', min: -180, max: 180, default: 0, signed: true, unit: '°' },
    { key: 'lutEnabled', tab: 'lut', type: 'toggle', default: false },
    { key: 'lutStrength', tab: 'lut', label: 'LUT 强度', min: 0, max: 100, default: 100, signed: false },
    // ===== 新增：超分辨率（Super-Resolution）=====
    { key: 'superRes', tab: 'sr', type: 'toggle', default: false },
    { key: 'superResScale', tab: 'sr', label: '放大倍数', min: 1, max: 2, step: 0.1, default: 1.5, signed: false },
    { key: 'superResStrength', tab: 'sr', label: '锐化强度', min: 0, max: 100, default: 50, signed: false },
    { key: 'aiSuperRes', tab: 'sr', type: 'toggle', default: false }
];

// ===== ACES 色彩管理字段（tab='aces'）=====
// 定义来源是 color/ui.js 的 ACESUI.fields()（单一来源，避免两处硬编码漂移）。
// ⚠ 加载顺序保证：filter.js 的 MODULES 里 color/* 排在 runtime 之前，
//   故此处 ACESUI 必然已就绪；用 try 兜底仅为防止单模块加载失败时整条滤镜链崩掉。
// 用 push 而非字面量展开：FILTER_PARAMS 是 const 数组，push 合法且保持定义集中。
(function registerAcesParams() {
    var src = null;
    try {
        if (window.ACESUI && typeof window.ACESUI.fields === 'function') src = window.ACESUI.fields();
    } catch (e) {
        console.warn('[filter] ACESUI 字段读取失败:', e);
    }
    if (!src || !src.length) {
        console.warn('[filter] ACES 字段未注册（color/ui.js 未加载？）—— ACES 面板将为空');
        return;
    }
    for (var i = 0; i < src.length; i++) {
        // 去重：重复 key 会让 ui.js 的 findParam 命中错误定义
        var dup = false;
        for (var j = 0; j < FILTER_PARAMS.length; j++) {
            if (FILTER_PARAMS[j].key === src[i].key) { dup = true; break; }
        }
        if (!dup) FILTER_PARAMS.push(src[i]);
    }
})();

// ===== 常量定义 =====
const CUSTOM_PRESETS_KEY = 'custom_filter_presets';
const FILTER_SETTINGS_KEY = 'lumetri_filter_settings';
const FILTER_CURVE_KEY = 'lumetri_filter_curve';   // 曲线控制点（独立于 settings，避免污染预设/同步）

// ===== 状态变量 =====
let currentPresetId = 'builtin_original';
let serverPresetsCache = [];
let serverPresetsLoaded = false;

// WebGL状态
let filterGlContext = null;
let filterCanvas = null;
let filterEnabled = false;
let filterAnimationFrameId = null;
let filterVideoElement = null;

// ===== 新帧计数 + 脏检查（性能）=====
// 原实现按 requestAnimationFrame（显示器刷新率 60~144Hz）**无条件**重绘并
// texImage2D 上传整帧，而视频只有 30fps → 2~5 倍的无效上传，且与 WebRTC 收包/解码
// 抢主线程（表现为开滤镜后掉帧、鼠标卡）。现在只在"视频真出了新帧"或"参数/尺寸变化"
// 时才重绘，rAF 只当心跳。不支持 requestVideoFrameCallback 时退回原行为。
let filterVideoFrameSeq = 0;      // 视频真实新帧计数（rVFC 驱动）
let filterRenderedSeq = -1;       // 上次重绘时的帧序号
let filterDrawSig = '';           // 上次重绘的参数/尺寸签名
let filterRvfcOn = false;

function startFilterFrameCounter(v) {
    if (!v || !v.requestVideoFrameCallback) {
        filterRvfcOn = false;
        return;
    }
    filterRvfcOn = true;
    filterVideoFrameSeq = 0;
    filterRenderedSeq = -1;
    filterDrawSig = '';
    (function tick() {
        if (!filterEnabled || !v || !v.requestVideoFrameCallback) return;
        v.requestVideoFrameCallback(function () {
            filterVideoFrameSeq++;
            tick();
        });
    })();
}

// 曲线 / LUT 纹理（第二、三纹理单元）
let filterCurveTex = null;
let filterLutTex = null;
let filterCurveData = null;     // Uint8Array(256*4)
let filterLutData = null;       // { data: Uint8Array, w, h }
let filterCurveDirty = false;
let filterLutDirty = false;
let filterLutSize = 0;

// ===== WebGL着色器 =====
const FILTER_VERTEX_SHADER = `
    attribute vec2 a_position;
    attribute vec2 a_texCoord;
    varying vec2 v_texCoord;
    void main() {
        gl_Position = vec4(a_position, 0.0, 1.0);
        v_texCoord = a_texCoord;
    }
`;

const FILTER_FRAGMENT_SHADER = `
    #ifdef GL_FRAGMENT_PRECISION_HIGH
    precision highp float;
    #else
    precision mediump float;
    #endif
    varying vec2 v_texCoord;
    uniform sampler2D u_texture;

    uniform float u_exposure;
    uniform float u_contrast;
    uniform float u_highlights;
    uniform float u_shadows;
    uniform float u_whites;
    uniform float u_blacks;
    uniform float u_temperature;
    uniform float u_tint;
    uniform float u_saturation;
    uniform float u_vibrance;
    uniform float u_fadedFilm;
    uniform float u_sharpen;
    uniform float u_vignette;
    uniform float u_grain;
    uniform float u_splitToneHighlightHue;
    uniform float u_splitToneHighlightSat;
    uniform float u_splitToneShadowHue;
    uniform float u_splitToneShadowSat;
    uniform float u_shadowR;
    uniform float u_shadowG;
    uniform float u_shadowB;
    uniform float u_midtoneR;
    uniform float u_midtoneG;
    uniform float u_midtoneB;
    uniform float u_highlightR;
    uniform float u_highlightG;
    uniform float u_highlightB;
    uniform bool u_preserveLuminance;
    uniform float u_clarity;
    // 通透光影：局部对比 / 去雾 / 柔光光晕 / 肤色柔化
    uniform float u_localContrast;
    uniform float u_dehaze;
    uniform float u_bloom;
    uniform float u_skinSmooth;
    uniform vec2 u_texSize;

    // 新增：曲线 / HSL 二级 / 3D LUT / USM
    uniform sampler2D u_curveTex;
    uniform bool u_curveEnabled;
    uniform sampler2D u_lutTex;
    uniform bool u_lutEnabled;
    uniform float u_lutSize;
    uniform float u_lutStrength;
    uniform bool u_hslEnabled;
    uniform float u_hslHue;
    uniform float u_hslHueRange;
    uniform float u_hslSat;
    uniform float u_hslLight;
    uniform float u_hslHueRotate;
    uniform vec2 u_texelSize;
    uniform float u_sharpenRadius;
    uniform float u_sharpenThreshold;

    // 专业调色：输入色彩空间转换 (CST)
    uniform int u_inputSpace;    // 0=Rec709 1=LOG 2=HLG 3=HDR/PQ
    uniform float u_cstStrength; // 0-1

    // 超分辨率（路径A）：边缘自适应非锐化
    uniform float u_superRes;
    uniform float u_srStrength;
    uniform float u_srThresh;

    float luminance(vec3 color) {
        return dot(color, vec3(0.2126, 0.7152, 0.0722));
    }

    float hue2rgb(float p, float q, float t) {
        if (t < 0.0) t += 1.0;
        if (t > 1.0) t -= 1.0;
        if (t < 1.0 / 6.0) return p + (q - p) * 6.0 * t;
        if (t < 1.0 / 2.0) return q;
        if (t < 2.0 / 3.0) return p + (q - p) * (2.0 / 3.0 - t) * 6.0;
        return p;
    }

    vec3 hslToRgb(float h, float s, float l) {
        float r, g, b;
        if (s == 0.0) {
            r = g = b = l;
        } else {
            float q = l < 0.5 ? l * (1.0 + s) : l + s - l * s;
            float p = 2.0 * l - q;
            r = hue2rgb(p, q, h + 1.0 / 3.0);
            g = hue2rgb(p, q, h);
            b = hue2rgb(p, q, h - 1.0 / 3.0);
        }
        return vec3(r, g, b);
    }

    vec3 hueToRgb(float hue) {
        float h = mod(hue / 360.0, 1.0);
        return hslToRgb(h, 1.0, 0.5);
    }

    vec3 rgb2hsl(vec3 c) {
        float maxc = max(c.r, max(c.g, c.b));
        float minc = min(c.r, min(c.g, c.b));
        float l = (maxc + minc) * 0.5;
        float h = 0.0;
        float s = 0.0;
        float d = maxc - minc;
        if (d > 0.00001) {
            if (l < 0.5) s = d / (maxc + minc);
            else s = d / (2.0 - maxc - minc);
            if (maxc == c.r) h = (c.g - c.b) / d + (c.g < c.b ? 6.0 : 0.0);
            else if (maxc == c.g) h = (c.b - c.r) / d + 2.0;
            else h = (c.b - c.g) / d + 4.0;
            h /= 6.0;
        }
        return vec3(h, s, l);
    }

    vec3 hsl2rgb(vec3 hsl) {
        float h = hsl.x, s = hsl.y, l = hsl.z;
        vec3 rgb = vec3(l);
        if (s > 0.0) {
            float q = l < 0.5 ? l * (1.0 + s) : l + s - l * s;
            float p = 2.0 * l - q;
            rgb.r = hue2rgb(p, q, h + 1.0 / 3.0);
            rgb.g = hue2rgb(p, q, h);
            rgb.b = hue2rgb(p, q, h - 1.0 / 3.0);
        }
        return rgb;
    }

    float random(vec2 co) {
        return fract(sin(dot(co.xy, vec2(12.9898, 78.233))) * 43758.5453);
    }

    // ===== 输入色彩空间转换 (CST) v2：把 LOG/HLG/PQ 素材规范化到 Rec.709 显示编码 =====
    // ⚠★ v1 四档三错的根因（2026-09-29 修，留痕）：
    //   · log 档：logToLin(x)=pow(x,2.2) 与 linTo709 的 pow(1/2.2) 相互抵消 ⇒ 整档空转，
    //     「灰片一键还原」内置预设实际什么都没做；
    //   · hlg 档：逆 OETF 输出场景线性直接喂 Reinhard（无参考白归一）⇒ 18% 灰只出 ~30%（应 ~46%）；
    //   · hdr 档：pqEotfInv 返回归一化值(1.0=10000nit) 却按 nit 再 ×0.01 ⇒ 100-nit 白成 0.0001
    //     ⇒ 画面近黑（差 4 个数量级）。与 aces.js ODT v2.0.1 的 pqEotf 量纲错同族。
    // v2 统一管线：解码 → 显示线性(1.0=SDR漫反射白) → toneSDR 肩部 → gamma2.2 编码。
    //   锚点（Python 权威 _t_cst_verify.py 复算，GPU 侧 _t_cst_mathcheck.js 对拍）：
    //   18% 灰 → 45.9% 信号（LOG/HLG/PQ 三档一致）；90% 白 → 91.4%；
    //   PQ 203nit 参考白 → 92.9%；1000nit 高光 → 99.1%。
    //   toneSDR 膝点 K=0.7 以下原样保留（灰调零干预，Lumetri 控件所见即所得）。
    // ⚠★ hlgOetfInv / pqEotfInv 的归属（v2 定案，真 bug，留痕）：
    //   这两个函数原本在此处定义，而 ACES 的 prologue（注入在本 shader 前部）
    //   里也定义了同名函数 ⇒ 拼接后同一 translation unit 出现两份函数体 ⇒
    //       ERROR: 0:886: 'hlgOetfInv' : function already has a body
    //       ERROR: 0:894: 'pqEotfInv'  : function already has a body
    //   ⇒ 整个片段着色器编译失败 ⇒ **滤镜全失效**（不只是 ACES 失效，连基础调色都没了）。
    //   两处实现**逐行数值等价**（HLG BT.2100 逆 OETF；PQ ST.2084 逆 EOTF），
    //   故：ACES 在场时用 ACES 的版本；ACES 缺席（prologue 未注入）时用下面这份本地副本。
    //   靠 ACES_PIPELINE 段里的 "#define ACES_PROLOGUE_PRESENT 1" 做编译期二选一 ——
    //   ⚠ 本行注释禁止出现裸反引号：此段处于 GLSL 模板字符串内部，反引号会截断字符串
    //   ⇒ 后续 GLSL 被当 JS 解析 ⇒ SyntaxError ⇒ 整个 filter 模块失效（2026-09-29 实修）。
    //   GLSL ES 1.00 支持 #ifdef，这是唯一能在"两种源码拼接形态"下都正确的方式。
    #ifndef ACES_PROLOGUE_PRESENT
    float hlgOetfInv(float x) {
        // HLG 逆 OETF（BT.2100）：把 HLG 编码还原为线性光
        float a = 0.17883277, b = 0.28466892, c = 0.55991073;
        if (x <= 0.5) {
            return x * x / 3.0;
        }
        return (exp((x - c) / a) + b) / 12.0;
    }
    float pqEotfInv(float x) {
        // PQ 逆 EOTF（ST.2084）：把 PQ 编码还原为线性光（峰值 10000 nit）
        float m1 = 0.1593017578125, m2 = 78.84375;
        float c1 = 0.8359375, c2 = 18.8515625, c3 = 18.6875;
        float xp = pow(max(x, 0.0), 1.0 / m2);
        float num = max(xp - c1, 0.0);
        float den = max(c2 - c3 * xp, 1e-6);
        return pow(num / den, 1.0 / m1);
    }
    float sLog3ToLinear(float x) {
        // Sony S-Log3 官方反函数 v2 —— 与 aces.js / Python 权威 _t_aces_verify.py 逐行同源。
        // ⚠ log 段指数必须是 (x*1023-420)/261.5；写成 (x-420/1023)*261.5/1023 是 v1 错式
        //   （乘除反了，往返误差 0.54，高光压暗约 2.2 档）—— aces.js 同函数已因此修过一轮。
        float cut = 171.2102946929 / 1023.0;
        return x >= cut
            ? (pow(10.0, (x * 1023.0 - 420.0) / 261.5) * 0.19 - 0.01)
            : (x - 95.0 / 1023.0) * 0.01125000 / (171.2102946929 / 1023.0 - 95.0 / 1023.0);
    }
    #endif

    // 肩部压缩（C1 连续）：K 以下原样保留（灰调零干预），以上软压渐近 1（高光不硬截）。
    //   g(K)=K、g'(K)=1、g(∞)=1；场景 0.9→0.82、1.0→0.85、2×→0.952、4×→0.973。
    float toneSDR(float x) {
        const float K = 0.7;
        if (x <= K) return x;
        float r = x - K;
        return K + (1.0 - K) * r / (r + (1.0 - K));
    }
    vec3 toneSDR3(vec3 x) { return vec3(toneSDR(x.r), toneSDR(x.g), toneSDR(x.b)); }
    vec3 linTo709(vec3 lin) {
        // 线性光 -> Rec709 显示（gamma 2.2 近似）
        return clamp(pow(max(lin, vec3(0.0)), vec3(1.0 / 2.2)), 0.0, 1.0);
    }
    vec3 inputCST(vec3 color) {
        vec3 lin;
        if (u_inputSpace == 1) {
            // LOG 灰片：S-Log3 解码（LogC3/V-Log 曲线形状近似，中灰偏差 ≤ ±0.3 档）。
            // 场景线性(0.18=灰)直接按显示线性使用 —— 与 HLG 档同为 0.18-gray 域，三档锚点一致。
            lin = vec3(sLog3ToLinear(color.r), sLog3ToLinear(color.g), sLog3ToLinear(color.b));
        } else if (u_inputSpace == 2) {
            // HLG (BT.2100)：逆 OETF → 场景线性。⚠ 有意不做 OOTF（场景 referred 解释）：
            //   18% 灰卡 = 场景 0.18 = 信号 0.6723，直接落回 0.18 → 46%。
            //   若按 BT.2408 显示 referred（^1.2 再 /0.20319），灰会落 ~70% 信号，画面发灰。
            lin = vec3(hlgOetfInv(color.r), hlgOetfInv(color.g), hlgOetfInv(color.b));
        } else if (u_inputSpace == 3) {
            // HDR/PQ (ST.2084)：pqEotfInv 返回归一化值（1.0 = 10000 nit，不是 nit！）
            //   ×10000 得 nit，再除以 BT.2408 HDR 参考白 203nit → 显示线性（diffuse 白 ≈ 1.0）。
            lin = vec3(pqEotfInv(color.r), pqEotfInv(color.g), pqEotfInv(color.b)) * (10000.0 / 203.0);
        } else {
            return color;   // rec709：不转换
        }
        vec3 out709 = linTo709(toneSDR3(lin));
        // strength 语义 = 转换结果不透明度：0 全原始编码、100 全转换（中间为常规混合）
        return mix(color, out709, u_cstStrength);
    }

    // 3D LUT（tiled 图集）三线性采样
    vec3 lutSlice(float rI, float gI, float bIdx, float tilesPerRow, float rows, float N) {
        float tx = mod(bIdx, tilesPerRow);
        float ty = floor(bIdx / tilesPerRow);
        float y0 = floor(rI); float y1 = min(y0 + 1.0, N - 1.0); float yf = rI - y0;
        float x0 = floor(gI); float x1 = min(x0 + 1.0, N - 1.0); float xf = gI - x0;
        float u00 = (tx * N + x0 + 0.5) / (tilesPerRow * N);
        float v00 = (ty * N + y0 + 0.5) / (rows * N);
        float u10 = (tx * N + x1 + 0.5) / (tilesPerRow * N);
        float v10 = (ty * N + y1 + 0.5) / (rows * N);
        vec3 s00 = texture2D(u_lutTex, vec2(u00, v00)).rgb;
        vec3 s10 = texture2D(u_lutTex, vec2(u10, v00)).rgb;
        vec3 s01 = texture2D(u_lutTex, vec2(u00, v10)).rgb;
        vec3 s11 = texture2D(u_lutTex, vec2(u10, v10)).rgb;
        vec3 a = mix(s00, s10, xf);
        vec3 b = mix(s01, s11, xf);
        return mix(a, b, yf);
    }

    vec3 sampleLUT(vec3 rgb) {
        float N = u_lutSize;
        float rI = clamp(rgb.r, 0.0, 1.0) * (N - 1.0);
        float gI = clamp(rgb.g, 0.0, 1.0) * (N - 1.0);
        float bI = clamp(rgb.b, 0.0, 1.0) * (N - 1.0);
        float tilesPerRow = ceil(sqrt(N));
        float rows = ceil(N / tilesPerRow);
        float b0 = floor(bI);
        float b1 = min(b0 + 1.0, N - 1.0);
        float bf = bI - b0;
        vec3 c0 = lutSlice(rI, gI, b0, tilesPerRow, rows, N);
        vec3 c1 = lutSlice(rI, gI, b1, tilesPerRow, rows, N);
        return mix(c0, c1, bf);
    }

    // ===== 通透光影算子：原始帧低频分量（固定 9 次纹理采样，不重复执行 grade()）=====
    vec3 tapRaw(vec2 uv) { return clamp(texture2D(u_texture, uv).rgb, 0.0, 1.0); }
    vec3 blur9raw(vec2 uv, float rpx) {
        vec2 o = u_texelSize * max(rpx, 1.0);
        vec3 s = tapRaw(uv);
        s += tapRaw(uv + vec2(-o.x, -o.y)) + tapRaw(uv + vec2(0.0, -o.y)) + tapRaw(uv + vec2(o.x, -o.y));
        s += tapRaw(uv + vec2(-o.x, 0.0)) + tapRaw(uv + vec2(o.x, 0.0));
        s += tapRaw(uv + vec2(-o.x, o.y)) + tapRaw(uv + vec2(0.0, o.y)) + tapRaw(uv + vec2(o.x, o.y));
        return s / 9.0;
    }
    // 低频分量按当前色调搬移亮度，避免与已调色画面 tone 不匹配产生硬边
    vec3 lowTone(vec2 uv, float rpx, vec3 ref) {
        vec3 b = blur9raw(uv, rpx);
        return b * (luminance(ref) / max(luminance(b), 0.02));
    }
    // 肤色掩膜（YCbCr 黄橙窗 + 亮度下限）
    float skinMask(vec3 c) {
        float y = luminance(c);
        float cb = 0.5 + (c.b - y) * 0.564;
        float cr = 0.5 + (c.r - y) * 0.713;
        float m = smoothstep(0.33, 0.40, cb) * (1.0 - smoothstep(0.50, 0.56, cb));
        m *= smoothstep(0.50, 0.54, cr) * (1.0 - smoothstep(0.64, 0.70, cr));
        return m * smoothstep(0.14, 0.26, y);
    }

    // 主调色管线（steps 1-14 + 曲线 + HSL 二级 + 3D LUT），供 USM 多次邻域采样复用
    vec3 grade(vec2 uv) {
        vec4 t = texture2D(u_texture, uv);
        vec3 color = t.rgb;

        // 0. 输入色彩空间转换 (CST)：LOG/HLG/HDR 素材先还原到 Rec709
        color = inputCST(color);

        // 0b. ACES 色彩管理（工作空间 = 显示域线性，故必须紧跟输入变换之后、
        //     在任何风格化调整之前 —— 后续 Lumetri 参数才有统一的数值基础）。
        //     acesApply 内部在 u_acesEnabled == 0 时原样返回，关闭零成本。
        //     ⚠ 定义在 ACES_PIPELINE 段（注入于本 shader 前部），此处调用合法。
        color = acesApply(color);
        float lum = luminance(color);

        // 1. 曝光
        color *= pow(2.0, u_exposure / 100.0);
        lum = luminance(color);

        // 2. 对比度
        float contrastFactor = u_contrast / 100.0;
        color = (color - 0.5) * (1.0 + contrastFactor) + 0.5;
        color = clamp(color, 0.0, 1.0);
        lum = luminance(color);

        // 2b. RGB 曲线（按通道重映射）
        if (u_curveEnabled) {
            float r = texture2D(u_curveTex, vec2(clamp(color.r, 0.0, 1.0), 0.5)).r;
            float g = texture2D(u_curveTex, vec2(clamp(color.g, 0.0, 1.0), 0.5)).g;
            float b = texture2D(u_curveTex, vec2(clamp(color.b, 0.0, 1.0), 0.5)).b;
            color = vec3(r, g, b);
            lum = luminance(color);
        }

        // 3. 高光
        if (u_highlights != 0.0) {
            float highlightMask = smoothstep(0.4, 1.0, lum);
            vec3 highlightAdj = color + (color - vec3(lum)) * (u_highlights / 100.0) * 0.8;
            color = mix(color, highlightAdj, highlightMask);
            color = clamp(color, 0.0, 1.0);
        }

        // 4. 阴影
        if (u_shadows != 0.0) {
            float shadowMask = 1.0 - smoothstep(0.0, 0.6, lum);
            vec3 shadowAdj = color + (color - vec3(lum)) * (u_shadows / 100.0) * 0.8;
            color = mix(color, shadowAdj, shadowMask);
            color = clamp(color, 0.0, 1.0);
        }

        // 5. 白色
        if (u_whites != 0.0) {
            float whiteMask = smoothstep(0.6, 1.0, lum);
            float whiteFactor = 1.0 + u_whites / 100.0 * 0.5;
            vec3 whiteAdj = color * whiteFactor;
            color = mix(color, whiteAdj, whiteMask);
            color = clamp(color, 0.0, 1.0);
        }

        // 6. 黑色
        if (u_blacks != 0.0) {
            float blackMask = 1.0 - smoothstep(0.0, 0.4, lum);
            float blackFactor = 1.0 + u_blacks / 100.0 * 0.5;
            vec3 blackAdj = color * blackFactor;
            color = mix(color, blackAdj, blackMask);
            color = clamp(color, 0.0, 1.0);
        }

        // 7. 色温
        if (u_temperature != 0.0) {
            float tempAmount = u_temperature / 100.0;
            color.r += tempAmount * 0.15;
            color.b -= tempAmount * 0.15;
            color = clamp(color, 0.0, 1.0);
        }

        // 8. 色调（绿/品红）
        if (u_tint != 0.0) {
            float tintAmount = u_tint / 50.0;
            color.g += tintAmount * 0.1;
            color.r -= tintAmount * 0.05;
            color.b += tintAmount * 0.05;
            color = clamp(color, 0.0, 1.0);
        }

        lum = luminance(color);

        // 9. 饱和度
        if (u_saturation != 0.0) {
            float satFactor = 1.0 + u_saturation / 100.0;
            color = mix(vec3(lum), color, satFactor);
            color = clamp(color, 0.0, 1.0);
        }

        // 10. 自然饱和度
        if (u_vibrance != 0.0) {
            float maxC = max(color.r, max(color.g, color.b));
            float minC = min(color.r, min(color.g, color.b));
            float currentSat = maxC - minC;
            float vibranceAmount = u_vibrance / 100.0;
            float vibranceFactor = 1.0 + vibranceAmount * (1.0 - currentSat);
            color = mix(vec3(lum), color, vibranceFactor);
            color = clamp(color, 0.0, 1.0);
        }

        // 10b. HSL 二级调色（按色相范围选区）
        if (u_hslEnabled) {
            vec3 hsl = rgb2hsl(color);
            float hue = hsl.x * 360.0;
            float hueDiff = abs(hue - u_hslHue);
            hueDiff = min(hueDiff, 360.0 - hueDiff);
            float hueMask = 1.0 - smoothstep(u_hslHueRange, u_hslHueRange + 25.0, hueDiff);
            float mask = clamp(hueMask, 0.0, 1.0);
            vec3 sel = color;
            if (u_hslHueRotate != 0.0) {
                vec3 sh = rgb2hsl(sel);
                sh.x = fract(sh.x + u_hslHueRotate / 360.0);
                sel = hsl2rgb(sh);
            }
            float selLum = luminance(sel);
            sel = mix(vec3(selLum), sel, 1.0 + u_hslSat / 100.0);
            vec3 sh2 = rgb2hsl(sel);
            sh2.z = clamp(sh2.z + u_hslLight / 100.0, 0.0, 1.0);
            sel = hsl2rgb(sh2);
            color = mix(color, clamp(sel, 0.0, 1.0), mask);
        }

        // 11. 颜色平衡
        if (u_shadowR != 0.0 || u_shadowG != 0.0 || u_shadowB != 0.0 ||
            u_midtoneR != 0.0 || u_midtoneG != 0.0 || u_midtoneB != 0.0 ||
            u_highlightR != 0.0 || u_highlightG != 0.0 || u_highlightB != 0.0) {

            vec3 originalColor = color;
            float originalLum = luminance(color);

            vec3 shadowShift = vec3(u_shadowR, u_shadowG, u_shadowB) / 100.0 * 0.3;
            vec3 midtoneShift = vec3(u_midtoneR, u_midtoneG, u_midtoneB) / 100.0 * 0.3;
            vec3 highlightShift = vec3(u_highlightR, u_highlightG, u_highlightB) / 100.0 * 0.3;

            float shadowMask = 1.0 - smoothstep(0.0, 0.5, lum);
            float midtoneMask = smoothstep(0.15, 0.5, lum) * (1.0 - smoothstep(0.5, 0.85, lum));
            float highlightMask = smoothstep(0.5, 1.0, lum);

            color += shadowShift * shadowMask;
            color += midtoneShift * midtoneMask;
            color += highlightShift * highlightMask;
            color = clamp(color, 0.0, 1.0);

            if (u_preserveLuminance) {
                float newLum = luminance(color);
                float lumRatio = originalLum / max(newLum, 0.001);
                color *= lumRatio;
                color = clamp(color, 0.0, 1.0);
            }
        }

        // 12. 清晰度（中间调对比度）
        if (u_clarity != 0.0) {
            lum = luminance(color);
            float midMask = smoothstep(0.1, 0.5, lum) * (1.0 - smoothstep(0.5, 0.9, lum));
            float clarityAmount = u_clarity / 100.0 * 0.6;
            vec3 clarityAdj = color + (color - vec3(lum)) * clarityAmount;
            color = mix(color, clarityAdj, midMask);
            color = clamp(color, 0.0, 1.0);
        }

        // 13. 淡化胶片
        if (u_fadedFilm > 0.0) {
            float fadedAmount = u_fadedFilm / 100.0;
            float contrastReduction = 1.0 - fadedAmount * 0.4;
            color = (color - 0.5) * contrastReduction + 0.5;
            color += fadedAmount * 0.08;
            color = clamp(color, 0.0, 1.0);
            lum = luminance(color);
            float satReduction = 1.0 - fadedAmount * 0.3;
            color = mix(vec3(lum), color, satReduction);
            color = clamp(color, 0.0, 1.0);
        }

        // 14. 分离色调
        if (u_splitToneHighlightSat > 0.0 || u_splitToneShadowSat > 0.0) {
            lum = luminance(color);
            vec3 highlightColor = hueToRgb(u_splitToneHighlightHue);
            vec3 shadowColor = hueToRgb(u_splitToneShadowHue);

            float highlightMask = smoothstep(0.5, 1.0, lum);
            float shadowMask = 1.0 - smoothstep(0.0, 0.5, lum);

            vec3 toneMixed = color;
            toneMixed = mix(toneMixed, mix(vec3(lum), highlightColor, u_splitToneHighlightSat / 100.0), highlightMask);
            toneMixed = mix(toneMixed, mix(vec3(lum), shadowColor, u_splitToneShadowSat / 100.0), shadowMask);
            color = toneMixed;
            color = clamp(color, 0.0, 1.0);
        }

        // 14b. 3D LUT（风格化定版，放在锐化/颗粒/晕影之前）
        if (u_lutEnabled) {
            vec3 lut = sampleLUT(color);
            color = mix(color, lut, u_lutStrength);
        }

        return color;
    }

    void main() {
        vec4 texColor = texture2D(u_texture, v_texCoord);
        vec3 graded = grade(v_texCoord);
        vec3 color = graded;

        // 15. 真实 USM 锐化（邻域采样原始调色结果，unsharp = 原图 + amount*(原图-模糊)）
        if (u_sharpen > 0.0) {
            float amount = u_sharpen / 100.0;
            float radius = max(u_sharpenRadius, 0.5);
            vec2 off = u_texelSize * radius;
            vec3 blurred = vec3(0.0);
            blurred += grade(v_texCoord + vec2(-off.x, -off.y));
            blurred += grade(v_texCoord + vec2(0.0, -off.y));
            blurred += grade(v_texCoord + vec2(off.x, -off.y));
            blurred += grade(v_texCoord + vec2(-off.x, 0.0));
            blurred += graded;
            blurred += grade(v_texCoord + vec2(off.x, 0.0));
            blurred += grade(v_texCoord + vec2(-off.x, off.y));
            blurred += grade(v_texCoord + vec2(0.0, off.y));
            blurred += grade(v_texCoord + vec2(off.x, off.y));
            blurred /= 9.0;
            vec3 detail = graded - blurred;
            float maxd = max(max(abs(detail.r), abs(detail.g)), abs(detail.b));
            float gate = smoothstep(u_sharpenThreshold, u_sharpenThreshold + 0.04, maxd);
            color = graded + detail * amount * gate;
            color = clamp(color, 0.0, 1.0);
        }

        // 15b. 通透光影增强：局部对比 / 去雾 / 柔光光晕 / 肤色柔化
        // 四项共用原始帧低频分量，固定 9 次纹理采样；全部默认 0，不影响既有预设
        if (u_localContrast > 0.0 || u_dehaze > 0.0 || u_bloom > 0.0 || u_skinSmooth > 0.0) {
            float px = max(u_texSize.x, u_texSize.y);
            if (u_localContrast > 0.0) {
                vec3 d = color - lowTone(v_texCoord, max(px * 0.012, 8.0), color);
                float g = smoothstep(0.0, 0.35, max(max(abs(d.r), abs(d.g)), abs(d.b)));
                color = clamp(color + d * (u_localContrast / 100.0 * 1.6) * g, 0.0, 1.0);
            }
            if (u_dehaze > 0.0) {
                float k = u_dehaze / 100.0 * 0.55;
                vec3 veil = blur9raw(v_texCoord, max(px * 0.02, 10.0));
                veil = min(veil, vec3(max(max(veil.r, veil.g), veil.b)));
                color = clamp((color - veil * k) / (1.0 - k * 0.6), 0.0, 1.0);
            }
            if (u_bloom > 0.0) {
                float l = luminance(color);
                vec3 glow = blur9raw(v_texCoord, max(px * 0.02, 10.0)) * smoothstep(0.60, 0.95, l);
                float gate = smoothstep(0.30, 0.78, l);
                color = clamp(1.0 - (1.0 - color) * (1.0 - glow * (u_bloom / 100.0 * 0.75) * gate), 0.0, 1.0);
            }
            if (u_skinSmooth > 0.0) {
                vec3 soft = lowTone(v_texCoord, max(px * 0.004, 3.0), color);
                color = mix(color, soft, skinMask(color) * (u_skinSmooth / 100.0));
            }
        }

        // 16. 颗粒
        if (u_grain > 0.0) {
            float noise1 = random(v_texCoord * 1000.0);
            float noise2 = random(v_texCoord * 1500.0 + vec2(noise1, 0.0));
            float noise = (noise1 + noise2) * 0.5 - 0.5;
            float grainAmount = u_grain / 100.0 * 0.15;
            color += noise * grainAmount * 2.0;
            color = clamp(color, 0.0, 1.0);
        }

        // 17. 晕影
        if (u_vignette > 0.0) {
            vec2 center = v_texCoord - 0.5;
            float dist = length(center);
            float vignetteAmount = u_vignette / 100.0;
            float vignetteRadius = 0.5 + vignetteAmount * 0.3;
            float vignetteSoftness = 0.4 + vignetteAmount * 0.3;
            float vignette = 1.0 - smoothstep(vignetteRadius - vignetteSoftness, vignetteRadius + vignetteSoftness, dist);
            vignette = mix(1.0, vignette, vignetteAmount);
            color *= vignette;
        }

        // 18. 超分辨率（路径A）：边缘自适应非锐化，增强放大后的高频细节
        if (u_superRes > 0.5) {
            vec2 off = u_texelSize;
            vec3 c0 = texture2D(u_texture, v_texCoord).rgb;
            vec3 srBlur = texture2D(u_texture, v_texCoord + vec2(-off.x, -off.y)).rgb
                       + texture2D(u_texture, v_texCoord + vec2(0.0, -off.y)).rgb
                       + texture2D(u_texture, v_texCoord + vec2(off.x, -off.y)).rgb
                       + texture2D(u_texture, v_texCoord + vec2(-off.x, 0.0)).rgb
                       + texture2D(u_texture, v_texCoord + vec2(off.x, 0.0)).rgb
                       + texture2D(u_texture, v_texCoord + vec2(-off.x, off.y)).rgb
                       + texture2D(u_texture, v_texCoord + vec2(0.0, off.y)).rgb
                       + texture2D(u_texture, v_texCoord + vec2(off.x, off.y)).rgb;
            srBlur /= 8.0;
            vec3 srDetail = c0 - srBlur;
            float srEdge = length(srDetail);
            float srGate = smoothstep(u_srThresh, u_srThresh * 3.0 + 0.001, srEdge);
            color = clamp(color + srDetail * u_srStrength * srGate, 0.0, 1.0);
        }

        gl_FragColor = vec4(color, texColor.a);
    }
`;

// ===== WebGL初始化 =====

function initFilterWebGL(videoElement) {
    if (!videoElement) return false;

    if (filterCanvas) {
        destroyFilterWebGL();
    }

    try {
        filterCanvas = document.createElement('canvas');
        filterCanvas.style.cssText = 'position:absolute;top:0;left:0;width:100%;height:100%;pointer-events:none;';

        const gl = filterCanvas.getContext('webgl') || filterCanvas.getContext('experimental-webgl');
        if (!gl) {
            console.warn('WebGL不可用');
            return false;
        }

        function compileShader(type, source) {
            const shader = gl.createShader(type);
            gl.shaderSource(shader, source);
            gl.compileShader(shader);
            if (!gl.getShaderParameter(shader, gl.COMPILE_STATUS)) {
                console.error('着色器编译失败:', gl.getShaderInfoLog(shader));
                gl.deleteShader(shader);
                return null;
            }
            return shader;
        }

        // ===== ACES：把色彩管理 GLSL 注入片段着色器 =====
        // ⚠★ 插入点（v2 定案，真 bug，留痕）：**必须**在 'varying vec2 v_texCoord;' 之后，
        //   而不是追加到 FILTER_FRAGMENT_SHADER 末尾。
        //   原因：GLSL ES 1.00 要求先声明后使用，而调用链是
        //       main() → grade() → acesApply()（定义在 ACES_PIPELINE 段里）
        //   若把 prologue 追加在末尾，acesApply 的定义出现在 main() 之后 ⇒
        //       ERROR: 0:14: 'acesApply' : no matching overloaded function found
        //   锚点选 'varying vec2 v_texCoord;' 是因为它恰好位于
        //   precision 声明之后、第一个函数定义（luminance）之前。
        //   另：acesApply 内部有 `if (u_acesEnabled == 0) return displayIn;` 早退，
        //   故**始终注入**即可，关闭时零成本，不需要在 JS 侧分支改写 shader 源。
        const ACES_ANCHOR = 'varying vec2 v_texCoord;';
        const buildFragmentSource = (function () {
            let prologue = '';
            try {
                if (window.ACESPipeline && typeof window.ACESPipeline.fragmentPrologue === 'function') {
                    prologue = window.ACESPipeline.fragmentPrologue() || '';
                }
            } catch (e) {
                console.warn('[filter] ACES prologue 生成失败:', e);
            }
            if (!prologue) {
                console.warn('[filter] ACES 色彩管理未注入（color 模块缺失）——滤镜仍可用，但无色彩管理');
                return function () { return FILTER_FRAGMENT_SHADER; };
            }
            const cut = FILTER_FRAGMENT_SHADER.indexOf(ACES_ANCHOR);
            if (cut < 0) {
                // 锚点消失说明有人改了 FILTER_FRAGMENT_SHADER 的结构；
                // 此时**不能**退回"追加末尾"（必然编译失败），直接不注入更安全。
                console.error('[filter] 片段着色器缺少锚点，ACES 未注入:', ACES_ANCHOR);
                return function () { return FILTER_FRAGMENT_SHADER; };
            }
            const at = cut + ACES_ANCHOR.length;
            const full = FILTER_FRAGMENT_SHADER.slice(0, at) + '\n' + prologue + '\n' +
                         FILTER_FRAGMENT_SHADER.slice(at);
            return function () { return full; };
        })();

        const vertexShader = compileShader(gl.VERTEX_SHADER, FILTER_VERTEX_SHADER);
        const fragmentShader = compileShader(gl.FRAGMENT_SHADER, buildFragmentSource());

        if (!vertexShader || !fragmentShader) return false;

        const program = gl.createProgram();
        gl.attachShader(program, vertexShader);
        gl.attachShader(program, fragmentShader);
        gl.linkProgram(program);

        if (!gl.getProgramParameter(program, gl.LINK_STATUS)) {
            console.error('程序链接失败:', gl.getProgramInfoLog(program));
            return false;
        }

        const positions = new Float32Array([-1, -1, 1, -1, -1, 1, 1, 1]);
        const texCoords = new Float32Array([0, 1, 1, 1, 0, 0, 1, 0]);

        const positionBuffer = gl.createBuffer();
        gl.bindBuffer(gl.ARRAY_BUFFER, positionBuffer);
        gl.bufferData(gl.ARRAY_BUFFER, positions, gl.STATIC_DRAW);

        const texCoordBuffer = gl.createBuffer();
        gl.bindBuffer(gl.ARRAY_BUFFER, texCoordBuffer);
        gl.bufferData(gl.ARRAY_BUFFER, texCoords, gl.STATIC_DRAW);

        const positionLoc = gl.getAttribLocation(program, 'a_position');
        const texCoordLoc = gl.getAttribLocation(program, 'a_texCoord');
        const textureLoc = gl.getUniformLocation(program, 'u_texture');

        const texture = gl.createTexture();
        gl.bindTexture(gl.TEXTURE_2D, texture);
        gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE);
        gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE);
        gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR);
        gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.LINEAR);

        // 曲线纹理（TEXTURE1）
        const curveTex = gl.createTexture();
        gl.bindTexture(gl.TEXTURE_2D, curveTex);
        gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, 1, 1, 0, gl.RGBA, gl.UNSIGNED_BYTE, new Uint8Array([255, 255, 255, 255]));
        gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE);
        gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE);
        gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR);
        gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.LINEAR);

        // LUT 纹理（TEXTURE2）
        const lutTex = gl.createTexture();
        gl.bindTexture(gl.TEXTURE_2D, lutTex);
        gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, 1, 1, 0, gl.RGBA, gl.UNSIGNED_BYTE, new Uint8Array([255, 255, 255, 255]));
        gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE);
        gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE);
        gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR);
        gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.LINEAR);

        filterGlContext = {
            gl: gl,
            program: program,
            positionBuffer: positionBuffer,
            texCoordBuffer: texCoordBuffer,
            positionLoc: positionLoc,
            texCoordLoc: texCoordLoc,
            textureLoc: textureLoc,
            texture: texture,
            curveTex: curveTex,
            lutTex: lutTex,
            uniformLocs: {}
        };

        filterVideoElement = videoElement;
        return true;
    } catch (e) {
        console.error('WebGL初始化失败:', e);
        return false;
    }
}

function destroyFilterWebGL() {
    if (filterAnimationFrameId) {
        cancelAnimationFrame(filterAnimationFrameId);
        filterAnimationFrameId = null;
    }
    if (filterGlContext) {
        const { gl, program, positionBuffer, texCoordBuffer, texture, curveTex, lutTex } = filterGlContext;
        if (curveTex) gl.deleteTexture(curveTex);
        if (lutTex) gl.deleteTexture(lutTex);
        if (texture) gl.deleteTexture(texture);
        if (positionBuffer) gl.deleteBuffer(positionBuffer);
        if (texCoordBuffer) gl.deleteBuffer(texCoordBuffer);
        if (program) gl.deleteProgram(program);
        filterGlContext = null;
    }
    if (filterCanvas && filterCanvas.parentNode) {
        filterCanvas.parentNode.removeChild(filterCanvas);
    }
    filterCanvas = null;
    filterVideoElement = null;
    // 保留曲线/LUT 数据（仅销毁 GL 纹理对象）；下次启用时靠 dirty 标记重新上传
    filterCurveDirty = true;
    filterLutDirty = true;
}

// uniform location 缓存（避免每帧重复 getUniformLocation）
function _getUniformLoc(name) {
    if (!filterGlContext) return null;
    const ctx = filterGlContext;
    if (ctx.uniformLocs[name] !== undefined && ctx.uniformLocs[name] !== null) return ctx.uniformLocs[name];
    const loc = ctx.gl.getUniformLocation(ctx.program, name);
    ctx.uniformLocs[name] = loc;
    return loc;
}

// 供 advanced.js 注入曲线 / LUT 纹理数据
function setCurveData(uint8) {
    filterCurveData = uint8;
    filterCurveDirty = true;
}
function setLutData(uint8, w, h, size) {
    filterLutData = { data: uint8, w: w, h: h };
    filterLutSize = size;
    filterLutDirty = true;
}
function clearLut() {
    filterLutData = null;
    filterLutSize = 0;
    filterLutDirty = false;
}

function renderFilterFrame() {
    if (!filterGlContext || !filterEnabled || !filterVideoElement) return;

    const { gl, program, positionBuffer, texCoordBuffer, positionLoc, texCoordLoc, textureLoc, texture } = filterGlContext;
    const video = filterVideoElement;

    if (!video.isConnected || video.readyState < 2) {
        if (!video.isConnected) {
            disableFilter();
        } else {
            filterAnimationFrameId = requestAnimationFrame(renderFilterFrame);
        }
        return;
    }

    const settings = getFilterSettings();
    const videoRect = video.getBoundingClientRect();
    const dpr = window.devicePixelRatio || 1;

    const videoW = video.videoWidth;
    const videoH = video.videoHeight;
    const containerW = videoRect.width;
    const containerH = videoRect.height;

    let displayW, displayH;
    if (videoW && videoH) {
        const videoRatio = videoW / videoH;
        const containerRatio = containerW / containerH;
        if (videoRatio > containerRatio) {
            displayW = containerW;
            displayH = containerW / videoRatio;
        } else {
            displayH = containerH;
            displayW = containerH * videoRatio;
        }
    } else {
        displayW = containerW;
        displayH = containerH;
    }

    const srOn = settings.superRes;
    const srScale = srOn ? Math.min(Math.max(parseFloat(settings.superResScale) || 1.5, 1.0), 2.0) : 1.0;

    let w = Math.max(1, Math.floor(displayW * dpr * srScale));
    let h = Math.max(1, Math.floor(displayH * dpr * srScale));
    // 移动端/小屏限制输出像素，避免高密度屏把超分放大到过大画布导致掉帧。
    // 1600 在 dpr=2.5 的手机上仍是 1600×900，每帧 texImage2D 上传 5.76 MB、
    // fragment shader 处理 144 万像素，30fps ≈ 172 MB/s 纹理带宽 —— 必掉帧。
    // 1280 约为原来的 64% 像素量，720p 级别的手机上肉眼几乎看不出差别。
    const SR_MAX_DIM = (/Mobi|Android|iPhone|iPad/i.test(navigator.userAgent) || window.innerWidth < 768) ? 1280 : 2560;
    if (w > SR_MAX_DIM || h > SR_MAX_DIM) {
        const k = SR_MAX_DIM / Math.max(w, h);
        w = Math.floor(w * k);
        h = Math.floor(h * k);
    }

    if (w <= 0 || h <= 0) {
        filterAnimationFrameId = requestAnimationFrame(renderFilterFrame);
        return;
    }

    if (filterCanvas.width !== w || filterCanvas.height !== h) {
        filterCanvas.width = w;
        filterCanvas.height = h;
        gl.viewport(0, 0, w, h);
        filterCanvas.style.width = displayW + 'px';
        filterCanvas.style.height = displayH + 'px';
        filterCanvas.style.left = '50%';
        filterCanvas.style.top = '50%';
        filterCanvas.style.transform = 'translate(-50%, -50%)';
    }

    // 脏检查：没有新视频帧、参数与尺寸都没变 → 跳过这次重绘（上一帧已经画在画布上）。
    // 注意不能用 video.currentTime 判新帧：WebRTC 下它被替换成墙钟逻辑时间，每帧都在走。
    var drawSig = '';
    try { drawSig = w + 'x' + h + '|' + JSON.stringify(settings); } catch (e) { drawSig = ''; }
    if (filterRvfcOn && filterVideoFrameSeq === filterRenderedSeq && drawSig === filterDrawSig) {
        filterAnimationFrameId = requestAnimationFrame(renderFilterFrame);
        return;
    }
    filterRenderedSeq = filterVideoFrameSeq;
    filterDrawSig = drawSig;

    try {
        gl.useProgram(program);

        gl.bindBuffer(gl.ARRAY_BUFFER, positionBuffer);
        gl.enableVertexAttribArray(positionLoc);
        gl.vertexAttribPointer(positionLoc, 2, gl.FLOAT, false, 0, 0);

        gl.bindBuffer(gl.ARRAY_BUFFER, texCoordBuffer);
        gl.enableVertexAttribArray(texCoordLoc);
        gl.vertexAttribPointer(texCoordLoc, 2, gl.FLOAT, false, 0, 0);

        // 上传视频帧到 TEXTURE0
        gl.activeTexture(gl.TEXTURE0);
        gl.bindTexture(gl.TEXTURE_2D, texture);
        gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, gl.RGBA, gl.UNSIGNED_BYTE, video);

        gl.uniform1i(_getUniformLoc('u_texture'), 0);

        const uniforms = [
            'u_exposure', 'u_contrast', 'u_highlights', 'u_shadows', 'u_whites', 'u_blacks',
            'u_temperature', 'u_tint', 'u_saturation', 'u_vibrance',
            'u_fadedFilm', 'u_sharpen', 'u_vignette', 'u_grain',
            'u_splitToneHighlightHue', 'u_splitToneHighlightSat',
            'u_splitToneShadowHue', 'u_splitToneShadowSat',
            'u_shadowR', 'u_shadowG', 'u_shadowB',
            'u_midtoneR', 'u_midtoneG', 'u_midtoneB',
            'u_highlightR', 'u_highlightG', 'u_highlightB',
            'u_clarity',
            'u_localContrast', 'u_dehaze', 'u_bloom', 'u_skinSmooth',
            'u_hslHue', 'u_hslHueRange', 'u_hslSat', 'u_hslLight', 'u_hslHueRotate'
        ];

        const paramMap = {
            'u_exposure': 'exposure',
            'u_contrast': 'contrast',
            'u_highlights': 'highlights',
            'u_shadows': 'shadows',
            'u_whites': 'whites',
            'u_blacks': 'blacks',
            'u_temperature': 'temperature',
            'u_tint': 'tint',
            'u_saturation': 'saturation',
            'u_vibrance': 'vibrance',
            'u_fadedFilm': 'fadedFilm',
            'u_sharpen': 'sharpen',
            'u_vignette': 'vignette',
            'u_grain': 'grain',
            'u_splitToneHighlightHue': 'splitToneHighlightHue',
            'u_splitToneHighlightSat': 'splitToneHighlightSat',
            'u_splitToneShadowHue': 'splitToneShadowHue',
            'u_splitToneShadowSat': 'splitToneShadowSat',
            'u_shadowR': 'shadowR',
            'u_shadowG': 'shadowG',
            'u_shadowB': 'shadowB',
            'u_midtoneR': 'midtoneR',
            'u_midtoneG': 'midtoneG',
            'u_midtoneB': 'midtoneB',
            'u_highlightR': 'highlightR',
            'u_highlightG': 'highlightG',
            'u_highlightB': 'highlightB',
            'u_clarity': 'clarity',
            'u_localContrast': 'localContrast',
            'u_dehaze': 'dehaze',
            'u_bloom': 'bloom',
            'u_skinSmooth': 'skinSmooth',
            'u_hslHue': 'hslHue',
            'u_hslHueRange': 'hslHueRange',
            'u_hslSat': 'hslSat',
            'u_hslLight': 'hslLight',
            'u_hslHueRotate': 'hslHueRotate'
        };

        uniforms.forEach(u => {
            const v = settings[paramMap[u]];
            gl.uniform1f(_getUniformLoc(u), (v === undefined || v === null) ? 0 : v);
        });

        // 曲线 / LUT 纹理上传（仅 dirty 时）
        // 曲线纹理：每帧强制绑定到 TEXTURE1（防止纹理单元被其他绑定占用而采样空纹理→黑屏）；仅 dirty 时上传数据
        gl.activeTexture(gl.TEXTURE1);
        gl.bindTexture(gl.TEXTURE_2D, filterGlContext.curveTex);
        if (filterCurveDirty && filterCurveData) {
            gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, 256, 1, 0, gl.RGBA, gl.UNSIGNED_BYTE, filterCurveData);
            filterCurveDirty = false;
        }
        // LUT 纹理：每帧强制绑定到 TEXTURE2；仅 dirty 时上传数据
        gl.activeTexture(gl.TEXTURE2);
        gl.bindTexture(gl.TEXTURE_2D, filterGlContext.lutTex);
        if (filterLutDirty && filterLutData) {
            gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, filterLutData.w, filterLutData.h, 0, gl.RGBA, gl.UNSIGNED_BYTE, filterLutData.data);
            filterLutDirty = false;
        }
        gl.activeTexture(gl.TEXTURE0);

        // 开关：仅在数据就绪时才启用，避免采样空纹理导致黑屏
        const curveOn = settings.curveEnabled && !!filterCurveData && filterCurveData.length >= 256 * 4;
        const lutOn = settings.lutEnabled && !!filterLutData;
        gl.uniform1i(_getUniformLoc('u_curveEnabled'), curveOn ? 1 : 0);
        gl.uniform1i(_getUniformLoc('u_lutEnabled'), lutOn ? 1 : 0);
        gl.uniform1i(_getUniformLoc('u_hslEnabled'), settings.hslEnabled ? 1 : 0);
        gl.uniform1f(_getUniformLoc('u_lutSize'), filterLutSize);   // shader 声明是 float，不可 uniform1i
        gl.uniform1i(_getUniformLoc('u_curveTex'), 1);
        gl.uniform1i(_getUniformLoc('u_lutTex'), 2);
        gl.uniform2f(_getUniformLoc('u_texelSize'), 1.0 / w, 1.0 / h);
        gl.uniform2f(_getUniformLoc('u_texSize'), w, h);

        // LUT 强度 0-100 -> 0-1；关闭时强制 0
        gl.uniform1f(_getUniformLoc('u_lutStrength'), lutOn ? ((settings.lutStrength || 100) / 100.0) : 0.0);
        // USM 阈值 0-100 -> 0-0.3
        gl.uniform1f(_getUniformLoc('u_sharpenThreshold'), (settings.usmThreshold || 0) / 100.0 * 0.3);
        // USM 半径（像素）
        gl.uniform1f(_getUniformLoc('u_sharpenRadius'), settings.usmRadius || 2.0);

        // 输入色彩空间转换 (CST) 参数
        const inputSpaceMap = { rec709: 0, log: 1, hlg: 2, hdr: 3 };
        gl.uniform1i(_getUniformLoc('u_inputSpace'), inputSpaceMap[settings.inputColorSpace] || 0);
        gl.uniform1f(_getUniformLoc('u_cstStrength'), (typeof settings.cstStrength === 'number' ? settings.cstStrength : 100) / 100.0);

        // ===== ACES 色彩管理 uniform + 边界纹理（TEXTURE3）=====
        // 由 pipeline.js 统一负责：12 个标量 uniform + 4 个 mat3 + u_tsPack(vec4[5])
        // + 边界纹理绑定。upload() 内部在纹理不可用时会**显式关掉 u_acesEnabled**
        // 并 bindTexture(null)（宁可退回原画质，也不静默黑屏）。
        // ⚠ 必须在此处调用而非 useProgram 之前：uniform 需要 program 已激活。
        // ⚠ upload 内部会 activeTexture(TEXTURE3)，故调用后必须切回 TEXTURE0，
        //   否则后面的 drawArrays 虽不受影响，但下一帧的视频帧上传会绑错单元。
        if (window.ACESPipeline && typeof window.ACESPipeline.upload === 'function') {
            try {
                ACESPipeline.upload(gl, program, settings);
            } catch (e) {
                console.warn('[filter] ACES uniform 上传失败:', e);
            }
            gl.activeTexture(gl.TEXTURE0);
        }

        gl.uniform1i(_getUniformLoc('u_preserveLuminance'), settings.preserveLuminance ? 1 : 0);

        // 超分辨率（路径A）参数
        gl.uniform1f(_getUniformLoc('u_superRes'), settings.superRes ? 1.0 : 0.0);
        gl.uniform1f(_getUniformLoc('u_srStrength'), settings.superRes ? ((settings.superResStrength || 50) / 100.0) : 0.0);
        gl.uniform1f(_getUniformLoc('u_srThresh'), 0.04);

        gl.drawArrays(gl.TRIANGLE_STRIP, 0, 4);
    } catch (e) {
        console.warn('[filter] render frame error:', e);
    }

    filterAnimationFrameId = requestAnimationFrame(renderFilterFrame);
}

function enableFilter() {
    const vidEl = getVideoElement();
    if (!vidEl) {
        console.warn('找不到视频元素，无法启用滤镜');
        return;
    }

    if (vidEl.readyState < 2) {
        const onLoaded = () => {
            vidEl.removeEventListener('loadeddata', onLoaded);
            enableFilter();
        };
        vidEl.addEventListener('loadeddata', onLoaded);
        return;
    }

    vidEl.style.filter = '';
    vidEl.style.willChange = '';
    vidEl.style.transform = '';
    vidEl.style.position = 'absolute';
    vidEl.style.clipPath = 'inset(100%)';

    if (!filterGlContext || filterVideoElement !== vidEl || !filterCanvas.parentNode) {
        if (filterGlContext) {
            disableFilter();
        }
        // 🔴 画布必须挂在「全屏目标」子树内：全屏由播放器根元素（.xgplayer / .video-js）
        // 发起，画布若落在外层 #video-container，全屏时画布不在全屏元素内 →
        // video 已被 clip-path 裁掉、画布又不可见 → 画面全黑。
        // 故优先取 video 所在的播放器根容器（同时也是字幕层的挂载父级，层叠关系可控）。
        let container = (vidEl.closest && vidEl.closest('.xgplayer, .video-js'))
            || vidEl.parentElement
            || document.querySelector('.video-js')
            || document.getElementById('video-container');
        if (!container) {
            const xgPlayerWrap = document.getElementById('xg-player');
            if (xgPlayerWrap) {
                container = xgPlayerWrap.querySelector('.xgplayer') || xgPlayerWrap;
            }
        }
        if (!container) {
            const fpWrap = document.getElementById('floating-player');
            if (fpWrap) {
                container = fpWrap.querySelector('.fp-video-wrap') || fpWrap;
            }
        }
        if (container && initFilterWebGL(vidEl)) {
            filterCanvas.style.cssText = 'position:absolute;top:50%;left:50%;transform:translate(-50%,-50%);pointer-events:none;z-index:1;object-fit:contain;';
            container.style.zIndex = '1';
            // 只在容器尚无定位时才补 relative：播放器根（.xgplayer）可能自带 absolute/fixed，
            // 强行改写会破坏它自身的布局（此前挂在无定位的外层容器，故无条件设置没暴露问题）
            const cs = window.getComputedStyle(container);
            if (!cs || cs.position === 'static') container.style.position = 'relative';
            var trackContainer = container.querySelector('.vjs-text-track-display, .vjs-subtitles');
            if (trackContainer) {
                trackContainer.style.zIndex = '100';
                trackContainer.style.position = 'absolute';
                trackContainer.style.bottom = '';
                trackContainer.style.top = '';
            }
            const firstChild = container.firstChild;
            if (firstChild) {
                container.insertBefore(filterCanvas, firstChild);
            } else {
                container.appendChild(filterCanvas);
            }
        } else {
            console.warn('WebGL初始化失败，回退到原视频显示');
            filterEnabled = false;
            vidEl.style.opacity = '1';
            vidEl.style.visibility = '';
            vidEl.style.position = '';
            vidEl.style.clipPath = '';
            vidEl.style.transform = '';
            vidEl.style.willChange = '';
            const filterBtn = document.getElementById('filter-btn');
            if (filterBtn) filterBtn.classList.remove('active');
            return;
        }
    }

    filterEnabled = true;

    // ACES 能力诊断：gl 就绪后探测浮点纹理/色域边界表，结果写进面板 #aces-diag
    // （面板未注入时 refreshDiag 内部自静默；每帧 renderFilterFrame 不调，避免重复探测开销）
    try {
        if (window.ACESUI && typeof window.ACESUI.refreshDiag === 'function') {
            // ⚠ filterGlContext 是包装对象 { gl, program, ... }，capability() 要的是真
            //   WebGL 上下文 —— v1 直接传包装对象 ⇒ 面板显示
            //   「诊断失败： gl.getExtension is not a function」（2026-09-29 用户截图实锤）。
            //   必须传 .gl（渲染链路 1159 行的 upload(gl,…) 走的是 955 行解构，本来就对）。
            window.ACESUI.refreshDiag(filterGlContext ? filterGlContext.gl : null);
        }
    } catch (e) { /* 诊断失败不影响滤镜 */ }

    // 幂等：先停掉可能仍在跑的旧循环，否则会并存两条 rAF 循环（各自的 id 只留最后一个，
    // 最先那条再也收不回来）→ 双倍渲染开销
    if (filterAnimationFrameId) {
        cancelAnimationFrame(filterAnimationFrameId);
        filterAnimationFrameId = null;
    }
    // 画面由画布承载后，原生 ::cue 字幕会被裁掉/被画布盖住 → 挂一层 DOM 字幕（z-index 高于画布）
    try {
        if (window.FilterSubtitle) window.FilterSubtitle.attach(vidEl);
    } catch (e) {
        console.warn('[filter] 字幕覆盖层挂载失败:', e);
    }
    startFilterFrameCounter(vidEl);
    renderFilterFrame();

    const filterBtn = document.getElementById('filter-btn');
    if (filterBtn) filterBtn.classList.add('active');
}

function disableFilter() {
    filterEnabled = false;

    if (filterAnimationFrameId) {
        cancelAnimationFrame(filterAnimationFrameId);
        filterAnimationFrameId = null;
    }

    const vidEl = getVideoElement();
    if (vidEl) {
        vidEl.style.opacity = '1';
        vidEl.style.visibility = '';
        vidEl.style.position = '';
        vidEl.style.clipPath = '';
        vidEl.style.filter = '';
        vidEl.style.transform = '';
        vidEl.style.willChange = '';
    }

    // 画布撤掉后 video 恢复显示，原生 ::cue 字幕重新可见 → 移除覆盖层，避免双份字幕
    try {
        if (window.FilterSubtitle) window.FilterSubtitle.detach();
    } catch (e) {
        console.warn('[filter] 字幕覆盖层移除失败:', e);
    }

    if (filterCanvas && filterCanvas.parentNode) {
        filterCanvas.parentNode.removeChild(filterCanvas);
    }
    destroyFilterWebGL();
}
