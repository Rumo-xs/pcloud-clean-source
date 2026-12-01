"""globals.d.ts 共享契约守卫 —— 防并发写入静默损坏。

## 为什么需要这个门禁

`globals.d.ts` 是**全库唯一的手工维护共享契约文件**：每一个迁移批次（T3-x / T4-x …）
都要往它里面追加符号声明。因此它是**唯一的写热点** —— 多个工程师/QA 并行工作时
会同时读改写它。

🔴 **真实事故（2026-10-01 实测）**：T3-5 的 QA 做反向实验（临时注释掉某声明 →
重跑 tsc → 恢复）期间，T3-6 的工程师**同时**在写入新声明。QA 事后靠"字节数
加减法"论证自己的 restore 没有破坏对方版本 —— 结论正确，但**是靠事后论证成立的，
不是靠机制保证的**。若时序稍偏，就会互相覆盖、静默丢声明。

## 本门禁查什么（三类，全部为「静默失效」类缺陷）

1. **结构完整性**（`declare global` 块）
   - 花括号必须正确配对闭合（早闭/晚闭都会让后续声明掉到块外 → 裸引用 TS2304）
   - 块内**不得混入 `interface Window` 成员形态**（`name?: type;`）—— 这类声明
     只满足 `window.X`，不满足裸调用，混进来会给人"已声明"的错觉
   - 必须存在 `interface Window` 块且正确闭合

2. **文件卫生**
   - 结尾必须是 `}\nexport {};\n`（缺 `export {}` 会让文件变成全局脚本，
     所有 `declare global` 语义失效 —— 这是最隐蔽的一种破坏）
   - 行尾必须 LF-only（tsc 产物惯例；混入 CRLF 会让 sha 漂移导致反复误判）
   - 无 UTF-8 BOM（本文件约定无 BOM，与 .bat 相反）

3. **符号回归**（可选，用 `--expect <file>`）
   - 给定一份「符号名每行一个」的清单，逐名确认仍在 `declare global` 块内声明。
     用于批次收口时的契约冻结。

## 用法

    python frontend_src/check_globals_contract.py
    python frontend_src/check_globals_contract.py --expect frontend_src/globals_contract.txt

退出码：0 = 通过，4 = 契约缺陷。
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
GLOBALS = ROOT / "frontend_src" / "ts" / "globals.d.ts"


def _match_block(text: str, header_re: str) -> tuple[int, int] | None:
    """从 header_re 首次匹配处起，用花括号配对返回 (开括号 idx, 闭括号 idx)。"""
    m = re.search(header_re, text)
    if not m:
        return None
    start = text.index("{", m.start())
    depth = 0
    for idx in range(start, len(text)):
        ch = text[idx]
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return start, idx
    return None  # 未闭合


def main() -> int:
    argv = sys.argv[1:]
    expect_file = None
    if "--expect" in argv:
        i = argv.index("--expect")
        if i + 1 >= len(argv):
            print("[FAIL] --expect 需要一个文件路径参数")
            return 4
        expect_file = Path(argv[i + 1])

    if not GLOBALS.exists():
        print(f"[FAIL] 未找到 {GLOBALS}")
        return 4

    raw = GLOBALS.read_bytes()
    text = raw.decode("utf-8")
    fails: list[str] = []
    notes: list[str] = []

    # ---------- 2. 文件卫生 ----------
    if raw[:3] == b"\xef\xbb\xbf":
        fails.append("文件带 UTF-8 BOM（本文件约定无 BOM，与 .bat 相反）")
    crlf = raw.count(b"\r\n")
    if crlf:
        fails.append(f"存在 CRLF 行尾 {crlf} 处（约定 LF-only）")
    if not re.search(r"\}\s*\n\s*export\s*\{\s*\}\s*;\s*$", text):
        # 先记下，等结构检查跑完再决定是否上报（避免次生现象掩盖根因）
        _tail_ok = False
    else:
        _tail_ok = True

    # ---------- 1. 结构完整性 ----------
    gb = _match_block(text, r"declare\s+global\s*\{")
    if gb is None:
        fails.append("未找到 declare global { 块，或其花括号未闭合")
        global_block = ""
    else:
        gs, ge = gb
        global_block = text[gs + 1 : ge]
        gline = text[:gs].count("\n") + 1
        eline = text[:ge].count("\n") + 1
        n_decl = len(re.findall(r"^\s*(?:var|function)\s", global_block, re.M))
        notes.append(f"declare global: L{gline}..L{eline}，{n_decl} 个 var/function 声明")
        # 块内不得混入 interface 成员形态：两空格缩进的 "name?: type;"
        # 排除 var/function/const/let 开头的行
        intruders = [
            (text[:gs].count("\n") + 2 + i, ln.strip())
            for i, ln in enumerate(global_block.split("\n"))
            if re.match(r"^\s{2,4}[A-Za-z_$][\w$]*\??\s*:", ln)
            and not re.match(r"^\s*(?:var|function|const|let|declare)\b", ln)
        ]
        if intruders:
            detail = "; ".join(f"L{n}: {s[:60]}" for n, s in intruders[:5])
            fails.append(
                f"declare global 块内混入 {len(intruders)} 行 interface 成员形态"
                f"（只满足 window.X，不满足裸调用）：{detail}"
            )

    wb = _match_block(text, r"interface\s+Window\s*\{")
    if wb is None:
        fails.append("未找到 interface Window { 块，或其花括号未闭合")
    else:
        ws, we = wb
        wline = text[:ws].count("\n") + 1
        eline = text[:we].count("\n") + 1
        n_mem = len(re.findall(r"^\s+[A-Za-z_$][\w$]*\??\s*:", text[ws + 1 : we], re.M))
        notes.append(f"interface Window: L{wline}..L{eline}，{n_mem} 个成员")

    # 结构缺陷优先报：若花括号未闭合，则结尾匹配的失败只是同一根因的次生现象，
    # 报它会误导排查方向 —— 故仅在结构完好时才上报结尾问题。
    # （2026-10-01 反向实验实测：删末尾 '}' 会同时触发两条，旧版正文报的是次生的 export {}。）
    structure_broken = any(
        "花括号未闭合" in f or "未找到 declare global" in f or "未找到 interface Window" in f
        for f in fails
    )
    if not _tail_ok and not structure_broken:
        fails.append(
            "结尾不是 '}\\nexport {};' —— 缺 export {} 会让文件退化为全局脚本，"
            "declare global 语义整体失效（最隐蔽的一种破坏）"
        )

    # ---------- 3. 符号回归 ----------
    if expect_file:
        if not expect_file.exists():
            fails.append(f"--expect 文件不存在: {expect_file}")
        elif not global_block:
            fails.append("--expect 校验跳过：declare global 块不可用")
        else:
            missing = []
            for line in expect_file.read_text(encoding="utf-8").splitlines():
                name = line.strip()
                if not name or name.startswith("#"):
                    continue
                if not re.search(
                    r"^\s*(?:var|function)\s+" + re.escape(name) + r"\b",
                    global_block,
                    re.M,
                ):
                    missing.append(name)
            if missing:
                fails.append(
                    f"契约回归失败：{len(missing)} 个符号已不在 declare global 块内 "
                    f"-> {', '.join(missing[:12])}"
                )
            else:
                notes.append(f"契约回归：--expect 清单内所有符号均在位")

    # ---------- 输出 ----------
    sha = __import__("hashlib").sha256(raw).hexdigest()
    print(f"[globals 守卫] {GLOBALS.relative_to(ROOT)}")
    print(f"  sha256={sha}")
    print(f"  {len(raw)}B / {text.count(chr(10))} 行")
    for n in notes:
        print(f"  - {n}")
    if fails:
        print()
        for f in fails:
            print(f"[GLOBALS-CONTRACT-FAIL] {f}")
        return 4
    print("  [OK] 契约结构完整（花括号配对 / 无成员混入 / export {} 在位 / LF-only）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
