"""M4-2 final check: one long run with per-region and per-country results (not only totals).

Reports, for one scenario / weeks / seed / AI on or off:
- every populated region's end / start population (the lowest ratio and how many fell below 0.8);
- per-country population, SoL (population-weighted), treasury and pop cash;
- total money at start and end (AI off must keep it exactly; AI on spends it only on missions);
- engine tick and AI time (mean of weeks 6.., P95) and the state hash.

    .venv\\Scripts\\python tools/verify_longrun.py --scenario data/scenario_1836.json --weeks 1000 --seed 42 --all-ai
    ... --json out.json
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def run(scenario: str, weeks: int, seed: int, all_ai: bool) -> dict:
    import numpy as np

    import game.core  # noqa: F401
    from game.ai import evaluate_all_ai_countries
    from game.core.engine import SimulationCore

    core = SimulationCore.load_scenario(scenario, seed=seed)
    st = core.state
    n_r = int(st.region_id.shape[0])

    def region_pop():
        return np.bincount(st.pop_region_id, weights=st.pop_size.astype(np.float64), minlength=n_r)[:n_r]

    p0, m0 = region_pop(), float(st.total_system_money())
    tick_ms, ai_ms = [], []
    n_c = int(st.country_id.shape[0])
    for _ in range(weeks):
        if all_ai:
            t = time.perf_counter()
            cmds = evaluate_all_ai_countries(core.create_snapshot(), list(range(n_c)))
            ai_ms.append((time.perf_counter() - t) * 1000)
            core.enqueue_commands(cmds)
        t = time.perf_counter()
        core.step_week()
        tick_ms.append((time.perf_counter() - t) * 1000)
    p1 = region_pop()
    populated = p0 > 0
    ratio = np.where(populated, p1 / np.maximum(p0, 1), np.nan)
    c_of_pop = st.region_owner_country_id[st.pop_region_id]
    w = st.pop_size.astype(np.float64)
    codes = list(st.country_idx_to_code)
    worst = [int(i) for i in np.argsort(np.nan_to_num(ratio, nan=9e9))[:3]]
    tm = np.array(tick_ms[5:]) if len(tick_ms) > 5 else np.array(tick_ms)
    return {
        "scenario": scenario, "weeks": weeks, "seed": seed, "ai": all_ai,
        "regions_populated": int(populated.sum()),
        "min_region_ratio": round(float(np.nanmin(ratio)), 3),
        "regions_below_0.8": int((ratio < 0.8).sum()),
        "worst": [(st.region_idx_to_code[i], int(p0[i]), int(p1[i])) for i in worst],
        "money": [round(m0, 2), round(float(st.total_system_money()), 2)],
        "sol": {codes[c]: round(float((st.pop_sol * w)[c_of_pop == c].sum() / max(1.0, w[c_of_pop == c].sum())), 2)
                for c in range(n_c)},
        "pop_by_country": {codes[c]: int(st.pop_size[c_of_pop == c].sum()) for c in range(n_c)},
        "treasury": {codes[c]: round(float(st.country_treasury[c]), 1) for c in range(n_c)},
        "pop_cash": {codes[c]: round(float(st.pop_cash[c_of_pop == c].sum()), 1) for c in range(n_c)},
        "tick_ms_mean": round(float(tm.mean()), 3), "tick_ms_p95": round(float(np.percentile(tm, 95)), 3),
        "ai_ms_mean": round(float(np.mean(ai_ms[5:])), 3) if len(ai_ms) > 5 else 0.0,
        "hash": st.compute_state_hash(),
    }


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--scenario", required=True)
    ap.add_argument("--weeks", type=int, default=400)
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--all-ai", action="store_true")
    ap.add_argument("--json", type=Path)
    args = ap.parse_args()
    res = run(args.scenario, args.weeks, args.seed, args.all_ai)
    text = json.dumps(res, ensure_ascii=False, indent=1)
    if args.json:
        args.json.write_text(text, encoding="utf-8")
    print(text)
    ok = res["regions_below_0.8"] == 0 and (args.all_ai or res["money"][0] == res["money"][1])
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
