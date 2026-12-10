"""F-04 reproduction (report only, no fix): the emergency supply flag.

engine.apply_pending_commands sets country_emergency_supply_flag[c] = 1 for an OpenTradeRouteCommand with
is_emergency=True *before* the duplicate / free-slot / path checks, and nothing ever sets it back to 0.
L2 trade (layers.py) then opens every later route of that country with is_emergency=flag, which gives the
route volume 20 instead of 8.

Part 1, minimal counterexample: one emergency route command that is rejected (no free route slot) still
sets the flag, and the country's next ordinary L2 route opens at volume 20.
Part 2, extent: AI-on runs (2035 / 1957 / 1836, 400 weeks, seeds 42/777/1000), per country: the week the
flag first went up, whether that first emergency command was itself rejected, how many emergency route
commands were rejected after setting the flag, and how many non-emergency (L2) routes opened at volume 20.

    .venv\\Scripts\\python tools/repro/f04_emergency_flag.py [--weeks 400] [--json out.json]
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))


def minimal() -> dict:
    import game.core  # noqa: F401
    from game.core.commands import PRIORITY_L1, OpenTradeRouteCommand
    from game.core.engine import SimulationCore

    core = SimulationCore.load_scenario(str(ROOT / "data" / "scenario_2035.json"), seed=42)
    st = core.state
    cid = 0
    mkts = [m for m in range(st.market_id.shape[0]) if int(st.market_owner_country_id[m]) == cid]
    other = [m for m in range(st.market_id.shape[0]) if int(st.market_owner_country_id[m]) != cid]
    st.route_active[:] = 1  # no free route slot: the emergency command must be rejected
    flag0 = int(st.country_emergency_supply_flag[cid])
    core.enqueue_commands([OpenTradeRouteCommand(country_id=cid, source_market=other[0], target_market=mkts[0],
                                                 good_id=47, is_import=True, is_emergency=True, priority=PRIORITY_L1)])
    core.apply_pending_commands()
    rej = [r for _, r in core.last_command_rejections]
    flag1 = int(st.country_emergency_supply_flag[cid])
    st.route_active[:] = 0
    snap = core.create_snapshot()
    return {"flag_before": flag0, "rejections": rej, "flag_after_rejected_command": flag1,
            "snapshot_flag_seen_by_ai": int(snap.country_emergency_supply_flag[cid]),
            "flag_cleared_anywhere": False}


def extent(scenario: str, weeks: int, seed: int) -> dict:
    import game.core  # noqa: F401
    from game.ai import evaluate_all_ai_countries
    from game.core.commands import PRIORITY_L1, OpenTradeRouteCommand
    from game.core.engine import SimulationCore

    core = SimulationCore.load_scenario(str(ROOT / "data" / scenario), seed=seed)
    st = core.state
    n_c = int(st.country_id.shape[0])
    codes = list(st.country_idx_to_code)
    out = {c: {"flag_week": None, "first_emergency_rejected": None, "emergency_cmds": 0,
               "emergency_rejected": 0, "l2_routes_at_20": 0, "l2_routes_at_8": 0} for c in codes}
    for _ in range(weeks):
        cmds = evaluate_all_ai_countries(core.create_snapshot(), list(range(n_c)))
        flags_before = st.country_emergency_supply_flag.copy()
        active_before = st.route_active.copy()
        core.enqueue_commands(cmds)
        core.step_week()
        rejected = {id(c) for c, _ in core.last_command_rejections}
        for c in cmds:
            if not isinstance(c, OpenTradeRouteCommand):
                continue
            row = out[codes[c.country_id]]
            if c.is_emergency and c.priority == PRIORITY_L1:
                row["emergency_cmds"] += 1
                row["emergency_rejected"] += id(c) in rejected
                if flags_before[c.country_id] == 0 and row["flag_week"] is None:
                    row["flag_week"] = int(st.current_week)
                    row["first_emergency_rejected"] = id(c) in rejected
        new = (st.route_active == 1) & (active_before == 0)
        for tr in new.nonzero()[0]:
            exp_c = int(st.market_owner_country_id[int(st.route_exporter_market[tr])])
            imp_c = int(st.market_owner_country_id[int(st.route_importer_market[tr])])
            vol = float(st.route_volume[tr])
            for c in cmds:
                if (isinstance(c, OpenTradeRouteCommand) and c.priority != PRIORITY_L1 and id(c) not in rejected
                        and c.source_market == int(st.route_exporter_market[tr])
                        and c.target_market == int(st.route_importer_market[tr])
                        and c.good_id == int(st.route_good_id[tr])):
                    out[codes[c.country_id]]["l2_routes_at_20" if vol >= 20.0 else "l2_routes_at_8"] += 1
                    break
    return {"scenario": scenario, "weeks": weeks, "seed": seed,
            "flag_end": {codes[c]: int(st.country_emergency_supply_flag[c]) for c in range(n_c)},
            "countries": out}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--weeks", type=int, default=400)
    ap.add_argument("--json", type=Path)
    args = ap.parse_args()
    res = {"minimal": minimal(), "runs": []}
    print(json.dumps(res["minimal"], ensure_ascii=False))
    for sc in ("scenario_2035.json", "scenario_1957.json", "scenario_1836.json"):
        for seed in (42, 777, 1000):
            r = extent(sc, args.weeks, seed)
            res["runs"].append(r)
            flagged = {k: v for k, v in r["countries"].items() if v["flag_week"] is not None}
            print(sc, seed, "flag_end", r["flag_end"], "flagged", json.dumps(flagged, ensure_ascii=False), flush=True)
    if args.json:
        args.json.write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
