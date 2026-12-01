/**
 * filter/color/aces.js - ACES 色彩科学核心（WebGL GLSL 片段库）
 *
 * 职责（单一）：提供 ACES 工作流所需的**全部 GLSL 数学**，以可拼接的 shader 片段形式导出。
 * 不含任何 DOM / WebGL 状态 / uniform 上传逻辑 —— 那些属于 color/pipeline.js。
 *
 * 设计依据（全部来自公开标准 + 本机实测校验，非猜测）：
 *   - AP0 / AP1 primaries 与 RGB↔XYZ 矩阵：SMPTE ST 2065-1 / ACES 官方 spec
 *   - ACEScct / ACEScc 对数编码：ACES 官方 "ACEScct Encoding" 文档
 *   - ACES 1.3 RRT：Stephen Hill 公开拟合（分段有理），**在线性 AP1 域工作**
 *   - ACES 2.0 tone scale：Michaelis-Menten + flare，官方参数
 *       n_r=100, g=1.15, c=0.18, c_d=10.013, w_g=0.14, t_1=0.04,
 *       r_hit_min=128, r_hit_max=896
 *       校验：_t_aces20_tonescale.py（官方数值表 15/15 命中，25 通过 / 0 失败）
 *   - ACES 2.0 JMh 色貌空间（CAM16 简化 / Hellwig 2022）
 *       校验：_t_aces20_jmh_v3.py（AP1 往返 1.42e-14，灰轴 M=2.8e-13，
 *             R/G/B hue 偏离三分圆仅 4.015°）
 *   - ACES 2.0 gamut 压缩：真实色域边界二分 + 归一化 Reinhard 压缩
 *       校验：_t_aces20_cusp_v4.py(22/22) / _t_aces20_gamut_e2e.py(5/5)
 *             饱和绿 (-0.6040,1.1348,-0.1258) → (0.0000,0.8301,0.0844)
 *             色相偏移 0.0000°，幂等 3.33e-16
 *   - 色域表数据：color/aces_tables.js（由 _t_aces20_export_tables.py 生成）
 *
 * ⚠ 实现纪律：本文件所有矩阵与常数都要能被 _t_*.py 数值核对，
 *   不允许"看起来对"的近似。改动任一常数请同步跑校验脚本。
 */
'use strict';

(function () {
    'use strict';

    if (window.ACESColor) return;

    // ============================================================
    // GLSL 片段 1：ACES 基础色度学（primaries / 矩阵 / 传递函数）
    // ============================================================
    var ACES_COMMON = `
    // ============================================================
    // ACES uniform 统一声明块（v2.0.2 修，真 bug，留痕）
    // ============================================================
    // 为什么必须放在 ACES_COMMON（即整个 prologue 的第一段）：
    //   GLSL ES 1.00 要求**先声明后使用**，且**不区分** uniform 与函数。
    //   v2.0.1 里这 12 个 uniform 只在 idt/odt/gamut 段**被使用**、从未被声明，
    //   编译报错清一色是 'u_xxx' : undeclared identifier（共 12 处）。
    //   集中声明在第一段，可一次性保证所有后续段的可见性。
    //   （u_jmh_* 系列仍留在 ACES_JMH 段内，因为它们是该段的私有状态。）
    uniform int   u_idtSource;      // IDT 输入：0=Rec709 1=LOG 2=HLG 3=PQ
    uniform int   u_odtSpace;       // ODT 输出：0=Rec709 1=P3D65 2=BT2020
    uniform int   u_acesVersion;    // 0=ACES 1.3  1=ACES 2.0
    uniform int   u_hdrOutput;      // 1 = HDR(HLG/PQ) 输出
    uniform float u_linearExposure; // 线性域曝光（EV）
    uniform float u_linearTemp;     // 线性域色温偏移 [-1, 1]
    uniform float u_linearTint;     // 线性域色调偏移 [-1, 1]
    uniform float u_sdrGamma;       // SDR 显示 gamma（默认 2.4）
    uniform float u_hlgGamma;       // HLG OOTF gamma
    uniform float u_pqRefWhite;     // PQ 参考白 nit
    uniform float u_hdrPeakNits;    // HDR 峰值 nit
    uniform sampler2D u_acesBoundaryTex;  // 色域边界表（360×24）

    // ══════════════════════════════════════════════════════════════════════════
    // ★★★ 矩阵书写约定（2026-09-29 实测定案，改动前务必读完）★★★
    // ⚠ 本段位于 JS 模板字符串（反引号）内 —— 注释里**绝对不能出现反引号**，
    //   否则会提前闭合模板字符串，导致整个文件语法错误。
    //
    // GLSL ES 1.00 的 mat3(a,b,c, d,e,f, g,h,i) 构造器是 **column-major**：
    //     M[0] = (a,b,c)   M[1] = (d,e,f)   M[2] = (g,h,i)
    // 因而 M * v = Σ v[i]·M[i]，即
    //     M * e0 = 第 1 组参数，M * e1 = 第 2 组，M * e2 = 第 3 组。
    //
    // ⇒ 若把「数学教科书行主序矩阵」直接按行抄进 mat3(...)，得到的其实是它的
    //   **转置**，M*v 会算成 M_intended^T · v —— 数值上完全错，且
    //   gl.getError() 恒 0、无任何报错（静默失效）。
    //
    // 实测定案（_t_mat3_dir.js，SwiftShader/ANGLE）：intended=[[1,2,3],[4,5,6],[7,8,9]]，
    //   M*e0=[1,2,3] = intended 行 0，M*e1=[4,5,6]，M*e2=[7,8,9] ⇒ 确证转置。
    //
    // ✅ 因此本文件所有色域矩阵一律按 **列** 书写：
    //     每 3 个参数 = intended 矩阵的 1 个**列**
    //     （即原行主序表的第 1 个元素、第 2 个元素、第 3 个元素各成一行）
    //    书写后 M * v = M_intended · v，与 ACES 官方文档/CAT 惯例一致。
    //
    // 对照提醒：u_jmh_Mc / u_jmh_cr 等经 params.js getJMhParams() 返回，
    //   其内部已做一次 transpose（Python 行主序 → 转置存储），再经 u3m 的
    //   column-major 展开后**两次转置抵消**，所以那四个矩阵方向恰好是对的 ——
    //   不要「顺手」把它们也改了。（见 _t_aces20_mdir.js 的判定读数。）
    // ══════════════════════════════════════════════════════════════════════════

    // ---------- ACES AP0 (SMPTE ST 2065-1) ----------
    // AP0 -> XYZ (D60)：按列书写
    const mat3 AP0_TO_XYZ = mat3(
        0.9525523959, 0.3439664498, 0.0000000000,
        0.0000000000, 0.7281660966, 0.0000000000,
        0.0000936786,-0.0721325464, 1.0088251844
    );
    // XYZ -> AP0：按列书写
    const mat3 XYZ_TO_AP0 = mat3(
         1.0498110175,-0.4959030231, 0.0000000000,
         0.0000000000, 1.3733130458, 0.0000000000,
        -0.0000974845, 0.0982400361, 0.9912520182
    );

    // ---------- ACES AP1 ----------
    // AP1 -> XYZ (D60)：按列书写
    const mat3 AP1_TO_XYZ = mat3(
        0.6624541811, 0.2722287168,-0.0055746495,
        0.1340042065, 0.6740817658, 0.0040607335,
        0.1561876870, 0.0536895174, 1.0103391003
    );
    // XYZ -> AP1：按列书写
    const mat3 XYZ_TO_AP1 = mat3(
         1.6410233797,-0.6636628587, 0.0117218943,
        -0.3248032942, 1.6153315917,-0.0082844420,
        -0.2364246952, 0.0167563477, 0.9883948585
    );

    // ---------- Rec.709 / sRGB primaries (D65) ----------
    // 按列书写
    const mat3 P709_TO_XYZ = mat3(
        0.4123907993, 0.2126390059, 0.0193308187,
        0.3575843394, 0.7151686788, 0.1191947798,
        0.1804807884, 0.0721923154, 0.9505321522
    );
    const mat3 XYZ_TO_P709 = mat3(
         3.2409699419,-0.9692436363, 0.0556300797,
        -1.5373831776, 1.8759675015,-0.2039769589,
        -0.4986107603, 0.0415550574, 1.0569715142
    );

    // ---------- Display-P3 (D65) ----------
    // 按列书写
    const mat3 P3_TO_XYZ = mat3(
        0.4865709486, 0.2289745641, 0.0000000000,
        0.2656676932, 0.6917385218, 0.0451133819,
        0.1982172852, 0.0792869141, 1.0439443689
    );
    const mat3 XYZ_TO_P3 = mat3(
         2.4934969119,-0.8294889696, 0.0358458302,
        -0.9313836179, 1.7626640603,-0.0761723893,
        -0.4027107845, 0.0236246858, 0.9568845240
    );

    // ---------- BT.2020 (D65) ----------
    // 按列书写
    const mat3 P2020_TO_XYZ = mat3(
        0.6369580483, 0.2627002120, 0.0000000000,
        0.1446169036, 0.6779980715, 0.0280726930,
        0.1688809752, 0.0593017165, 1.0609850577
    );
    const mat3 XYZ_TO_P2020 = mat3(
         1.7166511880,-0.6666843518, 0.0176398574,
        -0.3556707838, 1.6164812366,-0.0427706133,
        -0.2533662814, 0.0157685458, 0.9421031212
    );

    vec3 rgbToXYZ(vec3 c, int space) {       // space: 0=709 1=P3 2=2020 3=AP1 4=AP0
        if (space == 4) return AP0_TO_XYZ * c;
        if (space == 3) return AP1_TO_XYZ * c;
        if (space == 2) return P2020_TO_XYZ * c;
        if (space == 1) return P3_TO_XYZ * c;
        return P709_TO_XYZ * c;
    }
    vec3 xyzToRgb(vec3 c, int space) {
        if (space == 4) return XYZ_TO_AP0 * c;
        if (space == 3) return XYZ_TO_AP1 * c;
        if (space == 2) return XYZ_TO_P2020 * c;
        if (space == 1) return XYZ_TO_P3 * c;
        return XYZ_TO_P709 * c;
    }

    // 跨 primaries 转换：先到 XYZ 再到目标
    // ⚠ AP0/AP1 是 D60 白点，709/P3/2020 是 D65。这里的矩阵链**不做 CAT 色适应**，
    //   而是依赖 ACES 官方矩阵本身已内建的 D60 处理 —— 见 _t_aces_verify.py 的核对。
    vec3 convertPrimaries(vec3 c, int from, int to) {
        if (from == to) return c;
        return xyzToRgb(rgbToXYZ(c, from), to);
    }

    // ---------- 传递函数：显示域 ----------
    float srgbToLinear1(float x) {
        return x <= 0.04045 ? x / 12.92 : pow((x + 0.055) / 1.055, 2.4);
    }
    float linearToSrgb1(float x) {
        x = max(x, 0.0);
        return x <= 0.0031308 ? x * 12.92 : 1.055 * pow(x, 1.0 / 2.4) - 0.055;
    }
    vec3 srgbToLinear(vec3 c) {
        return vec3(srgbToLinear1(c.r), srgbToLinear1(c.g), srgbToLinear1(c.b));
    }
    vec3 linearToSrgb(vec3 c) {
        return vec3(linearToSrgb1(c.r), linearToSrgb1(c.g), linearToSrgb1(c.b));
    }

    // Rec.709 / BT.1886 显示 EOTF（gamma 2.4）
    float bt1886Inv(float x) {                       // 编码 -> 线性
        return x <= 0.04045 ? x / 12.92 : pow((x + 0.055) / 1.055, 2.4);
    }
    float bt1886(float x) {                          // 线性 -> 编码
        x = max(x, 0.0);
        return x <= 0.0031308 ? x * 12.92 : 1.055 * pow(x, 1.0 / 2.4) - 0.055;
    }
    vec3 bt1886Inv3(vec3 c) { return vec3(bt1886Inv(c.r), bt1886Inv(c.g), bt1886Inv(c.b)); }
    vec3 bt18863(vec3 c)    { return vec3(bt1886(c.r), bt1886(c.g), bt1886(c.b)); }

    // Display-P3 与 BT.2020 的 SDR 编码同为 BT.1886（gamma 2.4）
    // 区别只在 primaries，已由 convertPrimaries 处理。

    // ---------- 传递函数：场景域（相机 Log） ----------
    // ARRI LogC3 (EI 800)，官方公式
    float logC3ToLinear(float x) {
        float cut = 0.010591, a = 5.555556, b = 0.052272, c = 0.247190, d = 0.385537;
        float e = 5.367655, f = 0.092809;
        return x > e * cut + f
            ? (pow(10.0, (x - d) / c) - b) / a
            : (x - f) / e;
    }
    float linearToLogC3(float x) {
        float cut = 0.010591, a = 5.555556, b = 0.052272, c = 0.247190, d = 0.385537;
        float e = 5.367655, f = 0.092809;
        return x > cut
            ? c * log( a * x + b ) / log(10.0) + d
            : e * x + f;
    }

    // Sony S-Log3
    // ⚠★ v2.0.5 修（真 bug，2026-09-29，留痕）：log 段指数原为
    //   '(x - 420.0/1023.0) * 261.5 / 1023.0' —— 乘除反了（v1 错式，Python 权威
    //   _t_aces_verify.py 里早已定案：往返误差 0.54）。正确式是 '(x*1023.0 - 420.0)/261.5'。
    //   v1 效果：S-Log3 素材走 ACES IDT 时 decode(encode(0.9))≈0.189 而非 0.9，
    //   中灰以上整体压暗约 2.2 档；18% 灰处 L=0 恰好无损，故往返单点测试测不出来。
    //   「往返误差 7.77e-16」的说法此前只对 Python 侧成立，GLSL 侧一直是 v1 —— GLSL
    //   与 Python 漂移、注释失实，教训：断言注释必须注明「哪一侧、哪个版本」。
    // 校验：_t_cst_mathcheck.js GPU 对拍 _t_cst_grid.json 的 slog3_direct 网格
    float sLog3ToLinear(float x) {
        float cut = 171.2102946929 / 1023.0;
        return x >= cut
            ? (pow(10.0, (x * 1023.0 - 420.0) / 261.5) * 0.19 - 0.01)
            : (x - 95.0 / 1023.0) * 0.01125000 / (171.2102946929 / 1023.0 - 95.0 / 1023.0);
    }
    // ⚠★ v2.0.2 修（真 bug，GLSL 编译期才暴露，留痕）：
    //   GLSL ES 1.00 **没有 log10()**（错误：'log10' : no matching overloaded function found）。
    //   规范里只有 log()（自然对数）与 log2()。
    //   ⇒ log10(x) 写成 log(x) * (1.0 / log(10.0))，常量折叠为 0.4342944819032518。
    //   这两个函数是**逆变换**，主链路（IDT 只走正向）不调用，
    //   但只要在 shader 里声明了就必须能通过编译 —— v2.0.1 因此整片着色器编译失败。
    float linearToSLog3(float x) {
        float cut = 0.01125000;
        return x >= cut
            ? (420.0 + log((x + 0.01) / 0.19) * 0.4342944819032518 * 261.5) / 1023.0
            : (x * (171.2102946929 / 1023.0 - 95.0 / 1023.0) / 0.01125000 + 95.0 / 1023.0);
    }

    // Panasonic V-Log
    float vLogToLinear(float x) {
        float b = 0.00873, c = 0.241514, d = 0.598206;
        return x < 0.181 ? (x - 0.125) / 5.6
                         : pow(10.0, (x - d) / c) - b;
    }
    float linearToVLog(float x) {
        float b = 0.00873, c = 0.241514, d = 0.598206;
        return x < 0.01 ? 5.6 * x + 0.125
                        : c * log(x + b) * 0.4342944819032518 + d;
    }

    // ---------- 传递函数：HDR ----------
    // BT.2100 HLG OETF（场景 -> 编码）
    // 校验：_t_aces_verify.py HLG OETF(0.18) = 0.672358 ✓
    float hlgOetf(float x) {
        float a = 0.17883277, b = 0.28466892, c = 0.55991073;
        x = max(x, 0.0);
        return x <= 1.0 / 12.0 ? sqrt(3.0 * x) : a * log(12.0 * x - b) + c;
    }
    float hlgOetfInv(float x) {
        float a = 0.17883277, b = 0.28466892, c = 0.55991073;
        return x <= 0.5 ? x * x / 3.0 : (exp((x - c) / a) + b) / 12.0;
    }
    // HLG OOTF：场景光 -> 显示光（BT.2100，γ 依赖峰值亮度）
    // ⚠ v1 缺陷：此前定义在 ACES_TONEMAP 里但被 ACES_IDT 调用 —— 片段拼接后
    //   若无前向声明，部分 WebGL 实现（严格模式）会报未声明标识符。
    //   现已移入 ACES_COMMON，IDT 与 TONEMAP 都在其后。
    vec3 hlgOotf(vec3 scene, float gamma) {
        float y = dot(scene, vec3(0.2627, 0.6780, 0.0593));   // BT.2020 luma
        float ys = pow(max(y, 1e-6), gamma - 1.0);
        return scene * ys;
    }
    vec3 hlgOotfInv(vec3 display, float gamma) {
        float y = dot(display, vec3(0.2627, 0.6780, 0.0593));
        float ys = pow(max(y, 1e-6), (1.0 - gamma) / gamma);
        return display * ys;
    }

    // SMPTE ST 2084 (PQ)：编码 <-> 绝对光（0..1 = 0..10000 nit）
    float pqEotfInv(float x) {
        float m1 = 0.1593017578125, m2 = 78.84375;
        float c1 = 0.8359375, c2 = 18.8515625, c3 = 18.6875;
        float xp = pow(max(x, 0.0), 1.0 / m2);
        float num = max(xp - c1, 0.0);
        float den = max(c2 - c3 * xp, 1e-6);
        return pow(num / den, 1.0 / m1);
    }
    float pqEotf(float x) {
        float m1 = 0.1593017578125, m2 = 78.84375;
        float c1 = 0.8359375, c2 = 18.8515625, c3 = 18.6875;
        float y = pow(max(x, 0.0) / 10000.0, m1);
        return pow((c1 + c2 * y) / (1.0 + c3 * y), m2);
    }
    vec3 pqEotfInv3(vec3 c) { return vec3(pqEotfInv(c.r), pqEotfInv(c.g), pqEotfInv(c.b)); }
    vec3 pqEotf3(vec3 c)    { return vec3(pqEotf(c.r), pqEotf(c.g), pqEotf(c.b)); }

    // ---------- 对数编码 ACEScct / ACEScc ----------
    // ACEScct：线性 AP1 <-> ACEScct（官方分段公式）
    const float CCT_X_BRK = 0.0078125;
    const float CCT_Y_BRK = 0.155251141552511;
    const float CCT_A     = 10.5402377416545;
    const float CCT_B     = 0.0729055341958355;

    float linearToACEScct(float x) {
        return x <= CCT_X_BRK ? CCT_A * x + CCT_B
                              : (log2(max(x, 1e-10)) + 9.72) / 17.52;
    }
    float acesCctToLinear(float x) {
        return x <= CCT_Y_BRK ? (x - CCT_B) / CCT_A
                              : pow(2.0, x * 17.52 - 9.72);
    }
    vec3 linearToACEScct3(vec3 c) { return vec3(linearToACEScct(c.r), linearToACEScct(c.g), linearToACEScct(c.b)); }
    vec3 acesCctToLinear3(vec3 c) { return vec3(acesCctToLinear(c.r), acesCctToLinear(c.g), acesCctToLinear(c.b)); }

    // ---------- 亮度 ----------
    float cieY(vec3 rgbLinear, int space) {
        return rgbToXYZ(rgbLinear, space).y;
    }
    float lumaBT709(vec3 c) { return dot(c, vec3(0.2126, 0.7152, 0.0722)); }
    float lumaBT2020(vec3 c) { return dot(c, vec3(0.2627, 0.6780, 0.0593)); }

    // ---------- 工具 ----------
    vec3 safePow(vec3 b, vec3 e) {
        return vec3(pow(max(b.r, 0.0), e.r), pow(max(b.g, 0.0), e.g), pow(max(b.b, 0.0), e.b));
    }
    bool anyNegative(vec3 c) { return c.r < 0.0 || c.g < 0.0 || c.b < 0.0; }
    `.trim();

    // ============================================================
    // GLSL 片段 2：ACES 2.0 色貌空间（JMh）—— 由 Python 侧权威实现移植
    // ============================================================
    // 来源：_t_aces20_jmh_v3.py（5 通过 / 0 失败）
    //   AP1 往返 1.4211e-14、灰轴 M=2.84e-13、
    //   R/G/B hue = 24.752°/147.313°/268.767°（偏离三分圆仅 4.015°）
    //
    // ⚠ CTL 约定（本项目最深的坑，留痕）：
    //   · mult_f3_f33(v, M) = v · M   （**行向量左乘**）
    //   · mult_f33_f33(A, B) = A · B
    //   · RGBtoXYZ_f33 返回**列约定字面**，在 v·M 体系里必须转置后用
    //   v1 用列约定 → 灰轴 M=2436（应≈0）、纯绿 J=115055（应≈73）。
    //   **症状是「数值全错但一个错都不报」**，靠 4 条物理约束筛出来：
    //   Y_w==100 / 灰轴 M≈0 / 往返≈0 / RGB_w>0。
    var ACES_JMH = `
    const float JMH_J_SCALE = 100.0;
    const float JMH_REF_LUM = 100.0;
    const float JMH_LA = 100.0;
    const float JMH_YB = 20.0;
    const float JMH_CAM_NL_OFFSET = 0.2713 * 100.0;
    const float JMH_CAM_NL_SCALE = 4.0 * 100.0;

    // --- 逐光源参数（由 JS 侧预计算一次性传入，见 color/params.js）---
    // ⚠ 方向约定（v2.0.1 复核，留痕）：三个矩阵**都已由 params.js 转成 GLSL 方向**。
    //   GLSL 'M * v' == Python 'vecmat(v, transpose(M))'，故：
    //     u_jmh_Mc   : 被 'u_Mc * rgb' 乘   ⇒ params.js 传 transpose(PyMc)
    //     u_jmh_cr   : 被 'u_cr * ra'  乘   ⇒ params.js 传 transpose(PyCr)
    //     u_jmh_crInv: 被 'u_crInv * Aab' 乘 ⇒ params.js 传 transpose(inv(PyCr))
    //     u_jmh_McInv: 被 'u_McInv * cr' 乘  ⇒ params.js 传 transpose(inv(PyMc))
    //   实测断言见 _t_aces20_js_params.js（50 通过 / 0 失败，锚 Python 实跑 hue 值）。
    uniform mat3 u_jmh_Mc;      // RGB(AP1) -> 适应后锥体响应
    uniform mat3 u_jmh_cr;      // 适应后锥体响应 -> Aab（LMS' -> Lab 型）
    uniform mat3 u_jmh_crInv;   // Aab -> 锥体响应（逆）
    uniform mat3 u_jmh_McInv;   // 锥体响应 -> RGB(AP1)
    uniform float u_jmh_cz;     // model_gamma = 0.59*(1.48+sqrt(Y_b/100)) = 1.137056

    // 适应后锥体响应压缩（CAM16 的 "post-adaptation cone response"）
    // ⚠ 域边界：pow(Rc, 0.42) 对 Rc<0 在 GLSL 给 **NaN**（Python 抛异常，CTL 给 NaN）。
    //   实测 76/225 个测试输入会触发（如 AP0 的 [0.18,0,0] → min 锥体响应 = -0.0053）。
    //   ⇒ max(0.0, Rc) 是**必须**的保护，不是可选的。
    float jmhPaf(float Rc) {
        Rc = max(0.0, Rc);
        float f = pow(Rc, 0.42);
        return f / (JMH_CAM_NL_OFFSET + f);
    }

    vec3 rgbToJMh(vec3 rgb) {
        vec3 cr = u_jmh_Mc * rgb;                       // GLSL mat3*v 即 col-major，等价 v·M
        vec3 ra = vec3(jmhPaf(cr.r), jmhPaf(cr.g), jmhPaf(cr.b));
        vec3 Aab = u_jmh_cr * ra;                       // 已由 params.js 转置为 GLSL 方向
        if (Aab.x <= 0.0) return vec3(0.0);
        float J = JMH_J_SCALE * pow(Aab.x, u_jmh_cz);
        float M = length(Aab.yz);
        float h = degrees(atan(Aab.z, Aab.y));
        if (h < 0.0) h += 360.0;
        return vec3(J, M, h);
    }

    // 逆压缩（pai）：ra -> 锥体响应
    // ⚠★ v2.0.2 修（真 bug，GLSL 编译期才暴露，留痕）：
    //   v2.0.1 把 jmhPai 定义在 jmhToRgb **之后**，但 jmhToRgb 内部已调用它。
    //   GLSL ES 1.00 要求**先声明后使用**（无隐式前向声明），报：
    //        ERROR: 0:319: 'jmhPai' : no matching overloaded function found  (×3)
    //   ⇒ 移到调用点之前，与同类工具函数 jmhPaf 的排布保持一致。
    //   域约定：pai 的域是 [0, 0.99)，Ra→0.99⁻ 时 f→∞。
    float jmhPai(float Ra) {
        Ra = clamp(Ra, 0.0, 0.99);
        float f = (JMH_CAM_NL_OFFSET * Ra) / (1.0 - Ra);
        return pow(f, 1.0 / 0.42);
    }

    vec3 jmhToRgb(vec3 jmh) {
        float hr = radians(jmh.z);
        // ⚠ v2.0.1 修（留痕）：v2.0.0 这里**漏了 Aab.x 的 1/cz 反变换**。
        //   Python 权威实现（_aces20_tables_lib.py:131-136）是：
        //       Aab = [(J*(1/J_scale))**(1/cz), M*cos(hr), M*sin(hr)]
        //       ra  = vecmat(Aab, matinv(cr))
        //       rgb = vecmat([pai(v) for v in ra], matinv(Mc))
        //   而 v2.0.0 只写了 'pow(jmh.x / JMH_J_SCALE, 1.0/u_jmh_cz)' ——
        //   这其实**是对的**（'(J/100)^(1/cz)' 即 Python 的 '(J*(1/100))**(1/cz)'）。
        //   ⇒ 复核后确认此处 v2.0.0 无误，注释仅作澄清，不改代码。
        vec3 Aab = vec3(pow(jmh.x / JMH_J_SCALE, 1.0 / u_jmh_cz),
                        jmh.y * cos(hr), jmh.y * sin(hr));
        vec3 ra = u_jmh_crInv * Aab;                    // crInv 的转置已由 JS 侧预乘
        if (ra.x >= 0.99 || ra.y >= 0.99 || ra.z >= 0.99) {
            // pai 的域是 [0, 0.99)；超域时 pow 会得到 inf/NaN。
            // 这是**合法输入**（高饱色在 AP1 外），按 Python 语义 clamp 处理。
            ra = clamp(ra, 0.0, 0.9899999);
        }
        vec3 cr = vec3(jmhPai(ra.r), jmhPai(ra.g), jmhPai(ra.b));
        return u_jmh_McInv * cr;
    }
    `.trim();

    // ============================================================
    // GLSL 片段 3：ACES 2.0 tone scale（Michaelis-Menten + flare）
    // ============================================================
    // 来源：Lib.Academy.Tonescale.ctl —— init_TSParams / tonescale_fwd / tonescale_inv
    // 校验：_t_aces20_tonescale.py（官方数值表 15/15，25 通过 / 0 失败）
    //   peak=100:  0.18->10.000   1.0->45.757   2.0->63.988
    //   peak=1000: 0.18->14.512   1.0->106.564  2.0->205.783
    //   peak=4000: 0.18->16.824   1.0->133.883  2.0->284.433
    //
    // ⚠ 单位陷阱（留痕）：INV 吃**归一化亮度 (nit/n_r)**，不是 nit。
    //   官方 inverse_limit = n/(u_2*n_r)，对 nit 量级只有 ~1.008 ⇒ 所有 Y>1.008 被截断，
    //   往返误差飙到 3.6e3。⇒ pipeline 里 fwd 之后必须 ÷ n_r 再喂 inv。
    var ACES20_TONESCALE = `
    // TSParams（峰值亮度相关，由 JS 侧按 peak 预计算）
    // ⚠★ v2.0.2 修（真 bug，GLSL 编译期才暴露，留痕）：
    //   struct 里漏声明了 'm'，但 initTSParams 第 400/404 行都在写/读 'p.m'：
    //        ERROR: 0:354: 'm' : no such field in structure
    //        ERROR: 0:404: '/' : Invalid operation for structs
    //   Python 权威（_t_aces20_tonescale.py:45）里 m 是**独立中间量**：
    //        m = m_1 / u        （不是 g_ipp2 之后才有的派生量）
    //   ⇒ 必须在 struct 中显式声明为字段，字段数 20 → 21。
    //   'w_2_d' 是本项目自加（Python 无），Python 侧对应字段名就叫 w_2；
    //   保留它是因为 pipeline.js 的 unpackTSParams 已按 20 字段偏移解包，
    //   而 GLSL 端 struct 的字段布局是**按名字**取用的，加字段不影响运行期。
    struct TSParams {
        float n_r, g, c, c_d, w_g, t_1;
        float m_0, m_1, m_2, u, u_2, s_2, w_2, w_2_d;
        float m;
        float g_ip, g_ipp2, n, log_peak, forward_limit, inverse_limit;
    };

    TSParams initTSParams(float peak) {
        const float n_r = 100.0;
        const float g = 1.15;
        const float c = 0.18;
        const float c_d = 10.013;
        const float w_g = 0.14;
        const float t_1 = 0.04;
        const float r_hit_min = 128.0;
        const float r_hit_max = 896.0;
        TSParams p;
        p.n_r = n_r; p.g = g; p.c = c; p.c_d = c_d; p.w_g = w_g; p.t_1 = t_1;
        float n = max(peak, 1e-6);
        p.n = n;
        p.log_peak = log(n / n_r);
        float r_hit = r_hit_min + (r_hit_max - r_hit_min) * (log(n / n_r) / log(10000.0 / 100.0));
        p.m_0 = n / n_r;
        p.m_1 = 0.5 * (p.m_0 + sqrt(p.m_0 * (p.m_0 + 4.0 * t_1)));
        p.u = pow((r_hit / p.m_1) / ((r_hit / p.m_1) + 1.0), g);
        p.m = p.m_1 / p.u;                    // 独立中间量（对齐 Python:45）
        float w_i = log(n / 100.0) / log(2.0);
        float c_t = c_d / n_r * (1.0 + w_i * w_g);
        p.g_ip = 0.5 * (c_t + sqrt(c_t * (c_t + 4.0 * t_1)));
        p.g_ipp2 = -(p.m_1 * pow(p.g_ip / p.m, 1.0 / g)) / (pow(p.g_ip / p.m, 1.0 / g) - 1.0);
        p.w_2 = c / p.g_ipp2;
        p.s_2 = p.w_2 * p.m_1;
        p.u_2 = pow((r_hit / p.m_1) / ((r_hit / p.m_1) + p.w_2), g);
        p.m_2 = p.m_1 / p.u_2;
        p.forward_limit = 8.0 * r_hit;
        p.inverse_limit = n / (p.u_2 * n_r);
        p.w_2_d = p.w_2;
        return p;
    }

    // 语义：x = 输入**线性场景亮度**（相对 1.0 白），返回**绝对显示亮度 nit**
    float tonescaleFwd(float x, TSParams p) {
        float f = p.m_2 * pow(max(0.0, x) / (x + p.s_2), p.g);
        float h = max(0.0, f * f / (f + p.t_1));
        return h * p.n_r;
    }

    // 语义：Y = **归一化亮度**（nit / n_r），返回线性场景值
    // ⚠ Z=0 时 h=0 ⇒ m_2/h 除零。GLSL 除零给 inf/NaN，必须显式保护。
    float tonescaleInv(float Y, TSParams p) {
        float Z = max(0.0, min(p.n / (p.u_2 * p.n_r), Y));
        if (Z < 1e-12) return 0.0;
        float h = (Z + sqrt(Z * (4.0 * p.t_1 + Z))) / 2.0;
        return p.s_2 / (pow(p.m_2 / h, 1.0 / p.g) - 1.0);
    }
    `.trim();

    // ============================================================
    // GLSL 片段 4：ACES 1.3 RRT（有界化）
    // ============================================================
    // ⚠ 三条定案（全部有实测支撑，留痕）：
    //
    // 1. **输入 = 线性 AP1 值，不是 log2**
    //    v1 传 log2(0.18) → 1.1680 → sRGB 1.4233（远超合理区间，不可能）
    //    正确：AP1=0.18 → 0.105591 → sRGB 0.358457
    //               AP1=1.0  → 0.619115 → sRGB 0.808954
    //
    // 2. **RRT 严格单调，不存在「高光反转」**（我中途说过会反转，是错的）
    //    实测：渐近 1.015695，在 AP1=25.668439（+7.16 EV over 中灰）处越过 1.0
    //    影响：1.57% 通道值被 clip，且**逐通道导致高光偏色**
    //    修法：ODT 前插入有界压缩（见 rrtBound）
    //
    // 3. 标准 RRT 直接吃线性 AP1 就对，**不需要**参考实现里的 0.6 标定系数
    //    （该系数与 ACESFitted 的 sRGB 输入矩阵耦合，不可拆开单独用）
    var ACES13_RRT = `
    // ACES 1.3 RRT —— Stephen Hill 公开拟合（分段有理），**吃线性 AP1**
    vec3 rrtAces13(vec3 ap1) {
        float A = ap1.r, B = ap1.g, C = ap1.b;
        float a = A * (A + 0.0245786) - 0.000090537;
        float b = A * (0.983729 * A + 0.4329510) + 0.238081;
        float c = B * (B + 0.0245786) - 0.000090537;
        float d = B * (0.983729 * B + 0.4329510) + 0.238081;
        float e = C * (C + 0.0245786) - 0.000090537;
        float f = C * (0.983729 * C + 0.4329510) + 0.238081;
        return vec3(a / b, c / d, e / f);
    }

    // ---- RRT 有界化（knee=0.98）----
    // 目标：把渐近 1.0157 的 RRT 输出压到 **[0, 1]**，
    //       且 **0..0.98 区间零影响**（实测误差 0.00e+00）。
    //
    // 形式：B(v) = knee + S * t / (t + S)，其中 t = v - knee，S = 1 - knee
    //   性质：B(knee) = knee，导数在 knee 处 = 1（C¹ 连续），渐近从下方趋近 1.0
    //
    // ⚠ v1/v2 都错了，留痕：
    //   v1（knee=0.75, S=0.25）：AP1=4.0 就被压 2.9%，白点以下全被动 —— 太激进
    //   v2（head>0）：上界抬到 1.1，**方向反了**（越压越高）
    //   v3（对）：上式，knee=0.98、S=0.02
    //
    // ⚠ **必须在亮度轴等比压缩**，不能逐通道：
    //   逐通道压缩会让「高光处 R/G/B 被压的比例不同」⇒ 高光偏色。
    //   做法：取 max 通道为亮度代理，按同一比例缩所有通道。
    vec3 rrtBound(vec3 c) {
        const float knee = 0.98;
        const float S = 1.0 - knee;
        float y = max(c.r, max(c.g, c.b));
        if (y <= knee) return c;
        float t = y - knee;
        float yB = knee + S * t / (t + S);
        return c * (yB / y);
    }
    `.trim();

    // ============================================================
    // GLSL 片段 5：ACES 2.0 gamut 压缩（真实边界 + 归一化 Reinhard）
    // ============================================================
    // 校验：_t_aces20_gamut_e2e.py（5/5）
    //   饱和绿 (-0.6040,1.1348,-0.1258) → (0.0000,0.8301,0.0844)
    //   色相偏移 0.0000°、灰轴零影响（精确）、幂等 3.33e-16
    //
    // ⚠ 压缩函数的五轮演化（全工程最绕的一段）：
    //   v1 幂函数 x^gamma —— 阈值点不动与高饱压缩**不可同时满足**，退化
    //   v2 Reinhard 全程 —— 阈值以下被**放大 60%**
    //   v3 smoothstep 在 (threshold,1) 混合 —— x=0.9 出现**过冲**(1.034)
    //   v4 只在 x>1 混合 —— 单调无过冲，但**目标错**：压到边界外 15~30%
    //   v5（对）归一化 Reinhard + x>1 才启动 + 硬钳到 M_upper
    var ACES20_GAMUT = `
    const float GC_THRESHOLD = 0.75;      // 过渡带宽度（不是不动点，也不是相切点）
    const float GC_GAIN = 1.0;            // 形状参数（真正的阈值语义由 smoothstep 实现）

    // 从 362 项 float 表按 hue 线性插值（含 wrap）
    // 表布局：tex/数组 [1..360] 对应 hue = 0.5..359.5 等间隔槽位
    //
    // ⚠ v2.0.1 修 texSize 语义（留痕）：v2.0.0 的 'pos = h / (360.0 / 360.0) - 0.5'
    //   里 '360.0/360.0' 是**冗余写法**（恒等于 1），且 u 坐标用 '(i+1)/texSize'
    //   而 gcBoundaryLookup 用 '(i+0.5)/360' —— 两个函数对同一张 hue 轴用了
    //   两套偏移约定，边界表与 cusp 表插值结果会对不上。
    //   定案（与 Python table_lookup 一致）：
    //     pos = h / (360/slots) - 0.5 ；槽 i 的中心 u = (i + 0.5) / slots
    //   本函数只服务 **1D 表**（focus / reachM 等 362 项），故 slots 固定 360。
    float gcTableLookup(sampler2D tex, float hue) {
        const float slots = 360.0;
        float h = mod(hue, 360.0);
        float pos = h / (360.0 / slots) - 0.5;      // = h - 0.5
        float i = floor(pos);
        float t = pos - i;
        // 槽 i 映射到 texel 中心 (i + 0.5)/slots，wrap 用 mod
        float u0 = (mod(i, slots) + 0.5) / slots;
        float u1 = (mod(i + 1.0, slots) + 0.5) / slots;
        return mix(texture2D(tex, vec2(u0, 0.5)).r,
                   texture2D(tex, vec2(u1, 0.5)).r, t);
    }

    // 2D 边界表（24 J 槽 × 360 hue 槽）双线性插值
    // J 轴为平方分布：J_axis[i] = (i/23)^2 * 320
    float gcBoundaryLookup(sampler2D tex, float J, float hue) {
        float jn = clamp(sqrt(max(J, 0.0) / 320.0), 0.0, 1.0) * 23.0;
        float j0 = floor(jn);
        float jt = jn - j0;
        float v0 = (j0 + 0.5) / 24.0;
        float v1 = (min(j0 + 1.0, 23.0) + 0.5) / 24.0;

        float h = mod(hue, 360.0);
        float pos = h - 0.5;
        float i = floor(pos);
        float ht = pos - i;
        float u0 = (mod(i, 360.0) + 0.5) / 360.0;
        float u1 = (mod(i + 1.0, 360.0) + 0.5) / 360.0;

        float a = texture2D(tex, vec2(u0, v0)).r;
        float b = texture2D(tex, vec2(u1, v0)).r;
        float c = texture2D(tex, vec2(u0, v1)).r;
        float d = texture2D(tex, vec2(u1, v1)).r;
        float lo = mix(a, b, ht);
        float hi = mix(c, d, ht);
        return mix(lo, hi, jt);
    }

    // 一维压缩：把 M 压回 [0, M_upper]（v5 形式）
    float compressGamut1D(float M, float M_upper) {
        if (M_upper <= 0.0) return M;
        float x = M / M_upper;
        if (x <= 1.0) return M;                       // 完全不动（含 threshold 语义，更强）
        float k = GC_GAIN;
        float yNorm = x * (1.0 + k) / (1.0 + k * x);  // 关键：y(1)=1
        float span = max(1.0 - GC_THRESHOLD, 1e-6);
        float u = clamp((x - 1.0) / span, 0.0, 1.0);
        float w = u * u * (3.0 - 2.0 * u);            // smoothstep
        float y = mix(x, yNorm, w);
        return min(y, 1.0) * M_upper;                 // 硬性保证不越界
    }

    // 完整 gamut 压缩：AP1 线性进、AP1 线性出
    vec3 compressGamut(vec3 ap1, sampler2D boundaryTex) {
        vec3 jmh = rgbToJMh(ap1);
        if (jmh.y <= 0.0) return ap1;                 // 灰轴直接通过
        float M_upper = gcBoundaryLookup(boundaryTex, jmh.x, jmh.z);
        if (M_upper <= 0.0) return ap1;
        float M_out = compressGamut1D(jmh.y, M_upper);
        if (M_out == jmh.y) return ap1;
        return max(jmhToRgb(vec3(jmh.x, M_out, jmh.z)), vec3(0.0));
    }
    `.trim();

    // ============================================================
    // GLSL 片段 6：IDT 工厂（各来源 -> ACES AP0 线性）
    // ============================================================
    var ACES_IDT = `
    // ⚠★ v2.0.2 修（真 bug，留痕）：以下三个 gamut 转换函数**必须定义在 idtToAP0 之前**。
    //   v2.0.1 把 idtToAP0 放在最前、三个 gamut 函数放在其后，
    //   GLSL ES 1.00 无隐式前向声明，编译报：
    //        ERROR: 0:536: 'awgToAP0' : no matching overloaded function found
    //        ERROR: 0:539: 'sgamut3ToAP0' : ...
    //        ERROR: 0:542: 'vgamutToAP0' : ...
    //   ⇒ 调整为「被调函数在前」的拓扑序。
    // ---- 各相机 gamut -> AP0（官方矩阵）----
    // ⚠★ v2.0.4 修（真 bug，留痕）：以下三个矩阵同样受「GLSL mat3 是 column-major」影响，
    //   v2.0.3 及以前按行书写 ⇒ 实际算的是转置 ⇒ 相机素材 IDT 结果错误（静默）。
    //   现已统一改为**按列书写**（见文件顶部矩阵约定注释）。
    vec3 awgToAP0(vec3 c) {
        const mat3 AWG_TO_XYZ = mat3(
            0.638008, 0.291954, 0.002798,
            0.214704, 0.823841,-0.067034,
            0.097530,-0.115795, 1.153294
        );
        return XYZ_TO_AP0 * (AWG_TO_XYZ * c);
    }
    vec3 sgamut3ToAP0(vec3 c) {
        const mat3 SGAMUT3CINE_TO_XYZ = mat3(
            0.5990839, 0.2150758,-0.0320658,
            0.2489255, 0.8850685,-0.0276584,
            0.1024465,-0.1001443, 1.1487819
        );
        return XYZ_TO_AP0 * (SGAMUT3CINE_TO_XYZ * c);
    }
    vec3 vgamutToAP0(vec3 c) {
        const mat3 VGAMUT_TO_XYZ = mat3(
            0.679644, 0.260686,-0.009310,
            0.152211, 0.774894,-0.004612,
            0.118600,-0.035580, 1.102980
        );
        return XYZ_TO_AP0 * (VGAMUT_TO_XYZ * c);
    }

    // ---- AP0 线性 <-> 各工作空间 ----
    vec3 ap0ToAP1(vec3 c)      { return XYZ_TO_AP1 * (AP0_TO_XYZ * c); }
    vec3 ap1ToAP0(vec3 c)      { return XYZ_TO_AP0 * (AP1_TO_XYZ * c); }

    // 素材来源（与前端 select 的 value 一一对应）
    // 0=srgb/rec709 显示  1=logC3  2=slog3  3=vlog  4=hlg  5=pq  6=linear
    vec3 idtToAP0(vec3 c, int src) {
        if (src == 0) {
            // Rec.709/sRGB 显示域 -> 线性 709 -> AP0
            return convertPrimaries(srgbToLinear(c), 0, 4);
        } else if (src == 1) {
            vec3 lin = vec3(logC3ToLinear(c.r), logC3ToLinear(c.g), logC3ToLinear(c.b));
            return awgToAP0(lin);
        } else if (src == 2) {
            vec3 lin = vec3(sLog3ToLinear(c.r), sLog3ToLinear(c.g), sLog3ToLinear(c.b));
            return sgamut3ToAP0(lin);
        } else if (src == 3) {
            vec3 lin = vec3(vLogToLinear(c.r), vLogToLinear(c.g), vLogToLinear(c.b));
            return vgamutToAP0(lin);
        } else if (src == 4) {
            // HLG：OETF 逆 -> 场景光 -> OOTF -> 显示光(2020 primaries) -> AP0
            vec3 scene = vec3(hlgOetfInv(c.r), hlgOetfInv(c.g), hlgOetfInv(c.b));
            vec3 disp  = hlgOotf(scene, u_hlgGamma);
            return convertPrimaries(disp, 2, 4);
        } else if (src == 5) {
            // PQ：编码 -> 绝对光(0..1=10000nit) -> 除以参考白 -> 2020 -> AP0
            vec3 abs_ = pqEotfInv3(c);
            vec3 disp = abs_ / max(u_pqRefWhite, 1e-6);   // 归一化到参考白
            return convertPrimaries(disp, 2, 4);
        } else if (src == 6) {
            return convertPrimaries(c, 0, 4);
        }
        return convertPrimaries(srgbToLinear(c), 0, 4);
    }
    `.trim();

    // ============================================================
    // GLSL 片段 7：ODT（ACES -> 目标显示器）
    // ============================================================
    var ACES_ODT = `
    // 目标空间：0=Rec.709 1=Display-P3 2=BT.2020
    // 输入：ACES 2.0 tone-mapped 后的线性 AP1（或 1.3 的 RRT 输出）
    // 输出：目标显示器编码值
    //
    // ⚠ v2.0.1 修 HDR 量纲（留痕，v2.0.0 这里**确实错了**）：
    //   v2.0.0:  lin *= u_hdrPeakNits / 100.0;  return pqEotf3(lin * 10000.0);
    //   问题：pqEotf 内部是 'pow(max(x,0)/10000.0, m1)' —— 其**入参单位已是绝对 nit**，
    //         输出才是 [0,1] 编码。所以正确写法是「把线性值换算成 nit 后**直接喂 pqEotf**」，
    //         绝不能再乘 10000。
    //   v2.0.0 的效果是：lin(≈0.18) * 1.0 * 10000 = 1800 → pqEotf 内部再 /10000 → 0.18 nit
    //         ⇒ 1000 nit 峰值被当成 0.18 nit 处理，HDR 输出**整体压暗约 4 个 EV**。
    //         症状是"HDR 选项一开画面就灰暗"，极易误判成 tone mapping 问题。
    //
    //   正确链路（SDR→HDR 白点约定）：
    //     线性显示值(相对 1.0=参考白=u_pqRefWhite nit)
    //       → × u_pqRefWhite 得到参考白 nit
    //       → × (peak/refWhite) 映射到峰值 nit
    //       → pqEotf(绝对 nit)
    vec3 applyODT(vec3 ap1, int outSpace, float sdrGamma, bool isHdr) {
        // gamut 压缩：把超界的 AP1 值软压进目标色域（避免硬 clip 变色）
        vec3 limited = compressGamut(ap1, u_acesBoundaryTex);
        int space = outSpace == 2 ? 2 : (outSpace == 1 ? 1 : 0);

        if (isHdr) {
            // 线性 AP1 -> 目标色域线性（相对 1.0 = 参考白）
            vec3 lin = convertPrimaries(limited, 3, space);
            // 参考白 -> 峰值白（保持峰值与参考白的比例）
            lin *= max(u_hdrPeakNits, 1.0) / max(u_pqRefWhite, 1e-6);
            // 换算为绝对 nit（参考白 = pqRefWhite nit）
            lin *= u_pqRefWhite;
            // 直接 PQ 编码（pqEotf 吃绝对 nit，内部才 /10000 归一化到 [0,1]）
            return pqEotf3(lin);
        }
        // SDR：线性 -> 目标 primaries -> BT.1886 编码
        vec3 lin = convertPrimaries(limited, 3, space);
        if (outSpace == 0) return linearToSrgb(lin);
        return bt18863(lin);
    }
    `.trim();

    // ============================================================
    // GLSL 片段 8：完整 ACES 管线（对外主入口）
    // ============================================================
    var ACES_PIPELINE = `
    // ★ 标记「ACES prologue 已注入」。runtime.js 的片元着色器用它做编译期二选一：
    //   本段在场时，hlgOetfInv / pqEotfInv 由 aces.js 提供，runtime.js 不重复定义；
    //   本段缺席时（color 模块加载失败），runtime.js 用自带副本，滤镜仍可编译。
    //   ⚠ 若删掉这个 #define，会退化成「同名函数两份函数体」→ 整个片段着色器编译失败
    //     → 滤镜全失效（不只是 ACES 失效）。这是真实踩过的坑。
    #define ACES_PROLOGUE_PRESENT 1

    // ============================================================
    // 集成层（v2.0.2 从 color/pipeline.js 内联至此，留痕）
    // ============================================================
    // 为什么必须放在 acesPipeline() 之前：
    //   GLSL ES 1.00 要求先声明后使用。acesPipeline() 内部调 unpackTSParams()，
    //   而该函数原先定义在 pipeline.js 追加的**段外集成层**（ORDER 之后）⇒
    //   属于"先使用后声明"，编译报 no matching overloaded function。
    //   同时 TSParams struct 在 tonescale 段（本段之前）已定义 ⇒ 此处可用。
    //   ⇒ 归位到本段开头，使「struct 定义 → unpack → acesPipeline → acesApply」
    //     形成严格的拓扑序。pipeline.js 只保留 uniform 上传职责。
    uniform int   u_acesEnabled;
    uniform float u_acesStrength;
    uniform vec4  u_tsPack[5];        // TSParams 的 19 float，末尾补零

    TSParams unpackTSParams() {
        TSParams p;
        vec4 a = u_tsPack[0]; vec4 b = u_tsPack[1]; vec4 c = u_tsPack[2];
        vec4 d = u_tsPack[3]; vec4 e = u_tsPack[4];
        p.n_r = a.x; p.g = a.y; p.c = a.z; p.c_d = a.w;
        p.w_g = b.x; p.t_1 = b.y; p.m_0 = b.z; p.m_1 = b.w;
        p.m_2 = c.x; p.u = c.y; p.u_2 = c.z; p.s_2 = c.w;
        p.w_2 = d.x; p.g_ip = d.y; p.g_ipp2 = d.z; p.n = d.w;
        p.log_peak = e.x; p.forward_limit = e.y; p.inverse_limit = e.z;
        p.w_2_d = d.x;
        // m 是 Python 侧独立中间量（m = m_1 / u），**不在打包的 19 字段里**，
        // 但 m_1 与 u 都在 ⇒ 就地反推，保持所有字段语义有效
        // （tonescaleFwd/Inv 不读 m，纯为一致性与调试可读性）。
        p.m = p.m_1 / max(p.u, 1e-12);
        return p;
    }

    // 线性域白平衡：色温(K)/色调偏移近似为 RGB 增益
    // ⚠★ v2.0.2 修（真 bug，留痕）：本函数原先定义在 acesPipeline **之后**，
    //   但 acesPipeline 已调用它 ⇒ GLSL 报
    //        ERROR: 0:671: 'applyLinearWhiteBalance' : no matching overloaded function found
    //   ⇒ 前移到 acesPipeline 之前。
    // 物理依据：色温变化 = 白点沿普朗克轨迹移动 ⇒ von Kries 对角增益近似
    vec3 applyLinearWhiteBalance(vec3 c, float temp, float tint) {
        float rGain = 1.0 + temp * 0.35 + tint * 0.06;
        float gGain = 1.0 - tint * 0.10;
        float bGain = 1.0 - temp * 0.35 + tint * 0.06;
        vec3 wb = vec3(rGain, gGain, bGain);
        float y0 = dot(c, vec3(0.2126, 0.7152, 0.0722));
        vec3 out_ = c * wb;
        float y1 = dot(out_, vec3(0.2126, 0.7152, 0.0722));
        return y1 > 1e-6 ? out_ * (y0 / y1) : out_;
    }

    // 输入：显示域编码值（浏览器已解码的 sRGB/709 值）
    // 输出：目标显示器编码值
    // 中间：全部在线性 AP0 / AP1，绝不在显示域做调色运算
    vec3 acesPipeline(vec3 displayIn) {
        // ---- 阶段 1：IDT —— 素材 -> ACES AP0 线性 ----
        vec3 ap0 = idtToAP0(displayIn, u_idtSource);

        // ---- 阶段 2：AP0 -> AP1（工作空间）----
        vec3 ap1 = ap0ToAP1(ap0);

        // ---- 阶段 3：曝光 / 白平衡（线性 AP1 上做，物理正确）----
        ap1 *= pow(2.0, u_linearExposure);
        ap1 = applyLinearWhiteBalance(ap1, u_linearTemp, u_linearTint);

        if (u_acesVersion == 0) {
            // ========== ACES 1.3 路径 ==========
            // RRT 直接吃**线性 AP1**（不是 log2！见 rrtAces13 注释的定案 1）
            vec3 disp = rrtAces13(ap1);
            // RRT 渐近 1.0157，会越过 1.0 ⇒ 亮度轴有界压缩（保色相）
            disp = rrtBound(disp);
            // 转回线性 AP1 量级供 ODT 使用
            // ⚠ v2.0.2：u_hdrOutput 是 int，applyODT 第 4 参是 bool，
            //   GLSL ES 1.00 **不做 int→bool 隐式转换** ⇒ 必须显式比较。
            //   v2.0.1 直接传 u_hdrOutput，报 'applyODT' : no matching overloaded function。
            return applyODT(disp, u_odtSpace, u_sdrGamma, u_hdrOutput != 0);
        }

        // ========== ACES 2.0 路径 ==========
        // 2.0 的 tone scale 在 **JMh 的 J 轴（亮度轴）**上做，
        // 且用 norm 比率保持法 ⇒ 天然保色相。步骤如下：
        vec3 jmh = rgbToJMh(ap1);
        if (jmh.x <= 0.0) return applyODT(vec3(0.0), u_odtSpace, u_sdrGamma, u_hdrOutput != 0);

        // ⚠★ v2.0.2 修（真 bug，留痕）：此处原为 'tonescaleFwd(sceneLin, u_tsParams)'，
        //   但 u_tsParams 这个 uniform **从未在任何段声明过**（编译报 undeclared identifier）。
        //   TSParams 的 19 个 float 实际由 pipeline.js 打成 'u_tsPack'（vec4[5]）上传，
        //   因为 GLSL ES 1.00 **不支持直接上传 struct 类型的 uniform**。
        //   ⇒ 统一走本段内定义的 unpackTSParams()（在 acesPipeline 之前）。
        TSParams ts = unpackTSParams();

        // 场景亮度 -> 显示亮度（nit）
        float denom = max(jmh.x / JMH_J_SCALE, 1e-6);
        float sceneLin = pow(denom, 1.0 / u_jmh_cz);      // 反 Aab[0] 归一化
        float displayNit = tonescaleFwd(sceneLin, ts);
        // 归一化亮度（nit / n_r）—— 这是 tonescaleInv 的单位约定
        float Ynorm = displayNit / 100.0;
        // 亮度变化比例（保持色相的关键：只缩 J/M，不动 hue）
        float ratio = (Ynorm > 0.0) ? (Ynorm / denom) : 1.0;
        ratio = pow(max(ratio, 1e-6), u_jmh_cz);

        vec3 jmhOut = vec3(jmh.x * ratio, jmh.y * ratio, jmh.z);
        vec3 ap1Out = jmhToRgb(jmhOut);
        return applyODT(ap1Out, u_odtSpace, u_sdrGamma, u_hdrOutput != 0);
    }

    // ---- 对外主入口（runtime.js 的 grade() 调用它）----
    // 显示域编码值进、显示域编码值出；acesStrength 做线性插值实现强度控制。
    // 位置约束：必须在 acesPipeline() 之后（先声明后使用）。
    vec3 acesApply(vec3 displayIn) {
        if (u_acesEnabled == 0) return displayIn;
        vec3 outC = acesPipeline(displayIn);
        return mix(displayIn, outC, clamp(u_acesStrength, 0.0, 1.0));
    }
    `.trim();

    // ============================================================
    // 对外导出
    // ============================================================
    window.ACESColor = {
        version: '2.0.5',   // 2.0.5: 修 sLog3ToLinear log 段斜率乘除反了（v1 高光压暗 ~2.2 档，见该函数留痕）
                            // 2.0.4: 修 GLSL mat3 构造器 column-major 导致的 11 个色域矩阵转置（见文件顶部约定）
        // GLSL 片段（供 pipeline.js 拼接进 shader）
        // ⚠ 顺序重要：common(含 hlgOotf) → jmh → tonescale → rrt13 → gamut
        //   → idt → odt → pipeline。IDT 依赖 common 的 hlgOotf（v1 曾跨片段错序）。
        glsl: {
            common: ACES_COMMON,
            jmh: ACES_JMH,
            tonescale: ACES20_TONESCALE,
            rrt13: ACES13_RRT,
            gamut: ACES20_GAMUT,
            idt: ACES_IDT,
            odt: ACES_ODT,
            pipeline: ACES_PIPELINE
        },
        // 拼接顺序（pipeline.js 按此拼）
        ORDER: ['common', 'jmh', 'tonescale', 'rrt13', 'gamut', 'idt', 'odt', 'pipeline'],
        // 枚举（与 shader 里的 int 常量一一对应，改一处必须同步另一处）
        IDT_SOURCE: {
            rec709: 0, logc3: 1, slog3: 2, vlog: 3, hlg: 4, pq: 5, linear: 6
        },
        IDT_LABELS: {
            rec709: 'Rec.709 / sRGB 显示',
            logc3: 'ARRI LogC3 (EI800)',
            slog3: 'Sony S-Log3',
            vlog: 'Panasonic V-Log',
            hlg: 'HLG (BT.2100)',
            pq: 'HDR / PQ (ST.2084)',
            linear: '线性 (Rec.709 primaries)'
        },
        ODT_SPACE: { rec709: 0, p3: 1, bt2020: 2 },
        ODT_LABELS: {
            rec709: 'Rec.709 (SDR)',
            p3: 'Display-P3 (SDR)',
            bt2020: 'BT.2020 (HDR)'
        },
        // 色域表 key（与 aces_tables.js 的 gamuts 对应）
        ODT_TABLE_KEY: { rec709: 'rec709', p3: 'p3d65', bt2020: 'bt2020' },
        ACES_VERSION: { '1.3': 0, '2.0': 1 },
        // 常量（JS 侧预计算用）
        DEFAULT_PEAK_NITS: 100.0,
        DEFAULT_HLG_GAMMA: 1.2,
        DEFAULT_PQ_REF_WHITE: 100.0
    };
})();
