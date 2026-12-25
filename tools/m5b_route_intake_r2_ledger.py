"""ETS-M5B-ROUTE-INTAKE-R2: the reactors' fuel ledger, week by week (reads the game, changes nothing).

    python tools/m5b_route_intake_r2_ledger.py --arm P --seed 1000 --weeks 3432 --out DIR

A space reactor sets money aside before this week's price is known: order x price x 1.5. If this week's price is higher than 1.5 times the
price it was worked out with, it gets less fuel than it ordered, even beside a full store. For every reactor and week: the price two
settlements back (the normal game), the latest settled one (P), the one of this week; ordered, set aside, bought; and what the OTHER
price would have bought from the same order, cash and settlement (one week by itself, not another history). Writes DIR/ledger.<arm>.<ai>.<seed>.csv
and one line of totals."""

from __future__ import annotations

import argparse
import csv
import importlib.util
import json
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
FUEL = 52


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--arm", choices=("OFF", "B", "P", "BP"), required=True)
    p.add_argument("--seed", type=int, default=1000)
    p.add_argument("--ai", choices=("on", "off"), default="on")
    p.add_argument("--weeks", type=int, default=3432)
    p.add_argument("--out", type=Path, required=True)
    a = p.parse_args()
    import game.core.engine as E

    spec = importlib.util.spec_from_file_location("compare", ROOT / "tools/m5b_route_intake_compare.py")
    C = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(C)
    core = E.SimulationCore.load_scenario(ROOT / "data/scenario_2035.json", seed=a.seed, m5b_route_intake=a.arm if a.arm != "OFF" else False)
    st, real, box, rows = core.state, E.stage3_aggregate_orders, {}, []

    def stage3(s, *x, **k):
        box["old"], box["new"], box["cash"] = s.market_prev_price[:, FUEL].copy(), s.market_current_price[:, FUEL].copy(), s.bldg_cash_reserve.copy()
        out = real(s, *x, **k)
        box["aside"], box["pay"] = s.bldg_reserved_cash.copy(), s.bldg_expected_wages + s.bldg_expected_tax
        return out

    E.stage3_aggregate_orders = stage3
    while st.current_week < a.weeks:
        C.play(core, a.ai == "on")
        core.step_week()
        people = np.bincount(st.pop_region_id, weights=st.pop_size, minlength=len(st.region_id))
        for b in np.flatnonzero((st.bldg_in_good_ids == FUEL).any(axis=1) & (st.bldg_level > 0) & (st.region_has_atmosphere[st.bldg_region_id] == 0)):
            k, r = int(np.flatnonzero(st.bldg_in_good_ids[b] == FUEL)[0]), int(st.bldg_region_id[b])
            m, want = int(st.region_market_id[r]), float(st.bldg_submitted_in_qty[b, k])
            if want <= 0:
                continue
            free = max(0.0, float(box["cash"][b] - box["pay"][b]))
            this, old, new = float(st.market_current_price[m, FUEL]), float(box["old"][m]), float(box["new"][m])
            other = min(free, want * (old if "P" in a.arm else new) * 1.5)
            rows.append([int(st.current_week), str(st.region_idx_to_code[r]), round(old, 6), round(new, 6), round(this, 6), round(float(box["cash"][b]), 2), round(want, 6),
                         round(float(box["aside"][b]), 4), round(float(st.bldg_alloc_in_qty[b, k]), 6), round(min(want, other / this if this > 0 else want), 6),
                         round(float(st.region_stockpile[r, FUEL - 47]), 2), int(people[r])])
    a.out.mkdir(parents=True, exist_ok=True)
    with (a.out / f"ledger.{a.arm}.{a.ai}.{a.seed}.csv").open("w", newline="") as f:
        w = csv.writer(f, lineterminator="\n")
        w.writerow(["week", "settlement", "price_two_back", "price_latest", "price_this_week", "cash", "ordered", "set_aside", "bought", "other_price_would_buy", "store_after", "people"])
        w.writerows(rows)
    x = np.array([[*r[2:5], *r[6:11]] for r in rows], dtype=float)
    old, new, this, want, _aside, got, other, store = x.T
    short, oshort = got < want * (1 - 1e-6), other < want * (1 - 1e-6)
    print(json.dumps({"arm": a.arm, "ai": a.ai, "seed": a.seed, "hash": core.get_state_hash(), "reactor_weeks": len(x), "ordered": round(want.sum(), 1),
                      "bought_pct": round(100 * got.sum() / want.sum(), 2), "short_weeks": int(short.sum()), "short_beside_stock": int((short & (store > want)).sum()),
                      "other_price_short_weeks": int(oshort.sum()), "other_price_bought_pct": round(100 * other.sum() / want.sum(), 2),
                      "short_only_here": int((short & ~oshort).sum()), "short_only_with_the_other": int((~short & oshort).sum()),
                      "price_up_over_half_vs_latest": int((this > 1.5 * new).sum()), "price_up_over_half_vs_two_back": int((this > 1.5 * old).sum()),
                      "ups_and_downs": round(float(((this - new) * (new - old) < 0).mean()), 3)}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
