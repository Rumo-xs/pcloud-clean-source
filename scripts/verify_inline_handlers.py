# -*- coding: utf-8 -*-
"""内联句柄 × 全局可见集 差集验证器。

用途：前端模块化（ESM）改造前后，证明模板里的 on*="fn(" 句柄不会失效。

原理：
  模板内联句柄需要 fn 在【全局作用域】可见，且【以裸名可解析】。
  两种可见来源：
    classic 脚本：顶层 function/var/let/const（let/const 在经典脚本里也会挂到全局词法环境）
    ESM       ：仅 window.X = 赋值（模块顶层 let/const/var/function 都不上全局）
  因此：
    baseline 模式 可用集 = 顶层声明 ∪ window 赋值
    esm 模式      可用集 = window 赋值
  差集为空 = 安全。

用法：
  python verify_inline_handlers.py                 # 全量基线
  python verify_inline_handlers.py --mode esm      # 改造后（只看 window 赋值）
"""
import os, re, sys, json, collections

ROOT = r"<APP_ROOT>"
TPL = os.path.join(ROOT, "frontend/web/templates")
JSD = os.path.join(ROOT, "frontend/web/js")

# 在用播放器页 → (模块目录, 该页加载的该目录子模块, 加载器文件)
PAGES = {
 "player_mobile.html":    ("player_mobile", ["base","api","controls","playlist","subtitles","init"],
                           "player_mobile_inline.js"),
 "player_pc.html":        ("player_pc",     ["base","api","controls","playlist","subtitles","init","superres"],
                           "player_pc_inline.js"),
 "player_mobile_xg.html": ("player_mobile", ["base","api","controls","playlist","subtitles","xg","init"],
                           "player_mobile_xg_inline.js"),
 "player_pc_xg.html":     ("player_pc",     ["xg","superres"],
                           "player_pc_xg_inline.js"),
 "player_swipe.html":     ("player_swipe",  ["base","gestures","transition","api"],
                           "player_swipe_inline.js"),
 "player_swipe_xg.html":  ("player_swipe",  ["base","gestures","transition","api","bookmarks"],
                           "player_swipe_xg_inline.js"),
}
# 页面还会加载这些同源全局脚本（它们也提供全局函数给内联句柄）
OTHER_JS = ["csrf_guard.js","utils.js","audio_fx.js","vivo_caps.js","xgplayer_helper.js",
            "floating_player.js","smart_filter.js","image_viewer.js","loading.js","keymap.js",
            "shortcuts.js","i18n.js","theme/index.js","filter.js","filter_presets_data.js",
            "aurora_interactive.js","main.js"]
# 这些目录下的子模块也参与（filter/*）
EXTRA_DIRS = ["filter"]

DECL = re.compile(r"^(?:function|var|let|const|class)\s+([A-Za-z_$][\w$]*)", re.M)
WASSIGN = re.compile(r"\bwindow\.([A-Za-z_$][\w$]*)\s*=")
# 另两种等价导出形态：Object.defineProperty(window, 'X', ...) 与 expose('X', ...)/bind('X', ...)
WDEFPROP = re.compile(r"""Object\.defineProperty\(\s*window\s*,\s*["']([A-Za-z_$][\w$]*)["']""")
WEXPOSE = re.compile(r"""^\s*(?:expose|bind)\(\s*["']([A-Za-z_$][\w$]*)["']""", re.M)
HANDLER = re.compile(r"on\w+\s*=\s*[\"']([^\"']*?)\(")

def strip_comments(t):
    t = re.sub(r"/\*.*?\*/", "", t, flags=re.S)
    return re.sub(r"^\s*//.*$", "", t, flags=re.M)

def names_in(paths, mode):
    decl, wass = set(), set()
    for p in paths:
        if not os.path.exists(p):
            continue
        t = strip_comments(open(p, encoding="utf-8", errors="replace").read())
        decl |= set(DECL.findall(t))
        wass |= set(WASSIGN.findall(t)) | set(WDEFPROP.findall(t)) | set(WEXPOSE.findall(t))
    return (decl | wass) if mode == "baseline" else wass

def tpl_inline_names(tpl_path):
    """模板自身 <script> 块里定义的全局函数（内联脚本也会提供句柄实现）。"""
    t = open(tpl_path, encoding="utf-8", errors="replace").read()
    out = set()
    for m in re.finditer(r"<script(?![^>]*src=)[^>]*>(.*?)</script>", t, re.S | re.I):
        body = strip_comments(m.group(1))
        out |= set(DECL.findall(body))
    return out


JS_KW = {"if", "for", "while", "switch", "return", "typeof", "new", "delete", "void", "function", "catch", "do", "else"}

def handler_names(tpl_path):
    t = open(tpl_path, encoding="utf-8", errors="replace").read()
    out = set()
    for h in HANDLER.findall(t):
        h = h.strip()
        # 只认“裸标识符调用” fn(；含 . 的一律是 obj.fn()/event.stopPropagation() 这类表达式，跳过
        if not re.fullmatch(r"[A-Za-z_$][\w$]*", h):
            continue
        if h in JS_KW:
            continue
        out.add(h)
    return out

def main(mode):
    print("模式:", mode, "（可用集 = %s）" %
          ("顶层声明 ∪ window 赋值" if mode == "baseline" else "仅 window 赋值"))
    print()
    total_bad = 0
    rows = []
    DETAIL = {}
    for tpl, (d, mods, loader) in PAGES.items():
        tp = os.path.join(TPL, tpl)
        own = [os.path.join(JSD, d, m + ".js") for m in mods]
        ldr = os.path.join(JSD, loader)
        page_js = [os.path.join(JSD, x) for x in OTHER_JS]
        page_js += [ldr]
        page_js += own
        for ed in EXTRA_DIRS:
            dp = os.path.join(JSD, ed)
            if os.path.isdir(dp):
                page_js += [os.path.join(dp, f) for f in os.listdir(dp) if f.endswith(".js")]
                page_js.append(os.path.join(JSD, ed + ".js"))
        page_js += [os.path.join(JSD, "filter_presets_data.js")]
        avail = names_in(page_js, mode) | tpl_inline_names(tp)
        need = handler_names(tp)
        miss = sorted(need - avail)
        # 只看与"本页模块目录"相关的缺失（其他脚本的缺失另计）
        own_avail = names_in(own, mode)
        own_prov = sorted(need & names_in(own, "baseline"))
        rows.append((tpl, len(need), len(miss), len(own_prov)))
        if miss:
            DETAIL[tpl] = miss
        if miss:
            total_bad += len(miss)
    print("%-26s %8s %10s %10s" % ("模板", "句柄数", "全页缺失", "本页模块提供"))
    for tpl, n, m, om in rows:
        flag = "  <-- 有缺口" if m else ""
        print("%-26s %8d %10d %10d%s" % (tpl, n, m, om, flag))
    print()
    print("全页缺失合计:", total_bad)
    if "--detail" in sys.argv:
        for t, ms in DETAIL.items():
            print()
            print("[%s] 缺失 %d: %s" % (t, len(ms), ", ".join(ms)))

if __name__ == "__main__":
    main("esm" if "--mode" in sys.argv and "esm" in sys.argv else "baseline")
