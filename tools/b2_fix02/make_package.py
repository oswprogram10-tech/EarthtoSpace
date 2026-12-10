"""Write docs/b2_audit/fix02/SHA256SUMS.txt and build the B2-FIX-02 review ZIP (outside git).

    python tools/b2_fix02/make_package.py OUT_ZIP
"""
import hashlib
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
FILES = ["docs/b2_fix_02_report.md", "docs/HANDOFF.md"]
GLOBS = ["docs/b2_audit/fix02/**/*", "tools/b2_fix02/*", "tests/test_b2_fix02_*.py"]
EXTRA = ["game/core/layout.py", "tools/verify_layout.py", "tools/bench_k4.py", "tools/prepare_dplus_b.py",
         "tools/verify_b2.py", "tools/bench_scale.py"]


def files() -> list[Path]:
    out = {ROOT / f for f in FILES + EXTRA}
    for g in GLOBS:
        out |= {p for p in ROOT.glob(g) if p.is_file() and "__pycache__" not in p.parts}
    out.discard(ROOT / "docs/b2_audit/fix02/SHA256SUMS.txt")
    return sorted(out)


def main() -> int:
    fs = files()
    lines = [f"{hashlib.sha256(p.read_bytes()).hexdigest()}  {p.relative_to(ROOT).as_posix()}" for p in fs]
    sums = ROOT / "docs/b2_audit/fix02/SHA256SUMS.txt"
    sums.write_text("\n".join(lines) + "\n", encoding="utf-8")
    if len(sys.argv) > 1:
        out = Path(sys.argv[1])
        with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
            for p in fs + [sums]:
                z.write(p, "b2_fix_02/" + p.relative_to(ROOT).as_posix())
        print(out, hashlib.sha256(out.read_bytes()).hexdigest(), out.stat().st_size)
    print(len(lines), "files hashed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
