"""B2-PERF-04: cost of the cache eligibility check per call, and of issuing a snapshot (microbenchmark).

    python -I tools/b2_perf04/eligibility_cost.py --root TREE --cases CASES_DIR --out OUT.json

Runs on PERF-02, PERF-03 and PERF-04 trees (rows a tree cannot produce are left out). On the 600-region /
40-country case and the real 1836 scenario, warm (after one AI week):
- create_snapshot_us: StateSnapshot.from_state (immutable copies + registration in PERF-03/04);
- register_us (PERF-04): the issue-time record alone (one IssuedField per array field);
- tolist_hit_us: a hit through _snap_list (one field checked: identity, dtype, shape, strides, base);
- reachable_hit_us: a hit through _reachable_markets (five fields checked);
- check_1_us / check_5_us (PERF-04): the field check alone, 1 and 5 fields;
- untrusted_bypass_us: _snap_list on a dataclasses.replace() copy (registry miss + the uncached tolist);
- uncached_tolist_us: the same call with the cache off;
- cached_calls_per_ai_week: hits + misses + bypasses per family for one full AI week (all countries).
"""
import argparse
import json
import os
import sys
import timeit
from pathlib import Path


def _t(fn, number, repeat=7):
    return min(timeit.repeat(fn, number=number, repeat=repeat)) / number * 1e6


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", type=Path, required=True)
    ap.add_argument("--cases", type=Path, required=True, help="bench cases directory (synthetic scenarios)")
    ap.add_argument("--out", type=Path, required=True)
    a = ap.parse_args()
    sys.path.insert(0, str(a.root))
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "b2_perf02"))
    os.environ["B2PERF02_CASES"] = str(a.cases)
    import game.core
    if Path(game.core.__file__).resolve().parents[2] != a.root.resolve():
        raise SystemExit("wrong tree imported")
    import dataclasses
    import subprocess
    from bench import load_case  # tools/b2_perf02/bench.py (same synthetic cases)
    from game.ai import evaluate_all_ai_countries, snapshot_cache as SC
    from game.ai.layers import _reachable_markets, _snap_list

    out = {"root_commit": subprocess.run(["git", "rev-parse", "HEAD"], cwd=a.root, capture_output=True, text=True).stdout.strip(),
           "python": sys.version.split()[0], "cases": {}}
    F = "region_owner_country_id"
    for case in ("m4-600-40", "1836"):
        core, _, _ = load_case(case, a.cases, 42)
        ids = list(range(len(core.state.country_id)))
        evaluate_all_ai_countries(core.create_snapshot(), ids)
        r = {}
        r["create_snapshot_us"] = _t(core.create_snapshot, 50)
        snap = core.create_snapshot()
        try:
            from game.core import snapshot as S
            if hasattr(S, "issued_fields"):
                r["register_us"] = _t(lambda: S._register_issued(snap), 200)
        except ImportError:
            pass
        _snap_list(snap, F)
        _reachable_markets(snap, 0)
        r["tolist_hit_us"] = _t(lambda: _snap_list(snap, F), 20000)
        r["reachable_hit_us"] = _t(lambda: _reachable_markets(snap, 0), 20000)
        if hasattr(SC, "_checked_inputs"):
            slot = SC._slot_for(snap)
            from game.ai.layers import _REACHABLE_INPUTS
            n1 = (F,)
            r["check_1_us"] = _t(lambda: SC._checked_inputs(slot, snap, n1), 50000)
            r["check_5_us"] = _t(lambda: SC._checked_inputs(slot, snap, _REACHABLE_INPUTS), 50000)
        SC.set_enabled(False)
        r["uncached_tolist_us"] = _t(lambda: _snap_list(snap, F), 2000)
        SC.set_enabled(True)
        un = dataclasses.replace(snap)
        r["untrusted_bypass_us"] = _t(lambda: _snap_list(un, F), 2000)
        SC.reset_stats()
        evaluate_all_ai_countries(core.create_snapshot(), ids)
        r["cached_calls_per_ai_week"] = {k: sum(v) for k, v in SC.STATS.items()}
        r["hits_misses_bypass_per_ai_week"] = {k: list(v) for k, v in SC.STATS.items()}
        out["cases"][case] = r
    a.out.parent.mkdir(parents=True, exist_ok=True)
    a.out.write_text(json.dumps(out, indent=1), encoding="utf-8")
    print(json.dumps(out["cases"], indent=1))


if __name__ == "__main__":
    main()
