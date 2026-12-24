"""How full is each leg with a launch window, and who boards from low Earth orbit to Mars? Plain 2035 game; measures only.

    .venv\\Scripts\\python tools/leg_load_probe.py --seed 777 --player 0 --jitter 1 --weeks 3000
"""

from __future__ import annotations

import argparse
import os
import sys
from collections import Counter
from pathlib import Path

os.environ.setdefault("EARTHTOSPACE_SIM_THREADS", "1")
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import numpy as np  # noqa: E402

from game.ai import evaluate_all_ai_countries  # noqa: E402
from game.core.constants import ESCROW_IN_TRANSIT, GOOD_CODE_BY_ID  # noqa: E402
from game.core.engine import SimulationCore  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--seed", type=int, default=777)
    ap.add_argument("--player", type=int, default=0)
    ap.add_argument("--jitter", type=int, default=0, help="as in tools/cargo_table_probe.py")
    ap.add_argument("--weeks", type=int, default=3000)
    a = ap.parse_args()
    core = SimulationCore.load_scenario(ROOT / "data" / "scenario_2035.json", seed=a.seed)
    core.set_player_country(a.player)
    st = core.state
    if a.jitter:
        st.country_treasury *= 1.0 + 1e-4 * np.random.default_rng(a.jitter).uniform(-1.0, 1.0, st.country_treasury.shape)
    code, legs = st.region_idx_to_code, [e for e in range(len(st.edge_id)) if st.edge_synodic_weeks[e] > 10]
    mars = next(e for e in legs if code[st.edge_from_region[e]] == "earth_leo_hub" and code[st.edge_to_region[e]] == "mars_arcadia")
    fill, boarded, before = {e: [] for e in legs}, Counter(), {}
    while int(st.current_week) < a.weeks:
        core.enqueue_commands(evaluate_all_ai_countries(core.create_snapshot(), [c for c in range(6) if c != a.player]))
        week = int(st.current_week)
        core.step_week()
        live = np.flatnonzero(st.escrow_status == ESCROW_IN_TRANSIT)
        for e in legs:
            if 0.5 * (1.0 - np.cos(2.0 * np.pi * (week - st.edge_window_offset[e]) / st.edge_synodic_weeks[e])) < 0.35:
                left = ((st.escrow_waiting_window[live] == 1) & (st.escrow_edge_id[live] == e)).any()
                fill[e].append((week, float(st.edge_capacity_used[e] / st.edge_capacity_max[e]), left))
        now = {int(st.escrow_cargo_id[i]): (int(st.escrow_edge_id[i]) == mars and st.escrow_waiting_window[i] == 0, i) for i in live}
        for k, (aboard, i) in now.items():
            if aboard and not before.get(k, (False,))[0]:
                boarded[(code[st.escrow_dest_region[i]], GOOD_CODE_BY_ID[int(st.escrow_good_id[i])])] += float(st.escrow_qty[i])
        before = now
    for e in legs:
        x = np.array(fill[e], dtype=float)
        part = [x[(x[:, 0] >= w) & (x[:, 0] < w + 500), 1] for w in range(0, a.weeks, 500)]
        print(f"{code[st.edge_from_region[e]]} -> {code[st.edge_to_region[e]]}: open weeks, load by 500 weeks "
              f"{[round(float(p.mean()), 2) for p in part if len(p)]}, weeks with cargo left behind {100 * x[:, 2].mean():.0f}%")
    print("boarded to Mars:", {f"{d} {g}": f"{100 * q / sum(boarded.values()):.0f}%" for (d, g), q in boarded.most_common(12)})
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
