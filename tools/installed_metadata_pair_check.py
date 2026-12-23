#!/usr/bin/env python3
"""Raw-byte proof that an installed (or staged) S32 metadata pair is exactly the committed pair (metadata acceptance).

    python tools/installed_metadata_pair_check.py <folder> [--commit <rev>] [--stage-manifest <file>] [--json <out>]

<folder> is an install folder or a portable folder (the pair is under _internal/assets/sky), a dist folder, or a staging
folder (assets/sky). For each of the two files it reads the raw bytes only, never re-serialises JSON, and compares:
  * size, SHA-256 and the git blob id (SHA-1 of "blob <size>\\0" + bytes) with the blob of the same path at --commit
    (default HEAD) in this repository, read with `git cat-file`; a CRLF or BOM copy therefore never matches;
  * SHA-256 with the pin in build/release_assets_policy.json at that commit;
  * SHA-256 and size with STAGE_MANIFEST.json (default: next to the folder's EXE or in it), whose source_commit must be
    the commit itself;
  * the manifest's catalogue.sha256 field (read, not rewritten) with the installed catalogue's SHA-256.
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
PAIR = ("assets/sky/s32_source_catalog.json", "assets/sky/s32_ext_manifest.json")
GROUP = {"assets/sky/s32_source_catalog.json": "s32-source-catalog", "assets/sky/s32_ext_manifest.json": "s32-ext-manifest"}


def git(*args: str, binary: bool = False):
    out = subprocess.run(["git", "-C", str(ROOT), *args], capture_output=True, check=True)
    return out.stdout if binary else out.stdout.decode("utf-8").strip()


def blob_id(raw: bytes) -> str:
    return hashlib.sha1(b"blob %d\0" % len(raw) + raw).hexdigest()  # noqa: S324 - git's object id, compared only


def find_pair_root(folder: Path) -> Path | None:
    for base in (folder / "_internal", folder):
        if all((base / p).is_file() for p in PAIR):
            return base
    return None


def find_stage_manifest(folder: Path, pair_root: Path) -> Path | None:
    for c in (folder / "STAGE_MANIFEST.json", pair_root / "STAGE_MANIFEST.json"):
        if c.is_file():
            return c
    return None


def check(folder: Path, commit: str = "HEAD", stage_manifest: Path | None = None) -> dict:
    pair_root = find_pair_root(folder)
    if pair_root is None:
        return {"usable": False, "problems": ["the S32 pair is not in this folder (looked in _internal/assets/sky and assets/sky)"]}
    sha = git("rev-parse", "--verify", f"{commit}^{{commit}}")
    policy = json.loads(git("cat-file", "blob", f"{sha}:build/release_assets_policy.json", binary=True))
    pins = {g["id"]: g.get("sha256") for g in policy["groups"]}
    sm_path = stage_manifest or find_stage_manifest(folder, pair_root)
    sm = json.loads(sm_path.read_bytes()) if sm_path else None
    listed = {f["path"]: f for f in sm["files"]} if sm else {}
    problems: list[str] = []
    files = {}
    if sm is None:
        problems.append("STAGE_MANIFEST.json not found")
    elif sm.get("source_commit") != sha:
        problems.append(f"STAGE_MANIFEST source_commit {sm.get('source_commit')} is not the commit {sha}")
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
    return {"usable": True, "commit": sha, "pair_root": pair_root.relative_to(folder).as_posix() or ".",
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
