#!/usr/bin/env python3
"""Raw-byte proof that an installed (or staged) S32 metadata pair is exactly the committed pair (metadata acceptance).

    python tools/installed_metadata_pair_check.py <folder> [--commit <rev>] [--stage-manifest <file>] [--json <out>]

<folder> is an install folder or a portable folder (the pair is under _internal/assets/sky), a dist folder, or a staging
folder (assets/sky). For each of the two files it reads the raw bytes only, never re-serialises JSON, and compares:
  * size, SHA-256 and the git blob id (SHA-1 of "blob <size>\\0" + bytes) with the blob of the same path at --commit
    (default HEAD) in this repository, read with `git cat-file`; a CRLF or BOM copy therefore never matches;
  * SHA-256 with the pin in build/release_assets_policy.json at that commit;
  * SHA-256 and size with STAGE_MANIFEST.json (default: the one next to the folder's EXE, or at the top of a staging folder;
    acceptance R3: the packaged self-test's own choice - any other copy or spelling of it anywhere in the folder is refused,
    even when identical), whose source_commit must be the commit itself;
  * the manifest's catalogue.sha256 field (read, not rewritten) with the installed catalogue's SHA-256;
  * (acceptance R2) the STAGE_MANIFEST itself: each path listed once (a later valid row never hides an earlier invalid one),
    totals and tree hash consistent, source_tree = the commit's tree, and exactly the expected file set that staging the commit
    yields (same paths, same count);
  * (acceptance R2) one canonical copy only: in an install/portable/dist folder (it has _internal/) the pair must be under
    _internal/assets/sky and nowhere else - a second copy at the top level (valid or damaged) is refused, it is never skipped.
Exit 0 = everything equal; 1 = a difference (each one listed); 2 = unusable input. No folder path is printed.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
PAIR = ("assets/sky/s32_source_catalog.json", "assets/sky/s32_ext_manifest.json")
GROUP = {"assets/sky/s32_source_catalog.json": "s32-source-catalog", "assets/sky/s32_ext_manifest.json": "s32-ext-manifest"}


def git(*args: str, binary: bool = False):
    out = subprocess.run(["git", "-C", str(ROOT), *args], capture_output=True, check=True)
    return out.stdout if binary else out.stdout.decode("utf-8").strip()


def blob_id(raw: bytes) -> str:
    return hashlib.sha1(b"blob %d\0" % len(raw) + raw).hexdigest()  # noqa: S324 - git's object id, compared only


def canonical_base(folder: Path) -> Path:
    """An install, portable or dist folder (PyInstaller onedir) keeps its data in _internal/; a staging folder is the base."""
    return folder / "_internal" if (folder / "_internal").is_dir() else folder


def find_pair_root(folder: Path) -> Path | None:
    base = canonical_base(folder)
    return base if all((base / p).is_file() for p in PAIR) else None


def twin_copies(folder: Path) -> list[str]:
    """Pair files (or their folder) outside the canonical base: refused, whatever their bytes."""
    if canonical_base(folder) == folder:
        return []
    return [p for p in PAIR if (folder / p).exists()] + (["assets/sky/"] if (folder / "assets" / "sky").is_dir() and
                                                          not any((folder / p).exists() for p in PAIR) else [])


def expected_stage_paths(commit_sha: str) -> list[str]:
    """The files staging this commit yields (tools/stage_release_assets.py: policy at the commit, content gate applied)."""
    from tools import stage_release_assets as SA

    policy = json.loads(git("cat-file", "blob", f"{commit_sha}:build/release_assets_policy.json", binary=True))
    pl = SA.plan(commit_sha, policy, ROOT)
    blobs = SA.read_blobs([sha for _, sha, _ in pl["staged"]], ROOT)
    out = []
    for path, sha, _gid in pl["staged"]:
        data, _ = SA.project_json(path, blobs[sha], policy)
        if not SA.content_gate(path, data, policy):
            out.append(path)
    return sorted(out)


def find_stage_manifest(folder: Path, pair_root: Path | None = None) -> Path | None:
    """The packaged self-test's own choice (build/installer_selftest.stage_manifest_choice): only STAGE_MANIFEST.json next to
    the EXE (or at the top of a staging folder) counts; ``pair_root`` is no longer a place to look (acceptance R3)."""
    from build.installer_selftest import stage_manifest_choice

    return stage_manifest_choice(folder)[0]


def check(folder: Path, commit: str = "HEAD", stage_manifest: Path | None = None) -> dict:
    pair_root = find_pair_root(folder)
    if pair_root is None:
        where = "_internal/assets/sky" if canonical_base(folder) != folder else "assets/sky"
        return {"usable": False, "problems": [f"the S32 pair is not at its canonical place {where}"]}
    sha = git("rev-parse", "--verify", f"{commit}^{{commit}}")
    policy = json.loads(git("cat-file", "blob", f"{sha}:build/release_assets_policy.json", binary=True))
    pins = {g["id"]: g.get("sha256") for g in policy["groups"]}
    from build.installer_selftest import manifest_problems, stage_manifest_choice

    chosen, choice_problems = stage_manifest_choice(folder)  # one canonical STAGE_MANIFEST.json; copies and aliases refused
    sm_path = stage_manifest or chosen
    sm = json.loads(sm_path.read_bytes()) if sm_path else None

    problems: list[str] = [f"second copy outside the canonical place: {t} (refused even if its bytes are valid)" for t in twin_copies(folder)]
    problems += [p for p in choice_problems if not p.startswith("STAGE_MANIFEST.json not found")]  # reported once below
    rows = [f for f in (sm or {}).get("files", []) if isinstance(f, dict)]
    listed: dict[str, dict] = {}
    for f in rows:  # the FIRST row of a path is kept; any repeat is a problem below (never silently overwritten)
        listed.setdefault(f.get("path"), f)
    files = {}
    expected: list[str] = []
    if sm is None:
        problems.append("STAGE_MANIFEST.json not found")
    else:
        problems += manifest_problems(sm)
        if sm.get("source_commit") != sha:
            problems.append(f"STAGE_MANIFEST source_commit {sm.get('source_commit')} is not the commit {sha}")
        tree = git("rev-parse", f"{sha}^{{tree}}")
        if sm.get("source_tree") != tree:
            problems.append(f"STAGE_MANIFEST source_tree {sm.get('source_tree')} is not the commit's tree {tree}")
        expected = expected_stage_paths(sha)
        got = sorted(str(f.get("path")) for f in rows)
        if got != expected:
            extra, missing = sorted(set(got) - set(expected)), sorted(set(expected) - set(got))
            problems.append(f"STAGE_MANIFEST lists {len(got)} files, staging the commit yields {len(expected)} "
                            f"(extra {extra[:3]}, missing {missing[:3]})")
    for rel in PAIR:
        raw = (pair_root / rel).read_bytes()
        committed = git("cat-file", "blob", f"{sha}:{rel}", binary=True)
        row = {"bytes": len(raw), "sha256": hashlib.sha256(raw).hexdigest(), "blob": blob_id(raw),
               "committed_blob": git("rev-parse", f"{sha}:{rel}"), "committed_bytes": len(committed),
               "committed_sha256": hashlib.sha256(committed).hexdigest(), "policy_pin": pins.get(GROUP[rel]),
               "stage_manifest_sha256": listed.get(rel, {}).get("sha256"), "stage_manifest_bytes": listed.get(rel, {}).get("bytes"),
               "crlf": raw.count(b"\r\n"), "bom": raw.startswith(b"\xef\xbb\xbf")}
        files[rel] = row
        if row["blob"] != row["committed_blob"] or raw != committed:
            problems.append(f"{rel}: installed bytes are not the committed blob ({row['blob'][:12]} vs {row['committed_blob'][:12]})")
        if row["sha256"] != row["policy_pin"]:
            problems.append(f"{rel}: SHA-256 is not the policy pin")
        if sm is not None and (row["sha256"], row["bytes"]) != (row["stage_manifest_sha256"], row["stage_manifest_bytes"]):
            problems.append(f"{rel}: not the bytes STAGE_MANIFEST.json records")
        if row["crlf"] or row["bom"]:
            problems.append(f"{rel}: CRLF {row['crlf']} / BOM {row['bom']}")
    try:
        pinned = json.loads((pair_root / PAIR[1]).read_bytes())["catalogue"]["sha256"]
    except Exception as exc:  # noqa: BLE001
        pinned = f"unreadable: {type(exc).__name__}"
    if pinned != files[PAIR[0]]["sha256"]:
        problems.append("the external manifest's catalogue.sha256 is not the installed catalogue's SHA-256")
    return {"usable": True, "commit": sha, "pair_root": pair_root.relative_to(folder).as_posix() or ".", "expected_files": len(expected),
            "stage_manifest": sm_path.name if sm_path else None, "files": files, "manifest_pins_catalogue": pinned,
            "problems": problems}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("folder", type=Path)
    ap.add_argument("--commit", default="HEAD")
    ap.add_argument("--stage-manifest", type=Path, default=None)
    ap.add_argument("--json", type=Path)
    a = ap.parse_args(argv)
    if not a.folder.is_dir():
        print("folder not found")
        return 2
    res = check(a.folder, a.commit, a.stage_manifest)
    if a.json:
        a.json.write_text(json.dumps(res, indent=1) + "\n", encoding="utf-8")
    if not res["usable"]:
        print("; ".join(res["problems"]))
        return 2
    print(f"commit {res['commit']}  pair under {res['pair_root']}  stage manifest {res['stage_manifest']}")
    for rel, r in res["files"].items():
        print(f"  {rel}: {r['bytes']} B sha256 {r['sha256']} blob {r['blob']} (committed {r['committed_blob']})")
    for p in res["problems"]:
        print(f"  DIFFERENT: {p}")
    print("RESULT " + ("OK: installed raw bytes = committed blobs = policy pins = STAGE_MANIFEST" if not res["problems"] else "DIFFERENT"))
    return 0 if not res["problems"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
