"""B2-FIX-02 A-PKG01 / B2-FIX-03 B202-03: reproduce the approved A and A+B (R2B D+ V4R2) compiles from the two
approved ZIPs, without changing either ZIP.

The approved B compiler r3/r2b_dplus_final.py takes its own folder as ROOT
(``ROOT = os.path.dirname(os.path.abspath(__file__))``) and reads the A release under ROOT/ref/r6, checking every
file against ROOT/ref/r6/SHA256SUMS.txt. The B ZIP carries ROOT/ref/r6 without that manifest. The approved ZIPs
and their hashes are NOT changed (re-packaging would need a new approval); this tool prepares a scratch copy:

  1. check both ZIPs against the approved SHA-256 (anything else is refused);
  2. extract each into its own new, empty folder under --scratch (never inside the repository; no entry may
     leave its folder);
  3. find the one B compiler, read its ROOT contract from its source (refuse if it is not the one above),
     check that the A files the B ZIP carries in ROOT/ref/r6 are byte for byte those the verified A manifest
     lists, and copy that manifest (r2a_dplus_final_release/SHA256SUMS.txt) to ROOT/ref/r6/SHA256SUMS.txt
     (--ref-dir overrides the folder; not needed for the approved ZIPs);
  4. with --run:
     - run the approved A compiler (r2a_dplus_release.py, cwd = its folder) and compare its out/*.csv with the
       approved copies in the A ZIP;
     - run the B compiler (python -I, cwd = ROOT); it rewrites ROOT/out_final, so every file there is compared
       with the copy in the B ZIP: every CSV byte for byte, the text reports (.md / .log) up to their line ends
       and the one ENV line (reported as NEWLINE / ENV, anything else fails); the A+B matrix
       out_final/V4R2/abmatrix_long_2880.csv must have the approved SHA-256;
     - check that both ZIPs still have their approved hashes and both compilers are byte for byte the ZIPs'.

    python tools/prepare_dplus_b.py --a-zip A.zip --b-zip B.zip --scratch D:/tmp/dplus_b [--run] [--expect OUT=REF ...]

The ZIP contents are untrusted data: nothing is imported from them; the compilers run in separate isolated
interpreters (-I) only after both hashes match.
"""

from __future__ import annotations

import argparse
import hashlib
import re
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

APPROVED_A_SHA256 = "a8b2ff897525f5481004d83d43234c16f752decefd994775d2ce988fe35e7b6c"  # R2A D+ final release
APPROVED_B_SHA256 = "3da8d19fe14b6a5fa9d7eeb9ec2cd5af59d27d362c06e63d2718e3d1b439d2b0"  # R2B D+ V4R2 final release
APPROVED_AB_CSV_SHA256 = "d4aed497e7a78ceda1c288baa934209ff0d7f72830487cf51b22173a4166f086"  # A+B 2,880 cells
A_DIR = "r2a_dplus_final_release"
A_MANIFEST = f"{A_DIR}/SHA256SUMS.txt"
A_COMPILER = "r2a_dplus_release.py"
B_COMPILER = "r2b_dplus_final.py"
B_OUT = "out_final"
AB_CSV = "out_final/V4R2/abmatrix_long_2880.csv"
# The B compiler's ROOT / r6 contract, as written in its source
ROOT_CONTRACT = (r'^ROOT = os\.path\.dirname\(os\.path\.abspath\(__file__\)\)\s*$',
                 r'^R6DIR = os\.path\.join\(ROOT, "ref", "r6"\)\s*$')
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


def read_manifest(path: Path) -> dict[str, str]:
    out: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            digest, name = line.split(None, 1)
            out[name.strip().lstrip("*")] = digest.lower()
    return out


def b_root_of(compiler: Path) -> Path:
    """ROOT of the B compiler, from its own source (refuses a compiler with another contract)."""
    src = compiler.read_text(encoding="utf-8", errors="replace")
    for pat in ROOT_CONTRACT:
        if not re.search(pat, src, flags=re.MULTILINE):
            raise PrepareError(f"{compiler.name}: ROOT contract not found ({pat})")
    return compiler.parent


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
    listed = read_manifest(manifest)
    for name, digest in listed.items():
        f = a_dir / A_DIR / name
        if not f.is_file() or sha256(f) != digest:
            raise PrepareError(f"A file {name} does not match the A manifest")
    compilers = sorted(b_dir.rglob(B_COMPILER))
    if len(compilers) != 1:
        raise PrepareError(f"expected one {B_COMPILER} in the B ZIP, found {len(compilers)}")
    compiler = compilers[0]
    b_root = b_root_of(compiler)
    r6 = ref_dir if ref_dir is not None else b_root / "ref" / "r6"
    carried = sorted(str(p.relative_to(r6)).replace("\\", "/") for p in r6.rglob("*") if p.is_file()) if r6.is_dir() else []
    for name in carried:
        if name not in listed or sha256(r6 / name) != listed[name]:
            raise PrepareError(f"B ref/r6/{name} is not the A release file the manifest lists")
    target = r6 / "SHA256SUMS.txt"
    if target.exists():
        raise PrepareError(f"{target} already exists; the B ZIP is not the expected one")
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(manifest, target)
    return {"a_dir": a_dir, "a_root": a_dir / A_DIR, "b_dir": b_dir, "b_root": b_root, "compiler": compiler,
            "manifest": target, "manifest_sha256": sha256(target), "r6_files_checked": len(carried),
            "a_zip": a_zip, "b_zip": b_zip, "a_sha": a_sha, "b_sha": b_sha}


def _zip_bytes(zip_path: Path) -> dict[str, bytes]:
    with zipfile.ZipFile(zip_path) as z:
        return {i.filename: z.read(i) for i in z.infolist() if not i.is_dir()}


def _run(cmd: list[str], cwd: Path, log: list[str]) -> int:
    r = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=1800)
    log.append(f"$ (cd {cwd}) {' '.join(cmd)} -> exit {r.returncode}")
    log.extend("  " + x for x in r.stdout.splitlines()[-40:])
    if r.returncode != 0:
        log.extend("  ERR " + x for x in r.stderr.splitlines()[-40:])
    return r.returncode


ENV_LINE = re.compile(rb"^ENV python ")  # validation.log line naming the interpreter and the OS


def text_difference(new: bytes, approved: bytes) -> str:
    """How a compiler's text report differs from the approved one: SAME, NEWLINE (only the line ends: the
    compilers open text reports without newline='', so Windows writes CRLF where the approved Linux run wrote
    LF), ENV (also the one 'ENV python ... on <OS>' line) or DIFF (anything else)."""
    if new == approved:
        return "SAME"
    n, a = new.replace(b"\r\n", b"\n"), approved.replace(b"\r\n", b"\n")
    if n == a:
        return "NEWLINE"
    nl, al = n.split(b"\n"), a.split(b"\n")
    if len(nl) == len(al) and all(x == y or (ENV_LINE.match(x) and ENV_LINE.match(y)) for x, y in zip(nl, al)):
        return "ENV"
    return "DIFF"


def _compare_tree(out_dir: Path, zip_files: dict[str, bytes], zip_prefix: str, log: list[str],
                  only_csv: bool = False) -> int:
    """Every file the ZIP has under zip_prefix compared with the file the compiler wrote; also new files.
    CSV files must be byte for byte the approved ones. Text reports (.md, .log) may differ only in their line
    ends or the ENV line (logged as NEWLINE / ENV, with the line that differs); any other difference fails."""
    bad = 0
    want = {k[len(zip_prefix):]: v for k, v in zip_files.items() if k.startswith(zip_prefix)}
    have = {str(p.relative_to(out_dir)).replace("\\", "/") for p in out_dir.rglob("*") if p.is_file()}
    for name in sorted(set(want) | have):
        if only_csv and not name.endswith(".csv"):
            continue
        p = out_dir / name
        note = ""
        if name not in want:
            state = "NEW "
        elif not p.is_file():
            state = "GONE"
        elif name.endswith((".md", ".log")):
            state = text_difference(p.read_bytes(), want[name])
            if state == "ENV":
                envs = [x.decode("utf-8", "replace").strip() for x in p.read_bytes().splitlines() if ENV_LINE.match(x)]
                envs += [x.decode("utf-8", "replace").strip() for x in want[name].splitlines() if ENV_LINE.match(x)]
                note = f"  (this run: {envs[0]!r}; approved: {envs[-1]!r})"
        else:
            state = "SAME" if p.read_bytes() == want[name] else "DIFF"
        bad += state not in ("SAME", "NEWLINE", "ENV")
        log.append(f"  {state} {zip_prefix}{name}{note}")
    return bad


def run_compilers(info: dict, expect: list[tuple[str, str]] | None = None, log: list[str] | None = None) -> int:
    """Run the A and B compilers and compare their outputs with the approved copies (0 = all identical)."""
    log = log if log is not None else []
    bad = 0
    a_files, b_files = _zip_bytes(info["a_zip"]), _zip_bytes(info["b_zip"])
    a_comp = info["a_root"] / A_COMPILER
    if a_comp.is_file():
        log.append("== A compiler (approved r6) ==")
        rc = _run([sys.executable, "-I", str(a_comp)], info["a_root"], log)
        bad += rc != 0
        bad += _compare_tree(info["a_root"] / "out", a_files, f"{A_DIR}/out/", log, only_csv=True)
    log.append("== B compiler (A+B) ==")
    rc = _run([sys.executable, "-I", str(info["compiler"])], info["b_root"], log)
    bad += rc != 0
    b_prefix = str(info["b_root"].relative_to(info["b_dir"])).replace("\\", "/") + "/"
    if rc == 0:
        bad += _compare_tree(info["b_root"] / B_OUT, b_files, b_prefix + B_OUT + "/", log)
        ab = info["b_root"] / AB_CSV
        got = sha256(ab) if ab.is_file() else "missing"
        log.append(f"  A+B 2880 CSV {AB_CSV}: {got} ({'== approved' if got == APPROVED_AB_CSV_SHA256 else '!= approved'})")
        bad += got != APPROVED_AB_CSV_SHA256
    for out, ref in expect or []:
        o, f = info["b_root"] / out, info["b_root"] / ref
        same = o.is_file() and f.is_file() and o.read_bytes() == f.read_bytes()
        log.append(f"  {'SAME' if same else 'DIFF'} {out} vs {ref}")
        bad += not same
    log.append("== approved inputs unchanged ==")
    for name, p, want in (("A", info["a_zip"], info["a_sha"]), ("B", info["b_zip"], info["b_sha"])):
        got = sha256(p)
        log.append(f"  {name} ZIP {got} {'== approved' if got == want else '!= approved'}")
        bad += got != want
    for p, files, name in ((a_comp, a_files, f"{A_DIR}/{A_COMPILER}"),
                           (info["compiler"], b_files, b_prefix + B_COMPILER)):
        if name in files:
            same = p.is_file() and p.read_bytes() == files[name]
            log.append(f"  compiler {name}: {'unchanged' if same else 'CHANGED'}")
            bad += not same
    log.append(f"RESULT {'PASS' if bad == 0 else 'FAIL'} ({bad} problems)")
    return 0 if bad == 0 else 1


def run_compiler(info: dict, expect: list[tuple[str, str]]) -> int:
    """B2-FIX-02 interface: run the compilers, print the log."""
    log: list[str] = []
    rc = run_compilers(info, expect, log)
    print("\n".join(log))
    return rc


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
    for k in ("b_root", "compiler", "manifest", "manifest_sha256", "r6_files_checked"):
        print(f"{k}: {info[k]}")
    if not args.run:
        print(f"다음 명령으로 컴파일: (cd {info['b_root']}) {sys.executable} -I {info['compiler']}")
        return 0
    return run_compiler(info, [tuple(e.split("=", 1)) for e in args.expect])


if __name__ == "__main__":
    raise SystemExit(main())
