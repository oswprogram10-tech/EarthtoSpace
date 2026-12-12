"""B2-PERF-07 FIX01, R1 (B2-AUDIT-10: Linux codex-500-1 whole week p07/p06 = 1.0815).

Counts every Python function call made inside bench.py's measured week for one case and reports how many of
them run code in a list of files (by default every game/ file that differs between p06, p07 and FIX01:
game/ai/layers.py, game/ai/snapshot_cache.py, game/core/snapshot.py, game/ai/controller.py, game/ai/determinism.py). If the count is 0, the measured week of that case executes
no code that differs between those trees, so a time ratio between them is not caused by those changes.

The week is bench.week() itself (imported from bench.py of the same tools directory, with --root ROOT), after the
case's warm-up, so the counted calls are exactly the timed ones. Numba kernels are compiled code and are not
counted; they do not differ between the trees (game/ engine files are identical, see the report).

    python -I tools/b2_perf07/r1_codepath.py --root TREE --case codex-500-1 --cases-dir DIR --weeks 10 --out OUT.json
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from pathlib import Path

DEFAULT_FILES = ("game/ai/layers.py", "game/ai/snapshot_cache.py", "game/core/snapshot.py", "game/ai/controller.py",
                 "game/ai/determinism.py")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", required=True)
    ap.add_argument("--case", required=True)
    ap.add_argument("--cases-dir", type=Path, required=True)
    ap.add_argument("--weeks", type=int, default=10)
    ap.add_argument("--files", default=",".join(DEFAULT_FILES))
    ap.add_argument("--out", type=Path, required=True)
    a = ap.parse_args()
    root = Path(a.root).resolve()
    sys.argv = [sys.argv[0], "--root", str(root)]  # bench.py reads --root at import
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import bench  # noqa: E402  (tools/b2_perf07/bench.py)
    import game.core
    assert Path(game.core.__file__).resolve().parents[2] == root, "imported another tree"
    watched = {str((root / f).resolve()).lower(): f for f in a.files.split(",") if f}
    core, ai, _weeks = bench.load_case(a.case, a.cases_dir)
    for _ in range(bench.WARMUP):
        bench.week(core, ai)
    calls: Counter = Counter()
    by_file: Counter = Counter()

    def prof(frame, event, _arg):
        if event == "call":
            fn = frame.f_code.co_filename.lower()
            by_file[fn] += 1
            if fn in watched:
                calls[f"{watched[fn]}:{frame.f_code.co_name}"] += 1

    weeks = []
    for _ in range(a.weeks):
        sys.setprofile(prof)
        try:
            w = bench.week(core, ai)
        finally:
            sys.setprofile(None)
        weeks.append({"state_hash": w["_state_hash"], "n_commands": w["n_commands"]})
    top = by_file.most_common(15)
    res = {"root": root.name, "case": a.case, "ai": ai, "weeks": a.weeks, "watched_files": sorted(watched.values()),
           "calls_into_watched_files": sum(calls.values()), "watched_calls": dict(sorted(calls.items())),
           "total_python_calls": sum(by_file.values()),
           "top_files": [[Path(f).name, n] for f, n in top], "final_state_hash": weeks[-1]["state_hash"]}
    a.out.write_text(json.dumps(res, indent=1), encoding="utf-8")
    print(a.case, root.name, "ai", ai, "calls into watched files:", res["calls_into_watched_files"],
          "of", res["total_python_calls"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
