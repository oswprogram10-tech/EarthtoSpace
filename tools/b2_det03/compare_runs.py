"""B2-DET-03: compare evidence_collect run folders of two matrices file by file (decompressed content).

    python -I tools/b2_det03/compare_runs.py OUT.csv LABEL=DIR_A::DIR_B [LABEL=DIR_A::DIR_B ...]

Each DIR is a group folder (e.g. <matrix>/a0reg_det02) holding one folder per condition. Every record file
(weekly.csv, component / array SHA-256, ledger, regional population, AI commands, array schema, NPZ arrays) must
be identical; run.json (paths, commit, timing) is not compared. One row per label x condition: files compared,
files identical, first differing file. Exit 1 if anything differs or is missing.
"""
import csv
import gzip
import hashlib
import io
import sys
import zipfile
from pathlib import Path


def content(p: Path) -> bytes:
    if p.suffix == ".gz":
        return gzip.decompress(p.read_bytes())
    if p.suffix == ".npz":  # compare the arrays' bytes, not the zip container (timestamps)
        z = zipfile.ZipFile(io.BytesIO(p.read_bytes()))
        return b"".join(n.encode() + hashlib.sha256(z.read(n)).digest() for n in sorted(z.namelist()))
    return p.read_bytes()


def files(d: Path) -> dict[str, Path]:
    return {p.relative_to(d).as_posix(): p for p in d.rglob("*") if p.is_file() and p.name != "run.json"}


def main() -> int:
    out = Path(sys.argv[1])
    rows, bad = [], 0
    for spec in sys.argv[2:]:
        label, dirs = spec.split("=", 1)
        da, db = (Path(x) for x in dirs.split("::", 1))
        conds = sorted({p.name for p in da.iterdir() if p.is_dir()} | ({p.name for p in db.iterdir() if p.is_dir()} if db.exists() else set()))
        for c in conds:
            fa, fb = files(da / c) if (da / c).exists() else {}, files(db / c) if (db / c).exists() else {}
            names = sorted(set(fa) | set(fb))
            same = [n for n in names if n in fa and n in fb and content(fa[n]) == content(fb[n])]
            first = next((n for n in names if n not in same), "")
            ok = bool(names) and len(same) == len(names)
            bad += not ok
            rows.append({"label": label, "condition": c, "files": len(names), "identical": len(same),
                         "first_difference": first, "verdict": "IDENTICAL" if ok else "DIFFERENT"})
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    print({"rows": len(rows), "different": bad})
    return 1 if bad else 0


if __name__ == "__main__":
    raise SystemExit(main())
