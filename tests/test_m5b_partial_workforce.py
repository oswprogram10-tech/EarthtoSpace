"""ETS-M5-B r2: a newly built or extended facility hires, before payroll, only real idle workers of the same profession.

Synthetic 2035 saves of tools/m5b_shackleton_uncrewed_repro.py (Shackleton emptied, its ISRU plant an unbuilt site,
modules delivered by cargo in week 6, completion in week 9). Real resident cohorts are placed in the tick before
completion. Before r2, any resident at all made the new plant count all 50 template jobs (laborer 10, machinist 20,
engineer 20) as filled for that week's payroll, and the whole 60 went to the one resident.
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
from game.core.buildings import get_construction_spec  # noqa: E402
from game.core.commands import BuildModuleCommand, LaunchMissionCommand  # noqa: E402
from game.core.constants import PROF_ENGINEER, PROF_LABORER, PROF_MACHINIST, PROF_MINER, PROF_UNEMPLOYED  # noqa: E402

WC_GRANT = 0.15 * float(get_construction_spec(repro.FACILITY).cash_cost)
TEMPLATE = {PROF_LABORER: 10, PROF_MACHINIST: 20, PROF_ENGINEER: 20}  # job slots of a new building (unchanged)


def _payroll_view(monkeypatch, keys=(repro.FACILITY,)) -> list[dict]:
    """Per tick, as stage 7 sees it: each watched Shackleton building's level and staff, and resident cash in/out."""
    seen: list[dict] = []
    orig = engine_mod.stage7_accounting_and_dividends

    def wrapped(st, *args):
        r = int(st.region_code_to_idx[repro.SITE])
        bs = {st.bldg_idx_to_key[int(b)]: int(b) for b in np.flatnonzero(st.bldg_region_id == r)}
        rp = np.flatnonzero((st.pop_region_id == r) & (st.pop_size > 0))
        before = float(st.pop_cash[rp].sum())
        row = {"week": int(st.current_week) + 1,
               "staff": {k: st.bldg_employed_by_prof[bs[k]].copy() for k in keys},
               "level": {k: int(st.bldg_level[bs[k]]) for k in keys}}
        orig(st, *args)
        row["wages"] = {k: float(st.bldg_wages_paid[bs[k]]) for k in keys}
        row["resident_cash_gain"] = float(st.pop_cash[rp].sum()) - before
        seen.append(row)

    monkeypatch.setattr(engine_mod, "stage7_accounting_and_dividends", wrapped)
    return seen


def _at_completion(seen: list[dict], key: str = repro.FACILITY) -> dict:
    return next(s for s in seen if s["level"][key] == 1)


@pytest.mark.parametrize(
    "case, residents, elsewhere, hired",
    [
        ("nobody", None, 0, {}),
        ("one machinist", {PROF_MACHINIST: 1}, 0, {PROF_MACHINIST: 1}),
        ("one miner: no miner job in the template", {PROF_MINER: 1}, 0, {}),
        ("one unemployed: not yet qualified", {PROF_UNEMPLOYED: 1}, 0, {}),
        ("one machinist already working in the reactor", {PROF_MACHINIST: 1}, 1, {}),
        ("partial crew", {PROF_MACHINIST: 7, PROF_ENGINEER: 3, PROF_MINER: 5}, 0, {PROF_MACHINIST: 7, PROF_ENGINEER: 3}),
        ("more than enough", {PROF_LABORER: 30, PROF_MACHINIST: 30, PROF_ENGINEER: 30}, 0, TEMPLATE),
    ],
)
def test_new_facility_hires_only_real_idle_qualified_workers(monkeypatch, tmp_path, case, residents, elsewhere, hired):
    seen = _payroll_view(monkeypatch)
    rows = repro.run(11, False, save_dir=tmp_path, residents=residents, employed_elsewhere=elsewhere)
    done = next(r for r in rows if r["level"] == 1)
    assert done["week"] == 9  # cargo, completion week and order unchanged by the residents
    at = _at_completion(seen)
    staff = {int(p): int(n) for p, n in enumerate(at["staff"][repro.FACILITY]) if n}
    assert staff == hired, case
    n = sum(hired.values())
    assert at["wages"][repro.FACILITY] == pytest.approx(1.2 * n)
    assert done["slots"] == 50  # job slots unchanged
    assert done["cash"] == pytest.approx(WC_GRANT - 1.2 * n)  # working-capital grant, minus real wages only
    if residents is not None and sum(residents.values()) < 20 and not elsewhere:
        # the residents receive exactly the wages of the people really hired (nobody else lives there)
        assert at["resident_cash_gain"] == pytest.approx(1.2 * n)


def test_sufficient_crew_unchanged(monkeypatch, tmp_path):
    """Shackleton's own residents kept: the new plant still opens with all 50 jobs filled and pays 60 (as before)."""
    seen = _payroll_view(monkeypatch)
    repro.run(11, False, save_dir=tmp_path, uncrewed=False)
    at = _at_completion(seen)
    assert {int(p): int(n) for p, n in enumerate(at["staff"][repro.FACILITY]) if n} == TEMPLATE
    assert at["wages"][repro.FACILITY] == pytest.approx(60.0)


def _force_complete_next_tick(core, keys):
    for q in core.state.construction_queue:
        if core.state.bldg_idx_to_key[int(q["building_id"])] in keys:
            q["points_done"] = float(q["required_points"])
            q["weeks_elapsed"] = max(int(q["weeks_elapsed"]), int(q["min_weeks"]))


def test_same_week_orders_never_hire_one_person_twice(monkeypatch):
    """Two new sites and one added level complete in the same tick with one idle machinist: one hire in total."""
    keys = (repro.FACILITY, "building.radiation_shield_dome", "building.space_hab_module")
    core = repro.build_synthetic(1000, wait_for_cargo=False)
    st = core.state
    r = int(st.region_code_to_idx[repro.SITE])
    bs = {st.bldg_idx_to_key[int(b)]: int(b) for b in np.flatnonzero(st.bldg_region_id == r)}
    dome = bs["building.radiation_shield_dome"]
    st.bldg_level[dome] = 0
    st.bldg_job_slots[dome, :] = 0
    hab_slots0 = st.bldg_job_slots[bs["building.space_hab_module"]].copy()
    core.enqueue_commands([BuildModuleCommand(country_id=0, site_id=r, module_type_id=k) for k in keys])
    core.step_week()
    assert len(core.state.construction_queue) == 3
    _force_complete_next_tick(core, keys)
    repro.place_residents(core, {PROF_MACHINIST: 1})
    seen = _payroll_view(monkeypatch, keys)
    core.step_week()
    at = seen[-1]
    assert at["level"] == {repro.FACILITY: 1, "building.radiation_shield_dome": 1, "building.space_hab_module": 3}
    hires = {k: int(at["staff"][k][PROF_MACHINIST]) for k in keys}
    assert sum(hires.values()) == 1, hires
    assert sum(at["wages"].values()) == pytest.approx(1.2 * 1, rel=0.2)  # one wage, at that building's rate
    # job slots: new sites get the unchanged template, the added level the unchanged proportional rule
    assert {int(p): int(n) for p, n in enumerate(st.bldg_job_slots[dome]) if n} == TEMPLATE
    assert (st.bldg_job_slots[bs["building.space_hab_module"]] == (hab_slots0 * 3) // 2).all()


def test_level_up_in_partly_staffed_region_hires_only_idle(monkeypatch):
    """An added level hires only idle workers of the same profession (the existing rule, now shared): 2 of 40."""
    core = repro.build_synthetic(1000, wait_for_cargo=False)
    st = core.state
    r = int(st.region_code_to_idx[repro.SITE])
    hab = next(int(b) for b in np.flatnonzero(st.bldg_region_id == r)
               if st.bldg_idx_to_key[int(b)] == "building.space_hab_module")
    core.enqueue_commands([BuildModuleCommand(country_id=0, site_id=r, module_type_id="building.space_hab_module")])
    core.step_week()
    _force_complete_next_tick(core, ("building.space_hab_module",))
    repro.place_residents(core, {PROF_MACHINIST: 2})
    seen = _payroll_view(monkeypatch, ("building.space_hab_module",))
    core.step_week()
    at = seen[-1]
    assert at["level"]["building.space_hab_module"] == 3
    assert int(at["staff"]["building.space_hab_module"].sum()) == 2
    assert int(st.bldg_job_slots[hab, PROF_MACHINIST]) == 120


def test_save_before_completion_resumes_identically(tmp_path):
    """One machinist placed in week 8, the game saved and reopened there: same weeks, wages and hashes."""
    a = repro.run(12, False, save_dir=tmp_path / "a", residents={PROF_MACHINIST: 1})
    b = repro.run(12, False, save_dir=tmp_path / "b", residents={PROF_MACHINIST: 1}, save_at=8)
    assert [(r["week"], r["employed"], r["wages_paid"], r["hash"]) for r in a] == \
        [(r["week"], r["employed"], r["wages_paid"], r["hash"]) for r in b]
    done = next(r for r in b if r["level"] == 1)
    assert done["week"] == 9 and done["employed"] == 1 and done["wages_paid"] == pytest.approx(1.2)


def test_crewed_landing_is_not_a_resident_cohort(tmp_path):
    """The crewed landing mission succeeds, but no cohort row appears or grows at Shackleton and nobody is hired."""
    core = repro.build_synthetic(1000)
    st = core.state
    r = int(st.region_code_to_idx[repro.SITE])
    rows0 = np.flatnonzero(st.pop_region_id == r).tolist()
    n_pops0 = int(st.pop_size.shape[0])
    core.enqueue_commands([BuildModuleCommand(country_id=0, site_id=r, module_type_id=repro.FACILITY)])
    landed = False
    for _ in range(14):
        if int(st.current_week) == 2:  # as the repro tool (with this seed a week-0 launch fails in week 8)
            core.enqueue_commands([LaunchMissionCommand(country_id=0, mission_id="mission.lunar_crewed_landing")])
        core.step_week()
        landed |= any(e.get("type") == "MISSION" and e.get("success")
                      and e.get("mission_id") == "mission.lunar_crewed_landing" for e in core.last_week_events)
    assert landed
    assert np.flatnonzero(st.pop_region_id[:n_pops0] == r).tolist() == rows0
    assert not np.any(st.pop_region_id[n_pops0:] == r)
    assert int(st.pop_size[st.pop_region_id == r].sum()) == 0
    assert int(st.bldg_employed_by_prof[repro.site_building(core)].sum()) == 0
