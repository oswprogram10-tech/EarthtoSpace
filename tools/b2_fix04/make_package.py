"""Build the B2-FIX-04 ZIPs (outside git) and docs/b2_audit/fix04/SHA256SUMS.txt.

    python tools/b2_fix04/make_package.py OUT_DIR CAPTURE_ROOT

OUT_DIR/b2_fix_04_review.zip: report, HANDOFF, docs/b2_audit/fix04, tools/b2_fix04, the B2-FIX-04 tests, the
changed source files and one patch per B2-FIX-04 commit (1f77879..HEAD, git show without author lines).
OUT_DIR/b2_fix_04_windows_raw_capture.zip: from CAPTURE_ROOT (D:/audit03) the three Windows capture folders in
full (every NPZ, route-operands.json, stages.json), win-capture-meta (commands, logs, exit codes, environment,
source integrity), the comparison and probe outputs, the runner, the audit's capture script, and the tools.

Refuses to package a file that contains a local user name or home path.
"""
import getpass
import hashlib
import re
import subprocess
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
BASE = "1f77879"  # last B2-FIX-03 commit; B2-FIX-04 commits follow it
FILES = ["docs/b2_fix_04_report.md", "docs/HANDOFF.md", "build/m1_app.py", "build/sol_drift.py",
         "tests/test_m1_suite.py", "tests/test_b2_fix03_external_ids.py", "game/population/income_ledger.py"]
GLOBS = ["docs/b2_audit/fix04/**/*", "tools/b2_fix04/*", "tests/test_b2_fix04_*.py"]
SUMS = ROOT / "docs/b2_audit/fix04/SHA256SUMS.txt"
CAPTURES = ["win-2035-off-777-103", "win-2035-on-42-103", "win-1957-on-1000-156"]
_ME = sorted({getpass.getuser().lower(), Path.home().name.lower()} - {""})  # this machine's user, never hard-coded
_PRIVATE = re.compile(rb"(?i)(c:[\\/]+users[\\/]+(?!public|runneradmin)[a-z0-9_.-]+|/home/[a-z0-9_.-]+|pytest-of-(?!<)[a-z0-9_.-]+"
                      + b"".join(b"|" + re.escape(n.encode()) for n in _ME) + b")")


def sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def check_private(name: str, data: bytes) -> None:
    m = _PRIVATE.search(data)
    if m:
        raise SystemExit(f"refusing to package {name}: contains a local user path or name ({m.group(0)[:12]!r}...)")


def repo_files() -> list[Path]:
    out = {ROOT / f for f in FILES}
    for g in GLOBS:
        out |= {p for p in ROOT.glob(g) if p.is_file() and "__pycache__" not in p.parts}
    out.discard(SUMS)
    return sorted(out)


def commits() -> list[str]:
    r = subprocess.run(["git", "rev-list", "--reverse", f"{BASE}..HEAD"], cwd=ROOT, capture_output=True, check=True, text=True)
    return r.stdout.split()


def patch(c: str) -> bytes:
    return subprocess.run(["git", "show", "--format=commit %H%nDate: %ad%n%n%B", "--stat", "-p", c], cwd=ROOT,
                          capture_output=True, check=True).stdout


def write_zip(path: Path, prefix: str, items: list[tuple[str, bytes]]) -> None:
    lines = []
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        for name, data in items:
            check_private(name, data)
            z.writestr(f"{prefix}/{name}", data)
            lines.append(f"{hashlib.sha256(data).hexdigest()}  {prefix}/{name}")
        z.writestr(f"{prefix}/SHA256SUMS.txt", "\n".join(lines) + "\n")


def main() -> int:
    out_dir, cap = Path(sys.argv[1]), Path(sys.argv[2])
    fs = repo_files()
    for p in fs:
        check_private(p.relative_to(ROOT).as_posix(), p.read_bytes())
    SUMS.write_text("".join(f"{sha(p)}  {p.relative_to(ROOT).as_posix()}\n" for p in fs), encoding="utf-8")
    out_dir.mkdir(parents=True, exist_ok=True)

    items = [(p.relative_to(ROOT).as_posix(), p.read_bytes()) for p in fs + [SUMS]]
    for i, c in enumerate(commits(), 1):
        items.append((f"commits/{i:02d}_{c[:7]}.patch", patch(c)))
    review = out_dir / "b2_fix_04_review.zip"
    write_zip(review, "b2_fix_04", items)

    items = []
    for d in CAPTURES + ["win-capture-meta", "compare", "probe"]:
        for p in sorted((cap / d).rglob("*")):
            if p.is_file():
                items.append((f"{d}/{p.relative_to(cap / d).as_posix()}", p.read_bytes()))
    items.append(("runner/run_windows_capture.sh", (cap / "runner/run_windows_capture.sh").read_bytes()))
    items.append(("audit_script/capture_first_divergence.py", (cap / "scripts/capture_first_divergence.py").read_bytes()))
    for t in ("compare_raw_capture.py", "trig_probe.py", "explain_divergence.py"):
        items.append((f"tools/{t}", (ROOT / "tools/b2_fix04" / t).read_bytes()))
    items.append(("WINDOWS_LINUX_RAW_COMPARISON.md", (ROOT / "docs/b2_audit/fix04/WINDOWS_LINUX_RAW_COMPARISON.md").read_bytes()))
    items.append(("README.md", (ROOT / "docs/b2_audit/fix04/RAW_CAPTURE_README.md").read_bytes()))
    raw = out_dir / "b2_fix_04_windows_raw_capture.zip"
    write_zip(raw, "b2_fix_04_windows_raw_capture", items)

    for p in (review, raw):
        print(p.name, sha(p), p.stat().st_size)
    print(len(fs), "repository files hashed;", len(commits()), "commits")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
