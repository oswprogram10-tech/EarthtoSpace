"""B2-FIX-02 A-PKG01: reproduce the approved B-group (R2B D+ V4R2) compile from the two approved ZIPs.

The approved B ZIP's compiler (r3/r2b_dplus_final.py) reads the A release manifest at ref/r6/SHA256SUMS.txt,
which the B ZIP does not contain. The approved ZIPs and their hashes are NOT changed (re-packaging would need a
new approval and new hashes). Instead this tool prepares a clean scratch folder:

  1. check both ZIPs against the approved SHA-256 (refuse anything else);
  2. extract each into its own new, empty folder under --scratch (never inside the repository; no path may
     leave its folder);
  3. copy the verified A manifest (r2a_dplus_final_release/SHA256SUMS.txt) to <B root>/ref/r6/SHA256SUMS.txt,
     where <B root> is the folder holding r3/r2b_dplus_final.py (override with --ref-dir);
  4. with --run, run that compiler isolated (python -I, cwd = <B root>) and, with --expect, compare the listed
     output CSVs byte for byte against the approved copies.

    python tools/prepare_dplus_b.py --a-zip A.zip --b-zip B.zip --scratch D:/tmp/dplus_b [--run] [--expect out/x.csv=ref/x.csv ...]

The ZIP contents are untrusted data: the script never imports anything from them; --run starts the approved
compiler in a separate isolated interpreter only after both hashes match.
"""

from __future__ import annotations

import argparse
import hashlib
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

APPROVED_A_SHA256 = "a8b2ff897525f5481004d83d43234c16f752decefd994775d2ce988fe35e7b6c"  # R2A D+ final release
APPROVED_B_SHA256 = "3da8d19fe14b6a5fa9d7eeb9ec2cd5af59d27d362c06e63d2718e3d1b439d2b0"  # R2B D+ V4R2 final release
A_MANIFEST = "r2a_dplus_final_release/SHA256SUMS.txt"
B_COMPILER = "r2b_dplus_final.py"
REPO = Path(__file__).resolve().parents[1]


class PrepareError(Exception):
    pass


def sha256(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def safe_extract(zip_path: Path, dest: Path) -> None:
    if dest.exists() and any(dest.iterdir()):
        raise PrepareError(f"{dest} is not empty")
    dest.mkdir(parents=True, exist_ok=True)
    root = dest.resolve()
    with zipfile.ZipFile(zip_path) as z:
        for info in z.infolist():
            target = (dest / info.filename).resolve()
            if root != target and root not in target.parents:
                raise PrepareError(f"{zip_path.name}: entry {info.filename!r} leaves its folder")
        z.extractall(dest)


def prepare(a_zip: Path, b_zip: Path, scratch: Path, ref_dir: Path | None = None,
            a_sha: str = APPROVED_A_SHA256, b_sha: str = APPROVED_B_SHA256) -> dict:
    scratch = scratch.resolve()
    if scratch == REPO or REPO in scratch.parents:
        raise PrepareError("the scratch folder must be outside the repository")
    for name, p, want in (("A", a_zip, a_sha), ("B", b_zip, b_sha)):
        got = sha256(p)
        if got != want:
            raise PrepareError(f"{name} ZIP {p.name}: SHA-256 {got} is not the approved {want}")
    a_dir, b_dir = scratch / "A", scratch / "B"
    safe_extract(a_zip, a_dir)
    safe_extract(b_zip, b_dir)
    manifest = a_dir / A_MANIFEST
    if not manifest.is_file():
        raise PrepareError(f"A manifest {A_MANIFEST} missing")
    compilers = sorted(b_dir.rglob(B_COMPILER))
    if len(compilers) != 1:
        raise PrepareError(f"expected one {B_COMPILER} in the B ZIP, found {len(compilers)}")
    compiler = compilers[0]
    b_root = compiler.parent.parent  # the folder holding r3/
    target = (ref_dir if ref_dir is not None else b_root / "ref" / "r6") / "SHA256SUMS.txt"
    if target.exists():
        raise PrepareError(f"{target} already exists; the B ZIP is not the expected one")
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(manifest, target)
    return {"a_dir": a_dir, "b_dir": b_dir, "b_root": b_root, "compiler": compiler, "manifest": target,
            "manifest_sha256": sha256(target)}


def run_compiler(info: dict, expect: list[tuple[str, str]]) -> int:
    r = subprocess.run([sys.executable, "-I", str(info["compiler"])], cwd=info["b_root"], capture_output=True,
                       text=True, timeout=1800)
    print(r.stdout[-4000:])
    if r.returncode != 0:
        print(r.stderr[-4000:])
        return r.returncode
    bad = 0
    for out, ref in expect:
        o, f = info["b_root"] / out, info["b_root"] / ref
        same = o.is_file() and f.is_file() and o.read_bytes() == f.read_bytes()
        print(f"{'SAME' if same else 'DIFF'}  {out}  vs  {ref}")
        bad += not same
    return 1 if bad else 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--a-zip", type=Path, required=True)
    ap.add_argument("--b-zip", type=Path, required=True)
    ap.add_argument("--scratch", type=Path, required=True)
    ap.add_argument("--ref-dir", type=Path, default=None)
    ap.add_argument("--run", action="store_true")
    ap.add_argument("--expect", action="append", default=[], help="OUT=REF, paths relative to the B root")
    args = ap.parse_args(argv)
    try:
        info = prepare(args.a_zip, args.b_zip, args.scratch, args.ref_dir)
    except PrepareError as exc:
        print(f"준비 실패: {exc}")
        return 2
    for k in ("b_root", "compiler", "manifest", "manifest_sha256"):
        print(f"{k}: {info[k]}")
    if not args.run:
        print(f"다음 명령으로 컴파일: (cd {info['b_root']}) {sys.executable} -I {info['compiler']}")
        return 0
    return run_compiler(info, [tuple(e.split("=", 1)) for e in args.expect])


if __name__ == "__main__":
    raise SystemExit(main())
