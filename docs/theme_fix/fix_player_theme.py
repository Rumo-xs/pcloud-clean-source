# -*- coding: utf-8 -*-
"""播放器主题适配修复：把各播放器模板里焊死的 :root 深色色板改为按主题作用域。

问题根因：
  7 个播放器模板在 layout.html 的 style.css 之后注入 `:root { --bg:#0a0e17; --text:#f9fafb; ... }`，
  :root 与 html.theme-light 同权重（0,1,0）但后加载 → 模板必胜，
  导致主题切换对播放器页面完全无效（底色、文字、弹窗全部停留在深色）。

修复策略：
  1) `:root { ... }` → `html.theme-dark { ... }`（保留原深色值）
  2) 紧随其后插入一份 `html.theme-light { ... }` 浅色对应色板（只反转明暗，保留各页强调色）
  3) 幂等：已迁移过的模板跳过

用法：
  python docs/theme_fix/fix_player_theme.py --check   # 只检查
  python docs/theme_fix/fix_player_theme.py           # 执行修复
"""
import io
import os
import re
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..'))
TPL = os.path.join(ROOT, 'frontend', 'web', 'templates')

TEMPLATES = [
    'player.html', 'player_pc.html', 'player_pc_xg.html',
    'player_mobile.html', 'player_mobile_xg.html',
    'player_swipe.html', 'player_swipe_xg.html',
]

# 深色值 → 浅色值的映射（按变量名语义）
LIGHT_MAP = {
    '--bg':          '#F5F7FA',
    '--bg2':         '#FFFFFF',
    '--bg3':         '#EDF1F6',
    '--bg-card':     '#FFFFFF',
    '--card':        '#FFFFFF',
    '--border':      '#E1E6EE',
    '--border-strong': '#C9D2DE',
    '--text':        '#0A0E27',
    '--text2':       '#5A6072',
    '--text3':       '#8595A4',
    '--glass':       'rgba(10,14,39,0.04)',
    '--glass-hover': 'rgba(10,14,39,0.08)',
    '--accent-glow': None,   # 单独按 accent 推导
    '--shadow':      None,
}

# 强调色不要动（各页面品牌色保留），但浅色模式下某些强调色需加深以保证对比度
ACCENT_LIGHT = {
    '#6366f1': '#4F46E5',   # indigo
    '#22d3ee': '#0891B2',   # cyan
    '#8b5cf6': '#7C3AED',   # violet
    '#14b8a6': '#0D9488',   # teal
    '#10b981': '#059669',   # emerald
    '#f97316': '#EA580C',   # orange
    '#f59e0b': '#D97706',   # amber
    '#ef4444': '#DC2626',   # red
    '#f85149': '#D1242F',   # github red
    '#3ec77b': '#2E9E5B',   # green
    '#007aff': '#0064E0',   # apple blue
}

ROOT_RE = re.compile(
    r'(?P<indent>[ \t]*):root[ \t]*\{[ \t]*\r?\n(?P<body>.*?)(?P<close>[ \t]*\})',
    re.S,
)


def parse_vars(body):
    """解析 CSS 变量声明，保留顺序与注释。"""
    out = []
    for line in body.split('\n'):
        s = line.strip()
        m = re.match(r'^(--[\w-]+)\s*:\s*(.+?);?\s*$', s)
        if m:
            out.append((m.group(1), m.group(2).rstrip(';')))
        else:
            out.append((None, s))
    return out


def build_light(body):
    """基于深色块生成浅色块（同顺序、同变量名）。"""
    indent = None
    lines = []
    for name, val in parse_vars(body):
        if name is None:
            continue
        if indent is None:
            indent = 4
        if name in LIGHT_MAP and LIGHT_MAP[name]:
            nv = LIGHT_MAP[name]
        elif name == '--accent-glow':
            # rgba(r,g,b,0.15) → 浅色下降低不透明度
            nv = re.sub(r',\s*[\d.]+\)$', ', 0.12)', val)
        elif name in ('--glass', '--glass-hover'):
            nv = LIGHT_MAP.get(name) or val
        elif val in ACCENT_LIGHT:
            nv = ACCENT_LIGHT[val]
        elif val.startswith('rgba(255,255,255'):
            # 半透明白 → 半透明黑
            nv = val.replace('rgba(255,255,255', 'rgba(10,14,39')
        elif re.match(r'^#[0-9a-fA-F]{6}$', val):
            # 未映射的纯色：仅在明显是"深色"时反转（亮度 < 0.35）
            r, g, b = (int(val[i:i + 2], 16) for i in (1, 3, 5))
            lum = (0.2126 * r + 0.7152 * g + 0.0722 * b) / 255
            nv = '#FFFFFF' if lum < 0.12 else val
        else:
            nv = val
        lines.append(f'{indent * " "}{name}: {nv};')
    return '\n'.join(lines)


def migrate(text, fname):
    m = ROOT_RE.search(text)
    if not m:
        return text, f'跳过（未找到 :root 块）'
    if 'html.theme-dark' in text[:m.start() + 200] and 'html.theme-light' in text[m.start():m.end() + 2000]:
        return text, '跳过（已迁移）'

    indent = m.group('indent')
    body = m.group('body')
    # 递归处理嵌套（:root 内不会嵌套，安全）
    dark_block = (f'{indent}html.theme-dark {{\n{body}\n{indent}}}')
    light_body = build_light(body)
    light_block = (f'\n\n{indent}/* 浅色对应色板 —— 由 docs/theme_fix/fix_player_theme.py 生成，'
                   f'保持与深色同样的变量集 */\n{indent}html.theme-light {{\n{light_body}\n{indent}}}')
    new = text[:m.start()] + dark_block + light_block + text[m.end():]
    return new, '已迁移'


def main():
    check = '--check' in sys.argv
    total = 0
    for fn in TEMPLATES:
        p = os.path.join(TPL, fn)
        if not os.path.exists(p):
            print(f'{fn:24s} 文件不存在'); continue
        src = io.open(p, encoding='utf-8').read()
        new, status = migrate(src, fn)
        if new != src and not check:
            io.open(p, 'w', encoding='utf-8', newline='').write(new)
            total += 1
        print(f'{fn:24s} {status}')
    print(f'\n{"[检查模式] " if check else ""}共处理 {total} 个文件')


if __name__ == '__main__':
    main()
