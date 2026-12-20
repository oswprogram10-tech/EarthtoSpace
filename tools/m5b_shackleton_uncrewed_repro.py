"""ETS-M5-B: reproduce the uncrewed Shackleton facility payroll case on a fresh synthetic 2035 save.

Synthetic start (built here, never shipped as data): the 2035 scenario with every Shackleton resident cohort
emptied (their cash moved to the USA treasury, so total money is unchanged), every Shackleton job emptied (as
the weekly hiring step would do for a region with no people), and the ISRU plant set back to an unbuilt site
(level 0, no jobs; its cash reserve also moved to the treasury). The game is then saved and opened again with
the normal save/load path, the player (USA) orders the ISRU plant, and the week-by-week log shows when the
building materials actually arrive at Shackleton, when the plant completes, and its jobs and wages.

Run (repository root):  .venv\\Scripts\\python tools/m5b_shackleton_uncrewed_repro.py [--weeks 20] [--crewed-landing] [--crewed]
"""

from __future__ import annotations

import argparse
import sys
import tempfile
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from game.core.commands import BuildModuleCommand, LaunchMissionCommand  # noqa: E402
from game.core.constants import GOOD_ID_BY_CODE, STOCKPILE_OFFSET  # noqa: E402
from game.core.engine import SimulationCore  # noqa: E402
from game.core.persistence import load_simulation, save_simulation  # noqa: E402

SCENARIO = ROOT / "data" / "scenario_2035.json"
SITE = "luna_shackleton"
FACILITY = "building.space_isru_plant"
GID_MODULES = int(GOOD_ID_BY_CODE["goods.spacecraft_modules"])
GID_PROPELLANTS = int(GOOD_ID_BY_CODE["goods.propellants"])


def build_synthetic(seed: int = 1000, wait_for_cargo: bool = True, uncrewed: bool = True) -> SimulationCore:
    """2035 with an empty (uncrewed) Shackleton and its ISRU plant as an unbuilt site. Money is conserved.

    wait_for_cargo: Shackleton's spacecraft-module stock is emptied as well, so the plant can only be built once
    modules actually arrive by cargo (construction -> cargo arrival -> completion). Goods removed this way are part of
    the synthetic start, before the save; nothing is removed while the game runs.
    uncrewed=False keeps Shackleton's residents and jobs (the normal crewed comparison); only the plant is unbuilt.
    """
    core = SimulationCore.load_scenario(SCENARIO, seed=seed)
    st = core.state
    money0 = float(st.total_system_money())
    r = int(st.region_code_to_idx[SITE])
    owner = int(st.region_owner_country_id[r])
    if uncrewed:
        for p in np.flatnonzero(st.pop_region_id == r):
            st.country_treasury[owner] += float(st.pop_cash[p])
            st.pop_cash[p] = 0.0
            st.pop_size[p] = 0
        in_r = np.flatnonzero(st.bldg_region_id == r)
        st.bldg_employed_by_prof[in_r, :] = 0
        st.bldg_employment_ratio[in_r] = 0.0
    b = site_building(core)
    st.bldg_employed_by_prof[b, :] = 0
    st.bldg_employment_ratio[b] = 0.0
    st.country_treasury[owner] += float(st.bldg_cash_reserve[b])
    st.bldg_cash_reserve[b] = 0.0
    st.bldg_level[b] = 0
    st.bldg_job_slots[b, :] = 0
    if wait_for_cargo:
        st.region_stockpile[r, GID_MODULES - STOCKPILE_OFFSET] = 0.0
    assert abs(float(st.total_system_money()) - money0) < 1e-3 * max(1.0, abs(money0))
    return core


def site_building(core: SimulationCore) -> int:
    st = core.state
    r = int(st.region_code_to_idx[SITE])
    for b in np.flatnonzero(st.bldg_region_id == r):
        if st.bldg_idx_to_key[int(b)] == FACILITY:
            return int(b)
    raise RuntimeError(f"{FACILITY} not found at {SITE}")


def region_pop(core: SimulationCore, r: int) -> int:
    st = core.state
    return int(st.pop_size[st.pop_region_id == r].sum())


def run(weeks: int, crewed_landing: bool, seed: int = 1000, save_dir: Path | None = None,
        wait_for_cargo: bool = True, uncrewed: bool = True) -> list[dict]:
    """Synthetic save -> normal load -> order the plant -> weekly rows (the facts the report and tests read)."""
    tmp = Path(save_dir) if save_dir is not None else Path(tempfile.mkdtemp(prefix="m5b_"))
    path = save_simulation(build_synthetic(seed, wait_for_cargo, uncrewed), tmp / "m5b_shackleton_uncrewed.sav")
    core = load_simulation(path)
    st = core.state
    r = int(st.region_code_to_idx[SITE])
    owner = int(st.region_owner_country_id[r])
    core.set_player_country(owner)
    b = site_building(core)
    core.enqueue_commands([BuildModuleCommand(country_id=owner, site_id=r, module_type_id=FACILITY)])
    rows: list[dict] = []
    for _ in range(weeks):
        if crewed_landing and int(st.current_week) == 2:
            core.enqueue_commands([LaunchMissionCommand(country_id=owner, mission_id="mission.lunar_crewed_landing")])
        settled0 = int(st.escrow_settled_count_by_region[r])
        core.step_week()
        ev = list(core.last_week_events)
        rows.append({
            "week": int(st.current_week),
            "pop": region_pop(core, r),
            "level": int(st.bldg_level[b]),
            "slots": int(st.bldg_job_slots[b].sum()),
            "employed": int(st.bldg_employed_by_prof[b].sum()),
            "wages_paid": float(st.bldg_wages_paid[b]),
            "wage_rate": float(st.bldg_wage_rate[b]),
            "cash": float(st.bldg_cash_reserve[b]),
            "output": float(st.bldg_prev_tick_actual_output[b].sum()),
            "queue": [(q.get("points_done"), q.get("required_points"), q.get("stalled_reason"))
                      for q in st.construction_queue if int(q["building_id"]) == b],
            "events": [e.get("type") for e in ev if e.get("region_id") == r or e.get("building_id") == b
                       or str(e.get("type", "")).startswith(("MISSION", "CARGO"))],
            "missions": [(e.get("mission_id"), bool(e.get("success"))) for e in ev if e.get("type") == "MISSION"],
            "money": float(st.total_system_money()),
            "cargo_settled_here": int(st.escrow_settled_count_by_region[r]) - settled0,
            "modules_here": round(float(st.region_stockpile[r, GID_MODULES - STOCKPILE_OFFSET]), 2),
            "propellant_here": round(float(st.region_stockpile[r, GID_PROPELLANTS - STOCKPILE_OFFSET]), 2),
            "buffered": [dict(q.get("materials_buffered", {})) for q in st.construction_queue if int(q["building_id"]) == b],
        })
    return rows


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--weeks", type=int, default=20)
    ap.add_argument("--seed", type=int, default=1000)
    ap.add_argument("--crewed-landing", action="store_true")
    ap.add_argument("--crewed", action="store_true", help="keep Shackleton's residents (normal crewed comparison)")
    a = ap.parse_args()
    for row in run(a.weeks, a.crewed_landing, a.seed, uncrewed=not a.crewed):
        print(row)


if __name__ == "__main__":
    main()
