"""Compare a space base's real power balance (stage 2) with the one left for the screen, the AI and the independence rule.

Stage 4 replaces the electricity demand and deficit of a region with the residents' household order; with the opt-in
power rules (game.economy.power_rules, ``--rules on``) it adds the two (docs/m5b_power_rules_opt_in_r1_report.md). This
tool changes nothing in the game: it reads the row right after stage 2 and again at the end of the week.

    python tools/power_display_check.py --weeks 400 --seed 1000 --ai all --rules on
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import game.core.engine as engine  # noqa: E402
from game.ai.controller import evaluate_all_ai_countries  # noqa: E402
from game.core.constants import LOCAL_ELECTRICITY as ELEC  # noqa: E402


def check(weeks: int, seed: int, ai: str, rules: bool) -> dict:
    stage2, row = engine.stage2_tiered_infrastructure, {}

    def watched(st, *args, **kwargs):
        out = stage2(st, *args, **kwargs)
        row["real"] = st.region_local_goods[:, ELEC].copy()
        return out

    engine.stage2_tiered_infrastructure = watched
    try:
        core = engine.SimulationCore.load_scenario(ROOT / "data" / "scenario_2035.json", seed=seed,
                                                    m5b_power=rules)
        st = core.state
        player = st.country_code_to_idx["EUR"] if ai == "others" else -1
        countries = [c for c in range(st.country_id.shape[0]) if c != player] if ai != "off" else []
        real_short = seen = 0
        lowest, share = 1e9, []
        for _ in range(weeks):
            if countries:
                core.enqueue_commands(evaluate_all_ai_countries(core.create_snapshot(), countries))
            core.step_week()
            for r in range(st.region_id.shape[0]):
                if st.region_has_atmosphere[r] or st.pop_size[st.pop_region_id == r].sum() <= 0:
                    continue
                supply, demand, _price, deficit = row["real"][r]
                shown = st.region_local_goods[r, ELEC]
                lowest = min(lowest, supply / demand)
                share.append(shown[1] / demand)
                if deficit > 1e-6:
                    real_short += 1
                    seen += shown[3] > 1e-6
        st.m5b_power = {}  # the hash of the economy alone, comparable with the always-on candidate (PR #31)
        return {"real_short": real_short, "seen": int(seen), "lowest": lowest,
                "demand_share": sorted(share)[len(share) // 2], "hash": core.get_state_hash()[:12]}
    finally:
        engine.stage2_tiered_infrastructure = stage2


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--weeks", type=int, default=400)
    ap.add_argument("--seed", type=int, default=1000)
    ap.add_argument("--ai", choices=("all", "others", "off"), default="all", help="others: EUR has no AI")
    ap.add_argument("--rules", choices=("on", "off"), default="on", help="the opt-in power rules")
    a = ap.parse_args()
    r = check(a.weeks, a.seed, a.ai, a.rules == "on")
    print(f"A. real power: {r['real_short']} base-weeks short, lowest supply/demand {r['lowest']:.3f}")
    print(f"B. shown power: {r['seen']} of those {r['real_short']} base-weeks shown as short; "
          f"shown demand is {r['demand_share']:.1%} of the real one (median)")
    print(f"hash without the rules record {r['hash']}")
