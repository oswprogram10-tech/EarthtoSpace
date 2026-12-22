"""ETS-M5C-D04-LIFESUPPORT-R1: measure in 2035 what each life-support law (D04) really does, and check the screen's lines.

The same game is played under the three options (every country, set at the start; test input). Every week and base it
compares the lines of the region window (game.economy.life_support_account) with an independent count: residents, the
tank before and after, the residents' orders and the treasury contract worked out from the state stage 4 sees. It then
compares the options with each other. Nothing in the game is changed by this tool and no save is written.

    .venv\\Scripts\\python tools/m5c_life_support_check.py --weeks 400 --seeds 42 777 1000

Exit code 0 = every line shown was right, no base fell below --keep of its people and, with the AI off, no money appeared
or vanished (the AI's missions and buildings spend some for good, so there it is only printed).
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import numpy as np  # noqa: E402

import game.core.engine as engine  # noqa: E402
from game.ai.controller import evaluate_all_ai_countries  # noqa: E402
from game.core.constants import LAW_SLOT_LIFE_SUPPORT, LOCAL_GOOD_OFFSET, STOCKPILE_OFFSET  # noqa: E402
from game.economy import life_support_account as LS  # noqa: E402
from game.economy.accounting import space_upkeep_contract_value  # noqa: E402

GIDS = [LOCAL_GOOD_OFFSET + g for g in LS.GOODS]
NAMES = ("market", "public", "rationing")


def play(law: int, seed: int, weeks: int, ai: bool, power: bool) -> dict:
    core = engine.SimulationCore.load_scenario(ROOT / "data" / "scenario_2035.json", seed=seed, m5b_power=power)
    st = core.state
    st.country_laws[:, LAW_SLOT_LIFE_SUPPORT] = law
    space = np.flatnonzero(st.region_layer != 0)
    people = lambda: {int(r): int(st.pop_size[st.pop_region_id == r].sum()) for r in space}  # noqa: E731
    start, low, bad, seen = people(), {}, [], {}
    out = {"short": 0, "treasury": 0.0, "dry": 0, "residents": 0.0, "drift": 0.0}
    stage4, stage6 = engine.stage4_clear_markets_and_trade, engine.stage6_life_support_judgment

    def after4(s, *args, **kwargs):
        done = stage4(s, *args, **kwargs)
        seen["due"] = {}
        for b in np.flatnonzero(np.isin(s.bldg_out_good_ids, GIDS).any(axis=1)).tolist():
            r = int(s.bldg_region_id[b])
            if s.region_has_atmosphere[r] == 0 and s.bldg_is_bankrupt[b] == 0 and s.bldg_level[b] > 0:
                seen["due"][r] = seen["due"].get(r, 0.0) + space_upkeep_contract_value(
                    b, r, int(s.bldg_tier[b]), float(s.bldg_efficiency[b]), s.bldg_level, s.bldg_employment_ratio,
                    s.bldg_out_good_ids, s.bldg_out_qty_per_lvl, s.region_local_goods)
        return done

    def around6(s):
        tank = s.region_stockpile[:, [g - STOCKPILE_OFFSET for g in GIDS]].copy()
        seen["need"] = {int(r): float(s.pop_size[s.pop_region_id == r].sum()) for r in space}
        stage6(s)
        seen["used"] = tank - s.region_stockpile[:, [g - STOCKPILE_OFFSET for g in GIDS]]
        seen["input"] = {int(r): float(s.bldg_min_input_ratio[(s.bldg_region_id == r) & np.isin(
            s.bldg_out_good_ids, GIDS).any(axis=1)].max(initial=0.0)) for r in space}

    engine.stage4_clear_markets_and_trade, engine.stage6_life_support_judgment = after4, around6
    money = st.total_system_money()
    try:
        for w in range(1, weeks + 1):
            if ai:
                core.enqueue_commands(evaluate_all_ai_countries(core.create_snapshot(), list(range(len(st.country_id)))))
            core.step_week()
            for r, n in people().items():
                low[r] = min(low.get(r, n), n)
            for r in space.tolist():
                a = LS.account(st, r)
                if max(a.need) <= 0.0:
                    continue
                due = seen["due"].get(r, 0.0)
                right = (a.need == (seen["need"][r],) * 2 and np.allclose(a.delivered, seen["used"][r], atol=1e-6)
                         and a.residents_paid == 0.0 == float(st.pop_order_good_qty[:, GIDS].sum())
                         and a.treasury_paid is not None and abs(a.treasury_paid - due) <= 1e-6 * max(1.0, due))
                if not right:
                    bad.append(f"W{w} {st.region_idx_to_code[r]}: {a}, contract {due:,.0f}")
                out["short"] += min(d - n for d, n in zip(a.delivered, a.need)) < -1e-9
                out["treasury"] += a.treasury_paid or 0.0
                out["dry"] += bool(a.treasury_paid) and seen["input"][r] <= 0.0
                out["residents"] += a.residents_paid
    finally:
        engine.stage4_clear_markets_and_trade, engine.stage6_life_support_judgment = stage4, stage6
    out["drift"] = st.total_system_money() / money - 1.0
    out["keep"] = min(low[r] / n for r, n in start.items() if n)
    out["bad"] = bad
    out["end"] = [a.copy() for a in (st.region_local_goods, st.region_stockpile, st.pop_cash, st.pop_size, st.country_treasury)]
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--weeks", type=int, default=60)
    ap.add_argument("--seeds", type=int, nargs="+", default=[42])
    ap.add_argument("--keep", type=float, default=0.9)
    ap.add_argument("--power", action="store_true", help="with the opt-in power rules (PR #33)")
    a = ap.parse_args()
    ok = True
    for seed in a.seeds:
        for ai in (True, False):
            runs = [play(law, seed, a.weeks, ai, a.power) for law in range(3)]
            for name, x in zip(NAMES, runs):
                good = not x["bad"] and x["keep"] >= a.keep and x["residents"] == 0.0 and (ai or abs(x["drift"]) < 1e-9)
                ok = ok and good
                same = all(np.array_equal(p, q) for p, q in zip(runs[0]["end"], x["end"]))
                print(f"{'OK  ' if good else 'FAIL'} seed {seed} {a.weeks}w AI {'on ' if ai else 'off'} {name:9} short base-weeks "
                      f"{x['short']}, residents paid {x['residents']:,.0f}, treasury paid {x['treasury']:,.0f} (weeks without "
                      f"any input {x['dry']}), money {x['drift']:+.2e}, lowest base {x['keep']:.2f}"
                      f"{', same world as market' if same and name != 'market' else ''}", flush=True)
                for line in x["bad"][:3]:
                    print("     ", line)
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
