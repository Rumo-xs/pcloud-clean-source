"""Pre-migration baseline archiver — build-time safety gate (permanent tool).

Purpose
-------
Make pre-migration baseline archiving a **hard build gate** instead of an act of
human diligence. Before ``tsc`` overwrites ``frontend/web/js/*.js`` with a
compiled artifact, the *pristine on-disk bytes* of every file that is about to be
overwritten must already exist in
``deliverables/software-company/ts-migration-baseline/pre-migration-originals/``
as ``_orig_<basename>.js`` (and be registered in ``MANIFEST.json``).

Rationale (root cause)
----------------------
The T2 batch lost 3 files' pre-migration originals because *archiving was only
mentioned in the work order* and nothing enforced it. With ~27,000 lines still
to migrate (T3..T7), the same omission would recur. This gate removes the human
from the critical path: if a pristine target is about to be overwritten and no
baseline exists, the build **aborts** (exit != 0) before any byte is lost.

What "will be overwritten" means (rigorous definition)
------------------------------------------------------
``tsconfig.json`` uses ``include: ["ts/**/*.ts"]``, ``rootDir: "ts"``,
``outDir: "../frontend/web/js"``. For every non-declaration ``.ts`` file under
``frontend_src/ts/`` that is **not** excluded, ``tsc`` emits exactly one file at
``frontend/web/js/<same-relative-path>.js``. ``.d.ts`` files emit nothing, and
``ts/theme/**`` is excluded (see ``check_theme_guard.py`` / README #10).

Therefore the overwrite set is **exactly**::

    { frontend/web/js/<rel>.js :  frontend_src/ts/<rel>.ts exists,
                                  <rel> is not under ts/theme/**,
                                  <rel>.ts is not a *.d.ts }

This was verified empirically against ``tsc --listFiles``: the set derived from a
directory scan is *identical* to tsc's actual program (post-exclude). Hence this
tool does **not** need to invoke ``tsc`` — it is pure, fast, and side-effect free.

Chicken-and-egg question (answered)
-----------------------------------
Q: if the gate derives "this batch's targets" from the ``.ts`` include set, a file
that has not yet been written as ``.ts`` is absent from the set — so the gate
cannot catch its *first* migration. Real?

A: **No** — not for the overwrite semantics. A file that is not yet ``.ts`` is
also **not going to be overwritten** by this compile (tsc only emits for included
``.ts``). The dangerous moment is *after* ``ts/<rel>.ts`` is created and the
compile is about to run: at that instant ``ts/<rel>.ts`` **does** exist, so it
**is** in the target set and the pristine ``.js`` **is** snapshotted before the
overwrite. The T2 loss was not caused by a detection blind spot — it was caused
by the *absence of any gate at all*. This tool closes that gap.

(An *explicit*-target escape hatch via ``--target`` / ``--manifest`` is provided
for files that must be archived out of band, e.g. a target whose ``.ts`` is
introduced later in a separate step.)

Idempotence & safety
--------------------
- A target is skipped when ``_orig_<base>`` already exists **and** its sha256
  matches the current disk bytes (no rewrite, no MANIFEST churn).
- When the archived copy differs from the current disk bytes, the existing
  baseline is **kept** and a warning is emitted: the current bytes are almost
  certainly already a compiled artifact, so re-baselining would destroy the true
  original. Overwrite only with ``--force``.
- Writes go through a temp file + atomic ``os.replace`` so a crash never leaves a
  half-written baseline.
- **Provenance guard (never record an artifact as the "original").** Before
  archiving a target that has no baseline yet, git is consulted (read-only) to
  decide whether the disk bytes can be trusted as the pre-migration original:

  ===============  ===========================================  ==================
  git state        meaning                                      default
  ===============  ===========================================  ==================
  ``clean``        tracked, matches HEAD -> pristine original    archive
  ``modified``     tracked + `` M`` -> a prior compile already   SKIP (HISTORICAL)
                   overwrote it -> disk bytes are an artifact     ``--allow-modified``
  ``untracked``    ``??`` -> cannot prove either way             SKIP (UNKNOWN)
                                                                 ``--allow-untracked``
  ``unknown``      git unavailable / error / outside repo        SKIP (UNKNOWN)
                                                                 ``--allow-untracked``
  ===============  ===========================================  ==================

  The untracked case is the subtle one: an untracked ``.js`` may be a genuine
  original *or* an already-emitted artifact, and git cannot tell us. Archiving
  it blindly would produce a **permanently-green false guard** (artifact vs
  artifact always compares token-equal), so it is skipped by default and must be
  accepted explicitly. Tracked-clean files (the normal fresh-batch case) are
  unaffected.
- ``MANIFEST.json`` is appended to (never rewritten wholesale): existing entries
  keep their exact order and formatting.

Exit codes
----------
0 = clean (everything that will be overwritten is already, or has now been,
    safely archived; and every un-provable target has been surfaced as
    HISTORICAL/UNKNOWN without being silently mis-archived)
1 = **gate failure** — a pristine target is about to be overwritten and could
    not be archived (e.g. archive dir not writable). ``build_ts.bat`` hard-aborts.
2 = usage / IO error (bad args, unreadable tsconfig, malformed MANIFEST).

Usage
-----
::

    python archive_baseline.py                    # gate: archive anything missing
    python archive_baseline.py --dry-run          # report only, write nothing
    python archive_baseline.py --force            # re-baseline even if a copy exists
    python archive_baseline.py --allow-modified   # accept modified bytes explicitly
    python archive_baseline.py --allow-untracked  # accept untracked bytes explicitly
    python archive_baseline.py --target frontend/web/js/foo.js   # exclusive scope

Environment overrides (TEST-ONLY)
---------------------------------
Two env vars relocate where baselines and their ledger are written. They exist
*only* for isolated manual/automated testing; the production path (``build_ts.bat``)
clears both before invoking this script, so a stray inherited env can never
affect a real build.

- ``PCLOUD_ARCHIVE_ORIGINALS_DIR`` — override the ``_orig_*.js`` output dir
  (default: ``deliverables/software-company/ts-migration-baseline/pre-migration-originals/``).
- ``PCLOUD_ARCHIVE_MANIFEST_PATH`` — override the ``MANIFEST.json`` ledger path
  (default: ``deliverables/software-company/ts-migration-baseline/MANIFEST.json``).

.. warning::
   Setting only ONE of the two creates a **split-brain**: the ``_orig_`` copies
   and the ledger live in different places, so a written baseline is never
   registered (an orphan). Set both, or neither. ``build_ts.bat`` clears both to
   guarantee the production path always uses the defaults.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import tempfile
from pathlib import Path

# ---------------------------------------------------------------------------
# Paths (all derived from this file's location: frontend_src/ -> repo root).
# ---------------------------------------------------------------------------
_REPO_ROOT: Path = Path(__file__).resolve().parent.parent
_FRONTEND_SRC: Path = _REPO_ROOT / "frontend_src"

TS_ROOT: Path = _FRONTEND_SRC / "ts"
JS_ROOT: Path = _REPO_ROOT / "frontend" / "web" / "js"

BASELINE_DIR: Path = (
    _REPO_ROOT / "deliverables" / "software-company" / "ts-migration-baseline"
)
# The originals dir can be overridden for testing / out-of-tree runs via the
# PCLOUD_ARCHIVE_ORIGINALS_DIR environment variable. Default is in-repo.
_ORIG_ENV: str | None = os.environ.get("PCLOUD_ARCHIVE_ORIGINALS_DIR")
ORIGINALS_DIR: Path = Path(_ORIG_ENV) if _ORIG_ENV else (BASELINE_DIR / "pre-migration-originals")
# The MANIFEST path can likewise be overridden for isolated tests via
# PCLOUD_ARCHIVE_MANIFEST_PATH, so a test run never mutates the real manifest.
_MANIFEST_ENV: str | None = os.environ.get("PCLOUD_ARCHIVE_MANIFEST_PATH")
MANIFEST_PATH: Path = (
    Path(_MANIFEST_ENV) if _MANIFEST_ENV else (BASELINE_DIR / "MANIFEST.json")
)

# Relative path (under ts/) of the permanently-excluded ESM subsystem.
EXCLUDED_PREFIXES: tuple[str, ...] = ("theme/",)


def sha256_of(path: Path) -> str:
    """Return the lowercase hex sha256 digest of *path* (streamed, binary)."""
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def archive_name_for(target: Path) -> str:
    """Return the ``_orig_*`` basename that protects *target*.

    Why this is not simply ``_orig_<basename>``  (2026-10-01)
    --------------------------------------------------------
    ``ORIGINALS_DIR`` is a *flat* directory, but the JS tree has same-named
    files in several sub-directories (``player_pc/base.js``,
    ``player_mobile/base.js``, ``player_source_m/base.js`` — likewise
    ``api``/``controls``/``playlist``/``subtitles``/``init``/``xg``).  A flat
    ``_orig_<basename>`` scheme makes those collide in one slot, so the second
    directory silently reuses the first one's baseline: the archiver reports
    ``skipped`` (it never overwrites), and the caller then validates a
    ``player_mobile`` artifact against a ``player_pc`` original — a
    permanently-broken (or falsely-green) guard.

    Rule (backwards compatible, no re-archiving of existing baselines):
      - top-level file  ``frontend/web/js/i18n.js``
            -> ``_orig_i18n.js``                       (unchanged)
      - nested file     ``frontend/web/js/player_pc/base.js``
            -> ``_orig_player_pc__base.js``            (dir prefix + ``__``)

    The double underscore separates the flattened directory part from the file
    name and cannot occur in a normal JS file name, so the mapping is injective.
    """
    try:
        rel = target.resolve().relative_to(JS_ROOT.resolve())
    except ValueError:
        # Target outside the JS tree (unusual; keep the historical flat name).
        return f"_orig_{target.name}"
    parts = rel.as_posix().split("/")
    if len(parts) == 1:
        return f"_orig_{parts[0]}"          # top level: unchanged
    return f"_orig_{'__'.join(parts)}"      # nested: dir__...__file


def compute_target_set() -> list[Path]:
    """Return the ``frontend/web/js/*.js`` paths that ``tsc`` may overwrite.

    Derived from the ``.ts`` sources on disk (proven identical to the tsc
    program set — see module docstring). Sorted for stable output.
    """
    if not TS_ROOT.is_dir():
        raise FileNotFoundError(f"TS source root not found: {TS_ROOT}")

    targets: list[Path] = []
    for ts_path in sorted(TS_ROOT.rglob("*.ts")):
        if ts_path.name.endswith(".d.ts"):
            continue  # declaration files emit no JS
        rel = ts_path.relative_to(TS_ROOT).as_posix()  # e.g. "filter/ui.ts"
        rel_noext = rel[: -len(".ts")]                 # e.g. "filter/ui"
        if any(rel_noext.startswith(p) for p in EXCLUDED_PREFIXES):
            continue  # permanently-excluded subsystem (theme/)
        targets.append(JS_ROOT / f"{rel_noext}.js")
    return targets


def read_manifest() -> dict:
    """Load MANIFEST.json as a dict; raise on malformed JSON."""
    if not MANIFEST_PATH.is_file():
        raise FileNotFoundError(
            f"MANIFEST not found: {MANIFEST_PATH} "
            f"(parent dir missing, or path is a directory)"
        )
    with MANIFEST_PATH.open("r", encoding="utf-8") as fh:
        data = json.load(fh)
    if not isinstance(data, dict) or "entries" not in data:
        raise ValueError(f"MANIFEST schema unexpected (no 'entries'): {MANIFEST_PATH}")
    return data


def manifest_has_orig(manifest: dict, archive_name: str, sha256: str) -> bool:
    """True when an ``orig`` entry for *archive_name* with *sha256* exists."""
    for entry in manifest.get("entries", []):
        if (
            isinstance(entry, dict)
            and entry.get("kind") == "orig"
            and entry.get("src") == archive_name
            and entry.get("sha256") == sha256
        ):
            return True
    return False


def manifest_registers_basename(manifest: dict, archive_name: str) -> bool:
    """True when any ``orig`` entry references *archive_name* (any sha256)."""
    return any(
        isinstance(e, dict) and e.get("kind") == "orig" and e.get("src") == archive_name
        for e in manifest.get("entries", [])
    )


def _atomic_write_bytes(dest: Path, data: bytes) -> None:
    """Write *data* to *dest* atomically (temp file in same dir + os.replace)."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=str(dest.parent), prefix=".tmp_", suffix=".part")
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_name, dest)
    except BaseException:
        # Clean up the temp file on any failure; never leave a partial baseline.
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def append_manifest_entry(archive_name: str, nbytes: int, sha256: str) -> None:
    """Append one ``orig`` entry to MANIFEST.json, preserving everything else.

    The file is re-serialised with ``json.dumps(indent=2)`` (matching the
    existing on-disk style) after appending, and written atomically. Existing
    entries keep their order and content verbatim.
    """
    data = read_manifest()
    entries = data.setdefault("entries", [])
    entries.append(
        {"src": archive_name, "kind": "orig", "bytes": nbytes, "sha256": sha256}
    )
    # Keep counts in sync when the counter block is present (best-effort).
    counts = data.get("counts", {})
    if isinstance(counts, dict):
        orig_count = sum(
            1 for e in entries if isinstance(e, dict) and e.get("kind") == "orig"
        )
        counts["originals"] = orig_count
        counts["manifest_entries"] = len(entries)

    text = json.dumps(data, ensure_ascii=False, indent=2)
    # Match the existing MANIFEST.json byte convention exactly: CRLF line
    # endings (the file is Windows-authored) and NO trailing newline after the
    # final `}`. Writing via normal text mode would append a trailing newline
    # and/or rely on platform translation; we control the bytes directly.
    payload = text.replace("\n", "\r\n").encode("utf-8")
    _atomic_write_bytes(MANIFEST_PATH, payload)


def _git_state(target: Path) -> str:
    """Classify *target*'s git working-tree state (read-only).

    Returns one of:

    - ``"modified"``  — tracked and ``git status`` reports it changed (`` M``).
      A prior compile already overwrote it -> the disk bytes are a tsc
      artifact, **not** the original. (Confident.)
    - ``"clean"``     — tracked with no diff -> the disk bytes still match the
      committed version, i.e. a genuine pristine original. (Confident.)
    - ``"untracked"`` — not tracked by git (``?? ``). We **cannot** prove
      whether the current bytes are the pre-migration original or an already
      emitted artifact. Treated as **UNKNOWN** and *not* auto-archived by
      default (see ``--allow-untracked``).
    - ``"unknown"``   — git is unavailable / errored / path outside the repo.
      Also treated conservatively (see below).

    Why this matters
    ----------------
    The gate must never record an artifact as the "original": that would create
    a permanently-green *fake* guard (artifact vs artifact always compares
    token-equal). The dangerous quadrant is "no baseline + file already
    overwritten". Git's ``M`` flag reliably identifies tracked-and-overwritten
    files, but says **nothing** about untracked ones — an untracked ``.js`` may
    equally be pristine or already emitted. Hence untracked is surfaced
    explicitly rather than silently assumed pristine.
    """
    import subprocess

    try:
        rel = target.resolve().relative_to(_REPO_ROOT).as_posix()
    except ValueError:
        return "unknown"
    try:
        proc = subprocess.run(
            ["git", "-C", str(_REPO_ROOT), "status", "--porcelain", "--", rel],
            capture_output=True,
            text=True,
            timeout=30,
        )
    except (OSError, subprocess.SubprocessError):
        return "unknown"
    if proc.returncode != 0:
        return "unknown"
    out = proc.stdout.strip()
    if not out:
        # Nothing reported for this path. Distinguish "tracked & unchanged"
        # (clean) from "not tracked at all" (untracked) via needs-a-tracked-check.
        try:
            tracked = subprocess.run(
                ["git", "-C", str(_REPO_ROOT), "ls-files", "--error-unmatch", "--", rel],
                capture_output=True,
                text=True,
                timeout=30,
            )
        except (OSError, subprocess.SubprocessError):
            return "unknown"
        return "clean" if tracked.returncode == 0 else "untracked"
    # Porcelain format: "XY <path>". '??' means untracked; anything else means
    # the path deviates from HEAD in some way (modified/add/delete/rename) ->
    # treat as "modified" (conservative: never auto-archive).
    status = out[:2]
    if status == "??":
        return "untracked"
    return "modified"


def _archive_one(
    target: Path,
    *,
    force: bool,
    dry_run: bool,
    allow_modified: bool = False,
    allow_untracked: bool = False,
) -> tuple[str, str]:
    """Archive a single target if needed.

    Returns ``(status, message)`` where *status* is one of
    ``"archived"`` / ``"skipped"`` / ``"historical"`` / ``"unknown"`` /
    ``"error"``.
    """
    if not target.is_file():
        # Nothing on disk to archive: tsc will simply create the artifact.
        return "skipped", f"{target.name}: no on-disk .js (nothing to archive)"

    archive_name = archive_name_for(target)
    archive_path = ORIGINALS_DIR / archive_name
    disk_sha = sha256_of(target)
    disk_bytes = target.stat().st_size

    # Case 1: a baseline already exists -> the original is already protected.
    #   (a) baseline == disk : nothing has overwritten it yet.
    #   (b) baseline != disk : the expected steady state *after* a successful
    #       migration (baseline = pristine original, disk = tsc artifact). This
    #       is NOT an anomaly; we simply leave the true original untouched.
    # Either way the correct action is "skip" — never overwrite the original.
    if archive_path.is_file() and not force:
        existing_sha = sha256_of(archive_path)
        if existing_sha == disk_sha:
            return "skipped", (
                f"{target.name}: already archived & identical "
                f"(sha256={disk_sha[:12]}…)"
            )
        return "skipped", (
            f"{target.name}: already archived (original preserved; "
            f"disk differs = post-migration artifact)"
        )

    # Case 2: no baseline yet. We must decide whether the current disk bytes are
    # a pristine original (safe to archive) or an already-emitted artifact
    # (unsafe: archiving it builds a permanently-green false guard). Only git
    # can tell us, and only for *tracked* files.
    if not force:
        state = _git_state(target)
        if state == "modified" and not allow_modified:
            return "historical", (
                f"{target.name}: SKIPPED — no baseline and file is already "
                f"modified (previously migrated); disk bytes are a tsc artifact, "
                f"not the original. Recover via git, or pass --allow-modified to "
                f"accept the current bytes explicitly."
            )
        if state == "untracked" and not allow_untracked:
            return "unknown", (
                f"{target.name}: SKIPPED — no baseline and file is UNTRACKED by "
                f"git; cannot prove it is the pre-migration original (it may "
                f"already be a tsc artifact). Add it to git first, or pass "
                f"--allow-untracked to accept the current bytes explicitly."
            )
        # Both "untracked" (above) and "unknown" (here) share one contract: we
        # cannot prove the current disk bytes are the pre-migration original, so
        # the target is reported as UNKNOWN and skipped unless the operator
        # explicitly accepts the bytes with --allow-untracked. --allow-modified
        # does NOT apply here; it only covers the "modified" branch above.
        if state == "unknown" and not allow_untracked:
            return "unknown", (
                f"{target.name}: SKIPPED — no baseline and git state is UNKNOWN "
                f"(git unavailable, error, or path outside repo); cannot prove "
                f"the file is the pre-migration original (it may already be a "
                f"tsc artifact). Pass --allow-untracked to accept the current "
                f"bytes explicitly."
            )

    if dry_run:
        return "archived", (
            f"{target.name}: WOULD archive -> {archive_name} "
            f"(bytes={disk_bytes}, sha256={disk_sha[:12]}…)"
        )

    # Write the baseline atomically, then register it. These are two separate
    # files, so the pair is NOT a single atomic transaction: if we create the
    # ``_orig_`` copy but then fail to register it in MANIFEST, the copy would
    # be an orphan (disk has a baseline yet the ledger does not). To keep the
    # invariant "all-or-nothing", remember whether THIS call created the
    # ``_orig_`` and, on any failure of the manifest step, remove it again.
    data = target.read_bytes()
    archive_pre_existed = archive_path.exists()
    try:
        _atomic_write_bytes(archive_path, data)
        # Only append a MANIFEST entry when this exact (name, sha) is missing.
        manifest = read_manifest()
        if not manifest_has_orig(manifest, archive_name, disk_sha):
            if manifest_registers_basename(manifest, archive_name):
                # A different sha is already registered for this basename: this
                # is a re-baseline (--force). Append the new record too so the
                # history is lossless.
                append_manifest_entry(archive_name, disk_bytes, disk_sha)
            else:
                append_manifest_entry(archive_name, disk_bytes, disk_sha)
    except Exception as exc:  # noqa: BLE001 - compensate, then report uniformly
        # Compensation: if we just created the ``_orig_`` copy in this call and
        # the manifest step failed, drop it so no orphan baseline survives.
        # Never remove a pre-existing baseline belonging to another sha, and
        # never let a cleanup failure mask the original exception.
        if not archive_pre_existed:
            try:
                if archive_path.exists() and sha256_of(archive_path) == disk_sha:
                    archive_path.unlink()
            except OSError:
                pass
        return "error", f"{target.name}: FAILED to archive ({exc})"

    return "archived", (
        f"{target.name}: archived -> {archive_name} "
        f"(bytes={disk_bytes}, sha256={disk_sha[:12]}…)"
    )


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(
        description="Archive pre-migration baselines before tsc overwrites them.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="report what would happen; write nothing",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="re-baseline even when an archived copy already exists",
    )
    parser.add_argument(
        "--target",
        action="append",
        default=[],
        metavar="REL_JS",
        help="explicit, exclusive scope (repo-relative path e.g. "
        "frontend/web/js/foo.js); repeatable. When given, ONLY these targets "
        "are considered (the auto-derived set is ignored).",
    )
    parser.add_argument(
        "--allow-modified",
        action="store_true",
        help="also archive a target that git reports as already modified (i.e. "
        "accept the current disk bytes as the baseline even though they are "
        "likely a prior compile artifact). Off by default to protect the "
        "original.",
    )
    parser.add_argument(
        "--allow-untracked",
        action="store_true",
        help="also archive a target that git reports as UNTRACKED, or whose git "
        "state is UNKNOWN (git unavailable/error, or path outside the repo). "
        "Both routes are reported as UNKNOWN and are governed by this single "
        "flag. Off by default: such a .js cannot be proven to be the "
        "pre-migration original (it may already be a tsc artifact), so "
        "archiving it could create a permanently-green false guard. NOTE: "
        "--allow-modified does NOT accept these cases.",
    )
    args = parser.parse_args(argv[1:])

    if args.target:
        # Explicit, exclusive scope: only the named targets.
        targets = []
        seen: set[Path] = set()
        for rel in args.target:
            p = (_REPO_ROOT / rel).resolve()
            if p not in seen:
                targets.append(p)
                seen.add(p)
    else:
        try:
            targets = compute_target_set()
        except (FileNotFoundError, ValueError) as exc:
            print(f"[FAIL] archive gate: cannot compute target set: {exc}")
            return 2

    print("=" * 72)
    print("[archive] pre-migration baseline gate")
    print(f"[archive] target set: {len(targets)} file(s) that tsc may overwrite")
    # ORIGINALS_DIR is normally inside the repo, but the env override may point
    # elsewhere; never let a cosmetic banner crash the gate.
    try:
        originals_display = ORIGINALS_DIR.relative_to(_REPO_ROOT)
    except ValueError:
        originals_display = ORIGINALS_DIR
    print(f"[archive] originals dir: {originals_display}")
    print("=" * 72)

    archived: list[str] = []
    skipped: list[str] = []
    historical: list[str] = []
    unknown: list[str] = []
    errors: list[str] = []

    for target in targets:
        status, message = _archive_one(
            target,
            force=args.force,
            dry_run=args.dry_run,
            allow_modified=args.allow_modified,
            allow_untracked=args.allow_untracked,
        )
        if status == "archived":
            archived.append(message)
        elif status == "skipped":
            skipped.append(message)
        elif status == "historical":
            historical.append(message)
        elif status == "unknown":
            unknown.append(message)
        else:
            errors.append(message)

    def _dump(title: str, items: list[str]) -> None:
        if not items:
            return
        print(f"\n--- {title} ({len(items)}) ---")
        for line in items:
            print(f"  {line}")

    _dump("ARCHIVED", archived)
    _dump("SKIPPED (already archived)", skipped)
    _dump("HISTORICAL (already migrated, no baseline; not auto-archived)", historical)
    _dump("UNKNOWN (untracked/indeterminate; not auto-archived)", unknown)
    _dump("ERRORS", errors)

    print()
    if errors:
        print("=" * 72)
        print("[FAIL] ARCHIVE GATE TRIGGERED — baseline missing and could not be saved")
        print("=" * 72)
        for line in errors:
            print(f"  - {line}")
        print()
        print("  A pristine target is about to be overwritten by tsc with no")
        print("  baseline. Fix the cause (e.g. make the archive dir writable) and")
        print("  re-run; the build has been aborted to avoid losing the original.")
        print("  See frontend_src/README.md hard-constraint #11.")
        print("=" * 72)
        return 1

    verb = "would archive" if args.dry_run else "archived"
    print(
        f"[OK] archive gate: {len(archived)} {verb}, "
        f"{len(skipped)} skipped, "
        f"{len(historical)} historical-skipped, "
        f"{len(unknown)} unknown-skipped, "
        f"0 errors."
    )
    if historical:
        print(
            "     NOTE: historical targets above have no baseline and are already "
            "modified. They do not fail the build, but their pre-migration "
            "originals must be recovered from git (or accepted via "
            "--allow-modified) to keep token-equivalence verification possible."
        )
    if unknown:
        print(
            "     NOTE: UNKNOWN targets above have no baseline and are not "
            "provably the pre-migration original (untracked by git, or git state "
            "indeterminate). They were NOT auto-archived to avoid recording a "
            "tsc artifact as the original (a permanently-green false guard). "
            "Add them to git, or pass --allow-untracked to accept the current "
            "bytes explicitly."
        )
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
