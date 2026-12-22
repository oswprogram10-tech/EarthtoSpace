"""Copy player map-theme add-ons into the per-user themes folder, on request only.

An installed build looks for player themes in ``%APPDATA%/EarthtoSpace/themes`` (``game.user_paths.themes_dir``); a source
checkout keeps using the repository's ``themes/`` folder. This tool is the one explicit, safe way to bring existing theme
packages across. It never runs by itself.

  * Default is a dry run: it prints what it would copy and changes nothing. ``--apply`` copies.
  * The source folder is never modified, moved or deleted.
  * A package whose name already exists in the destination is skipped (never overwritten, never merged).
  * Each copy is built beside the destination and renamed into place only after every file is read back with an equal
    SHA-256, so an interrupted run leaves no half-copied package under its real name.
  * Symbolic links in a package are not followed or copied; the package is reported as skipped.

Usage: python tools/migrate_user_themes.py [--from DIR] [--to DIR] [--apply] [--json]
"""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import sys
from pathlib import Path

MANIFEST_NAME = "theme.json"


def _sha(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _has_link(pkg: Path) -> bool:
    return pkg.is_symlink() or any(p.is_symlink() for p in pkg.rglob("*"))


def plan(src: Path, dst: Path) -> list[dict]:
    """One entry per package folder in ``src``: action is copy, skip-exists, skip-symlink or skip-unreadable."""
    if src.resolve() == dst.resolve() or dst.resolve().is_relative_to(src.resolve()) or src.resolve().is_relative_to(dst.resolve()):
        raise ValueError("source and destination must be different, non-nested folders")
    out: list[dict] = []
    try:
        pkgs = sorted(p for p in src.iterdir() if p.is_dir() and (p / MANIFEST_NAME).is_file())
    except OSError as exc:
        raise ValueError(f"source folder cannot be read: {exc}") from exc
    for pkg in pkgs:
        if _has_link(pkg):
            action, why = "skip-symlink", "contains a symbolic link"
        elif (dst / pkg.name).exists():
            action, why = "skip-exists", "a package with this name is already in the destination (kept as is)"
        else:
            action, why = "copy", ""
        out.append({"package": pkg.name, "action": action, "reason": why})
    return out


def apply(src: Path, dst: Path, entries: list[dict]) -> list[dict]:
    """Carry out the ``copy`` entries; returns the entries with a ``result`` (copied / failed:<reason> / not-copied)."""
    dst.mkdir(parents=True, exist_ok=True)
    done: list[dict] = []
    for e in entries:
        e = dict(e)
        if e["action"] != "copy":
            e["result"] = "not-copied"
            done.append(e)
            continue
        pkg, final = src / e["package"], dst / e["package"]
        tmp = dst / f".{e['package']}.migrating"
        try:
            if tmp.exists():
                shutil.rmtree(tmp)  # only our own leftover from an interrupted earlier run
            shutil.copytree(pkg, tmp, symlinks=False)
            for f in sorted(p for p in pkg.rglob("*") if p.is_file()):
                if _sha(f) != _sha(tmp / f.relative_to(pkg)):
                    raise OSError(f"read-back mismatch for {f.relative_to(pkg).as_posix()}")
            if final.exists():  # appeared meanwhile: never overwrite
                raise FileExistsError("destination package appeared during the copy")
            tmp.rename(final)
            e["result"] = "copied"
        except Exception as exc:  # noqa: BLE001 - report per package, keep going
            shutil.rmtree(tmp, ignore_errors=True)
            e["result"] = f"failed:{type(exc).__name__}:{exc}"
        done.append(e)
    return done


def main(argv: list[str] | None = None) -> int:
    from game.themes.loader import REPO_THEMES_DIR
    from game.user_paths import themes_dir

    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--from", dest="src", type=Path, default=REPO_THEMES_DIR, help="folder holding theme packages (default: the repository themes/)")
    ap.add_argument("--to", dest="dst", type=Path, default=None, help="destination (default: the per-user themes folder)")
    ap.add_argument("--apply", action="store_true", help="copy; without it nothing is changed")
    ap.add_argument("--json", action="store_true", help="print the result as JSON")
    args = ap.parse_args(argv)
    dst = args.dst if args.dst is not None else themes_dir()
    try:
        entries = plan(args.src, dst)
    except ValueError as exc:
        print(f"migrate_user_themes: {exc}", file=sys.stderr)
        return 2
    result = apply(args.src, dst, entries) if args.apply else entries
    if args.json:
        print(json.dumps({"applied": args.apply, "from": str(args.src), "to": str(dst), "packages": result}, ensure_ascii=False, indent=1))
    else:
        print(f"{'APPLY' if args.apply else 'DRY RUN (nothing changed)'}: {args.src} -> {dst}")
        for e in result:
            print(f"  {e['package']}: {e.get('result', e['action'])}{(' - ' + e['reason']) if e['reason'] else ''}")
        if not result:
            print("  no theme packages found")
    return 1 if any(str(e.get("result", "")).startswith("failed") for e in result) else 0


if __name__ == "__main__":
    raise SystemExit(main())
