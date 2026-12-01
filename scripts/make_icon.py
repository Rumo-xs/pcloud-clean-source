# -*- coding: utf-8 -*-
"""生成 Smedia 应用图标（PNG / ICO / SVG）。

设计：圆角方形底 + 靛蓝→青的对角渐变，白色云朵，云心镂空一个播放三角
（"云端媒体"两层含义各取一个符号）。纯几何绘制，无位图素材依赖。

产物：
    ui/build/icon.png        512×512（窗口/任务栏图标）
    ui/build/icon.ico        16/24/32/48/64/128/256（exe 图标）
    frontend/web/icons/ic_smedia.svg   导航栏/登录页用的矢量标记
    edist/icon_preview.png   预览图（给用户看）

用法：.venv/Scripts/python.exe scripts/make_icon.py
"""
from __future__ import annotations

import os

from PIL import Image, ImageDraw

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
S = 512                      # 工作分辨率
RADIUS = 112                 # 圆角半径
C_TOP = (91, 140, 255)       # #5B8CFF
C_BOT = (34, 211, 238)       # #22D3EE


def _diag_gradient(size: int) -> Image.Image:
    """对角线渐变（左上靛蓝 → 右下青）。"""
    img = Image.new('RGB', (size, size))
    px = img.load()
    for y in range(size):
        for x in range(size):
            t = (x + y) / (2.0 * (size - 1))
            px[x, y] = (
                int(C_TOP[0] + (C_BOT[0] - C_TOP[0]) * t),
                int(C_TOP[1] + (C_BOT[1] - C_TOP[1]) * t),
                int(C_TOP[2] + (C_BOT[2] - C_TOP[2]) * t),
            )
    return img


def _cloud_mask(size: int) -> Image.Image:
    """云朵剪影（三个圆 + 圆角底座），返回 L 模式蒙版。"""
    m = Image.new('L', (size, size), 0)
    d = ImageDraw.Draw(m)
    k = size / 512.0
    # 底座
    d.rounded_rectangle([146 * k, 246 * k, 372 * k, 344 * k], radius=49 * k, fill=255)
    # 三个鼓包
    d.ellipse([160 * k, 196 * k, 268 * k, 304 * k], fill=255)   # 左
    d.ellipse([206 * k, 150 * k, 342 * k, 286 * k], fill=255)   # 中（最高）
    d.ellipse([302 * k, 214 * k, 388 * k, 300 * k], fill=255)   # 右
    return m


def _play_mask(size: int) -> Image.Image:
    """云心播放三角（用于镂空），略微圆角的三边形近似。"""
    m = Image.new('L', (size, size), 0)
    d = ImageDraw.Draw(m)
    k = size / 512.0
    d.polygon([(242 * k, 226 * k), (242 * k, 328 * k), (330 * k, 277 * k)], fill=255)
    return m


def _rounded_mask(size: int) -> Image.Image:
    m = Image.new('L', (size, size), 0)
    ImageDraw.Draw(m).rounded_rectangle([0, 0, size - 1, size - 1],
                                        radius=int(RADIUS * size / 512.0), fill=255)
    return m


def build_rgba(size: int) -> Image.Image:
    bg = _diag_gradient(size).convert('RGBA')
    cloud = _cloud_mask(size)
    play = _play_mask(size)
    hole = Image.new('L', (size, size), 0)
    hole.paste(cloud, (0, 0))
    # 从云里挖掉三角
    hole_tri = Image.composite(Image.new('L', (size, size), 0), hole, play)
    white = Image.new('RGBA', (size, size), (255, 255, 255, 255))
    bg.paste(white, (0, 0), hole_tri)
    # 圆角裁切
    out = Image.new('RGBA', (size, size), (0, 0, 0, 0))
    out.paste(bg, (0, 0), _rounded_mask(size))
    return out


SVG = '''<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 512 512" width="32" height="32" aria-label="Smedia">
  <defs>
    <linearGradient id="smg" x1="0" y1="0" x2="1" y2="1">
      <stop offset="0" stop-color="#5B8CFF"/>
      <stop offset="1" stop-color="#22D3EE"/>
    </linearGradient>
  </defs>
  <rect x="0" y="0" width="512" height="512" rx="112" fill="url(#smg)"/>
  <path fill="#fff" fill-rule="evenodd" d="M195 344h177a49 49 0 0 0 0-98 49 49 0 0 0-8 .7A68 68 0 0 0 214 196a54 54 0 0 0-19 148z
           M242 226v102l88-51-88-51z"/>
</svg>
'''


def main():
    os.makedirs(os.path.join(PROJECT_ROOT, 'ui', 'build'), exist_ok=True)
    icons = os.path.join(PROJECT_ROOT, 'frontend', 'web', 'icons')
    os.makedirs(icons, exist_ok=True)

    big = build_rgba(S)
    png = os.path.join(PROJECT_ROOT, 'ui', 'build', 'icon.png')
    big.save(png)

    ico = os.path.join(PROJECT_ROOT, 'ui', 'build', 'icon.ico')
    big.save(ico, format='ICO',
             sizes=[(s, s) for s in (16, 24, 32, 48, 64, 128, 256)])

    with open(os.path.join(icons, 'ic_smedia.svg'), 'w', encoding='utf-8', newline='\n') as f:
        f.write(SVG)

    prev = os.path.join(PROJECT_ROOT, 'edist', 'icon_preview.png')
    os.makedirs(os.path.dirname(prev), exist_ok=True)
    canvas = Image.new('RGB', (760, 300), (15, 16, 25))
    canvas.paste(big.resize((256, 256), Image.LANCZOS), (40, 22), big.resize((256, 256), Image.LANCZOS))
    for i, s in enumerate((64, 48, 32, 16)):
        small = big.resize((s, s), Image.LANCZOS)
        canvas.paste(small, (340 + i * 96, 40), small)
    canvas.save(prev)

    print('icon.png ->', png)
    print('icon.ico ->', ico)
    print('svg      ->', os.path.join(icons, 'ic_smedia.svg'))
    print('preview  ->', prev)


if __name__ == '__main__':
    main()
