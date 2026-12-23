"""Why did the reactor fuel of a new base run out? One line per week, read-only (ETS-M5B-PAID-PRESTOCK-R2).

    .venv\\Scripts\\python tools/m5b_fuel_trace.py neptune_orbit --seed 777 --owner BRZ --mode A --weeks 6600 --csv out.csv

Columns: fuel in the base's store and on its way, what the reactor asks for in a week, fuel the owner's Earth port could give above
its own reserve (a fifth of its store), the owner's treasury, rows of the cargo table in use, what experiment A lacked, asked for
and why not more (game/space/supply_trial.py), and what really left. ``--more-rows N``: tools/m5b_cargo_slots.py."""

from __future__ import annotations

import argparse
import csv
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools import m5b_cargo_slots as slots, m5b_supply_compare as cmp  # noqa: E402  (sets the thread count before numpy loads)

import numpy as np  # noqa: E402

from game.core.constants import ESCROW_IN_TRANSIT, GOOD_ID_BY_CODE, STOCKPILE_OFFSET, TIER_POWER  # noqa: E402
from game.core.engine import SimulationCore  # noqa: E402

FUEL = GOOD_ID_BY_CODE["goods.nuclear_fuel"]
SP = FUEL - STOCKPILE_OFFSET
COLUMNS = ("week", "rows", "store", "on_the_way", "asked_by_reactor", "port_above_reserve", "treasury", "missing", "asked", "why", "sent")


def trace(body: str, seed: int, owner: str, mode: str, weeks: int, more: int = 0, ai: bool = True) -> list[tuple]:
    policy = str(cmp.policy_file(False, 1.0, Path(tempfile.mkdtemp())))
    core = SimulationCore.load_scenario(cmp.flow.SCENARIO, seed=seed, m5b_frontier=policy, m5b_supply_trial="off" if mode == "control" else mode)
    st = core.state
    me = int(st.country_code_to_idx[owner])
    core.set_player_country(me)
    player, port, last, out = cmp.Player(body, 60, False), cmp.flow.S._owner_earth_regions(st, me)[0], int(st.escrow_next_cargo_id), []
    size = int(st.escrow_status.shape[0])
    for week in range(weeks):
        core.enqueue_commands((cmp.others(core) if ai else []) + player.orders(core))
        if more and st.escrow_status.shape[0] == size and np.count_nonzero(st.escrow_status == ESCROW_IN_TRANSIT) >= size - slots.NEAR:
            slots.longer(st, more)
        core.step_week()
        r = cmp.flow._site(st, body)
        if r >= 0:
            mine = np.flatnonzero((st.escrow_status == ESCROW_IN_TRANSIT) & (st.escrow_dest_region == r) & (st.escrow_good_id == FUEL))
            line = next((e for e in core.last_week_events if e.get("type") == "M5B_PRESTOCK" and e.get("good") == "goods.nuclear_fuel"), {})
            power = [b for b in np.flatnonzero(st.bldg_region_id == r).tolist() if int(st.bldg_tier[b]) == TIER_POWER]
            out.append((week, int(np.count_nonzero(st.escrow_status == ESCROW_IN_TRANSIT)), round(float(st.region_stockpile[r, SP]), 2),
                        round(float(st.escrow_qty[mine].sum()), 2), round(sum(float(st.bldg_submitted_in_qty[b, 0]) for b in power), 3),
                        round(float(st.region_stockpile[port, SP] - 0.2 * st.region_stockpile_max[port, SP]), 1),
                        round(float(st.country_treasury[me])), round(line.get("missing", 0.0), 1), round(line.get("asked", 0.0), 1),
                        line.get("why", ""), round(float(st.escrow_qty[mine][st.escrow_cargo_id[mine] >= last].sum()), 2)))
        last = int(st.escrow_next_cargo_id)
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("body")
    ap.add_argument("--seed", type=int, default=777)
    ap.add_argument("--owner", default="BRZ")
    ap.add_argument("--mode", choices=("control", "A", "P1", "P1A"), default="A")
    ap.add_argument("--weeks", type=int, default=6600)
    ap.add_argument("--more-rows", type=int, default=0)
    ap.add_argument("--csv", default="")
    a = ap.parse_args()
    rows = trace(a.body, a.seed, a.owner, a.mode, a.weeks, a.more_rows)
    if a.csv:
        with open(a.csv, "w", newline="", encoding="utf-8") as f:
            csv.writer(f, lineterminator="\n").writerows([COLUMNS, *rows])
    dry = [x[0] for x in rows if x[2] <= 0.0 and x[4] > 0.0]
    print(f"{a.body} {a.mode} seed {a.seed}: weeks without fuel {len(dry)}, first {dry[0] if dry else None}, most rows {max(x[1] for x in rows)}")
    print("  sent", [(x[0], x[10]) for x in rows if x[10] > 0.0])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
