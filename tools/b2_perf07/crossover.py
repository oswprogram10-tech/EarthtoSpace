"""B2-PERF-07 P07-01: where a fresh tolist() stops being cheaper than the per-snapshot tolist cache (warm, this PC).

For each size n and kind (1-D int64, 1-D float64, 2-D float64 with 12 columns as region_stockpile) an extra field of
that size is added through a dataclass subtype of StateSnapshot (issued by from_state, so it is cache-eligible).
Times (median of 7 repeats, microseconds per call), with the cache threshold set to 0 so every size uses the cache:
  fresh = arr.tolist()
  miss  = first _snap_list() on a just-issued snapshot (checks + build + store)
  hit   = later _snap_list() on the same snapshot
For k callers per snapshot: cached = miss + (k-1)*hit, fresh = k*fresh. Break-even sizes are reported for k = 5, 6
and 40 (the 5-country test, the 6-country scenarios, the 600/40 benchmark).
    python -I crossover.py ROOT OUT.json"""
import json, statistics as S, sys, time
from dataclasses import dataclass, field
from pathlib import Path
root = Path(sys.argv[1]).resolve(); sys.path[:0] = [str(root), str(root / "tests")]
import numpy as np
import game.ai.layers as L
from game.core.engine import SimulationCore
from game.core.snapshot import StateSnapshot, _ro_copy
L.SNAP_LIST_CACHE_MIN_SIZE = 0
core = SimulationCore.load_scenario(str(root / "data" / "scenario_2035.json"), seed=42)
P = time.perf_counter
SIZES = (4, 8, 16, 32, 64, 96, 128, 192, 256, 384, 512, 768, 1024, 2048)


def make(kind, n):
    if kind == "i64":
        src = np.arange(n, dtype=np.int64)
    elif kind == "f64":
        src = np.arange(n, dtype=np.float64) * 0.5
    else:
        src = (np.arange(max(1, n // 12) * 12, dtype=np.float64) * 0.25).reshape(-1, 12)

    @dataclass(frozen=True, slots=True)
    class X(StateSnapshot):
        xarr: np.ndarray = field(default_factory=lambda: _ro_copy(src))
    return X, src


res = []
for kind in ("i64", "f64", "2d"):
    for n in SIZES:
        X, src = make(kind, n)
        snaps = [X.from_state(core.state) for _ in range(400)]
        fresh, miss, hit = [], [], []
        for rep in range(7):
            a = snaps[0].xarr
            t = P()
            for _ in range(2000):
                a.tolist()
            fresh.append((P() - t) / 2000)
            t = P()
            for s in snaps[rep * 50:(rep + 1) * 50]:
                L._snap_list(s, "xarr")
            miss.append((P() - t) / 50)
            s = snaps[rep * 50]
            t = P()
            for _ in range(2000):
                L._snap_list(s, "xarr")
            hit.append((P() - t) / 2000)
        row = {"kind": kind, "n": int(src.size), "fresh_us": S.median(fresh) * 1e6, "miss_us": S.median(miss) * 1e6,
               "hit_us": S.median(hit) * 1e6}
        for k in (5, 6, 40):
            row[f"cached_k{k}"] = row["miss_us"] + (k - 1) * row["hit_us"]
            row[f"fresh_k{k}"] = k * row["fresh_us"]
        res.append(row)
        print(f"{kind} n={row['n']:5d} fresh {row['fresh_us']:7.3f} miss {row['miss_us']:7.3f} hit {row['hit_us']:6.3f}  "
              f"k5 {row['cached_k5']:7.2f}/{row['fresh_k5']:7.2f}  k40 {row['cached_k40']:8.2f}/{row['fresh_k40']:8.2f}")
        del snaps
be = {}
for kind in ("i64", "f64", "2d"):
    for k in (5, 6, 40):
        rows = [r for r in res if r["kind"] == kind]
        first = next((r["n"] for r in rows if r[f"cached_k{k}"] < r[f"fresh_k{k}"]), None)
        be[f"{kind}_k{k}"] = first
print("smallest size where the cache is cheaper:", be)
Path(sys.argv[2]).write_text(json.dumps({"root": root.name, "rows": res, "break_even_min_size": be}, indent=1), encoding="utf-8")
