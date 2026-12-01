"""SW audit: find every template reference to a JS/CSS asset and classify
whether it carries a `?v=` cache-buster (i.e. uses {{ asset(...) }} / asset_v()).

Why: the TS migration overwrites files IN PLACE (same name). The ONLY signal
that content changed is the `?v=` query produced by assets.asset_version().
Any loader that does NOT go through `{{ asset(...) }}` is therefore a silent
cache trap once the Service Worker (cache-first, static CACHE_NAME) is installed.

Cross-references frontend/web/static/service-worker.js STATIC_ASSETS so each
reference is flagged "pre-cached by SW -> definitely trapped" vs "not pre-cached
but still subject to runtime cache-first fill".

Writes a UTF-8 report (table) for team-lead.
"""
from __future__ import annotations

import re
from pathlib import Path

REPO = Path(r"<APP_ROOT>")
TPL = REPO / "frontend" / "web" / "templates"
SW = REPO / "frontend" / "web" / "static" / "service-worker.js"

# <script ... src="...">  and  <link ... href="...">  (attribute order agnostic)
SCRIPT_RE = re.compile(r"<script\b[^>]*\bsrc\s*=\s*([\"'])(.*?)\1", re.I | re.S)
LINK_RE = re.compile(r"<link\b[^>]*\bhref\s*=\s*([\"'])(.*?)\1", re.I | re.S)

# Jinja asset()/asset_v() calls (which produce ?v=)
ASSET_CALL_RE = re.compile(r"\{\{\s*asset", re.I)
ASSETV_CALL_RE = re.compile(r"asset_v\s*\(", re.I)


def parse_rules(text: str) -> list[dict]:
    """Extract per-line script/link references with their raw attribute value."""
    out: list[dict] = []
    for lineno, line in enumerate(text.splitlines(), start=1):
        for m in SCRIPT_RE.finditer(line):
            out.append({"line": lineno, "kind": "script", "attr": m.group(2).strip(), "text": line.strip()})
        for m in LINK_RE.finditer(line):
            out.append({"line": lineno, "kind": "link", "attr": m.group(2).strip(), "text": line.strip()})
    return out


def sw_static_assets() -> list[str]:
    if not SW.exists():
        return []
    txt = SW.read_text(encoding="utf-8", errors="replace")
    m = re.search(r"STATIC_ASSETS\s*=\s*\[(.*?)\]", txt, re.S)
    if not m:
        return []
    return re.findall(r"['\"]([^'\"]+)['\"]", m.group(1))


def main() -> int:
    static = sw_static_assets()
    static_set = set(static)

    lines: list[str] = []
    lines.append("# SW 普查：模板 JS/CSS 引用缓存失效面")
    lines.append("")
    lines.append(f"模板目录: {TPL}")
    lines.append(f"SW STATIC_ASSETS ({len(static)}):")
    for s in static:
        lines.append(f"    {s}")
    lines.append("")

    # Aggregated: bare references (no asset()) that point at local /js or /css
    bare: list[dict] = []
    total_refs = 0
    asset_refs = 0

    for tpl in sorted(TPL.glob("*.html")):
        text = tpl.read_text(encoding="utf-8", errors="replace")
        refs = parse_rules(text)
        for r in refs:
            a = r["attr"]
            total_refs += 1
            # Determine if the reference is templated via asset() (cache-busted)
            is_templated = bool(ASSET_CALL_RE.search(a)) or "asset_v(" in a
            if is_templated:
                asset_refs += 1
                continue
            # Only local js/css matter (external CDNs aren't in our SW scope)
            is_local = a.startswith("/js/") or a.startswith("/css/") or a.startswith("js/") or a.startswith("css/")
            if not is_local:
                continue
            norm = "/" + a.lstrip("/")
            bare.append({
                "file": tpl.name,
                "line": r["line"],
                "kind": r["kind"],
                "path": norm,
                "in_sw": norm in static_set,
                "text": r["text"],
            })

    lines.append("## 汇总")
    lines.append(f"模板引用总数(script+link): {total_refs}")
    lines.append(f"其中走 asset() 带 ?v=: {asset_refs}")
    lines.append(f"裸路径本地 JS/CSS 引用(无 ?v=): {len(bare)}")
    lines.append("")

    lines.append("## 裸路径引用清单（无 ?v=，TS 迁移后会静默失效）")
    lines.append("| 模板:行 | 类型 | 路径 | 在 SW 预缓存? |")
    lines.append("|---|---|---|---|")
    for b in bare:
        lines.append(f"| {b['file']}:{b['line']} | {b['kind']} | `{b['path']}` | {'★是' if b['in_sw'] else '否'} |")

    lines.append("")
    lines.append("## 裸路径引用去重（按脚本/样式路径）")
    by_path: dict[str, list[str]] = {}
    for b in bare:
        by_path.setdefault(b["path"], []).append(f"{b['file']}:{b['line']}")
    lines.append("| 路径 | 出现次数 | 出现在模板 | 在 SW 预缓存? |")
    lines.append("|---|---|---|---|")
    for p in sorted(by_path):
        locs = by_path[p]
        lines.append(f"| `{p}` | {len(locs)} | {', '.join(locs)} | {'★是' if p in static_set else '否'} |")

    report = "\n".join(lines) + "\n"
    (REPO / "frontend_src" / "_sw_audit.txt").write_text(report, encoding="utf-8")
    print(f"bare={len(bare)} total={total_refs} asset={asset_refs} static={len(static)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
