"""Build the B2-FIX-03 review ZIPs (outside git) and docs/b2_audit/fix03/SHA256SUMS.txt.

    python tools/b2_fix03/make_package.py OUT_DIR TRACE_DIR

OUT_DIR/b2_fix_03_review.zip: report, HANDOFF, docs/b2_audit/fix03, tools/b2_fix03, the B2-FIX-03 tests, the
changed source files and one patch per fix commit (git show without author lines).
OUT_DIR/b2_fix_03_windows_hash_trace.zip: the weekly traces (*.jsonl, *.log) of TRACE_DIR, the tracer, the job
script and the summary / comparison.
"""
import hashlib
import subprocess
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
COMMITS = ["44c508b", "aad5d68", "7353181", "4dde263", "a0c6560", "0f7bfdf"]
FILES = ["docs/b2_fix_03_report.md", "docs/HANDOFF.md", "tests/test_b2_fix02_pkg.py", "tests/test_b2_fix02_ideology.py",
         "game/core/engine.py", "game/core/layout.py", "game/core/persistence.py",
         "game/population/income_ledger.py", "game/population/movement_ledger.py", "game/population/lifecycle.py",
         "game/population/qualifications.py", "game/politics/ideology_registry.py",
         "game/politics/ideology_compiler.py", "tools/prepare_dplus_b.py", "tools/compile_dplus.py",
         "tools/verify_b2.py", "tools/b2_fix02/legacy_compare.py", "tools/b2_fix02/old_saves.py",
         "tools/b2_fix02/perf_table.py", "tools/bench_scale.py"]
GLOBS = ["docs/b2_audit/fix03/**/*", "tools/b2_fix03/*", "tests/test_b2_fix03_*.py"]
SUMS = ROOT / "docs/b2_audit/fix03/SHA256SUMS.txt"


def sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def files() -> list[Path]:
    out = {ROOT / f for f in FILES}
    for g in GLOBS:
        out |= {p for p in ROOT.glob(g) if p.is_file() and "__pycache__" not in p.parts}
    out.discard(SUMS)
    return sorted(out)


def patch(c: str) -> bytes:
    return subprocess.run(["git", "show", "--format=commit %H%nDate: %ad%n%n%B", "--stat", "-p", c], cwd=ROOT,
                          capture_output=True, check=True).stdout


def main() -> int:
    out_dir, trace_dir = Path(sys.argv[1]), Path(sys.argv[2])
    fs = files()
    SUMS.write_text("".join(f"{sha(p)}  {p.relative_to(ROOT).as_posix()}\n" for p in fs), encoding="utf-8")
    out_dir.mkdir(parents=True, exist_ok=True)
    review = out_dir / "b2_fix_03_review.zip"
    with zipfile.ZipFile(review, "w", zipfile.ZIP_DEFLATED) as z:
        lines = []
        for p in fs + [SUMS]:
            name = "b2_fix_03/" + p.relative_to(ROOT).as_posix()
            z.write(p, name)
            lines.append(f"{sha(p)}  {name}")
        for i, c in enumerate(COMMITS, 1):
            data = patch(c)
            name = f"b2_fix_03/commits/{i:02d}_{c}.patch"
            z.writestr(name, data)
            lines.append(f"{hashlib.sha256(data).hexdigest()}  {name}")
        z.writestr("b2_fix_03/PACKAGE_SHA256SUMS.txt", "\n".join(lines) + "\n")
    trace = out_dir / "b2_fix_03_windows_hash_trace.zip"
    with zipfile.ZipFile(trace, "w", zipfile.ZIP_DEFLATED) as z:
        lines = []
        items = [(p, "traces/" + p.name) for p in sorted(trace_dir.glob("*")) if p.suffix in (".jsonl", ".log", ".txt")
                 and not p.name.startswith("smoke")]
        items += [(ROOT / "tools/b2_fix03/hash_trace.py", "hash_trace.py"),
                  (ROOT / "tools/b2_fix03/trace_jobs.sh", "trace_jobs.sh")]
        for p, name in items:
            z.write(p, "b2_fix_03_windows_hash_trace/" + name)
            lines.append(f"{sha(p)}  b2_fix_03_windows_hash_trace/{name}")
        z.writestr("b2_fix_03_windows_hash_trace/SHA256SUMS.txt", "\n".join(lines) + "\n")
    for p in (review, trace):
        print(p.name, sha(p), p.stat().st_size)
    print(len(fs), "repository files hashed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
