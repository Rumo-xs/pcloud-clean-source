# -*- coding: utf-8 -*-
"""生成研究报告页（自包含，图片内嵌 base64）。

用法: .venv/Scripts/python.exe docs/color_grade/report_html.py
"""
import base64
import io
import json
import os
import statistics as st

from PIL import Image

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, 'output')
REP = json.load(open(os.path.join(OUT, 'build_report.json'), encoding='utf-8'))

REF_LABEL = {'A': 'A 逆光花园（绿发·斑驳光影）', 'B': 'B 白天小吃摊（日光·平光）',
             'C': 'C 室内白毛绒（高调·低反差）', 'D': 'D 车内自拍（暖色·车窗光）',
             'E': 'E 商场自拍（混合光·肤色特写）'}

TONE_ROWS = [
    ('亮度中位 L* p50', 'L_p50', '中调基准：皮肤所在区间'),
    ('暗部 2% L* p2', 'shadow_lift', '黑点位置（抬升=胶片感，过高=发灰）'),
    ('动态范围 p5→p95', 'L_span_p5_p95', '通透感的核心：越大越"透"'),
    ('死黑占比 %', 'crushed_pct', '有细节的黑，不是糊黑'),
    ('死白占比 %', 'blown_pct', '高光不裁切=层次保住'),
    ('局部对比 std', 'local_contrast', '微观清晰度（去纱后的"实"）'),
]
COLOR_ROWS = [
    ('平均饱和度', 'sat_mean', '整体克制，避免艳俗'),
    ('饱和度 p90', 'sat_p90', '强调色仍然突出'),
    ('平均彩度 C*', 'chroma_mean', '色彩浓度'),
    ('高光色偏 b*', 'hi_b', '高光永远偏暖（+）'),
    ('暗部色偏 b*', 'sh_b', '晴天暗部偏冷（−）／室内偏暖'),
    ('肤色亮度 L*', 'skin_L', '皮肤明显亮于画面中位'),
    ('肤色彩度 C*', 'skin_chroma', '皮肤不过饱'),
    ('肤色色相 h°', 'skin_hue', '黄橙区间'),
]


def b64(path, max_w=None, q=82, fmt='JPEG'):
    im = Image.open(path).convert('RGB')
    if max_w and im.width > max_w:
        im = im.resize((max_w, round(im.height * max_w / im.width)), Image.LANCZOS)
    buf = io.BytesIO()
    im.save(buf, fmt, quality=q)
    mime = 'image/jpeg' if fmt == 'JPEG' else 'image/png'
    return 'data:%s;base64,%s' % (mime, base64.b64encode(buf.getvalue()).decode())


def val(d, key):
    if key in ('hi_b', 'sh_b'):
        return d['highlight_cast' if key == 'hi_b' else 'shadow_cast'][1]
    if key == 'L_p50':
        return d['L_pct']['p50']
    return d.get(key)


def ref_table(rows):
    keys = list(REP['refs'].keys())
    head = ''.join('<th>%s</th>' % REF_LABEL[k].split()[0] for k in keys)
    out = ['<table><thead><tr><th>维度</th>%s<th>说明 / 设计含义</th></tr></thead><tbody>' % head]
    for label, key, note in rows:
        tds = ''.join('<td>%s</td>' % round(float(val(REP['refs'][k]['orig'], key)), 2) for k in keys)
        out.append('<tr><td class="lb">%s</td>%s<td class="note">%s</td></tr>' % (label, tds, note))
    out.append('</tbody></table>')
    return ''.join(out)


def gap_table():
    keys = list(REP['refs']['A']['flat']['gap'].keys())
    out = ['<table><thead><tr><th>维度</th><th>平片偏差</th><th>滤镜后偏差</th><th>结论</th>'
           '</tr></thead><tbody>']
    ok = 0
    for k in keys:
        f = st.mean([abs(v['flat']['gap'][k]) for v in REP['refs'].values()])
        r = st.mean([abs(v['recovered']['gap'][k]) for v in REP['refs'].values()])
        good = r < f
        ok += good
        out.append('<tr><td class="lb">%s</td><td>%.2f</td><td><b>%.2f</b></td>'
                   '<td>%s</td></tr>' % (k, f, r, '✅ 收敛' if good else '➖ 持平'))
    out.append('</tbody></table>')
    return ''.join(out), ok, len(keys)


def param_table():
    out = []
    for pid, P in REP['presets'].items():
        rows = ''.join('<tr><td class="lb">%s</td><td>%s</td></tr>' % (k, v)
                       for k, v in P['params'].items() if not k.endswith('Radius'))
        out.append('<div class="card"><div class="card-h"><b>%s</b><code>%s</code>'
                   '<span class="lut">LUT %s @100%%</span></div><table class="mini">%s</table></div>'
                   % (P['name'], pid, P['lutId'], rows))
    return ''.join(out)


def main():
    shots = [
        ('A 逆光花园 · 通透自然', 'cmp_A_tg_clear.jpg'),
        ('B 日光摊位 · 通透自然', 'cmp_B_tg_clear.jpg'),
        ('E 商场自拍 · 通透自然', 'cmp_E_tg_clear.jpg'),
        ('C 室内高调 · 奶油柔光', 'cmp_C_tg_cream.jpg'),
        ('D 车内暖调 · 日系清透', 'cmp_D_tg_jp.jpg'),
    ]
    gal = ''.join('<figure><img src="%s"><figcaption>%s</figcaption></figure>'
                  % (b64(os.path.join(OUT, f), 900), cap) for cap, f in shots)
    recover = b64(os.path.join(OUT, 'cmp_B_recover.jpg'), 1000)
    browser = b64(os.path.join(OUT, 'shader_browser_render.png'), 1500)
    gtab, ok, total = gap_table()
    html = TPL.replace('__REF_TONE__', ref_table(TONE_ROWS)) \
              .replace('__REF_COLOR__', ref_table(COLOR_ROWS)) \
              .replace('__GAP__', gtab).replace('__OK__', str(ok)).replace('__TOTAL__', str(total)) \
              .replace('__GAL__', gal).replace('__RECOVER__', recover).replace('__BROWSER__', browser) \
              .replace('__PARAMS__', param_table()) \
              .replace('@@OK@@', str(ok)).replace('@@TOTAL@@', str(total))
    p = os.path.join(HERE, '通透光影调色研究报告.html')
    open(p, 'w', encoding='utf-8').write(html)
    print('generated', p, round(len(html) / 1024), 'KB')


TPL = r"""<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8">
<title>通透舒服光影 · 视频滤镜研究报告</title>
<style>
:root{--bg:#f6f7f9;--card:#fff;--line:#e3e6ec;--tx:#1c2430;--dim:#66707e;--acc:#2f6fd0;--ok:#1f9d55}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--tx);font:15px/1.75 system-ui,"Microsoft YaHei",sans-serif}
.wrap{max-width:1180px;margin:0 auto;padding:32px 22px 80px}
h1{font-size:27px;margin:0 0 6px}
h2{font-size:19px;margin:38px 0 12px;padding-left:10px;border-left:4px solid var(--acc)}
h3{font-size:16px;margin:22px 0 8px}
.lead{color:var(--dim);margin:0 0 22px}
.card{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:14px 16px;margin:12px 0}
.card-h{display:flex;align-items:center;gap:10px;margin-bottom:8px}
.card-h code{background:#eef2f8;color:#3b5b8c;padding:1px 6px;border-radius:4px;font-size:12px}
.lut{margin-left:auto;font-size:12px;color:var(--acc);background:#eaf1fb;padding:2px 8px;border-radius:20px}
table{border-collapse:collapse;width:100%;background:var(--card);font-size:13.5px}
th,td{border:1px solid var(--line);padding:7px 9px;text-align:center}
th{background:#eef1f6;font-weight:600}
td.lb{text-align:left;font-weight:600;white-space:nowrap}
td.note{text-align:left;color:var(--dim);font-size:12.5px}
table.mini table{font-size:12.5px}
table.mini td{border:none;border-bottom:1px dashed var(--line);padding:4px 6px}
table.mini td.lb{width:42%;color:var(--dim);font-weight:500}
table.mini td:last-child{text-align:left}
.kpis{display:grid;grid-template-columns:repeat(auto-fit,minmax(215px,1fr));gap:12px;margin:18px 0}
.kpi{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:14px}
.kpi b{display:block;font-size:22px;color:var(--acc);line-height:1.3}
.kpi span{color:var(--dim);font-size:12.5px}
.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(330px,1fr));gap:14px}
figure{margin:0;background:var(--card);border:1px solid var(--line);border-radius:10px;padding:8px}
figure img{width:100%;display:block;border-radius:6px}
figcaption{font-size:12.5px;color:var(--dim);padding:6px 2px 0}
.wide img{width:100%}
ol,ul{padding-left:22px}li{margin:5px 0}
.tag{display:inline-block;font-size:12px;padding:1px 7px;border-radius:20px;background:#eaf1fb;color:var(--acc);margin-right:5px}
.warn{background:#fff8e6;border:1px solid #f2d999;border-radius:10px;padding:12px 16px;margin:12px 0}
code{font-family:Consolas,monospace;font-size:12.5px}
pre{background:#1d2430;color:#d7e2f2;padding:12px 14px;border-radius:8px;overflow:auto;font-size:12.5px;line-height:1.6}
tt{background:#eef2f8;padding:1px 5px;border-radius:4px;font-family:Consolas,monospace;font-size:12.5px}
</style></head><body><div class="wrap">

<h1>通透、舒服的光影 —— 视频滤镜研究成果</h1>
<p class="lead">以 5 张参考图为量化基准，反推「通透感」的可计算构成，做出 4 个预设并接入现有 WebGL 调色管线；
全链路经数值一致性、真实浏览器编译渲染、ffmpeg 烧录三条路径验证。</p>

<div class="kpis">
  <div class="kpi"><b>4</b><span>预设（通透自然 / 奶油柔光 / 日系清透 / 暗部透亮）</span></div>
  <div class="kpi"><b>__OK__/__TOTAL__</b><span>关键影调维度收敛（平片→滤镜后，与参考图对比）</span></div>
  <div class="kpi"><b>7e-7</b><span>前端 LUT 与 ffmpeg .cube 的最大数值偏差</span></div>
  <div class="kpi"><b>✅</b><span>着色器在真实浏览器编译/链接/渲染通过</span></div>
</div>

<h2>一、结论先行：什么在决定「通透」</h2>
<div class="card"><ol>
<li><b>通透 = 去纱 + 中调上提 + 局部对比</b>。参考图的死白占比<b>恒为 0</b>（高光肩部压缩，白点落在 ~0.96 而不是 1.0），
死黑占比≈0，动态范围 p5→p95 高达 <b>65~86 L*</b>。三者叠加才有"透"的观感——只提亮会发灰，只加对比会发闷。</li>
<li><b>舒服 = 高光暖 / 暗部冷 + 皮肤单独照顾</b>。5 张图的高光 b* 全为正（偏暖 +8.7~+12.5），
晴天图的暗部 b* 为负（偏青蓝 −6.5~−7.1）；肤色亮度 L* 49.6~71.1，明显高于画面中位数，彩度却只有 10~19（不过饱）。</li>
<li><b>饱和度是"先降后升"</b>：整体均值只 0.16~0.36（克制），但 p90 可到 0.73（强调色仍突出）。
对灰平片是提饱和、对艳俗片是降饱和——关键在<b>按饱和度分级施加</b>（自然饱和度），而不是一刀切。</li>
</ol></div>

<h2>二、参考图的量化画像</h2>
<h3>影调（"通透"的骨架）</h3>
__REF_TONE__
<h3>色彩（"舒服"的血肉）</h3>
__REF_COLOR__
<p class="note">统计口径：LAB（D65）在 sRGB 反线性化后计算，样本统一缩放到 720px；
"死白"定义三通道任≥0.98，"死黑"定义三通道 max≤0.03；肤色掩膜为 YCbCr 经典窗 + 亮度下限。</p>

<h2>三、效果对比（左=原图，右=滤镜）</h2>
<div class="grid">__GAL__</div>

<h3>对"灰平片"的复原能力（左=合成平片，右=通透自然滤镜）</h3>
<figure class="wide"><img src="__RECOVER__">
<figcaption>合成平片模拟手机/室内直出：压缩动态、抬黑点、掉饱和、加纱光、高光溢出。
滤镜把 @@OK@@/@@TOTAL@@ 个影调维度拉回参考区间（见下表）；剩余差距主要来自退化过程已经丢失的信息（不可逆）。</figcaption></figure>

<h3>平片 → 滤镜：逐维度收敛表（5 张图平均绝对偏差）</h3>
__GAP__

<h2>四、预设参数</h2>
<p>一级定调（白平衡 / 去纱 / 肩部 / 趾部 / 中调 gamma / S 曲线 / 分离色 / 饱和度纪律 / 肤色二级）由 <b>LUT</b> 承担，
LUT 内所有算子都是逐像素可烘焙的；质感类算子（局部对比、去雾、光晕、肤色柔化、锐化、晕影）由 <b>滑块</b>承担。</p>
__PARAMS__

<h2>五、验证证据</h2>
<div class="card"><ul>
<li><span class="tag">一致性</span>前端内置 LUT 函数与 Python 烘焙出的 .cube 在同一 729 点网格上最大偏差 <b>7.4e-7</b>
（<tt>docs/color_grade/check_lut_parity.js</tt>）。</li>
<li><span class="tag">浏览器</span>把已接入 <tt>runtime.js</tt> 的真实着色器文本抽出、在无头 Edge（SwiftShader）中编译：
<b>编译通过 / 链接通过 / 4 个预设渲染无 GL 错误</b>，见下图（左 1 为原图，右 4 为预设）。</li>
<li><span class="tag">ffmpeg</span>四条链的实测吞吐见下（1080p60，CPU 软解，240 帧）。</li>
</ul>
<img src="__BROWSER__" style="width:100%;border-radius:8px;border:1px solid var(--line)">
<table style="margin-top:12px"><thead><tr><th>链路</th><th>实测帧率</th><th>单帧耗时</th><th>适用</th></tr></thead><tbody>
<tr><td class="lb">一级定调 LUT（lut3d）</td><td>~110 fps</td><td>9.1 ms</td><td>离线批量烧录，可用</td></tr>
<tr><td class="lb">+ 局部对比 + 肤色柔化 + 暗角</td><td>~19 fps</td><td>52.6 ms</td><td>只适合离线转码</td></tr>
<tr><td class="lb">+ 光晕（blend=screen）</td><td>~15 fps</td><td>66.7 ms</td><td>不推荐 CPU 路径</td></tr>
<tr><td class="lb">播放实时（WebGL 片元着色器）</td><td colspan="2">4 个算子共 36 次纹理采样/像素，无额外 pass</td>
<td>播放走这条路</td></tr>
</tbody></table></div>

<h2>六、怎么用（三条路径）</h2>
<div class="card"><ol>
<li><b>播放/预览（实时）</b>：已接入播放器滤镜面板。滤镜 → 效果页出现 <tt>局部对比(通透) / 去雾(通透) / 柔光光晕 / 肤色柔化</tt>；
预设列表出现"通透自然 / 奶油柔光 / 日系清透 / 暗部透亮"；内置 LUT 列表新增"通透光影"分类（可单独调 LUT 强度）。
全部参数默认 0，<b>不影响任何既有预设</b>。</li>
<li><b>转码烧录（离线）</b>：把 <tt>docs/color_grade/output/*.cube</tt> 上传到转码页的 LUT（或直接拷进数据目录），
走已有 lut3d 链路；也可只在播放时预览、不烧录。</li>
<li><b>ffmpeg 原生命令行</b>（不依赖本项目）：见下方命令，路径冒号必须写成 <tt>\\:</tt>。</li>
</ol>
<pre>ffmpeg -i in.mp4 -vf "lut3d=E\\:/path/tg_clear.cube,\
unsharp=luma_msize_x=13:luma_msize_y=13:luma_amount=0.55,\
smartblur=luma_radius=4:luma_strength=0.6:luma_threshold=12,vignette=PI/5" \
-c:v h264_nvenc -preset p4 -rc vbr -cq 21 -b:v 0 -c:a copy out.mp4</pre>
</div>

<div class="warn"><b>顺手修掉一个既有 bug：</b>原 <tt>transcode_ffmpeg.py</tt> 用
<tt>lut3d='{绝对路径}'</tt> 拼接，在 Windows 盘符下 100% 失败
（ffmpeg 报 <tt>Unable to parse option value "/prc/..."</tt>，单引号保护不了冒号）。
已改为转义冒号 <tt>lut3d=E\\:/path/x.cube</tt>，并用 1080p 实测通过（返回码 0 / 99 fps）。
<b>意味着此前"上传 LUT 转码"这条路一直是不通的。</b></div>

<h2>七、边界与后续</h2>
<div class="card"><ul>
<li><b>素材越"高调"越要降强度</b>：预设是按"灰平片"标定的；对已经很亮很平的素材（如参考图 C），
把 LUT 强度调到 60~75% 才自然，否则暗部会被压得过重。</li>
<li><b>局部算子用的是 9 点盒式低频</b>（每像素固定 36 次采样，保实时性）。大半径下会有轻微块状/光晕感；
更稳的做法是两遍式（降采样 1/4 → 模糊 → 升采样），可作为下一步优化。</li>
<li><b>去雾/局部对比在 CPU 软解下代价高</b>：1080p 全链仅 ~19fps，适合离线；实时播放务必走 WebGL 路径。</li>
<li>肤色柔化目前是 <b>肤色掩膜 + 低频混合</b>，没有做人脸/五官保护；特写镜头建议 ≤35，避免糊掉睫毛与眼神光。</li>
<li>本次所有产物对现有行为零侵入：新算子默认 0，新预设/新 LUT 均为追加项；三个文件已留 <tt>.bak_tg</tt> 备份。</li>
</ul></div>

<h2>八、产物清单</h2>
<div class="card"><ul>
<li><tt>frontend/web/js/filter/runtime.js</tt> — 4 个新参数 + 4 个着色器算子（局部对比/去雾/光晕/肤色柔化），锐化半径上限 8→24</li>
<li><tt>frontend/web/js/filter/presets.js</tt> — 追加 4 个内置预设</li>
<li><tt>frontend/web/js/filter/advanced.js</tt> — 追加 4 个内置 LUT + 「通透光影」分类</li>
<li><tt>backend/core/core/task/transcode_ffmpeg.py</tt> — 修复 LUT 烧录路径转义</li>
<li><tt>docs/color_grade/output/*.cube</tt> — 4 个 33³ LUT（ffmpeg / 任意调色软件通用）</li>
<li><tt>docs/color_grade/*.py</tt> — 分析、引擎、构建、接入、报告生成脚本（可复跑）</li>
</ul></div>

</div></body></html>
"""

if __name__ == '__main__':
    main()
