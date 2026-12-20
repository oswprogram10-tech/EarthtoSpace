"""ETS-M5B-SHACKLETON-SUPPLY-R1: synthetic 2035 starts for the read-only Shackleton supply panel (tests, window smoke).

Every case starts from the real 2035 scenario and changes only what its name says, before any save; money is conserved
(an unbuilt building's cash goes to its owner's treasury). These are SYNTHETIC comparisons, not normal play:

* ``late_arrival``  - after 5 normal weeks the Shackleton food stock is cut to the reserve + 10 and the food cargo then
  on its last leg (#47 with seed 1000) is moved from arrival week 5 to week 8: the panel must show a caution (the
  stock runs out before the cargo arrives), then zero, then an actual depletion, then the real receipt.
* ``oxygen_rule``   - the life-support plant (the base's only O2/H2O maker) is unbuilt and the O2 tank set to 3,000:
  the game's normal rule (1 per resident per week) is then the net use, so the panel estimates at once; the tank runs
  dry and the game records the shortage (actual depletion).
* ``uncrewed``      - the residents are removed (tools/m5b_shackleton_uncrewed_repro, plants kept built).
* ``lost_cargo``    - after 2 normal weeks the LEO -> Shackleton leg is closed (capacity 0) while food cargo #47 is on
  its first leg: the engine marks it lost when it reaches that leg (the ledger's LOST state).

    .venv\\Scripts\\python tools/m5b_supply_synthetic.py --case late_arrival --save <file.sgs>
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))

import numpy as np  # noqa: E402

from game.core.constants import GOOD_ID_BY_CODE, STOCKPILE_OFFSET  # noqa: E402
from game.core.engine import SimulationCore  # noqa: E402
from game.core.persistence import save_simulation  # noqa: E402
from game.space import supply_readiness as sr  # noqa: E402

SCENARIO = ROOT / "data" / "scenario_2035.json"
SITE = "luna_shackleton"
FOOD = int(GOOD_ID_BY_CODE["goods.packaged_food"])
O2 = int(GOOD_ID_BY_CODE["local.oxygen"])
LATE_CARGO_WEEKS = 5  # normal weeks before the late-arrival change
LATE_NEW_ETA = 8
LATE_FOOD_ABOVE_RESERVE = 10.0
O2_TANK = 3000.0
CASES = ("late_arrival", "oxygen_rule", "uncrewed", "lost_cargo")


def _site(st) -> int:
    return int(st.region_code_to_idx[SITE])


def _food_cargo_to_site(st, r: int) -> list[int]:
    return [int(i) for i in np.flatnonzero((st.escrow_dest_region == r) & (st.escrow_good_id == FOOD)
                                           & (st.escrow_status == 0))]


def late_arrival(seed: int = 1000) -> SimulationCore:
    core = SimulationCore.load_scenario(SCENARIO, seed=seed)
    for _ in range(LATE_CARGO_WEEKS):
        core.step_week()
    st = core.state
    r = _site(st)
    sp = FOOD - STOCKPILE_OFFSET
    st.region_stockpile[r, sp] = sr.FOOD_RESERVE_SHARE * float(st.region_stockpile_max[r, sp]) + LATE_FOOD_ABOVE_RESERVE
    last_leg = [i for i in _food_cargo_to_site(st, r)
                if int(st.escrow_current_hop[i]) + 1 >= int(st.escrow_path_len[i]) and int(st.escrow_waiting_window[i]) == 0]
    if not last_leg:
        raise RuntimeError("no food cargo on its last leg to Shackleton at this week (seed?)")
    for i in last_leg:
        st.escrow_eta_week[i] = LATE_NEW_ETA
    return core


def oxygen_rule(seed: int = 1000) -> SimulationCore:
    core = SimulationCore.load_scenario(SCENARIO, seed=seed)
    st = core.state
    money0 = float(st.total_system_money())
    r = _site(st)
    owner = int(st.region_owner_country_id[r])
    for b in np.flatnonzero(st.bldg_region_id == r).tolist():
        if O2 in [int(g) for g in st.bldg_out_good_ids[b]]:
            st.country_treasury[owner] += float(st.bldg_cash_reserve[b])
            st.bldg_cash_reserve[b] = 0.0
            st.bldg_employed_by_prof[b, :] = 0
            st.bldg_employment_ratio[b] = 0.0
            st.bldg_job_slots[b, :] = 0
            st.bldg_level[b] = 0
    st.region_stockpile[r, O2 - STOCKPILE_OFFSET] = O2_TANK
    assert abs(float(st.total_system_money()) - money0) < 1e-3 * max(1.0, abs(money0))
    return core


def uncrewed(seed: int = 1000) -> SimulationCore:
    import m5b_shackleton_uncrewed_repro as repro

    return repro.build_synthetic(seed, wait_for_cargo=False, uncrewed=True, unbuilt=False)


def lost_cargo(seed: int = 1000) -> SimulationCore:
    core = SimulationCore.load_scenario(SCENARIO, seed=seed)
    for _ in range(2):
        core.step_week()
    st = core.state
    r = _site(st)
    hub = int(st.region_code_to_idx["earth_leo_hub"])
    for e in range(int(st.edge_id.shape[0])):
        if {int(st.edge_from_region[e]), int(st.edge_to_region[e])} == {hub, r}:
            st.edge_capacity_max[e] = 0.0
    return core


def build(case: str, seed: int = 1000) -> SimulationCore:
    return {"late_arrival": late_arrival, "oxygen_rule": oxygen_rule, "uncrewed": uncrewed,
            "lost_cargo": lost_cargo}[case](seed)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--case", choices=CASES, required=True)
    ap.add_argument("--seed", type=int, default=1000)
    ap.add_argument("--save", required=True)
    a = ap.parse_args()
    out = save_simulation(build(a.case, a.seed), a.save)
    print(f"synthetic {a.case} save: {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
