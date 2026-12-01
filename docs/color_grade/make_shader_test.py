# -*- coding: utf-8 -*-
"""生成独立 WebGL 测试页：用**已接入的 runtime.js 里的真实着色器文本**渲染 4 个预设。

产物: docs/color_grade/output/shader_test.html（内嵌 base64 图片，无跨域污染）
用法: .venv/Scripts/python.exe docs/color_grade/make_shader_test.py
"""
import base64
import io
import json
import os
import re
import sys

from PIL import Image

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, HERE)
from presets_def import PROFILES, PRESETS   # noqa: E402

OUT = os.path.join(HERE, 'output')
RUNTIME = os.path.join(ROOT, 'frontend', 'web', 'js', 'filter', 'runtime.js')


def extract(name, src):
    m = re.search(r'const %s = `(.*?)`;' % name, src, re.S)
    assert m, '未找到 %s' % name
    return m.group(1)


def main():
    src = open(RUNTIME, encoding='utf-8').read()
    vs = extract('FILTER_VERTEX_SHADER', src)
    fs = extract('FILTER_FRAGMENT_SHADER', src)
    img = Image.open(os.path.join(OUT, 'src_E.png')).convert('RGB')
    img = img.resize((520, round(img.height * 520 / img.width)), Image.LANCZOS)
    buf = io.BytesIO()
    img.save(buf, 'JPEG', quality=88)
    b64 = base64.b64encode(buf.getvalue()).decode()

    harness = open(os.path.join(HERE, 'shader_test_template.html'), encoding='utf-8').read()
    cfg = {pid: {'params': P['params'], 'lut': P['lutId'], 'name': P['name']} for pid, P in PRESETS.items()}
    profs = {k: {kk: vv for kk, vv in v.items() if kk not in ('title', 'desc')} for k, v in PROFILES.items()}
    gen = open(os.path.join(OUT, 'transparency_presets.js'), encoding='utf-8').read()
    i = gen.index('function __tgProfile(p) {')
    j = gen.index('var TRANSPARENCY_LUTS')
    prof_fn = gen[i:j].rstrip() + '\nwindow.__tgProfile = __tgProfile;\n'
    html = (harness.replace('__VERT__', vs).replace('__FRAG__', fs)
                   .replace('__PROFILE_FN__', prof_fn)
                   .replace('__IMG__', b64)
                   .replace('__PRESETS__', json.dumps(cfg, ensure_ascii=False))
                   .replace('__PROFILES__', json.dumps(profs, ensure_ascii=False)))
    p = os.path.join(OUT, 'shader_test.html')
    open(p, 'w', encoding='utf-8').write(html)
    print('generated', p, len(html), 'bytes')


if __name__ == '__main__':
    main()
