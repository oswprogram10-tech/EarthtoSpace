"""Stage the approved, tracked assets for a packaged build, with a deterministic manifest.

What goes into the package is decided here and nowhere else:

  * Source = the blobs of one git commit (``--commit``, default HEAD), never the working folder. Untracked files,
    local edits, line-ending conversion, other developers' copies and personal files cannot get in.
  * Only paths named by a group of ``build/release_assets_policy.json`` are staged. The policy also lists what is never
    staged (3D models and NAIF/JPL kernels are NOT_APPROVED), personal or development leftovers, and names to skip.
  * A tracked file under a staging root that nothing names is UNCLASSIFIED: reported, not staged, and an error with
    ``--strict`` (the build script uses it), so a new asset needs an explicit approval line before it can ship.
  * A missing optional group is recorded and skipped (the game starts without it); a missing required group is an error.
  * A policy entry may name a JSON file whose top-level keys are cut down to an allow-list (``json_keep_keys``), for registries that
    carry development-only sections. The tracked file is never modified; the stage holds the projection and the manifest records
    the SHA-256 of the original blob next to the staged one.
  * Content gate: every staged text file is scanned for private data (absolute local paths, e-mail addresses, secret keywords,
    local addresses). A file that matches is not staged (an error with ``--strict``), whatever group approved it.
  * GLB release allowlist (P0): the files to be staged are checked against build/body_glb_release_manifest.json of the same
    commit (tools/body_glb_release_allowlist.py check_files): a model or notice that no approved entry allows is refused, and
    every allowlisted model and each of its required notices must be among them with the recorded bytes. Today nothing is
    approved, so this refuses any model or anything under assets/bodies/glb/notices/. A malformed release manifest stops it.
  * Same commit + same policy => byte-identical STAGE_MANIFEST.json and the same ``tree_sha256``; staged files get a fixed
    modification time. The manifest holds no dates, host names or absolute paths.

Usage:
  python tools/stage_release_assets.py --out dist/_stage/stable [--commit HEAD] [--strict]
  python tools/stage_release_assets.py --verify dist/_stage/stable

Exit codes: 0 ok, 1 policy violation or verification failure, 2 usage or git error.
"""

from __future__ import annotations

import argparse
import fnmatch
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path, PurePosixPath

ROOT = Path(__file__).resolve().parents[1]
POLICY_PATH = ROOT / "build" / "release_assets_policy.json"
MANIFEST_NAME = "STAGE_MANIFEST.json"
SCHEMA = "ets-stage-manifest/1"
FIXED_MTIME = 315532800  # 1980-01-01T00:00:00Z, the earliest time a zip can hold
GLB_RELEASE_MANIFEST = "build/body_glb_release_manifest.json"
GLB_IDS_TABLE = "assets/bodies/body_asset_ids.json"


class StageError(Exception):
    """A policy violation or an unusable source; the message says what to fix."""


def _git(*args: str, cwd: Path = ROOT, text: bool = True) -> str | bytes:
    try:
        r = subprocess.run(["git", *args], cwd=cwd, capture_output=True, check=True)
    except (OSError, subprocess.CalledProcessError) as exc:
        detail = exc.stderr.decode("utf-8", "replace").strip() if isinstance(exc, subprocess.CalledProcessError) and exc.stderr else str(exc)
        raise StageError(f"git {' '.join(args)} failed: {detail}") from exc
    return r.stdout.decode("utf-8") if text else r.stdout


def load_policy(path: Path = POLICY_PATH) -> dict:
    policy = json.loads(path.read_text(encoding="utf-8"))
    if policy.get("schema") != "ets-release-assets-policy/1":
        raise StageError(f"{path}: unknown policy schema {policy.get('schema')!r}")
    return policy


def _safe_path(p: str) -> str:
    pp = PurePosixPath(p)
    if not p or pp.is_absolute() or "\\" in p or ":" in pp.parts[0] or "/".join(pp.parts) != p \
            or any(part in ("", ".", "..") for part in pp.parts):
        raise StageError(f"unsafe path in the source tree: {p!r}")
    return p


def list_tree(commit: str, roots: list[str], cwd: Path = ROOT) -> list[tuple[str, str, str]]:
    """(mode, blob sha, path) of every entry under the roots at ``commit``, sorted by path."""
    out = _git("ls-tree", "-r", "-z", "--full-tree", commit, "--", *roots, cwd=cwd, text=False)
    rows = []
    for rec in out.split(b"\0"):
        if not rec:
            continue
        meta, path = rec.split(b"\t", 1)
        mode, kind, sha = meta.decode().split()
        rows.append((mode, sha, path.decode("utf-8")))
    return sorted(rows, key=lambda r: r[2])


def read_blobs(shas: list[str], cwd: Path = ROOT) -> dict[str, bytes]:
    """Blob contents by id through one ``git cat-file --batch`` call; each blob is re-hashed against its own id."""
    uniq = sorted(set(shas))
    if not uniq:
        return {}
    proc = subprocess.run(["git", "cat-file", "--batch"], cwd=cwd, input=("\n".join(uniq) + "\n").encode(), capture_output=True)
    if proc.returncode != 0:
        raise StageError("git cat-file --batch failed: " + proc.stderr.decode("utf-8", "replace").strip())
    buf, pos, got = proc.stdout, 0, {}
    for sha in uniq:
        nl = buf.index(b"\n", pos)
        header = buf[pos:nl].decode().split()
        if len(header) != 3 or header[1] != "blob":
            raise StageError(f"blob {sha} not readable: {buf[pos:nl].decode(errors='replace')}")
        size = int(header[2])
        data = buf[nl + 1 : nl + 1 + size]
        if hashlib.sha1(b"blob %d\0" % size + data).hexdigest() != sha:  # noqa: S324 - git object id, not a security hash
            raise StageError(f"blob {sha} does not match its own id")
        got[sha] = data
        pos = nl + 1 + size + 1
    return got


def project_json(path: str, data: bytes, policy: dict) -> tuple[bytes, dict | None]:
    """Apply the policy's top-level key allow-list for ``path`` (if any). Returns (bytes to stage, derived-record or None).
    Deterministic: same input, same output bytes; key order is the original's."""
    rule = policy.get("json_keep_keys", {}).get(path)
    if rule is None:
        return data, None
    obj = json.loads(data.decode("utf-8"))
    if not isinstance(obj, dict):
        raise StageError(f"{path}: json_keep_keys applies to a JSON object")
    keep = list(rule["keep"])
    missing = [k for k in keep if k not in obj]
    if missing:
        raise StageError(f"{path}: allow-listed key(s) missing from the file: {', '.join(missing)}")
    dropped = [k for k in obj if k not in keep]
    out = json.dumps({k: obj[k] for k in obj if k in keep}, ensure_ascii=False, indent=1) + "\n"
    return out.encode("utf-8"), {"from_blob_sha256": hashlib.sha256(data).hexdigest(), "transform": "json-keep-keys/1",
                                 "kept_keys": keep, "dropped_keys": dropped}


def content_gate(path: str, data: bytes, policy: dict) -> list[str]:
    """Ids of the policy's content rules that a staged text file matches (empty = clean). Binary files are not scanned."""
    gate = policy.get("content_gate")
    if not gate or PurePosixPath(path).suffix.lower() not in gate["text_suffixes"]:
        return []
    text = data.decode("utf-8", errors="replace")
    return [r["id"] for r in gate["rules"] if re.search(r["pattern"], text)]


def classify(path: str, policy: dict) -> tuple[str, str]:
    """('stage', group id) | ('skip', rule) | ('exclude', reason) | ('unclassified', '')."""
    parts = path.split("/")
    base = parts[-1].lower()
    low = path.lower()
    for comp in policy.get("deny_components", []):
        if comp in parts[:-1] or comp == parts[-1]:
            return "exclude", f"personal-or-development:{comp}"
    for pat in policy.get("deny_names", []):
        if fnmatch.fnmatchcase(base, pat.lower()):
            return "exclude", f"personal-or-development:{pat}"
    for rule in policy.get("never", []):
        if any(fnmatch.fnmatchcase(base, p.lower()) or fnmatch.fnmatchcase(low, p.lower()) for p in rule["patterns"]):
            return "exclude", f"{rule['status']}:{rule['id']}"
    if parts[-1] in policy.get("skip_names", []):
        return "skip", parts[-1]
    best = None
    for g in policy["groups"]:
        pre = g["prefix"]
        if path == pre or (pre.endswith("/") and path.startswith(pre)):
            if best is None or len(pre) > len(best["prefix"]):
                best = g
    return ("stage", best["id"]) if best else ("unclassified", "")


def plan(commit: str, policy: dict, cwd: Path = ROOT) -> dict:
    rows = list_tree(commit, policy["roots"], cwd)
    staged, excluded, unclassified, skipped = [], [], [], {}
    for mode, sha, path in rows:
        _safe_path(path)
        if mode == "120000":
            excluded.append({"path": path, "reason": "symlink"})
            continue
        if mode == "160000":
            excluded.append({"path": path, "reason": "submodule"})
            continue
        action, what = classify(path, policy)
        if action == "stage":
            staged.append((path, sha, what))
        elif action == "skip":
            skipped[what] = skipped.get(what, 0) + 1
        elif action == "exclude":
            excluded.append({"path": path, "reason": what})
        else:
            unclassified.append(path)
    present = {g for _, _, g in staged}
    missing_required = [g["id"] for g in policy["groups"] if g.get("required") and g["id"] not in present]
    missing_optional = [g["id"] for g in policy["groups"] if not g.get("required") and g["id"] not in present]
    return {"staged": staged, "excluded": excluded, "unclassified": unclassified, "skipped": skipped,
            "missing_required": missing_required, "missing_optional": missing_optional}


def check_pins(staged: list[tuple[str, str, str]], blobs: dict[str, bytes], policy: dict) -> None:
    """A group with ``sha256`` names one exact file whose bytes are pinned: any other bytes stop staging (strict or not).
    Used for metadata the game checks byte for byte (the S32 catalogue's hash is itself pinned in the external manifest)."""
    by_id = {g["id"]: g for g in policy["groups"]}
    for g in policy["groups"]:
        if "sha256" in g and (g["prefix"].endswith("/") or not re.fullmatch(r"[0-9a-f]{64}", str(g["sha256"]))):
            raise StageError(f"group {g['id']}: a pinned group needs an exact file prefix and a 64-hex sha256")
    for path, sha, gid in staged:
        want = by_id[gid].get("sha256")
        if want is not None and hashlib.sha256(blobs[sha]).hexdigest() != want:
            raise StageError(f"{path}: bytes differ from the sha256 pinned in the policy (group {gid}); nothing was staged")


def _allowlist_module():
    try:
        from tools import body_glb_release_allowlist as AL
    except ImportError:  # run as a script: tools/ itself is on the path
        import body_glb_release_allowlist as AL
    return AL


def glb_release_refusals(commit: str, prepared: list[tuple[str, bytes]], cwd: Path = ROOT) -> list[str]:
    """The release allowlist of ``commit`` applied to the files about to be staged (path, bytes). No release manifest at that
    commit = an empty allowlist. A release manifest that does not validate is itself a refusal."""
    AL = _allowlist_module()
    have = set(_git("ls-tree", "-r", "--name-only", "--full-tree", commit, "--", GLB_RELEASE_MANIFEST, GLB_IDS_TABLE, cwd=cwd).split())
    doc = None
    if GLB_RELEASE_MANIFEST in have:
        if GLB_IDS_TABLE not in have:
            return [f"{GLB_RELEASE_MANIFEST} is at {commit[:12]} but {GLB_IDS_TABLE} is not"]
        doc = json.loads(_git("show", f"{commit}:{GLB_RELEASE_MANIFEST}", cwd=cwd))
        try:
            bad = AL.problems(doc, json.loads(_git("show", f"{commit}:{GLB_IDS_TABLE}", cwd=cwd)))
        except AL.ReleaseManifestError as exc:
            bad = [str(exc)]
        if bad:
            return [f"{GLB_RELEASE_MANIFEST}: {b}" for b in bad[:20]]
    return AL.check_files([(path, (lambda d=data: d)) for path, data in sorted(prepared)], doc)


def tree_hash(files: list[dict]) -> str:
    h = hashlib.sha256()
    for f in sorted(files, key=lambda x: x["path"]):
        h.update(f"{f['sha256']}  {f['path']}\n".encode("utf-8"))
    return h.hexdigest()


def stage(out: Path, commit: str, policy_path: Path, strict: bool, cwd: Path = ROOT) -> dict:
    policy = load_policy(policy_path)
    commit_sha = _git("rev-parse", "--verify", f"{commit}^{{commit}}", cwd=cwd).strip()
    tree_sha = _git("rev-parse", f"{commit_sha}^{{tree}}", cwd=cwd).strip()
    pl = plan(commit_sha, policy, cwd)
    if pl["missing_required"]:
        raise StageError("required asset groups have no tracked files: " + ", ".join(pl["missing_required"]))
    if strict and pl["unclassified"]:
        shown = "\n  ".join(pl["unclassified"][:20])
        raise StageError(f"{len(pl['unclassified'])} tracked file(s) under the staging roots are not approved by the policy "
                         f"(add a group, a never-rule or a skip-rule in {policy_path.name}):\n  {shown}")
    blobs = read_blobs([sha for _, sha, _ in pl["staged"]], cwd)
    check_pins(pl["staged"], blobs, policy)
    prepared, gated = [], []
    for path, sha, gid in pl["staged"]:
        data, derived = project_json(path, blobs[sha], policy)
        hits = content_gate(path, data, policy)
        if hits:
            gated.append({"path": path, "reason": "content-gate:" + ",".join(hits)})
        else:
            prepared.append((path, data, gid, derived))
    if gated and strict:
        raise StageError("content gate refused " + str(len(gated)) + " file(s) (private data patterns): "
                         + "; ".join(f"{g['path']} [{g['reason']}]" for g in gated[:10]))
    present = {gid for _, _, gid, _ in prepared}
    lost = [g["id"] for g in policy["groups"] if g.get("required") and g["id"] not in present]
    if lost:
        raise StageError("required asset groups have no stageable files after the content gate: " + ", ".join(lost))
    refused = glb_release_refusals(commit_sha, [(path, data) for path, data, _, _ in prepared], cwd)
    if refused:
        raise StageError("GLB release allowlist refused the stage (nothing was staged): " + "; ".join(refused[:10]))
    if out.exists():
        if not (out / MANIFEST_NAME).is_file():
            raise StageError(f"{out} exists and is not a previous stage (no {MANIFEST_NAME}); refusing to delete it")
        shutil.rmtree(out)  # our own earlier output only
    files = []
    groups: dict[str, dict] = {}
    for path, data, gid, derived in prepared:
        dest = out / path
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(data)
        os.utime(dest, (FIXED_MTIME, FIXED_MTIME))
        entry = {"path": path, "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest(), "group": gid}
        if derived:
            entry["derived"] = derived
        files.append(entry)
        g = groups.setdefault(gid, {"files": 0, "bytes": 0})
        g["files"] += 1
        g["bytes"] += len(data)
    status = {g["id"]: g["status"] for g in policy["groups"]}
    for gid, g in groups.items():
        g["status"] = status[gid]
    manifest = {
        "schema": SCHEMA,
        "source_commit": commit_sha,
        "source_tree": tree_sha,
        "policy": POLICY_PATH.name if policy_path == POLICY_PATH else policy_path.name,
        "policy_sha256": hashlib.sha256(policy_path.read_bytes().replace(b"\r\n", b"\n")).hexdigest(),  # LF-normalised: a CRLF checkout must not change the manifest
        "release_rights_signoff": policy.get("release_rights_signoff", "NOT_GIVEN"),
        "totals": {"files": len(files), "bytes": sum(f["bytes"] for f in files)},
        "groups": dict(sorted(groups.items())),
        "excluded": sorted(pl["excluded"] + gated, key=lambda e: e["path"]),
        "skipped_by_name": dict(sorted(pl["skipped"].items())),
        "unclassified": pl["unclassified"],
        "missing_optional_groups": sorted(set(pl["missing_optional"]) | {g["id"] for g in policy["groups"] if not g.get("required") and g["id"] not in present}),
        "tree_sha256": tree_hash(files),
        "files": files,
    }
    (out / MANIFEST_NAME).write_text(json.dumps(manifest, indent=1, sort_keys=True, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")
    os.utime(out / MANIFEST_NAME, (FIXED_MTIME, FIXED_MTIME))
    return manifest


def worktree_note(commit: str, roots: list[str], cwd: Path = ROOT) -> str:
    """A reminder (never part of the manifest, so staging stays deterministic) when the working folder differs from the commit
    that was staged: uncommitted or untracked files under the staging roots are NOT packaged."""
    try:
        if _git("rev-parse", "--verify", f"{commit}^{{commit}}", cwd=cwd).strip() != _git("rev-parse", "HEAD", cwd=cwd).strip():
            return f"NOTE: {commit} is not the checked-out commit; the stage uses {commit}."
        out = _git("status", "--porcelain", "--", *roots, cwd=cwd)
    except StageError:
        return ""
    lines = [ln for ln in out.splitlines() if ln.strip()]
    if not lines:
        return ""
    return (f"NOTE: {len(lines)} path(s) under the staging roots differ from the commit (uncommitted or untracked) and are NOT packaged: "
            + ", ".join(ln[3:] for ln in lines[:5]) + (" ..." if len(lines) > 5 else ""))


def verify(stage_dir: Path) -> list[str]:
    """Problems found re-hashing a staged tree against its own manifest (empty list = identical)."""
    mp = stage_dir / MANIFEST_NAME
    if not mp.is_file():
        return [f"{MANIFEST_NAME} missing in {stage_dir}"]
    m = json.loads(mp.read_text(encoding="utf-8"))
    problems, listed = [], set()
    for f in m["files"]:
        p = stage_dir / f["path"]
        listed.add(f["path"])
        if not p.is_file():
            problems.append(f"missing: {f['path']}")
        elif p.stat().st_size != f["bytes"] or hashlib.sha256(p.read_bytes()).hexdigest() != f["sha256"]:
            problems.append(f"changed: {f['path']}")
    for p in sorted(stage_dir.rglob("*")):
        rel = p.relative_to(stage_dir).as_posix()
        if p.is_file() and rel != MANIFEST_NAME and rel not in listed:
            problems.append(f"not in the manifest: {rel}")
    if tree_hash(m["files"]) != m["tree_sha256"]:
        problems.append("tree_sha256 does not match the listed files")
    return problems


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--out", type=Path, help="stage folder to (re)create; must be absent or a previous stage")
    ap.add_argument("--commit", default="HEAD")
    ap.add_argument("--policy", type=Path, default=POLICY_PATH)
    ap.add_argument("--strict", action="store_true", help="unclassified tracked files are an error")
    ap.add_argument("--verify", type=Path, help="re-hash an existing stage folder against its manifest and exit")
    ap.add_argument("--repo", type=Path, default=ROOT, help=argparse.SUPPRESS)
    args = ap.parse_args(argv)
    if args.verify:
        problems = verify(args.verify)
        for p in problems:
            print("VERIFY FAIL:", p, file=sys.stderr)
        print("verify:", "FAIL" if problems else "OK", args.verify)
        return 1 if problems else 0
    if not args.out:
        ap.error("--out is required unless --verify is given")
    try:
        m = stage(args.out, args.commit, args.policy, args.strict, args.repo)
    except StageError as exc:
        print(f"stage_release_assets: {exc}", file=sys.stderr)
        return 1 if any(k in str(exc) for k in ("not approved", "required asset groups", "allowlist refused")) else 2
    print(f"staged {m['totals']['files']} files, {m['totals']['bytes']:,} bytes from {m['source_commit'][:12]} -> {args.out}")
    note = worktree_note(args.commit, load_policy(args.policy)["roots"], args.repo)
    if note:
        print(note)
    print(f"tree_sha256 {m['tree_sha256']}")
    if m["excluded"]:
        print(f"excluded {len(m['excluded'])} (NOT_APPROVED / personal / link): " + ", ".join(sorted({e['reason'] for e in m['excluded']})))
    if m["unclassified"]:
        print(f"WARNING {len(m['unclassified'])} unclassified tracked file(s) were not staged")
    if m["missing_optional_groups"]:
        print("optional groups with no tracked files (skipped): " + ", ".join(m["missing_optional_groups"]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
