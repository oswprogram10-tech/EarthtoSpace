"""B2-FIX-04 regression: what the fixed (per pop UID) SoL check reports on the default M1 scenario, beyond the
100 weeks the M1 verification runs, so the known M1 survival issue (two space outposts reach 0 population by
week 1,000; pre-B2, same hash) can be told apart from anything the fixed tool newly catches.

For each seed and checkpoint it prints: pops compared / new / retired UIDs, the largest per-UID SoL drift (the
same |now - start| / start as build/sol_drift.py, 15% threshold), the UIDs over 15% with their region, and
each region's population against week 0. Read-only on the game; no state is changed beyond stepping weeks.

    python -I tools/b2_fix04/m1_sol_longrun.py --seeds 42 777 1000 --weeks 100 400 1000 --out OUT.json
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

import numpy as np  # noqa: E402

from build.sol_drift import capture_sol, sol_drift  # noqa: E402
from game.core.engine import SimulationCore  # noqa: E402


def _region_pop(state) -> dict[int, float]:
    out: dict[int, float] = {}
    for r, s in zip(np.asarray(state.pop_region_id).tolist(), np.asarray(state.pop_size, dtype=np.float64).tolist()):
        out[int(r)] = out.get(int(r), 0.0) + float(s)
    return out


def run(seed: int, checkpoints: list[int], ai: bool) -> dict:
    core = SimulationCore.load_scenario(ROOT / "data" / "m1_scenario.json", seed=seed)
    st = core.state
    init = capture_sol(st)
    uid_region0 = {int(u): int(r) for u, r in zip(st.pop_uid, st.pop_region_id)}
    reg0 = _region_pop(st)
    names = list(getattr(st, "region_names", []) or [])
    rows = []
    week = 0
    for cp in sorted(checkpoints):
        while week < cp:
            if ai:
                from game.ai.controller import evaluate_all_ai_countries
                core.enqueue_commands(evaluate_all_ai_countries(core.create_snapshot(), list(range(len(st.country_id)))))
            core.step_week()
            week += 1
        d = sol_drift(init, st)
        over = sorted(((u, v) for u, v in d.by_uid.items() if v > 0.15), key=lambda t: -t[1])
        reg = _region_pop(st)
        rows.append({
            "week": week, "compared": d.compared, "new_uids": len(d.new_uids), "retired_uids": list(d.retired_uids),
            "retired_regions": sorted({uid_region0.get(u, -1) for u in d.retired_uids}),
            "max_drift": d.max_drift, "worst_uid": d.worst_uid,
            "over_15pct": [{"uid": u, "drift": v, "region": uid_region0.get(u, -1)} for u, v in over],
            "tool_would_pass_sol": d.max_drift <= 0.15 and d.complete,
            "region_population_vs_week0": {str(r): {"name": names[r] if r < len(names) else str(r),
                                                    "week0": reg0.get(r, 0.0), "now": reg.get(r, 0.0)}
                                           for r in sorted(set(reg0) | set(reg))},
            "state_hash": core.get_state_hash(),
        })
    return {"seed": seed, "ai": ai, "checkpoints": rows}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--seeds", type=int, nargs="+", default=[42, 777, 1000])
    ap.add_argument("--weeks", type=int, nargs="+", default=[100, 400, 1000])
    ap.add_argument("--ai", action="store_true")
    ap.add_argument("--out", type=Path, required=True)
    args = ap.parse_args(argv)
    res = [run(s, args.weeks, args.ai) for s in args.seeds]
    args.out.write_text(json.dumps(res, indent=1), encoding="utf-8")
    for r in res:
        for c in r["checkpoints"]:
            low = {k: round(v["now"] / v["week0"], 3) for k, v in c["region_population_vs_week0"].items() if v["week0"] > 0}
            print(f"seed {r['seed']} ai {r['ai']} week {c['week']}: compared {c['compared']} new {c['new_uids']} "
                  f"retired {len(c['retired_uids'])} (regions {c['retired_regions']}) max drift {c['max_drift']:.4f} "
                  f"over15% {[(o['uid'], o['region'], round(o['drift'], 3)) for o in c['over_15pct']]} "
                  f"pass {c['tool_would_pass_sol']} pop ratio by region {low}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
