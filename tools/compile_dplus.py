"""M4-2.1A: recompile the 36 x 46 A-law D+ preference matrix with the product compiler and diff it against the approved
release output (data/politics/r2a_dplus/alaw_dplus_matrix_long.csv).

Exit code 0 only when every cell (score, tier, valid) is equal; 1 on any difference or compile/validation error.

    .venv\\Scripts\\python tools/compile_dplus.py [--dir DIR] [--write OUT.csv]

--dir   a folder with the four D+ input files and alaw_dplus_matrix_long.csv (default data/politics/r2a_dplus)
--write also write the recompiled long CSV (CRLF, like the release) to OUT.csv
"""

from __future__ import annotations

import argparse
import csv
import io
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import game.core  # noqa: E402,F401  (import order: core before politics)
from game.politics.ideology_compiler import (  # noqa: E402
    TIER_NAMES,
    DplusCompileError,
    compile_from_dir,
    load_dplus_inputs,
    long_rows,
    ranking_constraint_results,
)
from game.politics.ideology_registry import DPLUS_DIR  # noqa: E402
from game.politics.political_preferences import reform_kind_counts  # noqa: E402


def _csv_text(rows: list[list[str]]) -> str:
    buf = io.StringIO()
    csv.writer(buf).writerows(rows)  # default lineterminator '\r\n', as the release's csv.writer output
    return buf.getvalue()


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--dir", type=Path, default=DPLUS_DIR)
    ap.add_argument("--write", type=Path, default=None)
    args = ap.parse_args(argv)
    try:
        m = compile_from_dir(args.dir)
    except DplusCompileError as e:
        print("컴파일/검증 오류:")
        for x in str(e).split("; "):
            print("  " + x)
        return 1
    got = long_rows(m)
    with open(args.dir / "alaw_dplus_matrix_long.csv", encoding="utf-8", newline="") as f:
        want = list(csv.reader(f))
    diffs = []
    if got[0] != want[0]:
        diffs.append(f"헤더 다름: {got[0]} / 승인본 {want[0]}")
    wmap = {(r[0], r[1]): r[2:] for r in want[1:]}
    gmap = {(r[0], r[1]): r[2:] for r in got[1:]}
    for k in sorted(set(wmap) | set(gmap)):
        if wmap.get(k) != gmap.get(k):
            diffs.append(f"{k[0]} {k[1]}: 컴파일 {gmap.get(k)} / 승인본 {wmap.get(k)}")
    order_same = [r[:2] for r in got[1:]] == [r[:2] for r in want[1:]]
    if not order_same:
        diffs.append("행 순서가 승인본과 다릅니다")
    if args.write:
        args.write.write_bytes(_csv_text(got).encode("utf-8"))
    tiers = Counter(TIER_NAMES[int(t)] for t in m.tier.ravel())
    rc = ranking_constraint_results(m, load_dplus_inputs(args.dir)["constraints"])
    zeros = int((m.valid & (m.score == 0)).sum())
    print(f"cells {m.score.size} | " + " ".join(f"{k}={tiers.get(k, 0)}" for k in ("core", "explicit", "tag", "vector", "none"))
          + f" | valid {int(m.valid.sum())} (valid 0: {zeros})")
    print(f"ranking constraints {sum(ok for *_r, ok in rc)}/{len(rc)}")
    print("R4 " + ", ".join(f"{k} {n}" for k, n in reform_kind_counts(m).items()))
    print(f"approved CSV: {len(want) - 1} cells, differences {len(diffs)}")
    for d in diffs[:50]:
        print("  " + d)
    return 1 if diffs or not all(ok for *_r, ok in rc) else 0


if __name__ == "__main__":
    sys.exit(main())
