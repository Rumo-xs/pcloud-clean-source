"""Regression suite for verify_tokens._normalize_template / tokenize.

Permanent tool test (keep alongside verify_tokens.py).

Origin (2026-10-01, QA-13 on T3-7):
The first cut of _normalize_template erased *all* whitespace inside a
``${...}`` interpolation with ``re.sub(r"\\s+", "", inner)``. That also ate the
whitespace *inside nested string literals*, so
    ``${fn('a b')}``  vs  ``${fn('a  b')}``
compared equal even though the two strings differ. String content is semantic.
The fix is _strip_code_ws(): drop whitespace only outside nested strings/comments.

The two cases marked [QA-13] below are exactly the ones QA used to prove the bug;
they must stay in the suite so the blind spot can never come back.

Usage:  python _test_verify_tokens.py     (exit 0 = all pass, 1 = failures)
"""
from __future__ import annotations

import sys

import verify_tokens as vt

# (label, raw_a, raw_b, expected_equal)
# expected_equal describes what the TOKENIZER should decide: "do these two
# source strings have the same meaningful token stream?"
CASES: list[tuple[str, str, str, bool]] = [
    # ---- interpolation whitespace = reflow noise => equal ----
    ("[reflow] ${a||0} vs ${a || 0}",
     "`x${a||0}y`", "`x${a || 0}y`", True),
    ("[reflow] ${g(a)+k} vs ${g(a) + k}",
     "`${g(a)+k}`", "`${g(a) + k}`", True),
    ("[reflow] nested object spacing",
     "`${f({a:1,b:2})}`", "`${f({ a: 1, b: 2 })}`", True),
    ("[reflow] multi-interpolation",
     "`${a||0}-${b&&1}`", "`${a || 0}-${b && 1}`", True),
    ("[reflow] nested ${} inside ${}",
     "`${fn(`${a||0}`)}`", "`${fn(`${a || 0}`)}`", True),

    # ---- string literal content inside interpolation => NOT equal ----
    ("[QA-13] ${fn('a b')} vs ${fn('a  b')}",
     "`${fn('a b')}`", "`${fn('a  b')}`", False),
    ("[QA-13] ${g(\"hi there\")} vs ${g(\"hi  there\")}",
     "`${g(\"hi there\")}`", "`${g(\"hi  there\")}`", False),
    ("[content] ${x+'a b'} vs ${x+'ab'}",
     "`${x+'a b'}`", "`${x+'ab'}`", False),
    ("[content] real DOM string (favorites_inline pattern)",
     "`${'<img src=\"/icons/ic_package.svg\" alt=\"\" class=\"icon-sm\">'}`",
     "`${'<img src=\"/icons/ic_package.svg\" alt=\"\" class=\"icon-sm\"/>'}`",
     False),

    # ---- literal text outside ${} => NOT equal ----
    ("[literal] text whitespace differs",
     "`a b`", "`a  b`", False),
    ("[literal] text char differs",
     "`a b`", "`ab`", False),
    ("[literal] literal ws + interp reflow mixed => NOT equal",
     "`a  b${x||0}`", "`a b${x || 0}`", False),

    # ---- interpolation code semantics => NOT equal ----
    ("[semantic] 0 -> 1",
     "`${a||0}`", "`${a||1}`", False),
    ("[semantic] + -> -",
     "`${g(a)+k}`", "`${g(a)-k}`", False),
    ("[semantic] || -> &&",
     "`${a||b}`", "`${a&&b}`", False),
    ("[semantic] identifier rename",
     "`${targetName}`", "`${targetNames}`", False),

    # ---- non-template sanity ----
    ("[plain] string literal whitespace differs",
     "var s = 'a b';", "var s = 'a  b';", False),
    ("[plain] comment differences ignored",
     "var a = 1; // one", "var a = 1; /* two */", True),
]


def main() -> int:
    failures: list[str] = []
    for label, a, b, expected in CASES:
        ta = vt.tokenize(a)
        tb = vt.tokenize(b)
        got = (ta == tb)
        mark = "ok " if got == expected else "FAIL"
        if got != expected:
            failures.append(
                f"{label}\n    expected_equal={expected} got={got}\n"
                f"    a={a!r}\n    b={b!r}\n    ta={ta!r}\n    tb={tb!r}"
            )
        print(f"[{mark}] {label}  (expected={expected} got={got})")

    print()
    if failures:
        print(f"=== {len(failures)} FAILURE(S) ===")
        for f in failures:
            print(f)
        return 1
    print(f"=== ALL {len(CASES)} CASES PASS ===")
    return 0


if __name__ == "__main__":
    sys.exit(main())
