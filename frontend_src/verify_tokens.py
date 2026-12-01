"""Token-stream equivalence verifier for the TS migration (permanent tool).

Purpose
-------
Prove that a compiled JS artifact is *token-for-token* identical to the
pre-migration JS baseline. Comments and all whitespace are discarded; only
the meaningful token stream is compared. This is far stronger than a plain
text diff (which would flag reflowed formatting) and catches any accidental
semantic change introduced during the TS port.

Design notes
------------
- The tokenizer is *string/comment/regex aware* so that `//` inside a string
  literal (e.g. a URL) or a `/*` inside a template literal never confuses it.
- Regex-literal detection is heuristic but conservative: a `/` starts a regex
  only when the previous significant token cannot end an expression (i.e. it
  is an operator, punctuation, or a keyword like `return`). This is the same
  heuristic used by lightweight JS lexers and is sufficient for our corpus.
- Output is written to a file (UTF-8) because stdout is not surfaced by the
  harness; the caller Reads the file.

Usage
-----
    python verify_tokens.py <baseline.js> <candidate.js> [--json out.json]

Exit code 0 => equivalent, 1 => not equivalent, 2 => usage/IO error.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

# Keywords after which a `/` begins a regex literal, not a division.
_REGEX_PRECEDERS: frozenset[str] = frozenset(
    {
        "return", "typeof", "instanceof", "in", "of", "new", "delete", "void",
        "throw", "case", "do", "else", "yield", "await", "default", "extends",
    }
)

# Multi-character operators, longest first so greedy matching is correct.
_OPERATORS: tuple[str, ...] = (
    ">>>=", "===", "!==", "**=", "&&=", "||=", "??=", ">>>", "...", "=>",
    "==", "!=", "<=", ">=", "&&", "||", "??", "?.", "++", "--", "+=", "-=",
    "*=", "/=", "%=", "&=", "|=", "^=", "<<", ">>", "**", "{", "}", "(", ")",
    "[", "]", ";", ",", "<", ">", "+", "-", "*", "/", "%", "&", "|", "^", "!",
    "~", "?", ":", "=", ".", "@",
)


def _is_ident_start(ch: str) -> bool:
    return ch.isalpha() or ch in "_$" or ord(ch) > 127


def _is_ident_part(ch: str) -> bool:
    return ch.isalnum() or ch in "_$" or ord(ch) > 127


def _scan_nested_string(raw: str, start: int) -> int:
    """Return the index just past a *plain* string literal beginning at ``start``.

    Only single/double quotes — backticks (nested templates) are handled by the
    recursive path in :func:`_strip_code_ws`, because their ``${}`` needs the
    very normalization we are applying.
    """
    q = raw[start]
    k = start + 1
    n = len(raw)
    while k < n:
        if raw[k] == "\\":
            k += 2
            continue
        k += 1
        if raw[k - 1] == q:
            break
    return k


def _strip_code_ws(code: str) -> str:
    """Erase whitespace that is *code-level* inside an interpolation.

    Why not just ``re.sub(r"\\s+", "", code)``?  (2026-10-01, found by QA-13)
    A blanket erase also eats the whitespace *inside nested string literals*,
    so ``${fn('a b')}`` and ``${fn('a  b')}`` would compare equal even though
    they are different strings.  String content is semantic; only the spacing
    around operators/keywords is reflow noise.

    Rule, by region:
      - plain string literal (``'`` / ``"``) -> copied verbatim (content is data)
      - comment                               -> copied verbatim
      - nested template (`` ` ``)             -> *recursed*: its own ``${}``
                                                 needs the same normalization,
                                                 while its literal text stays
      - code                                  -> whitespace erased
    """
    out: list[str] = []
    i = 0
    n = len(code)
    while i < n:
        c = code[i]
        # Line comment: copy verbatim (its content is not reflowable either,
        # and erasing it could glue two tokens together).
        if c == "/" and i + 1 < n and code[i + 1] == "/":
            j = i
            while j < n and code[j] not in "\n\r":
                j += 1
            out.append(code[i:j])
            i = j
            continue
        # Block comment: copy verbatim.
        if c == "/" and i + 1 < n and code[i + 1] == "*":
            j = i + 2
            while j + 1 < n and not (code[j] == "*" and code[j + 1] == "/"):
                j += 1
            j = min(j + 2, n)
            out.append(code[i:j])
            i = j
            continue
        # Nested template: recurse so its interpolations are normalized too.
        if c == "`":
            j = i + 1
            depth = 0
            while j < n:
                d = code[j]
                if d == "\\":
                    j += 2
                    continue
                if depth == 0 and d == "`":
                    j += 1
                    break
                if d == "$" and j + 1 < n and code[j + 1] == "{":
                    depth += 1
                    j += 2
                    continue
                if depth > 0 and d == "}":
                    depth -= 1
                    j += 1
                    continue
                j += 1
            out.append(_normalize_template(code[i:j]))
            i = j
            continue
        # Plain string literal: copy verbatim.
        if c in ("'", '"'):
            j = _scan_nested_string(code, i)
            out.append(code[i:j])
            i = j
            continue
        # Escape outside a string (rare): copy the pair verbatim.
        if c == "\\" and i + 1 < n:
            out.append(code[i : i + 2])
            i += 2
            continue
        # Code-level whitespace: the reflow noise we want to erase.
        if c.isspace():
            i += 1
            continue
        out.append(c)
        i += 1
    return "".join(out)


def _normalize_template(raw: str) -> str:
    """Whitespace-normalize the ``${...}`` interpolations inside a template literal.

    Why this exists (2026-10-01, reader.js):
    tsc re-prints template-literal interpolations, inserting spaces around binary
    operators: ``${a||0}`` becomes ``${a || 0}``. Because the whole template is
    kept as one token, that reflow showed up as a bogus token difference and made
    an otherwise byte-equivalent migration report ``equal=False``.

    Fix: erase whitespace *inside* each interpolation. The literal (non-``${}``)
    text is left untouched, because whitespace there is *semantically meaningful*
    — it is rendered to the DOM.

    Example:  ``<div data-n="${a||0}"> x </div>``
              -> ``<div data-n="${a||0}"> x </div>``   (``||`` spacing erased,
                                                      `` x `` preserved)
    """
    out: list[str] = []
    i = 0
    n = len(raw)
    while i < n:
        c = raw[i]
        if c == "\\" and i + 1 < n:          # keep escapes verbatim
            out.append(raw[i : i + 2])
            i += 2
            continue
        if c == "$" and i + 1 < n and raw[i + 1] == "{":
            # Walk to the matching '}' honouring nesting, strings and escapes.
            j = i + 2
            depth = 1
            buf: list[str] = []
            while j < n and depth > 0:
                d = raw[j]
                if d == "\\" and j + 1 < n:
                    buf.append(raw[j : j + 2])
                    j += 2
                    continue
                if d in ("'", '"', "`"):     # nested string: copy verbatim
                    q = d
                    k = j + 1
                    while k < n:
                        if raw[k] == "\\":
                            k += 2
                            continue
                        k += 1
                        if raw[k - 1] == q:
                            break
                    buf.append(raw[j:k])
                    j = k
                    continue
                if d == "{":
                    depth += 1
                elif d == "}":
                    depth -= 1
                    if depth == 0:
                        j += 1
                        break
                buf.append(d)
                j += 1
            inner = "".join(buf)
            out.append("${" + _strip_code_ws(inner) + "}")
            i = j
            continue
        out.append(c)
        i += 1
    return "".join(out)


def tokenize(src: str) -> list[str]:
    """Return the meaningful token stream of a JS/TS source string."""
    tokens: list[str] = []
    i = 0
    n = len(src)
    prev_significant = ""  # last emitted token, used for regex disambiguation

    while i < n:
        ch = src[i]

        # Whitespace (incl. BOM / line separators) is insignificant.
        if ch.isspace() or ch == "\ufeff":
            i += 1
            continue

        # Line comment.
        if ch == "/" and i + 1 < n and src[i + 1] == "/":
            i += 2
            while i < n and src[i] not in "\n\r":
                i += 1
            continue

        # Block comment.
        if ch == "/" and i + 1 < n and src[i + 1] == "*":
            i += 2
            while i + 1 < n and not (src[i] == "*" and src[i + 1] == "/"):
                i += 1
            i += 2
            continue

        # String literal (single or double quote).
        if ch in ("'", '"'):
            quote = ch
            j = i + 1
            while j < n:
                if src[j] == "\\":
                    j += 2
                    continue
                if src[j] == quote:
                    j += 1
                    break
                if src[j] in "\n\r":
                    break  # unterminated; stop at newline defensively
                j += 1
            tokens.append(src[i:j])
            prev_significant = tokens[-1]
            i = j
            continue

        # Template literal: keep the whole thing as one token, honouring ${...}
        # nesting so that a backtick inside an interpolation does not end it.
        if ch == "`":
            j = i + 1
            depth = 0
            while j < n:
                c = src[j]
                if c == "\\":
                    j += 2
                    continue
                if depth == 0 and c == "`":
                    j += 1
                    break
                if c == "$" and j + 1 < n and src[j + 1] == "{":
                    depth += 1
                    j += 2
                    continue
                if depth > 0 and c == "}":
                    depth -= 1
                    j += 1
                    continue
                j += 1
            # Normalize whitespace inside ${...} interpolations: tsc re-prints
            # binary operators with spaces (``${a||0}`` -> ``${a || 0}``), which
            # would otherwise register as a bogus token difference. Literal text
            # outside ``${}`` keeps its whitespace — it is rendered to the DOM.
            tok = _normalize_template(src[i:j])
            tokens.append(tok)
            prev_significant = tok
            i = j
            continue

        # Identifier / keyword.
        if _is_ident_start(ch):
            j = i
            while j < n and _is_ident_part(src[j]):
                j += 1
            tok = src[i:j]
            tokens.append(tok)
            prev_significant = tok
            i = j
            continue

        # Number literal (incl. hex/oct/bin/float/exponent/bigint separators).
        if ch.isdigit() or (ch == "." and i + 1 < n and src[i + 1].isdigit()):
            j = i
            while j < n and (src[j].isalnum() or src[j] in "._"):
                j += 1
            tok = src[i:j]
            tokens.append(tok)
            prev_significant = tok
            i = j
            continue

        # Regex literal vs. division disambiguation.
        if ch == "/":
            starts_regex = (
                prev_significant == ""
                or prev_significant in _REGEX_PRECEDERS
                or (not prev_significant[-1:].isalnum() and prev_significant[-1:] not in "_$)]}")
            )
            if starts_regex:
                j = i + 1
                in_class = False
                while j < n:
                    c = src[j]
                    if c == "\\":
                        j += 2
                        continue
                    if c == "[":
                        in_class = True
                    elif c == "]":
                        in_class = False
                    elif c == "/" and not in_class:
                        j += 1
                        break
                    elif c in "\n\r":
                        break  # not actually a regex; bail out
                    j += 1
                while j < n and src[j].isalpha():  # flags
                    j += 1
                tok = src[i:j]
                tokens.append(tok)
                prev_significant = tok
                i = j
                continue

        # Operators / punctuation (greedy longest match).
        for op in _OPERATORS:
            if src.startswith(op, i):
                tokens.append(op)
                prev_significant = op
                i += len(op)
                break
        else:
            # Unknown byte; emit as-is so mismatch is visible rather than lost.
            tokens.append(ch)
            prev_significant = ch
            i += 1

    return tokens


def main(argv: list[str]) -> int:
    if len(argv) < 3:
        print("usage: verify_tokens.py <baseline.js> <candidate.js> [--json out]")
        return 2
    base_path = Path(argv[1])
    cand_path = Path(argv[2])
    json_out: Path | None = None
    if "--json" in argv:
        idx = argv.index("--json")
        if idx + 1 < len(argv):
            json_out = Path(argv[idx + 1])

    base = base_path.read_text(encoding="utf-8", errors="replace")
    cand = cand_path.read_text(encoding="utf-8", errors="replace")

    tb = tokenize(base)
    tc = tokenize(cand)

    diffs: list[dict[str, object]] = []
    limit = min(len(tb), len(tc))
    for k in range(limit):
        if tb[k] != tc[k]:
            diffs.append({"index": k, "baseline": tb[k], "candidate": tc[k]})
            if len(diffs) >= 25:
                break

    equal = len(tb) == len(tc) and not diffs
    result = {
        "baseline": str(base_path),
        "candidate": str(cand_path),
        "baseline_token_count": len(tb),
        "candidate_token_count": len(tc),
        "equal": equal,
        "first_diffs": diffs,
    }

    report = (
        f"equal={equal}\n"
        f"baseline_tokens={len(tb)} candidate_tokens={len(tc)}\n"
        f"diff_count_shown={len(diffs)}\n"
    )
    if diffs:
        report += "differences (index, baseline, candidate):\n"
        for d in diffs:
            report += f"  [{d['index']}] {d['baseline']!r} != {d['candidate']!r}\n"

    if json_out is not None:
        json_out.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    out_path = Path(__file__).with_name("_verify_tokens.out.txt")
    out_path.write_text(report, encoding="utf-8")
    print(report)
    return 0 if equal else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
