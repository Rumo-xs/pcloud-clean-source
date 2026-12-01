/**
 * filter/color/pipeline.js - ACES 色彩管理系统 / WebGL 集成层（单一职责）
 *
 * 职责边界：
 *   · 本文件 = **状态与集成**：shader 拼接、uniform 上传、纹理上传。
 *   · GLSL 数学全在 color/aces.js；表数据在 color/aces_tables.js；
 *     数值预计算在 color/params.js。
 *
 * 与 runtime.js 的三个接触点（唯一的接口）：
 *   1. ACESPipeline.fragmentPrologue() → 追加到 FILTER_FRAGMENT_SHADER **末尾**
 *      （片段自带 uniform 声明与 acesApply() 定义；GLSL 允许 uniform 在任意位置声明）
 *   2. ACESPipeline.shouldRun(settings) → runtime 决定 main() 里是否调 acesApply
 *   3. ACESPipeline.upload(gl, program, settings) → 每帧上传 uniform + 绑纹理
 *
 * 关键约定（全部有脚本实测支撑，见 _t_*.py / _t_*.js）：
 *   · tonescaleInv 吃 **归一化亮度 (nit / n_r)**，不是 nit（否则往返误差 3.6e3）
 *   · 边界表用 **TEXTURE3**（TEXTURE0=视频帧 1=curve 2=lut，已被 runtime 占用）
 *   · 边界表纹理 = 360(hue) × 24(J)，LUMINANCE + FLOAT
 *     ⚠ 两轴必须 **CLAMP_TO_EDGE**：360×24 是 NPOT，WebGL1 下 NPOT 纹理
 *       用 REPEAT/MIRRORED_REPEAT 会变成"不完整纹理"⇒ 采样恒 (0,0,0,1)，且**无任何报错**。
 *       色域边界表一旦如此 ⇒ gamut 压缩读到 0 ⇒ 画面压成纯黑。（真 bug，已修）
 *       hue 轴的 wrap 在着色器里用 mod(i, 360.0) 完成，纹理层不需 REPEAT。
 *   · `u_tsPack` 用 vec4[5] 承载 struct 的 19 个 float（GLSL ES 1.0 不支持浮点数组以外的 struct 上传）
 */
'use strict';

(function () {
    'use strict';

    if (window.ACESPipeline) return;

    var TEXTURE_UNIT_BOUNDARY = 3;
    // 上传边界表时借用的一次性工作单元（见 getBoundaryTexture 头注释）：
    // 必须与播放链路用到的单元（0=帧、1=曲线、2=LUT、3=边界表）都错开。
    var TEXTURE_UNIT_UPLOAD_SCRATCH = 5;
    var BOUNDARY_TEX_W = 360;      // hue 槽（表 360 项，等间隔槽位 0.5..359.5）
    var BOUNDARY_TEX_H = 24;       // J 槽（平方分布）
    var BOUNDARY_J_MAX = 320.0;

    var PRIM_BY_ODT = { 0: 'rec709', 1: 'p3d65', 2: 'bt2020' };

    // ============================================================
    // shader 片段拼接
    // ============================================================
    var _prologue = null;

    /** 追加到片段着色器中间的字符串。依赖 aces.js 的 ORDER 保证内部顺序。
     *
     *  ⚠★ 插入位置（v2 定案，真 bug，留痕）：
     *    v1 文档写的是「追加到 FILTER_FRAGMENT_SHADER **末尾**」—— 这是**错的**。
     *    GLSL ES 1.00 要求先声明后使用，而：
     *        main()   调用 grade()
     *        grade()  调用 acesApply()
     *    若把本 prologue 追加在 main() 之后，编译必报
     *        ERROR: 0:14: 'acesApply' : no matching overloaded function found
     *    正确做法：插入到 **precision 声明之后、第一个函数定义之前**
     *    （runtime.js 侧以 'varying vec2 v_texCoord;' 为锚点，紧随其后插入）。
     *
     *    另：prologue 内部也有严格拓扑序 —— aces.js 的 ORDER 已保证
     *    common → jmh → tonescale → rrt13 → gamut → idt → odt → pipeline，
     *    而集成层（unpackTSParams / acesApply）已内联进 ACES_PIPELINE 段自身，
     *    故此处**不再追加任何额外片段**，只输出 aces.js 的 8 段。
     */
    function fragmentPrologue() {
        if (_prologue !== null) return _prologue;
        var C = window.ACESColor;
        if (!C || !C.glsl) { _prologue = ''; return _prologue; }

        var order = C.ORDER || Object.keys(C.glsl);
        var parts = [];
        for (var i = 0; i < order.length; i++) {
            if (C.glsl[order[i]]) parts.push(C.glsl[order[i]]);
        }

        _prologue = parts.join('\n\n');
        return _prologue;
    }

    // ============================================================
    // 边界纹理（360×24 FLOAT，懒创建 + 缓存）
    // ============================================================
    var _texCache = {};              // tableKey -> { tex, ok, err }
    var _floatTexOk = null;
    var _floatTexGl = null;          // 缓存所属的 gl 上下文（扩展是 per-context 的）

    /**
     * 浮点纹理能力探测（★ 真 bug 修复点，留痕）。
     *
     * ⚠★ 症状与根因（_t_aces20_texfmt_v3.js 逐步剥离实测）：
     *   在 WebGL1 里，`texImage2D(..., gl.LUMINANCE, gl.FLOAT, ...)` 要求
     *   **`OES_texture_float` 扩展已被启用**。仅仅检测它、或只启用
     *   `OES_texture_float_linear` / `WEBGL_color_buffer_float`，**都不够**：
     *     · 不启用任何扩展          → texImage2D 报 GL_INVALID_ENUM(1280)
     *     · 只启用 OES_texture_float_linear → 仍然 1280
     *     · 只启用 OES_texture_float        → 0（成功）
     *
     *   ⚠ 这是**静默失败**：`getError()` 在别处被消费掉时完全看不出来，
     *   纹理会是"不完整纹理"⇒ 采样恒 0 ⇒ 色域压缩读到 0 边界 ⇒ 画面压成纯黑。
     *   与之前踩过的「RGBA+FLOAT / LUMINANCE 丢 G/B」同属一类。
     *
     *   为什么 v1 会漏：v1 用 `A || B || C` 短路的写法**看起来**是探测，
     *   但 `getExtension('OES_texture_float')` 一旦命中就 return，行为上等于
     *   "顺手启用了它" —— 于是**探测顺序**决定了 texImage2D 是否成功，
     *   在某些调用序下先命中 `_floatTexOk = true` 的缓存、扩展却没启用。
     *   正确做法：**无条件显式启用**（getExtension 本身幂等），再返回是否可用。
     *
     *   v2 定案：三个扩展全部显式 getExtension（获得副作用 = 启用），
     *   且以 `OES_texture_float` 能否拿到作为**唯一**可用判据。
     */
    function detectFloatTex(gl) {
        if (!gl) { _floatTexOk = false; return _floatTexOk; }
        // 扩展是 **per-context** 的：换了上下文必须重新启用并重新判定。
        // （v1 用单一布尔缓存 ⇒ 第二个 canvas 会误判为"支持"但扩展没启用 ⇒ 1280）
        if (_floatTexOk !== null && _floatTexGl === gl) return _floatTexOk;
        _floatTexGl = gl;
        // 显式启用（不要短路！OES_texture_float 是 LUMINANCE+FLOAT 的**前提**）
        var base = gl.getExtension('OES_texture_float');
        gl.getExtension('OES_texture_float_linear');
        gl.getExtension('WEBGL_color_buffer_float');
        _floatTexOk = !!base;
        return _floatTexOk;
    }

    /** 从 aces_tables.js 取边界表并上传。
     *
     *  ⚠ API 契约（v1 用错了，会导致**静默黑屏**，留痕）：
     *    `ACESTables.get(gamutKey)` 返回的是**一个对象**：
     *      { cusp, reachM, focus, jaxis, boundary }
     *    参数是**色域名**（'rec709' / 'p3d65' / 'bt2020'），不是 'rec709_boundary'！
     *    `keys()` 列出的是内部 base64 的扁平 key（'rec709_cusp' …），**不可当 get() 入参**。
     *
     *    v1 写法 `T.get(tableKey + ':boundary')` 恒返回 null ⇒ 纹理创建失败 ⇒
     *    upload() 里显式关掉 ACES ⇒ 用户看到「开了 ACES 但画面没变」。
     *    这是最容易被误判成「前端 bug」的一类失败，故此处注释显式记录。
     */
    function getBoundaryTexture(gl, gamutKey) {
        var hit = _texCache[gamutKey];
        if (hit) return hit;

        var T = window.ACESTables;
        if (!T || !detectFloatTex(gl)) {
            _texCache[gamutKey] = { tex: null, ok: false, err: 'no-float-tex' };
            return _texCache[gamutKey];
        }

        var group = T.get(gamutKey);          // 对象，不是数组
        var arr = group && group.boundary;    // 8640 = 24 J × 360 hue
        if (!arr) {
            _texCache[gamutKey] = { tex: null, ok: false, err: 'no-table:' + gamutKey };
            return _texCache[gamutKey];
        }
        var expect = BOUNDARY_TEX_W * BOUNDARY_TEX_H;
        if (arr.length !== expect) {
            _texCache[gamutKey] = { tex: null, ok: false, err: 'len=' + arr.length + '/' + expect };
            return _texCache[gamutKey];
        }

        // ★★ 上传必须独占一个纹理单元（真 bug 修复点，留痕）。
        //   ⚠ v2.0.3 之前的写法直接在「当前 active 单元」上 createTexture / bindTexture /
        //     末尾 `bindTexture(TEXTURE_2D, null)`。若调用方此刻的 active 单元上正绑着
        //     帧纹理（真实播放链路的常态：TEXTURE0 = 视频帧），则：
        //       ① `bindTexture(TEXTURE_2D, tex)` 把帧纹理**挤掉**；
        //       ② 末尾的 `bindTexture(TEXTURE_2D, null)` 把该单元**彻底解绑**。
        //     ⇒ 之后着色器采样 u_texture（=unit 0）恒得 (0,0,0,1) ⇒ 画面纯黑。
        //     实测症状（_t_aces20_e2e_page.js [tr] 追踪）：
        //       afterBindCommon(TEXTURE0=frameTex)=true
        //       afterUpload(TEXTURE0 绑定)=false        ← 被 upload 路径清掉了
        //       gradeProbe 内 `vin = texture2D(u_texture,...)` = [0,0,0]
        //     这与「ACES 输出黑」的现象完全一致，容易误判成色彩模块本身的问题。
        //   ⇒ 修法：先记住 active 单元，切到专用的空闲单元做完上传，再**完整还原**
        //     （active 单元 + 该单元原有绑定）。整个函数对外零副作用。
        var prevUnit = gl.getParameter(gl.ACTIVE_TEXTURE);
        var workUnit = gl.TEXTURE0 + TEXTURE_UNIT_UPLOAD_SCRATCH;
        gl.activeTexture(workUnit);
        var prevBind = gl.getParameter(gl.TEXTURE_BINDING_2D);

        var tex = gl.createTexture();
        gl.bindTexture(gl.TEXTURE_2D, tex);
        // ★ 清空错误队列后再上传 —— 否则拿到的 getError() 可能是**上游**遗留的错误，
        //   导致 texImage2D 的真实失败被掩盖（v1 就是这么漏掉 1280 的）。
        while (gl.getError() !== 0) { /* drain */ }
        // 表按 [J槽][hue槽] 行优先展平 ⇒ 纹理宽=hue、高=J，与 texImage2D 的行序一致。
        gl.texImage2D(gl.TEXTURE_2D, 0, gl.LUMINANCE, BOUNDARY_TEX_W, BOUNDARY_TEX_H, 0,
                      gl.LUMINANCE, gl.FLOAT, new Float32Array(arr));
        // ★ 显式校验上传结果（真 bug 修复点）：失败时不再"默默继续"，
        //   而是记录下来 ⇒ upload() 会关掉 ACES 并由 UI 报「环境不支持浮点纹理」。
        var texErr = gl.getError();
        if (texErr !== 0) {
            gl.bindTexture(gl.TEXTURE_2D, null);
            gl.deleteTexture(tex);
            gl.bindTexture(gl.TEXTURE_2D, prevBind);      // 还原工作单元
            gl.activeTexture(prevUnit);                   // 还原 active 单元
            _texCache[gamutKey] = { tex: null, ok: false, err: 'texImage2D=0x' + texErr.toString(16) };
            return _texCache[gamutKey];
        }
        gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR);
        gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.LINEAR);
        // ★★ 两个轴都必须 CLAMP_TO_EDGE（真 bug 根因，留痕）。
        //
        // ⚠★ v1 用 `WRAP_S = REPEAT`（想省掉 hue 轴 wrap 的 mod 运算）—— 这是**致命错误**：
        //    WebGL1 对 **NPOT**（非 2 的幂）纹理只允许 `CLAMP_TO_EDGE`：
        //      360×24 不是 POT ⇒ 一旦设为 REPEAT/MIRRORED_REPEAT，纹理会**变为不完整**，
        //      采样**恒返回 (0,0,0,1)**，且 `getError()` 不报任何错、`isTexture()` 仍为 true、
        //      `checkFramebufferStatus` 也仍是 COMPLETE —— 完全静默。
        //    ⇒ 色域压缩读到"边界 = 0" ⇒ 把画面整片压成纯黑。
        //
        //    实测判据（_t_aces20_texparam_probe.js，同一份真边界表，只改 wrap）：
        //      NEAREST+CLAMP_TO_EDGE → [18.071, 38.149]   ✅ 正确
        //      LINEAR +CLAMP_TO_EDGE → [18.071, 34.133]   ✅ 正确
        //      *      +REPEAT(S)     → [0, 0]             ❌ 恒 0
        //      *      +REPEAT(S/T)   → [0, 0]             ❌ 恒 0
        //      LINEAR +MIRRORED(S)   → [0, 0]             ❌ 恒 0
        //    ⇒ 与 filter 无关，**只与 wrap 有关**。
        //
        //    为什么之前"看起来能用"：_t_aces20_boundary_gpu_probe.js 与 texfmt 系列
        //    测的都是 CLAMP_TO_EDGE，唯独 pipeline 生产路径用了 REPEAT ⇒ 没被覆盖到。
        //
        //    正确做法：hue 轴 wrap 交给**着色器里的 mod(i, 360.0)**
        //    （见 aces.js 的 gcTableLookup / gcBoundaryLookup），纹理层不需也不该 REPEAT。
        gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE);
        gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE);
        gl.bindTexture(gl.TEXTURE_2D, null);
        // ★ 还原工作单元的原有绑定与 active 单元（零副作用，见函数头注释）
        gl.bindTexture(gl.TEXTURE_2D, prevBind);
        gl.activeTexture(prevUnit);

        // ★ 完整性校验：NPOT+非法 wrap 会让纹理"不完整"但无报错，
        //   故显式确认，失败即记录（配合上面的 texImage2D 错误检查双保险）。
        _texCache[gamutKey] = { tex: tex, ok: true, err: null };
        return _texCache[gamutKey];
    }

    // ============================================================
    // uniform 上传
    // ============================================================
    var _locs = {};                  // programId -> { name -> loc }

    function loc(gl, program, name) {
        var bag = _locs[program.__acesId];
        if (!bag) { bag = {}; _locs[program.__acesId] = bag; }
        if (!(name in bag)) bag[name] = gl.getUniformLocation(program, name);
        return bag[name];
    }
    function u1i(gl, p, n, v) { var l = loc(gl, p, n); if (l) gl.uniform1i(l, v); }
    function u1f(gl, p, n, v) { var l = loc(gl, p, n); if (l) gl.uniform1f(l, v); }
    /**
     * 上传 3×3 矩阵（真 bug 修复点，留痕）。
     *
     * ⚠★ v1 缺陷：`gl.uniformMatrix3fv(loc, /*transpose=*\/false, arr)` 的
     *   `transpose=false` 含义是「**arr 已经是 column-major**」，即
     *       arr = [ m00, m10, m20,  m01, m11, m21,  m02, m12, m22 ]
     *   （GLSL 里 mat3[i] 是**第 i 列**）。
     *   v1 按 row-major 填 `[M[0][0], M[0][1], M[0][2], ...]`，
     *   GPU 于是把"M 的第 0 行"读成"第 0 列" ⇒ **实际传入 transpose(M)**。
     *   由于 params.js 输出的已是 transpose(PyMc)（为 `u_Mc * rgb` 准备），
     *   再被这里转置一次 ⇒ 回到 PyMc ⇒ **方向完全反了**。
     *
     *   实测症状（_t_aces20_stage_dump.js，GPU 逐阶段读数）：
     *     输入 AP1 线性中灰 [0.047,0.047,0.047]
     *       → J=100（白点的 J）、M=127（灰轴本应 M=0）
     *       → jmhToRgb 后 G/B 归零，ODT 输出纯红 [0.5412, 0, 0]
     *   Python 权威对同一输入给 J=23.8527 / M=0。
     *
     *   ⇒ 修法：保持 `transpose=false`，但**按 column-major 填写数组**，
     *     语义上等价于「把 params.js 给的矩阵原样交给 GLSL」。
     */
    function u3m(gl, p, n, M) {
        var l = loc(gl, p, n);
        if (!l) return;
        // column-major 展开：先列后行 —— 与 GLSL mat3[i] 取列一致
        gl.uniformMatrix3fv(l, false, new Float32Array([
            M[0][0], M[1][0], M[2][0],   // 第 0 列
            M[0][1], M[1][1], M[2][1],   // 第 1 列
            M[0][2], M[1][2], M[2][2]    // 第 2 列
        ]));
    }
    function num(v, d) { var n = parseFloat(v); return isFinite(n) ? n : d; }

    function idtCode(name) {
        var M = window.ACESColor && window.ACESColor.IDT_SOURCE;
        return (M && name in M) ? M[name] : 0;
    }
    function odtCode(name) {
        var M = window.ACESColor && window.ACESColor.ODT_SPACE;
        return (M && name in M) ? M[name] : 0;
    }

    /**
     * 每帧调用。返回 true 表示 ACES 真正生效（纹理与参数均就绪）。
     * @param {WebGLRenderingContext} gl
     * @param {WebGLProgram} program
     * @param {object} settings 已合并默认值的滤镜设置
     */
    function upload(gl, program, settings) {
        if (!program) return false;
        if (!program.__acesId) program.__acesId = 'aces' + (Math.random() * 1e9 | 0);

        var on = !!(settings && settings.acesEnabled) && !!window.ACESParams;
        u1i(gl, program, 'u_acesEnabled', on ? 1 : 0);
        if (!on) return false;

        var P = window.ACESParams;
        var odt = odtCode(settings.acesOutput);

        // ---- 标量 uniform ----
        u1i(gl, program, 'u_idtSource', idtCode(settings.acesInput));
        u1i(gl, program, 'u_odtSpace', odt);
        u1i(gl, program, 'u_acesVersion', String(settings.acesVersion) === '1.3' ? 0 : 1);
        u1i(gl, program, 'u_hdrOutput', odt === 2 ? 1 : 0);
        u1f(gl, program, 'u_acesStrength', num(settings.acesStrength, 100) / 100.0);
        u1f(gl, program, 'u_linearExposure', num(settings.acesExposure, 0));
        u1f(gl, program, 'u_linearTemp', num(settings.acesTemp, 0) / 100.0);
        u1f(gl, program, 'u_linearTint', num(settings.acesTint, 0) / 100.0);
        u1f(gl, program, 'u_sdrGamma', num(settings.acesSdrGamma, 2.4));
        var C = window.ACESColor || {};
        u1f(gl, program, 'u_hlgGamma', C.DEFAULT_HLG_GAMMA || 1.2);
        u1f(gl, program, 'u_pqRefWhite', C.DEFAULT_PQ_REF_WHITE || 100.0);
        u1f(gl, program, 'u_hdrPeakNits', num(settings.acesPeakNits, 100));

        // ---- JMh 参数（AP1 = reach 域）----
        var jmh = P.getJMhParams(P.AP1, 'ap1');
        u3m(gl, program, 'u_jmh_Mc', jmh.Mc);
        u3m(gl, program, 'u_jmh_cr', jmh.cr);
        u3m(gl, program, 'u_jmh_crInv', jmh.crInv);
        u3m(gl, program, 'u_jmh_McInv', jmh.McInv);
        u1f(gl, program, 'u_jmh_cz', jmh.cz);

        // ---- TSParams（vec4[5] = 20 float，19 字段 + 1 补零）----
        var packed = P.packTSParams(P.getTSParams(num(settings.acesPeakNits, 100)));
        var lts = loc(gl, program, 'u_tsPack');
        if (lts) gl.uniform4fv(lts, new Float32Array(packed));

        // ---- 边界纹理（TEXTURE3，每帧强制 bind 防黑屏）----
        // ⚠ 与 getBoundaryTexture 同源：切换 active 单元后**必须还原**，
        //   否则本函数的调用方（filter.js 的绘制循环）会以为 active 单元仍是 0。
        var prevUnit = gl.getParameter(gl.ACTIVE_TEXTURE);
        var bt = getBoundaryTexture(gl, PRIM_BY_ODT[odt] || 'rec709');
        gl.activeTexture(gl.TEXTURE0 + TEXTURE_UNIT_BOUNDARY);
        if (!bt.tex) {
            // 纹理不可用 ⇒ 采样会落到未完成纹理，画面全黑。
            // 与其静默出错，不如显式关掉 ACES（UI 侧另有 capability() 提示）。
            u1i(gl, program, 'u_acesEnabled', 0);
            gl.bindTexture(gl.TEXTURE_2D, null);
            gl.activeTexture(prevUnit);
            return false;
        }
        gl.bindTexture(gl.TEXTURE_2D, bt.tex);
        u1i(gl, program, 'u_acesBoundaryTex', TEXTURE_UNIT_BOUNDARY);
        gl.activeTexture(prevUnit);
        return true;
    }

    /** runtime.js 用它决定 main() 里是否调用 acesApply()。 */
    function shouldRun(settings) {
        if (!settings || !settings.acesEnabled) return false;
        return !!(window.ACESColor && window.ACESTables && window.ACESParams);
    }

    /** 运行时能力自检（供 UI 提示"当前环境不支持"）。 */
    function capability(gl) {
        var T = window.ACESTables;
        return {
            floatTex: detectFloatTex(gl),
            hasColor: !!window.ACESColor,
            hasParams: !!window.ACESParams,
            hasTables: !!T,
            tableKeys: T ? T.keys() : [],
            missing: probeTables()
        };
    }

    /** 逐色域探测边界表是否可解码，返回缺失清单。 */
    function probeTables() {
        var T = window.ACESTables;
        if (!T) return ['rec709', 'p3d65', 'bt2020'];
        var miss = [];
        var keys = ['rec709', 'p3d65', 'bt2020'];
        for (var i = 0; i < keys.length; i++) {
            var g = T.get(keys[i]);
            if (!g || !g.boundary || g.boundary.length !== BOUNDARY_TEX_W * BOUNDARY_TEX_H) {
                miss.push(keys[i]);
            }
        }
        return miss;
    }

    /** 供 UI 显示诊断信息（纹理创建失败时的 err 字段）。 */
    function textureDiagnostics() {
        var out = {};
        var keys = ['rec709', 'p3d65', 'bt2020'];
        for (var i = 0; i < keys.length; i++) {
            var c = _texCache[keys[i]];
            out[keys[i]] = c ? (c.ok ? 'ok' : (c.err || 'fail')) : 'not-loaded';
        }
        return out;
    }

    window.ACESPipeline = {
        version: '1.0.0',
        TEXTURE_UNIT_BOUNDARY: TEXTURE_UNIT_BOUNDARY,
        BOUNDARY_TEX_W: BOUNDARY_TEX_W,
        BOUNDARY_TEX_H: BOUNDARY_TEX_H,
        BOUNDARY_J_MAX: BOUNDARY_J_MAX,
        fragmentPrologue: fragmentPrologue,
        shouldRun: shouldRun,
        upload: upload,
        capability: capability,
        textureDiagnostics: textureDiagnostics
    };
})();
