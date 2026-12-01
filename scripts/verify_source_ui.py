# -*- coding: utf-8 -*-
"""外部影视源面板（video_source.js）静态一致性校验器。

用途：不开浏览器就抓出"改了 JS 忘了改 CSS / 模板锚点被删 / DOM id 拼错"这类问题。
本项目没有自动化测试，这类**结构性**错误在浏览器里表现为"点了没反应"，
排查成本远高于跑一次本脚本。

原理（三项差集，全空才算通过）：
  1. JS 里 `$('id')` / `getElementById('id')` 引用的每个 id，
     必须同时出现在 **本文件创建的 DOM**（PANEL_HTML 内联 / 模板提供 / 运行时动态创建）里；
  2. JS 里 `closest('#id')` 引用的 id 同上；
  3. JS 里用到的每个 class 必须在 CSS 里有定义（宿主页面自带的两三个除外）。

用法：
  python tools/verify_source_ui.py                 # 默认校验影视源面板
  python tools/verify_source_ui.py path/to/x.js    # 换一个面板脚本
退出码：0 = 通过；1 = 存在差集（把差的项都列出来）。

⚠ 它**只覆盖结构性引用**，覆盖不了时机（解析期 vs DOMContentLoaded）与
  同名覆盖 —— 那两类问题仍必须实测。与 tools/verify_inline_handlers.py 互补。
"""
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# 宿主页面/运行时提供的 id：不是被校验脚本自己创建的，属正常
HOST_PROVIDED_IDS = {'source-view', 'm-source-view', 'vs-toast'}
# 宿主页面自带、不必在面板 CSS 里定义的 class
HOST_PROVIDED_CLASSES = {'video-library', 'm-app'}
# 选中态 class 由各自组件控制，不要求面板 CSS 定义
IGNORED_CLASSES = {'active'}

# 模板锚点：面板脚本依赖这些钩子存在，缺一个入口就整组不显示
TEMPLATE_HOOKS = {
    'video_pc.html': ['.video-library', 'data-source-entry', 'data-mode=', 'id="source-view"'],
    'video_mobile.html': ['.m-app', 'data-source-entry', 'data-mode=', 'id="m-source-view"'],
}


def _read(path):
    with open(path, encoding='utf-8') as f:
        return f.read()


def check_pair(js_path, css_path, templates=None):
    js, css = _read(js_path), _read(css_path)
    created = set(re.findall(r"id=\\?['\"]([a-zA-Z0-9_-]+)\\?['\"]", js))
    created |= set(re.findall(r"\.id\s*=\s*['\"]([a-zA-Z0-9_-]+)['\"]", js))
    refs = set(re.findall(r"\$\('([a-zA-Z0-9_-]+)'\)", js))
    refs |= set(re.findall(r"getElementById\('([a-zA-Z0-9_-]+)'\)", js))
    sels = set(re.findall(r"closest\('#([a-zA-Z0-9_-]+)'\)", js))

    missing_ids = sorted((refs | sels) - created - HOST_PROVIDED_IDS)

    classes = set()
    for group in re.findall(r"class=\"([a-zA-Z0-9_ -]+)\"", js):
        classes |= set(group.split())
    for pat in (r"closest\('\.([a-zA-Z0-9_-]+)'\)",
                r"querySelectorAll\('\.([a-zA-Z0-9_-]+)'\)",
                r"querySelector\('\.([a-zA-Z0-9_-]+)'\)"):
        classes |= set(re.findall(pat, js))
    classes -= IGNORED_CLASSES | HOST_PROVIDED_CLASSES
    missing_css = sorted(c for c in classes if ('.' + c) not in css)

    missing_hooks = {}
    for tpl, hooks in (templates or TEMPLATE_HOOKS).items():
        body = _read(os.path.join(ROOT, 'frontend', 'web', 'templates', tpl))
        gone = [h for h in hooks if h not in body]
        if gone:
            missing_hooks[tpl] = gone

    print('文件：%s' % os.path.relpath(js_path, ROOT))
    print('  · 脚本创建的 id  %d 个' % len(created))
    print('  · 脚本引用的 id  %d 个' % len(refs | sels))
    print('  · 使用到的 class %d 个' % len(classes))
    print('  · 引用但未创建   %s' % (missing_ids or '无 ✅'))
    print('  · CSS 未定义的 class %s' % (missing_css or '无 ✅'))
    for tpl, gone in missing_hooks.items():
        print('  · 模板 %s 缺少锚点 %s' % (tpl, gone))
    if not missing_hooks:
        print('  · 模板锚点 %s ✅' % list(TEMPLATE_HOOKS))
    return not (missing_ids or missing_css or missing_hooks)


def main(argv):
    base = os.path.join(ROOT, 'frontend', 'web')
    js = argv[0] if argv else os.path.join(base, 'js', 'video_source.js')
    css = os.path.join(base, 'css', os.path.splitext(os.path.basename(js))[0] + '.css')
    if not os.path.isfile(js) or not os.path.isfile(css):
        print('找不到文件：%s / %s' % (js, css))
        return 2
    ok = check_pair(js, css)
    print('\n%s' % ('✅ 通过（结构性引用一致；时机与同名覆盖仍需实测）' if ok
                    else '❌ 存在差集，见上'))
    return 0 if ok else 1


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
