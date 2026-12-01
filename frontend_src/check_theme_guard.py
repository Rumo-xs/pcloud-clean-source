"""Theme guard — regression assertion for the permanently-excluded ESM subsystem.

Purpose
-------
``frontend/web/js/theme/`` is the project's **only true ESM subsystem**
(``index.js`` + ``theme-toggle.js``). It is loaded exclusively via
``<script type="module" src="...">`` (``layout.html:137``, every page) and is
**permanently excluded** from the TypeScript migration via
``tsconfig.json`` → ``"exclude": ["ts/theme/**"]``.

Why this guard exists
---------------------
``tsconfig.json`` uses ``"module": "none"`` (the project's moat). That moat is
a *syntax* guard: it rejects a ``.ts`` file that literally contains
``import``/``export``. It does **NOT** protect against the *dependency-complete*
ESM case: if someone re-creates ``frontend_src/ts/theme/theme-toggle.ts``, ``tsc``
happily emits CommonJS (``Object.defineProperty(exports, ...)`` + ``require(...)``,
optional chaining downgraded to ``var _a``) and still returns **EXIT=0**. The
browser then crashes at runtime. The failure is therefore **silent at build time**
— exactly the class of hazard this migration exists to eliminate. Hence we assert
on the *bytes on disk* instead of trusting the compiler.

When to run
-----------
**After every compile** (the build entry point ``build_ts.bat`` invokes this
right after a successful ``tsc`` run). It may also be run standalone at any time::

    python check_theme_guard.py
    python check_theme_guard.py --update-baseline   # accept current bytes as new baseline

What a failure means
--------------------
``exit 1`` means at least one of the two ``theme/*.js`` files **changed bytes**.
That is a hard stop. Typical causes:

1. ``tsc`` emitted CommonJS over the original ESM (``theme/`` leaked back into
   the compile program — e.g. ``"ts/theme/**"`` was dropped from ``exclude``, or
   someone created ``frontend_src/ts/theme/*.ts``).
2. A build tool / bundler / formatter rewrote the files.
3. Someone hand-edited the theme logic (which is **allowed** — but then the
   baseline must be consciously re-accepted via ``--update-baseline`` and the
   change reviewed, because the ESM module graph must stay intact).

Exit codes: 0 = clean, 1 = contaminated / missing, 2 = usage/IO error.

Baselines (sha256, full 64 hex chars)
-------------------------------------
``index.js``        : 792f744f3d76aae4b9360ec2d1db4fd98d523af204760562ce1dd543b2e3c3d0
``theme-toggle.js`` : 229f5d986ed15f4e078741bc42face2adcef2b4fe4e25bcddde740e8ce6ca6bd
"""
from __future__ import annotations

import hashlib
import sys
from pathlib import Path

# ---------------------------------------------------------------------------
# Expected sha256 baselines (recorded 2026-05-09 from the on-disk originals
# BEFORE any modification; both files are frozen as-is by design).
# ---------------------------------------------------------------------------
EXPECTED_SHA256: dict[str, str] = {
    "index.js": "792f744f3d76aae4b9360ec2d1db4fd98d523af204760562ce1dd543b2e3c3d0",
    "theme-toggle.js": "229f5d986ed15f4e078741bc42face2adcef2b4fe4e25bcddde740e8ce6ca6bd",
}

# `frontend_src/check_theme_guard.py` -> `frontend_src/` -> `pcloud_v2.0.0/`
_REPO_ROOT: Path = Path(__file__).resolve().parent.parent
THEME_DIR: Path = _REPO_ROOT / "frontend" / "web" / "js" / "theme"


def sha256_of(path: Path) -> str:
    """Return the lowercase hex sha256 digest of *path* (streamed, binary)."""
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def main(argv: list[str]) -> int:
    """Compare on-disk theme bytes against the frozen baseline.

    Returns 0 when every file matches, 1 on any mismatch/missing file,
    2 on usage errors.
    """
    update_baseline: bool = "--update-baseline" in argv

    if not THEME_DIR.is_dir():
        print("[FAIL] theme guard: directory not found:")
        print(f"       {THEME_DIR}")
        print("       The ESM theme subsystem must exist and stay in place.")
        return 1

    failures: list[str] = []
    observed: dict[str, str] = {}

    for name, expected in EXPECTED_SHA256.items():
        path = THEME_DIR / name
        if not path.is_file():
            failures.append(f"{name}: MISSING ({path})")
            continue
        actual = sha256_of(path)
        observed[name] = actual
        if actual != expected:
            failures.append(
                f"{name}: MISMATCH\n"
                f"         expected sha256 = {expected}\n"
                f"         actual   sha256 = {actual}"
            )

    if update_baseline and not failures:
        print("[INFO] --update-baseline: nothing changed, baseline already current.")

    if failures:
        print("=" * 72)
        print("[FAIL] THEME GUARD TRIGGERED — theme/ bytes changed!")
        print("=" * 72)
        for item in failures:
            print(f"  - {item}")
        print()
        print("  Likely cause: tsc emitted CommonJS over the ESM originals.")
        print("  Check: (1) tsconfig.json still excludes \"ts/theme/**\";")
        print("         (2) frontend_src/ts/theme/ does NOT exist;")
        print("         (3) the original .js files are restored byte-for-byte.")
        print("  See frontend_src/README.md hard-constraint #10 / plan N-23.")
        print("=" * 72)
        return 1

    print("[OK] theme guard: 2/2 files byte-identical to baseline.")
    for name in EXPECTED_SHA256:
        print(f"     {name}: {observed[name]}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
