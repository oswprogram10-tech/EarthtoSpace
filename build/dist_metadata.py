"""Package-metadata hygiene for a PyInstaller folder: keep developer/build paths out of what is shipped.

Why: PyInstaller copies the ``*.dist-info`` folders of the packages it bundles. pip writes ``direct_url.json`` into the dist-info of
anything installed from a local folder (``pip install -e .`` or ``pip install ./x``); that file holds the absolute path of the
developer's checkout (``file:///C:/Users/<name>/...``). It is not needed at run time and it must not be handed to players.

What this does, and only this:
  * ``direct_url.json`` files whose content is a local path / file URL / UNC path / URL with credentials are REMOVED (and their
    line is removed from the sibling ``RECORD``), because the file only exists to record where the package was installed from.
    A direct_url.json that holds a plain https URL without credentials is kept.
  * METADATA, LICENSE*, entry_points.txt, top_level.txt, WHEEL, INSTALLER, REQUESTED and every other file are left byte-identical,
    so versions, licenses and ``importlib.metadata`` lookups behave as before (a missing direct_url.json simply means "not a direct
    install", which importlib.metadata reports as None).
  * Other metadata text that merely looks like a personal path (e.g. a package's own long description) is only REPORTED
    (advisory), never edited: it is third-party content.

CLI (also used by build_windows.ps1 and CI):
    python -m build.dist_metadata scan  <dist>               # report, exit 0
    python -m build.dist_metadata apply <dist> [--report f]  # remove the leaks, prove nothing else changed, exit 1 if any remain
    python -m build.dist_metadata check <dist>               # exit 1 when a direct_url.json leak is present
Reports never contain the path itself, only its kind and the SHA-256 of the file."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path

META_SUFFIXES = (".dist-info", ".egg-info")
LEAK_PATTERNS = {
    "windows-abs-path": re.compile(r"(?<![A-Za-z0-9])[A-Za-z]:(?:\\{1,4}|/(?!/))"),
    "unc-path": re.compile(r"(?:^|[\"'\s])\\\\{1,2}[A-Za-z0-9_.$-]+\\{1,2}"),
    "unix-home-path": re.compile(r"(?:^|[\"'\s(=])(?:/home/|/Users/|/root/)[^/\s\"']+/"),
}
CREDENTIALS_URL = re.compile(r"[a-z][a-z0-9+.-]*://[^/\s\"'@]+@", re.I)
ADVISORY_SUFFIXES = {"", ".txt", ".json", ".md", ".rst", ".cfg"}
ADVISORY_NAMES = ("METADATA", "PKG-INFO", "entry_points.txt", "top_level.txt", "WHEEL", "INSTALLER", "REQUESTED", "RECORD")


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def metadata_dirs(dist: Path) -> list[Path]:
    return sorted(p for p in dist.rglob("*") if p.is_dir() and p.name.endswith(META_SUFFIXES))


def direct_url_leak(text: str) -> str | None:
    """Kind of leak in a direct_url.json body, or None when it holds nothing personal (a plain https URL)."""
    try:
        data = json.loads(text)
        url = str(data.get("url", "")) if isinstance(data, dict) else ""
    except (ValueError, AttributeError):
        data, url = None, ""
    probe = text if data is None else json.dumps(data, ensure_ascii=False)
    if url.lower().startswith("file:"):
        return "file-url"
    for kind, pat in LEAK_PATTERNS.items():
        if pat.search(probe) or pat.search(text):
            return kind
    if CREDENTIALS_URL.search(probe):
        return "url-with-credentials"
    if data is None:
        return "unparseable"  # cannot prove it is harmless
    return None


def scan(dist: Path) -> dict:
    dist = Path(dist)
    dirs = metadata_dirs(dist)
    direct, advisory, nfiles = [], [], 0
    for d in dirs:
        for p in sorted(d.rglob("*")):
            if not p.is_file():
                continue
            nfiles += 1
            rel = p.relative_to(dist).as_posix()
            if p.name == "direct_url.json":
                kind = direct_url_leak(p.read_text(encoding="utf-8", errors="replace"))
                direct.append({"path": rel, "sha256": _sha(p), "leak": kind is not None, "kind": kind})
            elif (p.name in ADVISORY_NAMES or p.name.startswith(("LICENSE", "LICENCE", "COPYING"))) and p.suffix in ADVISORY_SUFFIXES and p.stat().st_size < 4_000_000:
                text = p.read_text(encoding="utf-8", errors="replace")
                kinds = sorted(k for k, pat in LEAK_PATTERNS.items() if pat.search(text))
                if kinds:
                    advisory.append({"path": rel, "kinds": kinds})
    return {"metadata_dirs": len(dirs), "metadata_files": nfiles, "direct_url_files": direct,
            "direct_url_leaks": sum(1 for x in direct if x["leak"]), "advisory_hits": advisory}


def find_leaks(dist: Path) -> list[str]:
    """Relative paths of leaking direct_url.json files (used by the packaged self-test and by `check`)."""
    return [x["path"] for x in scan(dist)["direct_url_files"] if x["leak"]]


def _drop_record_line(record: Path, entry_rel_to_site: str) -> bool:
    raw = record.read_bytes()
    lines = raw.splitlines(keepends=True)
    keep = [ln for ln in lines if not ln.decode("utf-8", "replace").split(",", 1)[0].replace("\\", "/").endswith(entry_rel_to_site)]
    if len(keep) == len(lines):
        return False
    record.write_bytes(b"".join(keep))
    return True


def _tree(dist: Path) -> dict[str, str]:
    return {p.relative_to(dist).as_posix(): _sha(p) for p in sorted(dist.rglob("*")) if p.is_file()}


def apply(dist: Path) -> dict:
    """Remove leaking direct_url.json files; return before/after proof. Everything else must stay byte-identical."""
    dist = Path(dist)
    before_scan = scan(dist)
    before_tree = _tree(dist)
    removed = []
    for x in before_scan["direct_url_files"]:
        if not x["leak"]:
            continue
        p = dist / x["path"]
        record = p.parent / "RECORD"
        p.unlink()
        rec = _drop_record_line(record, f"{p.parent.name}/direct_url.json") if record.is_file() else False
        removed.append({"path": x["path"], "kind": x["kind"], "sha256": x["sha256"], "record_line_removed": rec})
    after_scan = scan(dist)
    after_tree = _tree(dist)
    gone = {r["path"] for r in removed}
    records = {str((dist / r["path"]).parent.relative_to(dist).as_posix()) + "/RECORD" for r in removed}
    changed = sorted(k for k in after_tree if k in before_tree and before_tree[k] != after_tree[k] and k not in records)
    added = sorted(k for k in after_tree if k not in before_tree)
    vanished = sorted(k for k in before_tree if k not in after_tree and k not in gone)
    return {"before": {k: before_scan[k] for k in ("metadata_dirs", "metadata_files", "direct_url_leaks")} | {"direct_url_files": before_scan["direct_url_files"]},
            "removed": removed,
            "after": {k: after_scan[k] for k in ("metadata_dirs", "metadata_files", "direct_url_leaks", "advisory_hits")} | {"direct_url_files": after_scan["direct_url_files"]},
            "files_before": len(before_tree), "files_after": len(after_tree),
            "other_files_changed": changed, "files_added": added, "files_vanished_unexpectedly": vanished,
            "ok": after_scan["direct_url_leaks"] == 0 and not changed and not added and not vanished
                  and len(after_tree) == len(before_tree) - len(removed)}


def _print(rep: dict) -> None:
    if "removed" in rep:
        print(f"metadata folders {rep['before']['metadata_dirs']}, metadata files {rep['before']['metadata_files']}, "
              f"files in package before {rep['files_before']} / after {rep['files_after']}")
        print(f"direct_url.json before: {len(rep['before']['direct_url_files'])} file(s), {rep['before']['direct_url_leaks']} with a local/build path")
        for r in rep["removed"]:
            print(f"  removed  {r['path']}  kind={r['kind']}  sha256={r['sha256'][:16]}  RECORD line removed={r['record_line_removed']}")
        print(f"direct_url.json after: {len(rep['after']['direct_url_files'])} file(s), {rep['after']['direct_url_leaks']} with a local/build path")
        print(f"other files changed: {len(rep['other_files_changed'])}, added: {len(rep['files_added'])}, vanished: {len(rep['files_vanished_unexpectedly'])}")
        print(f"advisory (third-party text that merely looks like a path; reported, not edited): {len(rep['after']['advisory_hits'])}")
        print("RESULT", "OK" if rep["ok"] else "FAIL")
    else:
        print(f"metadata folders {rep['metadata_dirs']}, files {rep['metadata_files']}, direct_url.json {len(rep['direct_url_files'])}, "
              f"leaking {rep['direct_url_leaks']}, advisory {len(rep['advisory_hits'])}")
        for x in rep["direct_url_files"]:
            print(f"  {'LEAK' if x['leak'] else 'ok  '} {x['path']}  kind={x['kind']}  sha256={x['sha256'][:16]}")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("mode", choices=["scan", "apply", "check"])
    ap.add_argument("dist", type=Path)
    ap.add_argument("--report", type=Path)
    a = ap.parse_args(argv)
    if not a.dist.is_dir():
        print(f"not a folder: {a.dist}", file=sys.stderr)
        return 2
    if a.mode == "apply":
        rep = apply(a.dist)
        _print(rep)
        code = 0 if rep["ok"] else 1
    else:
        rep = scan(a.dist)
        _print(rep)
        code = 1 if (a.mode == "check" and rep["direct_url_leaks"]) else 0
    if a.report:
        a.report.parent.mkdir(parents=True, exist_ok=True)
        a.report.write_text(json.dumps(rep, ensure_ascii=False, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    return code


if __name__ == "__main__":
    raise SystemExit(main())
