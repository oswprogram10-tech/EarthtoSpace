"""M42-001 (P0): hiring must move people, never lose them.

The stage 8 hiring kernel used to take hires out of the unemployed cohort and add them to "the first
pop of the target profession in the region". With no such pop the hires vanished (Codex audit:
100 unemployed, 20 jobs, no worker cohort -> 80 people left). It also only took from the first
unemployed cohort while counting the whole region's unemployed as available.
"""

from __future__ import annotations

import numpy as np
import pytest

import game.core  # noqa: F401  (import order: core before population)
from game.core.constants import PROF_UNEMPLOYED
from game.core.engine import SimulationCore
from game.population.qualifications import stage8_qualifications_and_hiring

R = 0  # hist1836.BRZ_ALAGOAS: 6 pops, 5 buildings


def _isolated_region(unemployed: list[int], jobs: dict[int, int], keep: dict[int, int] | None = None):
    """Region R with only the given unemployed cohorts (+ optional employed cohorts), and one open building
    whose slots are `jobs` (profession -> slots), nobody employed."""
    core = SimulationCore.load_scenario("data/scenario_1836.json", seed=42)
    st = core.state
    pm = np.flatnonzero(st.pop_region_id == R)
    keep = keep or {}
    st.pop_size[pm] = 0
    i = 0
    for size in unemployed:
        st.pop_profession[pm[i]] = PROF_UNEMPLOYED
        st.pop_size[pm[i]] = size
        i += 1
    for prof, size in keep.items():
        st.pop_profession[pm[i]] = prof
        st.pop_size[pm[i]] = size
        i += 1
    for p in pm[i:]:  # leftover rows: size 0 with a profession nobody hires for here
        st.pop_profession[p] = 12
    bm = np.flatnonzero(st.bldg_region_id == R)
    st.bldg_employed_by_prof[bm] = 0
    st.bldg_job_slots[bm] = 0
    b = bm[0]
    for prof, slots in jobs.items():
        st.bldg_job_slots[b, prof] = slots
    st.bldg_level[b] = max(1, int(st.bldg_level[b]))
    st.bldg_is_bankrupt[b] = 0
    st.bldg_throttle[b] = 1.0
    return core, st, b


def _region_people(st) -> int:
    return int(st.pop_size[st.pop_region_id == R].sum())


def _employed_in_region(st) -> np.ndarray:
    return st.bldg_employed_by_prof[st.bldg_region_id == R].sum(0)


def _people_by_prof(st) -> np.ndarray:
    m = st.pop_region_id == R
    return np.bincount(st.pop_profession[m], weights=st.pop_size[m], minlength=13).astype(np.int64)


def test_no_target_cohort_keeps_everyone():
    core, st, _ = _isolated_region([100], {1: 20})
    stage8_qualifications_and_hiring(st)
    assert _region_people(st) == 100
    by = _people_by_prof(st)
    emp = _employed_in_region(st)
    assert by[1] == emp[1] == 20 and by[PROF_UNEMPLOYED] == 80


def test_several_unemployed_cohorts_and_professions():
    core, st, _ = _isolated_region([30, 50], {1: 60, 2: 15})
    stage8_qualifications_and_hiring(st)
    assert _region_people(st) == 80
    by = _people_by_prof(st)
    emp = _employed_in_region(st)
    # every counted hire is a person who moved: employment never exceeds the profession's people
    for prof in (1, 2):
        assert emp[prof] <= by[prof]
    assert by[PROF_UNEMPLOYED] + by[1] + by[2] == 80
    assert emp[1] + emp[2] == 80 - by[PROF_UNEMPLOYED]


def test_zero_unemployed_and_existing_target():
    core, st, _ = _isolated_region([0], {1: 20}, keep={1: 5})
    stage8_qualifications_and_hiring(st)
    assert _region_people(st) == 5
    core, st, _ = _isolated_region([40], {1: 20}, keep={1: 5})
    stage8_qualifications_and_hiring(st)
    assert _region_people(st) == 45
    assert _people_by_prof(st)[1] >= _employed_in_region(st)[1]


def test_full_cohort_cap_refuses_instead_of_losing(monkeypatch):
    from game.population import qualifications as q

    monkeypatch.setattr(q, "MAX_POP_GROUPS_PER_REGION", 0)  # no room for a new cohort anywhere
    core, st, _ = _isolated_region([100], {1: 20})
    stage8_qualifications_and_hiring(st)
    assert _region_people(st) == 100
    assert _employed_in_region(st)[1] == 0  # refused: nowhere to put the hires


def test_after_hiring_save_and_next_ticks_stay_whole(tmp_path):
    from game.core.persistence import load_simulation, save_simulation

    core, st, _ = _isolated_region([100], {1: 20})
    stage8_qualifications_and_hiring(st)
    p = tmp_path / "h.sgs"
    save_simulation(core, p)
    other = load_simulation(p)
    assert other.state.compute_state_hash() == core.state.compute_state_hash()
    for _ in range(3):
        core.step_week()
        other.step_week()
        assert _region_people(core.state) == _region_people(other.state) > 0
    assert other.state.compute_state_hash() == core.state.compute_state_hash()
