"""ETS-M4-6: Belgium pilot long run, per state (never only totals).

Runs data/scenario_1836_belgium_pilot.json for N weeks with BEL as the player (no AI for BEL), the AI for the
other six (--ai) or for nobody (--no-ai), and reports, per region, the start / minimum / end population, money
conservation every week, the world's worst region and the tick time. Exit 1 when money drifts, a state loses
more than --max-drop of its start population at any week, or a state is emptied.

    .venv\\Scripts\\python tools/m46_belgium_longrun.py --weeks 400 --seed 42 --ai --json out.json
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import numpy as np  # noqa: E402

from game.ai import evaluate_all_ai_countries  # noqa: E402
from game.core.engine import SimulationCore  # noqa: E402

PILOT = ROOT / "data" / "scenario_1836_belgium_pilot.json"


def run(weeks: int, seed: int, ai: bool, max_drop: float) -> dict:
    core = SimulationCore.load_scenario(str(PILOT), seed=seed)
    st = core.state
    bel = st.country_code_to_idx["BEL"]
    n_r = int(st.region_id.shape[0])
    sizes = lambda: np.bincount(st.pop_region_id, weights=st.pop_size, minlength=n_r)  # noqa: E731
    start = sizes()
    low = start.copy()
    m0 = st.total_system_money()
    worst_drift = 0.0
    ticks = []
    for _ in range(weeks):
        if ai:
            cmds = evaluate_all_ai_countries(core.create_snapshot(), [c for c in range(st.country_id.shape[0]) if c != bel])
            if cmds:
                core.enqueue_commands(cmds)
        t = time.perf_counter()
        core.step_week()
        ticks.append(time.perf_counter() - t)
        worst_drift = max(worst_drift, abs(st.total_system_money() - m0) / max(1.0, m0))
        low = np.minimum(low, sizes())
    end = sizes()
    codes = st.region_idx_to_code
    owner = st.region_owner_country_id
    bel_rows = [i for i in range(n_r) if int(owner[i]) == bel]
    per_state = {codes[i]: {"start": int(start[i]), "min": int(low[i]), "end": int(end[i]),
                            "min_ratio": round(float(low[i] / start[i]), 4), "end_ratio": round(float(end[i] / start[i]), 4)}
                 for i in bel_rows}
    ratio = np.where(start > 0, low / np.maximum(start, 1), 1.0)
    worst = int(np.argmin(ratio))
    fails = [c for c, v in per_state.items() if v["end"] <= 0 or v["min_ratio"] < 1.0 - max_drop]
    if worst_drift > 1e-9:
        fails.append(f"money drift {worst_drift:.3e}")
    return {"weeks": weeks, "seed": seed, "ai": ai, "hash": st.compute_state_hash(),
            "bel_states": per_state, "bel_treasury_end": round(float(st.country_treasury[bel]), 2),
            "world_worst_region": {"code": codes[worst], "min_ratio": round(float(ratio[worst]), 4)},
            "countries_min_ratio": {c: round(float(ratio[[i for i in range(n_r) if int(owner[i]) == k]].min()), 4)
                                    for c, k in sorted(st.country_code_to_idx.items())},
            "money_max_rel_drift": worst_drift, "tick_ms_mean": round(1000 * float(np.mean(ticks)), 2),
            "fails": fails}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--weeks", type=int, default=400)
    ap.add_argument("--seed", type=int, default=42)
    g = ap.add_mutually_exclusive_group()
    g.add_argument("--ai", dest="ai", action="store_true", default=True)
    g.add_argument("--no-ai", dest="ai", action="store_false")
    ap.add_argument("--max-drop", type=float, default=0.10, help="largest allowed fall below a state's start population")
    ap.add_argument("--json", type=Path)
    a = ap.parse_args()
    res = run(a.weeks, a.seed, a.ai, a.max_drop)
    text = json.dumps(res, ensure_ascii=False, indent=1)
    if a.json:
        a.json.write_text(text + "\n", encoding="utf-8")
    print(text)
    return 1 if res["fails"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
