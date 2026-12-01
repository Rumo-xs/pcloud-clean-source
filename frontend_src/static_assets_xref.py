#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
STATIC_ASSETS 交叉核对器（永久可复现）。

任务来源：team-lead 指令 —— "你普查了『谁没带 ?v=』，没普查『谁被 SW 预缓存』。
这两个集合的交集才是真正的 P0。"

本脚本做的是**反方向**核对：
  对 `service-worker.js` 的 STATIC_ASSETS 列表里**每一项**，
  判定是否有模板以**裸路径**（未经 asset()、无 ?v=）引用它。

用法:
    python frontend_src/static_assets_xref.py
输出:
    frontend_src/_static_assets_xref.txt  (UTF-8, 无 BOM)

作者: software-engineer-2
"""

from __future__ import annotations

import os
import re
from typing import Dict, List, NamedTuple, Optional, Tuple

# ---- 路径常量（相对仓库根解析，脚本自身位置无关） ----
_THIS_DIR = os.path.dirname(os.path.abspath(__file__))
_REPO_ROOT = os.path.dirname(_THIS_DIR)
_TEMPLATES_DIR = os.path.join(_REPO_ROOT, "frontend", "web", "templates")
_SW_PATH = os.path.join(_REPO_ROOT, "frontend", "web", "static", "service-worker.js")
_OUT_PATH = os.path.join(_THIS_DIR, "_static_assets_xref.txt")

# 匹配 <script ... src="..."> 与 <link ... href="...">
_SCRIPT_SRC_RE = re.compile(r"""<script\b[^>]*\bsrc\s*=\s*["']([^"']+)["']""", re.IGNORECASE)
_LINK_HREF_RE = re.compile(r"""<link\b[^>]*\bhref\s*=\s*["']([^"']+)["']""", re.IGNORECASE)


class Ref(NamedTuple):
    """一处模板引用。"""

    template: str
    line_no: int
    raw: str          # 原始标签内的属性值
    is_asset: bool    # 是否走 asset()/asset_v()（= 带 ?v=）
    path: str         # 归一化后的路径（asset() 内取字符串字面量；裸路径原样）


# 会被 TS 迁移「原地覆盖同名文件」的资源前缀。
# 只有这些前缀下的资源，裸路径才会造成「用户端跑旧码」的静默失效。
# 依据：迁移范围 = frontend/web/js/*.js（served as /js/xxx.js）。
MIGRATABLE_PREFIXES: Tuple[str, ...] = ("/js/",)


def is_migratable(path: str) -> bool:
    """判定某路径是否会落入 TS 迁移的原地覆盖范围。"""
    for prefix in MIGRATABLE_PREFIXES:
        # 排除 /js/vendor/** 与 /js/filter/**（vendored / 明令不迁移）
        if path.startswith(prefix):
            rest = path[len(prefix):]
            if rest.startswith("vendor/") or rest.startswith("filter/"):
                return False
            return True
    return False


def parse_static_assets(sw_text: str) -> List[str]:
    """从 service-worker.js 源码抽出 STATIC_ASSETS 数组的字面量项。"""
    m = re.search(r"STATIC_ASSETS\s*=\s*\[(.*?)\]", sw_text, re.DOTALL)
    if not m:
        raise RuntimeError("未在 service-worker.js 中找到 STATIC_ASSETS 数组")
    body = m.group(1)
    items = re.findall(r"""["']([^"']+)["']""", body)
    return items


def _extract_asset_inner(raw: str) -> Optional[str]:
    """若 raw 形如 {{ asset('/js/x.js') }} / {{ asset_v('...') }}，返回内部路径字面量。"""
    am = re.search(r"asset(?:_v)?\s*\(\s*['\"]([^'\"]+)['\"]", raw)
    if am:
        return am.group(1)
    return None


def normalize_path(value: str) -> str:
    """
    把引用值归一化为「站点绝对路径」形式，便于与 STATIC_ASSETS 逐项比对。

    - asset('/js/x.js')  -> 内部字面量 '/js/x.js'
    - 裸 '/js/x.js'       -> '/js/x.js'
    - 'js/x.js'           -> '/js/x.js'（补前导斜杠）
    - 带 ?v= 或 #frag 的  -> 去掉查询串与片段
    """
    v = value.strip()
    # 去 query / fragment
    v = re.split(r"[?#]", v, maxsplit=1)[0]
    if not v:
        return v
    if not v.startswith("/"):
        v = "/" + v
    return v


def scan_templates() -> Tuple[List[Ref], List[str]]:
    """扫描全部模板，返回 (引用列表, 模板文件列表)。"""
    refs: List[Ref] = []
    files: List[str] = []
    for name in sorted(os.listdir(_TEMPLATES_DIR)):
        if not name.lower().endswith(".html"):
            continue
        fpath = os.path.join(_TEMPLATES_DIR, name)
        files.append(name)
        with open(fpath, "r", encoding="utf-8", errors="replace") as fh:
            for idx, line in enumerate(fh, start=1):
                for regex in (_SCRIPT_SRC_RE, _LINK_HREF_RE):
                    for attr in regex.findall(line):
                        inner = _extract_asset_inner(attr)
                        if inner is not None:
                            refs.append(Ref(name, idx, attr, True, normalize_path(inner)))
                        else:
                            # 纯裸路径（去掉 jinja 变量占位后的静态部分）
                            refs.append(Ref(name, idx, attr, False, normalize_path(attr)))
    return refs, files


def build_report() -> str:
    with open(_SW_PATH, "r", encoding="utf-8") as fh:
        sw_text = fh.read()
    assets = parse_static_assets(sw_text)
    refs, templates = scan_templates()

    lines: List[str] = []
    ap = lines.append
    ap("# STATIC_ASSETS 交叉核对报告")
    ap("")
    ap("> 方向：**每一项 STATIC_ASSETS，是否有模板以裸路径引用它？**")
    ap("> 生成：`frontend_src/static_assets_xref.py`（永久可复现）")
    ap("")
    ap(f"- STATIC_ASSETS 项数：**{len(assets)}**")
    ap(f"- 模板文件数：**{len(templates)}**")
    ap(f"- 模板引用总数（script+link）：**{len(refs)}**")
    ap("")
    ap("---")
    ap("")
    ap("## 1. 逐项核对表")
    ap("")
    ap("| # | STATIC_ASSETS 项 | 是否被模板引用 | 引用形式 | 引用位置 | 可迁移? | 判定 |")
    ap("|---|---|---|---|---|---|---|")

    bare_in_assets: List[str] = []
    true_p0: List[str] = []
    for i, asset_path in enumerate(assets, start=1):
        migratable = is_migratable(asset_path)
        matches = [r for r in refs if r.path == asset_path]
        if not matches:
            ap(f"| {i} | `{asset_path}` | 否 | - | - | {'是' if migratable else '否'} | 仅 SW 引用（模板无引用） |")
            continue
        bare = [r for r in matches if not r.is_asset]
        asset_refs = [r for r in matches if r.is_asset]
        forms = []
        if asset_refs:
            forms.append(f"asset()×{len(asset_refs)}")
        if bare:
            forms.append(f"**裸路径×{len(bare)}**")
        locs = ", ".join(f"{r.template}:{r.line_no}" for r in matches)
        if bare and migratable:
            verdict = "**真 P0**（预缓存 ∩ 裸路径 ∩ 可迁移）"
            bare_in_assets.append(asset_path)
            true_p0.append(asset_path)
        elif bare:
            verdict = "非 P0（裸路径但**不迁移**，不会被原地覆盖）"
            bare_in_assets.append(asset_path)
        else:
            verdict = "安全（仅 asset() 引用）"
        ap(f"| {i} | `{asset_path}` | 是 | {' + '.join(forms)} | {locs} | "
           f"{'是' if migratable else '否'} | {verdict} |")

    ap("")
    ap("## 2. 结论：预缓存 ∩ 裸路径 交集")
    ap("")
    ap("### 2.1 真 P0（交集 ∩ 可迁移 = 会静默失效）")
    ap("")
    if true_p0:
        for p in true_p0:
            ap(f"- `{p}`")
    else:
        ap("**无** —— 没有任何 STATIC_ASSETS 项既被裸路径引用、又会落入 TS 迁移的原地覆盖范围。")
    ap("")
    ap("### 2.2 交集但不可迁移（裸路径无害，无需改）")
    ap("")
    non_migratable_bare = [p for p in bare_in_assets if not is_migratable(p)]
    if non_migratable_bare:
        for p in non_migratable_bare:
            ap(f"- `{p}`")
        ap("")
        ap("> 说明：这些资源**不会被 TS 迁移原地覆盖**，其裸路径不含「内容变了但 URL 不变」"
           "的失效风险。其中 `manifest.json` 是 PWA 清单，**必须**保持裸路径（浏览器按稳定"
           "URL 识别应用身份）；`video-js.css`/`video.min.js` 为 vendored 库；"
           "`css/style.css` 仅 dev-only 页引用（无路由）。")
    else:
        ap("（无）")
    ap("## 3. 待办：STATIC_ASSETS 中「仅 SW 引用、模板无引用」的冗余项")
    ap("")
    ap("下列项在模板中完全找不到引用（可能为历史遗留），供 Step2 决策：")
    ap("")
    for asset_path in assets:
        if not any(r.path == asset_path for r in refs):
            ap(f"- `{asset_path}`")
    ap("")
    return "\n".join(lines)


def main() -> None:
    report = build_report()
    with open(_OUT_PATH, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(report)
    # 同时打印到 stdout（Bash 工具可捕获）
    print(report)


if __name__ == "__main__":
    main()
