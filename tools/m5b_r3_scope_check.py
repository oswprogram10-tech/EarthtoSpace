"""ETS-M5-B r3: where does the lunar-base staffing rule apply? Same cases, run on any checkout, compared by JSON.

Each case starts from a shipped scenario (seed 1000), optionally turns one building back into an unbuilt site (level 0,
no jobs; its cash reserve moved to the owner's treasury, so money is unchanged), orders it (new building) or its next
level (level-up), lets the order register for one week, then marks it finished so it completes in the next tick. Stage 7
(payroll) of that tick is observed: the building's level, workers by profession, wages paid (capped by the building's
cash, so a new building's 15% working-capital grant often limits it). idle_before_tick: idle laborers, machinists and
engineers (the new-building job template) just before that tick. The state hash is recorded
right after that tick and 4 weeks later. Run the same script on main, r2 and r3 and compare the JSON files.

    .venv\\Scripts\\python tools/m5b_r3_scope_check.py --json out.json [--root <checkout>]
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ap = argparse.ArgumentParser()
ap.add_argument("--json", required=True)
ap.add_argument("--root", default=str(Path(__file__).resolve().parents[1]))
ARGS = ap.parse_args()
ROOT = Path(ARGS.root).resolve()
sys.path.insert(0, str(ROOT))

import numpy as np  # noqa: E402

import game.core.engine as engine_mod  # noqa: E402
from game.core.commands import BuildModuleCommand  # noqa: E402
from game.core.engine import SimulationCore  # noqa: E402

# (name, scenario, region code, building key, mode) - mode "new": unbuild then build; "new_site": already level 0;
# "levelup": order the next level of the building as it is; "new_keep_cash": as "new" but the building keeps its cash
# reserve, so the payroll is not capped by the new building's working-capital grant
CASES = [
    ("지구 농장 인력 부족 1836 생피에르 신규", "scenario_1836.json", "hist1836.FRA_SAINT_PIERRE", "building.earth_farm", "new"),
    ("지구 농장 인력 부족 1836 생피에르 신규(기존 현금 유지)", "scenario_1836.json", "hist1836.FRA_SAINT_PIERRE",
     "building.earth_farm", "new_keep_cash"),
    ("지구 농장 인력 부족 1836 생피에르 증축", "scenario_1836.json", "hist1836.FRA_SAINT_PIERRE", "building.earth_farm", "levelup"),
    ("지구 농장 2035 KSC 신규", "scenario_2035.json", "earth_usa_ksc", "building.earth_farm", "new"),
    ("화성 2035 아카디아 수경 농장 신규", "scenario_2035.json", "mars_arcadia", "building.hydroponic_farm", "new"),
    ("다른 달 기지 2035 고요의 바다 ISRU 신규", "scenario_2035.json", "luna_tranquillitatis", "building.space_isru_plant", "new"),
    ("빈 궤도 1957 LEO 허브 원자로 자리", "scenario_1957.json", "earth_leo_hub", "building.space_reactor", "new_site"),
    ("빈 달 기지 1957 섀클턴 원자로 자리", "scenario_1957.json", "luna_shackleton", "building.space_reactor", "new_site"),
    ("달 기지 2035 섀클턴 ISRU 신규(주민 유지)", "scenario_2035.json", "luna_shackleton", "building.space_isru_plant", "new"),
]


def run_case(scenario: str, code: str, key: str, mode: str) -> dict:
    core = SimulationCore.load_scenario(ROOT / "data" / scenario, seed=1000)
    st = core.state
    r = int(st.region_code_to_idx[code])
    owner = int(st.region_owner_country_id[r])
    b = next(int(x) for x in np.flatnonzero(st.bldg_region_id == r) if st.bldg_idx_to_key[int(x)] == key)
    if mode in ("new", "new_keep_cash"):
        if mode == "new":
            st.country_treasury[owner] += float(st.bldg_cash_reserve[b])
            st.bldg_cash_reserve[b] = 0.0
        st.bldg_level[b] = 0
        st.bldg_job_slots[b, :] = 0
        st.bldg_employed_by_prof[b, :] = 0
        st.bldg_employment_ratio[b] = 0.0
    level0 = int(st.bldg_level[b])
    core.set_player_country(owner)
    core.enqueue_commands([BuildModuleCommand(country_id=owner, site_id=r, module_type_id=key)])
    core.step_week()
    rejected = [str(x) for x in core.last_command_rejections]
    queued = [q for q in st.construction_queue if int(q["building_id"]) == b]
    if not queued:
        return {"error": "order not queued", "rejections": rejected}
    for q in queued:
        q["points_done"] = float(q["required_points"])
        q["weeks_elapsed"] = max(int(q["weeks_elapsed"]), int(q["min_weeks"]))
    seen: dict = {"idle_before_tick": {p: int(v) for p, v in zip((2, 4, 6), core._idle_workers_by_profession(r)[[2, 4, 6]])}}
    orig = engine_mod.stage7_accounting_and_dividends

    def wrapped(state, *args):
        seen["level"] = int(state.bldg_level[b])
        seen["staff"] = {int(p): int(n) for p, n in enumerate(state.bldg_employed_by_prof[b]) if n}
        orig(state, *args)
        seen["wages"] = round(float(state.bldg_wages_paid[b]), 6)
        seen["cash_after_payroll"] = round(float(state.bldg_cash_reserve[b]), 6)
        seen["wage_rate"] = round(float(state.bldg_wage_rate[b]), 6)

    engine_mod.stage7_accounting_and_dividends = wrapped
    try:
        core.step_week()
    finally:
        engine_mod.stage7_accounting_and_dividends = orig
    out = {"level_before": level0, "region_pop": int(st.pop_size[st.pop_region_id == r].sum()), **seen,
           "slots_after": int(st.bldg_job_slots[b].sum()), "staff_end_of_tick": int(st.bldg_employed_by_prof[b].sum()),
           "hash_after_tick": core.get_state_hash()[:16]}
    for _ in range(4):
        core.step_week()
    out["hash_plus4"] = core.get_state_hash()[:16]
    out["money"] = round(float(st.total_system_money()), 2)
    return out


def main() -> None:
    res = {name: run_case(sc, code, key, mode) for name, sc, code, key, mode in CASES}
    Path(ARGS.json).write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    for k, v in res.items():
        print(k, {x: v.get(x) for x in ("level", "staff", "wages", "idle_before_tick", "hash_plus4", "error")})


if __name__ == "__main__":
    main()
