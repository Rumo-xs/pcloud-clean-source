"""裸调用（bare global call）覆盖度门禁。

## 为什么需要这个门禁

`globals.d.ts` 是手工维护的全局符号契约。若某个名字被 **裸标识符** 调用
（`foo()`，无 `window.` 前缀），它必须在 `declare global` 块内以 `var` 或 `function`
声明；只写在 `interface Window` 里**不够**（裸引用会 `TS2304`）。

🔴 **为什么 tsc 拦不住**：TypeScript **不检查 HTML 模板**，也**不检查字符串字面量内
的名字**。因此模板 `onclick="foo()"` 或 JS 拼接的 `'<button onclick="foo()">'`
对 tsc 完全不可见 —— 缺失时构建照常 `EXIT=0`，属**静默缺口**。
一旦此后有任何 `.ts` 内部裸引用该名，即 `TS2304`；而 `noEmitOnError:true` 会让 tsc
**拒绝覆盖产物**，构建静默失败、旧产物看似"没变"，极难察觉。

## 判据

S = 模板内联处理器裸调用 ∪ 模板内的裸标识符调用
差集 = S − (globals.d.ts `declare global` 块内 var/function 声明名 ∪ 本模板自身脚本内本地声明)
**差集必须为空**。

## 用法

    python frontend_src/check_naked_calls.py                    # 扫描全部模板（仅报告）
    python frontend_src/check_naked_calls.py mtxt_reader.html    # 只扫指定模板
    python frontend_src/check_naked_calls.py --strict             # 只卡「已迁移域」的缺口
    python frontend_src/check_naked_calls.py --strict a.html b.html

## --strict 语义（构建门禁用）

未迁移的域（如 settings/player/admin）其模板裸调用名**尚未登记是正常的** —— 它们会
随着各自批次迁移时登记。故：
- **默认模式**：全量扫描并报告，退出码只看「所有模板差集是否为空」。
- **--strict 模式**：只对「该模板引用的 .js 中**至少有一个已有 `.ts` 源**」的模板判失败。
  即：**已迁移的域不允许有缺口**；未迁移域的缺口仅提示、不失败。
  这正是 `build_ts.bat` 第 4 步使用的模式。

退出码：0 = 通过，3 = 存在缺口。
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TPL_DIR = ROOT / "frontend" / "web" / "templates"
GD = ROOT / "frontend_src" / "ts" / "globals.d.ts"
JS_DIR = ROOT / "frontend" / "web" / "js"

# JS / DOM / 浏览器内置：裸调用它们不需要 globals 登记。
BUILTINS = {
    # 关键字 / 语法
    "function", "if", "for", "while", "switch", "catch", "return", "typeof",
    "new", "delete", "in", "of", "do", "else", "try", "throw", "await", "yield",
    # 原生构造函数 / 全局对象
    "Array", "Object", "JSON", "String", "Number", "Boolean", "Math", "Date",
    "RegExp", "Error", "Set", "Map", "WeakMap", "WeakSet", "Symbol", "Promise",
    "Proxy", "Reflect", "BigInt", "Intl", "Atomics", "Buffer",
    # 原生函数
    "parseInt", "parseFloat", "isNaN", "isFinite", "encodeURIComponent",
    "decodeURIComponent", "decodeURI", "encodeURI", "setTimeout", "clearTimeout",
    "setInterval", "clearInterval", "requestAnimationFrame", "cancelAnimationFrame",
    "queueMicrotask", "structuredClone", "fetch", "alert", "confirm", "prompt",
    "btoa", "atob", "escape", "unescape", "eval", "print", "open", "close",
    "require",
    # 常用原型方法（正则粗筛时会误捕，列入白名单）
    "addEventListener", "removeEventListener", "querySelector", "querySelectorAll",
    "getElementById", "createElement", "createElementNS", "appendChild",
    "removeChild", "forEach", "map", "filter", "find", "findIndex", "indexOf",
    "lastIndexOf", "join", "split", "slice", "splice", "concat", "replace",
    "replaceAll", "test", "match", "matchAll", "trim", "includes", "startsWith",
    "endsWith", "push", "pop", "shift", "unshift", "sort", "reverse", "keys",
    "values", "entries", "some", "every", "reduce", "reduceRight", "toFixed",
    "toLowerCase", "toUpperCase", "getTime", "setTime", "toString", "valueOf",
    "assign", "freeze", "keys", "getItem", "setItem", "removeItem", "clear",
    "then", "catch", "finally", "resolve", "reject", "all", "race", "allSettled",
}


def declared_bare_callable() -> set[str]:
    """`globals.d.ts` 的 `declare global` 块内声明的 var / function 名。"""
    gd = GD.read_text(encoding="utf-8")
    if "declare global" not in gd:
        return set()
    block = gd.split("declare global", 1)[1]
    names = set(re.findall(r"^\s{4}(?:var|function)\s+([A-Za-z_$][A-Za-z0-9_$]*)", block, re.M))
    return names


def template_bare_calls(tpl_html: str) -> set[str]:
    """模板内联处理器（onclick/onchange/...）里的裸调用名。"""
    return set(re.findall(
        r"(?:onclick|onchange|oninput|onsubmit|ondblclick|oncontextmenu|onkeydown|onkeyup)"
        r"\s*=\s*\"([A-Za-z_$][A-Za-z0-9_$]*)\s*\(",
        tpl_html,
    ))


def jsfile_bare_calls(js_text: str) -> set[str]:
    """JS 内**拼接进 HTML 字符串**的处理器裸调用名（tsc 完全看不见的那类）。

    覆盖 `onclick="foo("`、`onclick=\\"foo("`、`onclick="...;foo("` 三种常见形态。
    """
    names = set()
    names |= set(re.findall(
        r"on(?:click|change|input|submit|dblclick|contextmenu|keydown|keyup)"
        r"\s*=\s*\\*['\"]([A-Za-z_$][A-Za-z0-9_$]*)\(",
        js_text,
    ))
    names |= set(re.findall(
        r"on\w+\s*=\s*\\*['\"][^'\"]*;\s*([A-Za-z_$][A-Za-z0-9_$]*)",
        js_text,
    ))
    names |= set(re.findall(r"'([A-Za-z_$][A-Za-z0-9_$]*)\(\s*'\s*\+\s*\w+\.id", js_text))
    return names


def script_srcs(tpl_html: str) -> list[str]:
    """模板引用的本地 .js 路径（去重、保序）。

    ⚠️ 本工程模板**主要用 Jinja2 的 `{{ asset('...') }}`** 引脚本，而非字面量
    `src="js/x.js"`。早期实现只认字面量 src，导致「已迁移域」判定恒为 False
    （`is_migrated_tpl` 永远假）⇒ JS 字符串裸调用扫描被整段跳过。两种形态都要认。
    """
    raw: list[str] = []
    # (1) 字面量 src="js/x.js" / src="/js/x.js"
    raw += re.findall(r"""<script[^>]*\bsrc\s*=\s*["']([^"']+)["']""", tpl_html)
    # (2) Jinja2 {{ asset('...') }} / {{ asset("...") }}
    raw += re.findall(r"""\{\{\s*asset\(\s*['"]([^'"]+)['"]""", tpl_html)
    # (3) 兜底：模板里出现的 '/js/xxx.js' 字面量（如 JS 动态注入 <script>）
    raw += re.findall(r"""['"](/js/[^'"]+\.js)['"]""", tpl_html)

    out: list[str] = []
    for m in raw:
        p = m.split("?")[0].strip()
        if p.startswith("http://") or p.startswith("https://") or p.startswith("//"):
            continue
        p = p.lstrip("/")
        if p.startswith("js/"):
            out.append(p)
    seen, uniq = set(), []
    for p in out:
        if p not in seen:
            seen.add(p)
            uniq.append(p)
    return uniq


def scan_template(tpl_path: Path) -> tuple[set[str], set[str], list[str], dict[str, set[str]]]:
    """扫描单个模板。

    返回 `(S, missing_enforced, srcs, missing_by_js)`：
    - `S`：全部裸调用名（模板内联 ∪ 各 js 内拼接字符串）
    - `missing_enforced`：**应失败**的缺口 —— 仅当来源是
      「模板内联」或「**该 js 自身已迁移**」时才算数。
      ⚠️ 未迁移 js（如 `ai_proofread.js`）里拼接的裸调用名**不计入** ——
      它们会在自己的批次登记，否则每批都会误报邻居。
    - `missing_by_js`：逐文件缺口明细，便于定位。

    为什么必须区分来源：一个模板常同时引用**已迁移**与**未迁移**的 js
    （如 `mtxt_reader.html` 同时引 `mtxt_reader.js`[已迁] 与 `ai_proofread.js`[未迁]）。
    若只按「模板是否含已迁移 js」整体判定，未迁移邻居的裸调用会被误报为缺口。
    """
    html = tpl_path.read_text(encoding="utf-8")
    declared = declared_bare_callable()
    migrated = migrated_stems()

    enforced: set[str] = set()
    by_js: dict[str, set[str]] = {}

    # (1) 模板自身内联处理器的裸调用 —— 模板已存在，来源即模板，一律计入。
    tpl_bare = template_bare_calls(html)
    for n in tpl_bare:
        if n not in declared and n not in BUILTINS:
            enforced.add(n)
    by_js["<template-inline>"] = {
        n for n in tpl_bare if n not in declared and n not in BUILTINS
    }

    # (2) 各 js 文件内**拼接进 HTML 字符串**的裸调用 —— 只在该 js 已迁移时才计入。
    srcs = script_srcs(html)
    own_stem = tpl_path.stem            # 模板自身的「主 JS」名（如 mtxt_reader.html -> mtxt_reader）
    for rel in srcs:
        f = JS_DIR / rel[len("js/"):]
        if not f.exists():
            continue
        stem = f.stem
        bare = jsfile_bare_calls(f.read_text(encoding="utf-8", errors="replace"))
        bad = {n for n in bare if n not in declared and n not in BUILTINS}
        if bad:
            by_js[rel] = bad
        # 🔑 只有「该 js 已迁移」**且** 它是本模板的**主 JS**时才强制。
        # 为什么排除工具模块：`utils.js` / `vivo_caps.js` / `filter_presets_data.js` 等
        # 被 settings/player 等**尚未迁移的域**广泛复用；它们早已迁移，但宿主模板
        # 的其余几百个裸调用属该域自己的批次。若按「模板含任一已迁移 js」判定，
        # 会把这些域误报成缺口（实测误报 400 个）。
        if stem in migrated and stem == own_stem:
            enforced |= bad

    S = tpl_bare | {n for s in by_js.values() for n in s}
    return S, enforced, srcs, by_js


def migrated_stems() -> set[str]:
    """已有 `.ts` 源的模块名（= 已迁移或迁移中的域）。"""
    ts_dir = ROOT / "frontend_src" / "ts"
    if not ts_dir.exists():
        return set()
    return {
        p.stem
        for p in ts_dir.rglob("*.ts")
        if p.name not in ("globals.d.ts",)
    }


def main(argv: list[str]) -> int:
    strict = "--strict" in argv
    args = [a for a in argv if not a.startswith("--")]

    declared = declared_bare_callable()
    print("globals.d.ts declare-global 可裸调用符号数 =", len(declared))
    if strict:
        print("模式 = --strict（只卡「已迁移域」的缺口）")

    if args:
        targets = [TPL_DIR / a for a in args]
    else:
        targets = sorted(TPL_DIR.glob("*.html"))

    migrated = migrated_stems()
    total_missing: dict[str, list[str]] = {}   # 需失败（strict 下的已迁移域）
    advisory: dict[str, list[str]] = {}        # 仅提示（未迁移域）
    scanned = 0
    for tpl in targets:
        if not tpl.exists():
            print("[skip] not found:", tpl)
            continue
        scanned += 1
        S, enforced, srcs, by_js = scan_template(tpl)
        # 「本模板是否已迁移」= 它自己的主 JS 有 `.ts` 源。
        # 不能用「引用了任一已迁移 js」判定 —— utils/vivo_caps/filter_presets_data 等
        # 工具模块被尚未迁移的 settings/player 广泛复用，会误报整域为缺口。
        own_stem = tpl.stem
        is_migrated_tpl = own_stem in migrated and any(
            Path(s).stem == own_stem for s in srcs
        )

        bucket = total_missing if (is_migrated_tpl or not strict) else advisory
        if enforced:
            for n in enforced:
                bucket.setdefault(n, []).append(tpl.name)

        if enforced and not is_migrated_tpl:
            status = "ADV"
        elif enforced:
            status = "GAP"
        else:
            status = "OK"
        note = f" migrated={','.join(sorted({s for s in srcs if Path(s).stem in migrated}))}" if srcs else ""
        print(f"[{status:3}] {tpl.name:34} bare={len(S):3} js={len(srcs):2} missing={len(enforced)}{note}")

    print("-" * 68)
    if strict and advisory:
        print(f"提示（未迁移域，暂不阻断）：{len(advisory)} 个符号待各自批次登记")
    if total_missing:
        print("缺口符号 (%d)：" % len(total_missing))
        for n, where in sorted(total_missing.items()):
            print(f"  {n:30} <- {', '.join(sorted(set(where))[:4])}")
        print("DIFF_EMPTY = False")
        return 3
    scope = "已迁移域" if strict else "全部模板"
    print(f"DIFF_EMPTY = True  （扫描 {scanned} 个模板；{scope}无缺口）")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
