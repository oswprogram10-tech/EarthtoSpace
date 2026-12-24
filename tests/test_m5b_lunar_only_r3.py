"""ETS-M5-B r3: the real-workforce rule for new buildings applies only at the 2035 Shackleton lunar base.

r2 applied "hire only idle workers of the same profession" to every new building; the independent review found an
Earth farm going from 50 workers / 1,200 payroll to far fewer. r3 keeps main everywhere except the Shackleton base
(internal region code ``luna_shackleton``) of a game started from the 2035 scenario. Added levels already used the
idle-worker rule everywhere on main and are unchanged; their Shackleton results are pinned here at payroll time.
Expected values for the non-Shackleton paths were measured on main f869d40 (tools/m5b_r3_scope_check.py).
"""

from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "tools") not in sys.path:
    sys.path.insert(0, str(ROOT / "tools"))

import game.core.engine as engine_mod  # noqa: E402
import m5b_shackleton_uncrewed_repro as repro  # noqa: E402
from game.core.commands import BuildModuleCommand  # noqa: E402
from game.core.constants import PROF_ENGINEER, PROF_LABORER, PROF_MACHINIST, PROF_MINER  # noqa: E402
from game.core.engine import SimulationCore  # noqa: E402

TEMPLATE = {PROF_LABORER: 10, PROF_MACHINIST: 20, PROF_ENGINEER: 20}


def _bldg(st, code: str, key: str) -> int:
    r = int(st.region_code_to_idx[code])
    return next(int(b) for b in np.flatnonzero(st.bldg_region_id == r) if st.bldg_idx_to_key[int(b)] == key)


def _unbuild(st, b: int, keep_cash: bool = False) -> None:
    owner = int(st.region_owner_country_id[int(st.bldg_region_id[b])])
    if not keep_cash:
        st.country_treasury[owner] += float(st.bldg_cash_reserve[b])
        st.bldg_cash_reserve[b] = 0.0
    st.bldg_level[b] = 0
    st.bldg_job_slots[b, :] = 0
    st.bldg_employed_by_prof[b, :] = 0
    st.bldg_employment_ratio[b] = 0.0


def _empty_region(st, code: str) -> None:
    """Residents to 0 (cash to the owner's treasury) and the region's jobs emptied, as weekly hiring would leave them."""
    r = int(st.region_code_to_idx[code])
    owner = int(st.region_owner_country_id[r])
    for p in np.flatnonzero(st.pop_region_id == r):
        st.country_treasury[owner] += float(st.pop_cash[p])
        st.pop_cash[p] = 0.0
        st.pop_size[p] = 0
    in_r = np.flatnonzero(st.bldg_region_id == r)
    st.bldg_employed_by_prof[in_r, :] = 0
    st.bldg_employment_ratio[in_r] = 0.0


def _complete_at_payroll(monkeypatch, core: SimulationCore, orders: list[tuple[str, str]], before_tick=None) -> dict:
    """Order (code, key) items, register them for a week, mark them finished; return stage 7's view of the next tick."""
    st = core.state
    cmds, targets = [], []
    for code, key in orders:
        r = int(st.region_code_to_idx[code])
        cmds.append(BuildModuleCommand(country_id=int(st.region_owner_country_id[r]), site_id=r, module_type_id=key))
        targets.append(_bldg(st, code, key))
    core.enqueue_commands(cmds)
    core.step_week()
    for q in st.construction_queue:
        if int(q["building_id"]) in targets:
            q["points_done"] = float(q["required_points"])
            q["weeks_elapsed"] = max(int(q["weeks_elapsed"]), int(q["min_weeks"]))
    if before_tick is not None:
        before_tick(core)
    seen: dict = {}
    orig = engine_mod.stage7_accounting_and_dividends

    def wrapped(state, *args):
        seen["level"] = [int(state.bldg_level[b]) for b in targets]
        seen["staff"] = [{int(p): int(n) for p, n in enumerate(state.bldg_employed_by_prof[b]) if n} for b in targets]
        orig(state, *args)
        seen["wages"] = [float(state.bldg_wages_paid[b]) for b in targets]

    monkeypatch.setattr(engine_mod, "stage7_accounting_and_dividends", wrapped)
    core.step_week()
    monkeypatch.setattr(engine_mod, "stage7_accounting_and_dividends", orig)
    return seen


# ---------------------------------------------------------------- added levels at Shackleton (main rule, pinned)
@pytest.mark.parametrize(
    "case, key, residents, elsewhere, added",
    [
        ("nobody", "building.space_isru_plant", None, 0, {}),
        ("one machinist", "building.space_isru_plant", {PROF_MACHINIST: 1}, 0, {PROF_MACHINIST: 1}),
        ("one miner: the ISRU level has miner jobs", "building.space_isru_plant", {PROF_MINER: 1}, 0, {PROF_MINER: 1}),
        ("one miner: no miner jobs in the habitat", "building.space_hab_module", {PROF_MINER: 1}, 0, {}),
        ("machinist already in the reactor", "building.space_isru_plant", {PROF_MACHINIST: 1}, 1, {}),
        ("enough people", "building.space_isru_plant", {PROF_MINER: 60, PROF_MACHINIST: 60, PROF_ENGINEER: 60}, 0,
         {PROF_MINER: 50, PROF_MACHINIST: 20, PROF_ENGINEER: 30}),
    ],
)
def test_shackleton_level_up_hires_only_idle_at_payroll(monkeypatch, case, key, residents, elsewhere, added):
    core = repro.build_synthetic(1000, wait_for_cargo=False, unbuilt=False)
    b = _bldg(core.state, repro.SITE, key)
    lvl0 = int(core.state.bldg_level[b])
    wage = float(core.state.bldg_wage_rate[b])

    def place(c):
        if residents:
            repro.place_residents(c, residents, elsewhere)

    seen = _complete_at_payroll(monkeypatch, core, [(repro.SITE, key)], place)
    assert seen["level"] == [lvl0 + 1]
    assert seen["staff"] == [added], case
    assert seen["wages"][0] == pytest.approx(wage * sum(added.values()), rel=0.05)


def test_shackleton_two_level_ups_same_week_share_one_worker(monkeypatch):
    core = repro.build_synthetic(1000, wait_for_cargo=False, unbuilt=False)
    keys = ("building.space_hab_module", "building.life_support_plant")
    seen = _complete_at_payroll(monkeypatch, core, [(repro.SITE, k) for k in keys],
                                lambda c: repro.place_residents(c, {PROF_MACHINIST: 1}))
    assert seen["level"] == [3, 3]
    assert sum(s.get(PROF_MACHINIST, 0) for s in seen["staff"]) == 1
    assert sum(seen["wages"]) == pytest.approx(1.0, rel=0.25)


def test_shackleton_two_new_sites_same_week_share_one_worker(monkeypatch):
    core = repro.build_synthetic(1000, wait_for_cargo=False)
    dome = _bldg(core.state, repro.SITE, "building.radiation_shield_dome")
    _unbuild(core.state, dome)
    seen = _complete_at_payroll(monkeypatch, core, [(repro.SITE, repro.FACILITY),
                                                    (repro.SITE, "building.radiation_shield_dome")],
                                lambda c: repro.place_residents(c, {PROF_MACHINIST: 1}))
    assert seen["level"] == [1, 1]
    assert sum(sum(s.values()) for s in seen["staff"]) == 1
    assert sum(seen["wages"]) == pytest.approx(1.2, rel=0.2)


# ---------------------------------------------------------------- everywhere else: main unchanged
def test_earth_farm_short_of_workers_keeps_main_staffing(monkeypatch):
    """1836 Saint-Pierre (France): idle laborers 20, machinists 7, engineers 2. main: 50 workers, payroll 1,200."""
    core = SimulationCore.load_scenario(ROOT / "data" / "scenario_1836.json", seed=1000)
    _unbuild(core.state, _bldg(core.state, "hist1836.FRA_SAINT_PIERRE", "building.earth_farm"), keep_cash=True)
    seen = _complete_at_payroll(monkeypatch, core, [("hist1836.FRA_SAINT_PIERRE", "building.earth_farm")])
    assert seen["staff"] == [TEMPLATE]
    assert seen["wages"] == [pytest.approx(1200.0)]


def test_earth_farm_level_up_keeps_main(monkeypatch):
    core = SimulationCore.load_scenario(ROOT / "data" / "scenario_1836.json", seed=1000)
    seen = _complete_at_payroll(monkeypatch, core, [("hist1836.FRA_SAINT_PIERRE", "building.earth_farm")])
    assert seen["level"] == [2]
    assert seen["staff"] == [{1: 80, 2: 20}]
    assert seen["wages"] == [pytest.approx(2400.0)]


@pytest.mark.parametrize("code", ["luna_tranquillitatis", "mars_arcadia"])
def test_other_bodies_and_bases_keep_main_even_when_empty(monkeypatch, code):
    """Same synthetic as Shackleton (nobody there, ISRU/farm unbuilt): main's 50 template workers stay."""
    core = SimulationCore.load_scenario(ROOT / "data" / "scenario_2035.json", seed=1000)
    key = "building.space_isru_plant" if code == "luna_tranquillitatis" else "building.hydroponic_farm"
    _empty_region(core.state, code)
    _unbuild(core.state, _bldg(core.state, code, key))
    seen = _complete_at_payroll(monkeypatch, core, [(code, key)])
    assert seen["staff"] == [TEMPLATE]


def test_1957_shackleton_site_keeps_main(monkeypatch):
    """Same region code, but a game started in 1957: not the 2035 pilot, main's behaviour (50 counted) stays."""
    core = SimulationCore.load_scenario(ROOT / "data" / "scenario_1957.json", seed=1000)
    seen = _complete_at_payroll(monkeypatch, core, [("luna_shackleton", "building.space_reactor")])
    assert seen["staff"] == [TEMPLATE] and seen["wages"] == [pytest.approx(50.0)]


def test_rule_follows_region_code_not_display_name(monkeypatch):
    """Renaming Shackleton keeps the rule; giving another base Shackleton's display name does not move it there."""
    core = repro.build_synthetic(1000, wait_for_cargo=False)
    st = core.state
    sh = int(st.region_code_to_idx[repro.SITE])
    tq = int(st.region_code_to_idx["luna_tranquillitatis"])
    names = st.region_display_names
    shack_name = names[sh] if sh < len(names) else ""
    while len(names) <= max(sh, tq):
        names.append("")
    names[sh] = "임시 이름"
    names[tq] = shack_name or "달 남극 섀클턴 기지"
    _empty_region(st, "luna_tranquillitatis")
    _unbuild(st, _bldg(st, "luna_tranquillitatis", "building.space_isru_plant"))
    seen = _complete_at_payroll(monkeypatch, core, [(repro.SITE, repro.FACILITY),
                                                    ("luna_tranquillitatis", "building.space_isru_plant")])
    assert seen["staff"] == [{}, TEMPLATE]
