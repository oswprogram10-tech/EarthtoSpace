"""B2-PERF-03: cost of the cache eligibility check and of the snapshot change, per call (microbenchmark).

    python -I tools/b2_perf03/eligibility_cost.py --root TREE --out OUT.json

Measures on the 600-region / 40-country case and the real 1836 scenario (warm, after one AI week):
- StateSnapshot.from_state (create_snapshot) time: includes the immutable copies and, in PERF-03, the registration;
- a cache hit through _snap_list (the hottest cached call), and a bypass of an untrusted snapshot;
- in PERF-03 only: the first-time check of an input array (registry lookup + memory check).
Works on PERF-02 and PERF-03 trees (the PERF-03-only rows are absent on PERF-02).
"""
import argparse
import json
import os
import sys
import timeit
from pathlib import Path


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
    from bench import load_case  # tools/b2_perf02/bench.py (same synthetic cases)
    from game.ai import evaluate_all_ai_countries, snapshot_cache as SC
    from game.ai.layers import _snap_list

    out = {"root_commit": __import__("subprocess").run(["git", "rev-parse", "HEAD"], cwd=a.root, capture_output=True,
                                                        text=True).stdout.strip(), "cases": {}}
    for case in ("m4-600-40", "1836"):
        core, _, _ = load_case(case, a.cases, 42)
        ids = list(range(len(core.state.country_id)))
        evaluate_all_ai_countries(core.create_snapshot(), ids)
        r = {}
        n = 50
        r["create_snapshot_us"] = min(timeit.repeat(core.create_snapshot, number=n, repeat=5)) / n * 1e6
        snap = core.create_snapshot()
        _snap_list(snap, "region_owner_country_id")
        m = 20000
        r["cache_hit_us"] = min(timeit.repeat(lambda: _snap_list(snap, "region_owner_country_id"), number=m, repeat=5)) / m * 1e6
        SC.set_enabled(False)
        r["uncached_tolist_us"] = min(timeit.repeat(lambda: _snap_list(snap, "region_owner_country_id"), number=2000, repeat=5)) / 2000 * 1e6
        SC.set_enabled(True)
        un = dataclasses.replace(snap)
        r["untrusted_bypass_us"] = min(timeit.repeat(lambda: _snap_list(un, "region_owner_country_id"), number=2000, repeat=5)) / 2000 * 1e6
        try:
            from game.core.snapshot import has_immutable_memory, issued_arrays
            arr = snap.region_owner_country_id
            r["first_check_us"] = min(timeit.repeat(lambda: (issued_arrays(snap).get(id(arr)) is arr) and has_immutable_memory(arr),
                                                    number=m, repeat=5)) / m * 1e6
        except ImportError:
            pass
        SC.reset_stats()
        evaluate_all_ai_countries(core.create_snapshot(), ids)
        r["cached_calls_per_ai_week"] = {k: sum(v) for k, v in SC.STATS.items()}
        out["cases"][case] = r
    a.out.parent.mkdir(parents=True, exist_ok=True)
    a.out.write_text(json.dumps(out, indent=1), encoding="utf-8")
    print(json.dumps(out["cases"], indent=1))


if __name__ == "__main__":
    main()
