# -*- coding: utf-8 -*-
"""把「通透光影」滤镜包接入现有滤镜体系（纯增量、幂等）。

改动：
1) frontend/web/js/filter/runtime.js  —— 4 个新参数 + 着色器算子(局部对比/去雾/光晕/肤色柔化) + 半径上限放宽
2) frontend/web/js/filter/presets.js  —— 追加 4 个内置预设（引用内置 LUT）
3) frontend/web/js/filter/advanced.js —— 追加 4 个内置 LUT（程序化函数）+ 一个 LUT 分类

用法: .venv/Scripts/python.exe docs/color_grade/integrate.py
"""
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, HERE)
from presets_def import PROFILES, PRESETS   # noqa: E402

JS = os.path.join(ROOT, 'frontend', 'web', 'js', 'filter')
MARK = '通透光影'          # 幂等标记

# ============ 1. runtime.js ============
NEW_PARAMS = """    { key: 'localContrast', tab: 'effects', label: '局部对比(通透)', min: 0, max: 100, default: 0, signed: false },
    { key: 'dehaze', tab: 'effects', label: '去雾(通透)', min: 0, max: 100, default: 0, signed: false },
    { key: 'bloom', tab: 'effects', label: '柔光光晕', min: 0, max: 100, default: 0, signed: false },
    { key: 'skinSmooth', tab: 'effects', label: '肤色柔化', min: 0, max: 100, default: 0, signed: false },
"""

NEW_UNIFORMS = """    // 通透光影：局部对比 / 去雾 / 柔光光晕 / 肤色柔化
    uniform float u_localContrast;
    uniform float u_dehaze;
    uniform float u_bloom;
    uniform float u_skinSmooth;
    uniform vec2 u_texSize;
"""

NEW_HELPERS = """    // ===== 通透光影算子：原始帧低频分量（固定 9 次纹理采样，不重复执行 grade()）=====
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

"""

NEW_MAIN_BLOCK = """        // 15b. 通透光影增强：局部对比 / 去雾 / 柔光光晕 / 肤色柔化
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

"""


def patch_runtime():
    p = os.path.join(JS, 'runtime.js')
    s = open(p, encoding='utf-8').read()
    if MARK in s:
        print('runtime.js 已接入，跳过'); return
    # 1) 参数 + 半径上限
    a = "    { key: 'clarity', tab: 'effects', label: '清晰度', min: -100, max: 100, default: 0, signed: true },\n"
    assert a in s, 'clarity 参数锚点未找到'
    s = s.replace(a, a + NEW_PARAMS, 1)
    a = "{ key: 'usmRadius', tab: 'creative', label: '锐化半径', min: 1, max: 8, default: 2, signed: false }"
    assert a in s, 'usmRadius 锚点未找到'
    s = s.replace(a, "{ key: 'usmRadius', tab: 'creative', label: '锐化/清晰度半径', min: 1, max: 24, "
                     "default: 2, signed: false }", 1)
    # 2) uniform 声明
    a = "    uniform float u_clarity;\n"
    assert a in s
    s = s.replace(a, a + NEW_UNIFORMS, 1)
    # 3) 辅助函数
    a = "    // 主调色管线（steps 1-14 + 曲线 + HSL 二级 + 3D LUT），供 USM 多次邻域采样复用\n"
    assert a in s
    s = s.replace(a, NEW_HELPERS + a, 1)
    # 4) 主流程算子（插在颗粒之前）
    a = "        // 16. 颗粒\n"
    assert a in s
    s = s.replace(a, NEW_MAIN_BLOCK + a, 1)
    # 5) uniform 传值
    a = "            'u_clarity',\n"
    assert a in s
    s = s.replace(a, a + "            'u_localContrast', 'u_dehaze', 'u_bloom', 'u_skinSmooth',\n", 1)
    a = "            'u_clarity': 'clarity',\n"
    assert a in s
    s = s.replace(a, a + "            'u_localContrast': 'localContrast',\n"
                         "            'u_dehaze': 'dehaze',\n"
                         "            'u_bloom': 'bloom',\n"
                         "            'u_skinSmooth': 'skinSmooth',\n", 1)
    a = "        gl.uniform2f(_getUniformLoc('u_texelSize'), 1.0 / w, 1.0 / h);\n"
    assert a in s
    s = s.replace(a, a + "        gl.uniform2f(_getUniformLoc('u_texSize'), w, h);\n", 1)
    open(p, 'w', encoding='utf-8').write(s)
    print('runtime.js 已接入')


def patch_presets():
    p = os.path.join(JS, 'presets.js')
    s = open(p, encoding='utf-8').read()
    if MARK in s:
        print('presets.js 已接入，跳过'); return
    drop = ('localContrastRadius', 'dehazeRadius')
    items = []
    for pid, P in PRESETS.items():
        params = {k: v for k, v in P['params'].items() if k not in drop}
        params = {'lut': P['lutId'], 'lutStrength': P['lutStrength'], **params}
        lines = ',\n'.join('            %s: %s' % (k, json.dumps(v, ensure_ascii=False))
                           for k, v in params.items())
        items.append("    {\n        id: '%s',\n        name: '%s',\n        builtin: true,\n"
                     "        desc: '%s',\n        // 通透光影：LUT 一级定调 + 四算子质感（%s）\n"
                     "        params: {\n            ...DEFAULT_FILTER_SETTINGS,\n%s\n        }\n    }"
                     % (pid, P['name'], PROFILES[P['lutId']]['desc'], MARK, lines))
    block = ',\n' + ',\n'.join(items) + '\n'
    a = "\n];\n\n// ===== 预设系统 ====="
    assert a in s, 'BUILTIN_PRESETS 结尾锚点未找到'
    s = s.replace(a, block + '\n];\n\n// ===== 预设系统 =====', 1)
    open(p, 'w', encoding='utf-8').write(s)
    print('presets.js 已追加 %d 个预设' % len(items))


def patch_advanced():
    p = os.path.join(JS, 'advanced.js')
    s = open(p, encoding='utf-8').read()
    if MARK in s:
        print('advanced.js 已接入，跳过'); return
    gen = open(os.path.join(HERE, 'output', 'transparency_presets.js'), encoding='utf-8').read()
    m = re.search(r'(    )?function __tgProfile\(p\) \{.*?\n\}\n', gen, re.S)
    builder = m.group(0)
    builder = builder.replace('function __tgProfile(p) {', 'function __tgProfile(p) {', 1)
    if not builder.startswith('    '):
        builder = '\n'.join(('    ' + ln) if ln.strip() else ln for ln in builder.split('\n'))
    a = "    const BUILTIN_LUTS = {\n"
    assert a in s
    entries = []
    for key, prof in PROFILES.items():
        cfg = json.dumps({k: v for k, v in prof.items() if k not in ('title', 'desc')},
                         ensure_ascii=False)
        entries.append("        %s: {          // %s\n            name: '%s', size: 33,\n"
                       "            fn: __tgProfile(%s)\n        }," % (key, MARK, prof['title'], cfg))
    s = s.replace(a, "    // ===== %s：一级定调 LUT =====\n%s\n%s%s"
                  % (MARK, builder, a, '\n'.join(entries) + '\n'), 1)
    a = "    const BUILTIN_LUT_CATEGORIES = [\n"
    assert a in s
    s = s.replace(a, a + "        {\n            id: 'transparency',\n            name: '%s',\n"
                         "            luts: ['tg_clear', 'tg_cream', 'tg_jp', 'tg_night']\n        },\n"
                  % MARK, 1)
    open(p, 'w', encoding='utf-8').write(s)
    print('advanced.js 已追加 %d 个内置 LUT + 1 个分类' % len(PROFILES))


if __name__ == '__main__':
    patch_runtime()
    patch_presets()
    patch_advanced()
