"""M4-1-PUBLIC-MAIN-08: the shipped era map folder holds exactly the allowlisted files, byte for byte.

    python tools/check_public_maps.py            # check assets/maps/history against ALLOWLIST.sha256
    python tools/check_public_maps.py --write    # (developer) re-pin after replacing a file on purpose
    python tools/check_public_maps.py --staging <dir>  # check a packaged/staged tree (e.g. dist/.../_internal)

The allowlist pins every data file (relative path, SHA-256). ATTRIBUTION.md and the allowlist itself are the
only other files allowed. Anything else (review ZIPs, reports, images, local paths) fails the check.
"""

from __future__ import annotations

import argparse
import hashlib
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REL = Path("assets") / "maps" / "history"
ALLOW = "ALLOWLIST.sha256"
EXTRA = {"ATTRIBUTION.md", ALLOW}


def sha(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def files(folder: Path) -> list[str]:
    return sorted(p.relative_to(folder).as_posix() for p in folder.rglob("*") if p.is_file())


def read_allow(folder: Path) -> dict[str, str]:
    out = {}
    for ln in (folder / ALLOW).read_text(encoding="utf-8").splitlines():
        if ln.strip() and not ln.startswith("#"):
            h, name = ln.split(None, 1)
            out[name.strip()] = h
    return out


def check(folder: Path) -> list[str]:
    if not folder.is_dir():
        return [f"{folder}: missing"]
    allow = read_allow(folder)
    have = files(folder)
    errs = [f"not allowlisted: {f}" for f in have if f not in allow and f not in EXTRA]
    errs += [f"missing: {f}" for f in allow if f not in have]
    errs += [f"sha256 differs: {f}" for f in allow if f in have and sha(folder / f) != allow[f]]
    return errs


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--write", action="store_true")
    ap.add_argument("--staging", type=Path, help="root of a staged/packaged tree that contains assets/maps/history")
    a = ap.parse_args(argv)
    folder = (a.staging / REL) if a.staging else ROOT / REL
    if a.write:
        rows = [f"{sha(folder / f)}  {f}" for f in files(folder) if f not in EXTRA]
        (folder / ALLOW).write_text("# exact SHA-256 of every shipped era map file (tools/check_public_maps.py)\n"
                                    + "\n".join(rows) + "\n", encoding="utf-8")
        print(f"pinned {len(rows)} files")
        return 0
    errs = check(folder)
    for e in errs:
        print("FAIL", e)
    n = len(read_allow(folder)) if (folder / ALLOW).is_file() else 0
    print(f"{folder}: {n} allowlisted files, {len(errs)} problems")
    return 1 if errs else 0


if __name__ == "__main__":
    raise SystemExit(main())
