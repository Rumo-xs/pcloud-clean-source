"""LUT（.cube）解析器。

职责：
- 解析 Adobe/IRIDAS .cube 3D LUT 文本格式，提取 LUT_3D_SIZE 与 RGB 数据。
- 前端无法直接运行 ffmpeg，浏览器里用 WebGL 采样同一张 LUT。
  v2（2026-09-29 P1）：/filter/luts/<id>/data 改为返回 lut_to_tiled_rgba 的
  二进制 tiled RGBA uint8（33³ 约 6.3MB JSON 文本 → 153KB 二进制），
  前端免 JSON 解析直接 texImage2D；lut_to_tiled_rgba 的布局与前端
  buildLutAtlas 逐像素一致。
- 后端烧录则复用 ffmpeg 原生 `lut3d` 滤镜直接吃 .cube 文件，无需转换。

.cube 数据行顺序（spec 规定）：r 变化最快，其次 g，最后 b。
即 index = r + g*N + b*N*N，与 ffmpeg lut3d / 多数实现一致。
"""
import re

_CUBE_SIZE_RE = re.compile(r'^\s*LUT_3D_SIZE\s+(\d+)\s*$', re.IGNORECASE)
_TITLE_RE = re.compile(r'^\s*TITLE\s+"?(.*?)"?\s*$', re.IGNORECASE)
_FLOAT_RE = re.compile(r'[-+]?\d*\.?\d+(?:[eE][-+]?\d+)?')


def parse_cube(content):
    """解析 .cube 文本。

    返回 dict：
        {
            'size': int,                 # N
            'title': str,
            'data': [r,g,b, r,g,b, ...], # 长度 N*N*N*3，顺序 r最快（见模块 docstring）
        }
    或失败时抛出 ValueError。
    """
    if isinstance(content, (bytes, bytearray)):
        content = content.decode('utf-8', errors='replace')

    size = None
    title = ''
    data = []

    for raw_line in content.splitlines():
        line = raw_line.strip()
        if not line or line.startswith('#'):
            continue

        m = _TITLE_RE.match(line)
        if m:
            title = m.group(1).strip()
            continue

        m = _CUBE_SIZE_RE.match(line)
        if m:
            size = int(m.group(1))
            continue

        # 跳过其它元数据行（DOMAIN_MIN / DOMAIN_MAX / LUT_1D_SIZE 等）
        if line.upper().startswith(('DOMAIN_MIN', 'DOMAIN_MAX', 'LUT_1D_SIZE', 'DOMAIN_EXT')):
            continue

        # 数据行：3 个浮点数（可能用逗号或空格分隔）
        nums = _FLOAT_RE.findall(line)
        if len(nums) >= 3:
            try:
                data.append(float(nums[0]))
                data.append(float(nums[1]))
                data.append(float(nums[2]))
            except ValueError:
                continue

    if size is None:
        raise ValueError('缺少 LUT_3D_SIZE 定义')

    expected = size * size * size * 3
    if len(data) < expected:
        raise ValueError(
            f'数据行不足：期望 {expected} 个数值，实际 {len(data)} 个'
        )

    # 截断到精确长度（容忍末尾多余空行/注释）
    data = data[:expected]

    return {
        'size': size,
        'title': title,
        'data': data,
    }


def lut_to_tiled_rgba(parsed, max_value=1.0):
    """把解析结果（扁平 RGB 浮点，顺序 r最快）转换为 tiled 2D 图集的 RGBA uint8 字节串。

    v1 名为 lut_to_tiled_uint8（RGB 3 通道 list，零消费方的预备件）；
    v2（2026-09-29 P1）改为 RGBA 4 通道 bytes，与前端 buildLutAtlas /
    runtime.setLutData 的纹理格式（gl.RGBA + UNSIGNED_BYTE）完全对齐，
    后端一次算好，前端免解析直接 texImage2D。

    tiled 布局：把 N×N×N 的 LUT 展开成图集，每行 tilesPerRow 个 N×N 切片，
    切片内像素 x=g、y=r（即像素 (tile_x+g, tile_y+r) 对应输入 (r,g)），
    切片索引 = b。与前端 buildLutAtlas 逐像素一致。
        tilesPerRow = ceil(sqrt(N))
        atlasW = tilesPerRow * N
        atlasH = ceil(N/tilesPerRow) * N
    返回 (bytes_rgba, atlasW, atlasH, N)；alpha 恒 255。
    量化：int(round(v / max_value * 255))——与前端 Math.round 在 x.5 处可能差 1，
    属预期（对拍容差 ±1）。
    """
    import math
    size = parsed['size']
    data = parsed['data']
    tiles_per_row = int(math.ceil(math.sqrt(size)))
    rows = int(math.ceil(size / tiles_per_row))
    atlas_w = tiles_per_row * size
    atlas_h = rows * size

    atlas = bytearray(atlas_w * atlas_h * 4)   # RGB 从 0 起，alpha 单独铺 255
    for i in range(3, len(atlas), 4):
        atlas[i] = 255

    for b in range(size):
        tile_x = (b % tiles_per_row) * size
        tile_y = (b // tiles_per_row) * size
        src_plane = b * size * size * 3
        for g in range(size):
            for r in range(size):
                # .cube 顺序：index = r + g*N + b*N*N
                src_idx = src_plane + (g * size + r) * 3
                rr = data[src_idx]
                gg = data[src_idx + 1]
                bb = data[src_idx + 2]
                # 目标像素：atlas 坐标 (tile_x + g, tile_y + r)
                dst_idx = ((tile_y + r) * atlas_w + (tile_x + g)) * 4
                atlas[dst_idx] = max(0, min(255, int(round(rr / max_value * 255))))
                atlas[dst_idx + 1] = max(0, min(255, int(round(gg / max_value * 255))))
                atlas[dst_idx + 2] = max(0, min(255, int(round(bb / max_value * 255))))

    return bytes(atlas), atlas_w, atlas_h, size


def premix_cube(cube_text, strength):
    """生成预混合 .cube 文本：每个网格点 y' = x + strength * (y - x)。

    2026-09-29 P3：转码烧录此前忽略 lut_strength（恒 100% 直烧），与预览端
    mix(color, lut(color), strength)（runtime.js 滤镜着色器）不一致。
    LUT 是查表映射，out = mix(x, lut(x), s) 无法靠缩放原 LUT 表达；
    但它可以表达为「一张新 LUT」：lut'(x) = x + s·(lut(x) − x)（x 为网格
    输入坐标，DOMAIN [0,1] 含端点）。烧录端用 lut'(x) 直烧即与预览在网格点
    上严格等价，网格间差异仅由插值算法引入（ffmpeg tetrahedral vs 预览
    trilinear，与本就存在的插值差异同级）。
    这样滤镜链保持单个 lut3d，无 blend 双路开销。

    参数 strength ∈ [0,1]；1 返回与逐点等价的文本，0 返回恒等 LUT。
    精度：输出 %.6f，对最终 8bit 量化（1/255≈3.9e-3）无影响。
    """
    parsed = parse_cube(cube_text)
    n = parsed['size']
    data = parsed['data']
    if n < 2:
        raise ValueError('LUT_3D_SIZE 至少为 2')

    step = 1.0 / (n - 1.0)
    coords = [i * step for i in range(n)]
    lines = ['TITLE "premix s=%.4f"' % strength, 'LUT_3D_SIZE %d' % n, '']
    idx = 0
    for b in range(n):
        xb = coords[b]
        for g in range(n):
            xg = coords[g]
            for r in range(n):
                xr = coords[r]
                y1 = data[idx]
                y2 = data[idx + 1]
                y3 = data[idx + 2]
                idx += 3
                lines.append('%.6f %.6f %.6f' % (
                    xr + strength * (y1 - xr),
                    xg + strength * (y2 - xg),
                    xb + strength * (y3 - xb)))
    return '\n'.join(lines) + '\n'
