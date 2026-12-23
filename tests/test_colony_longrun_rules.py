"""ETS-COLONY-LONGRUN-COLLAPSE-R1: the three rules that keep Bennu and Ceres alive in long 2035 games.

1. Settlers have the worker profession the base lacks most (only laborers went before).
2. A space plant short of cash does not raise its wage (it ran out of money for fuel before).
3. The independence rule counts imported alloys and steel, which cannot be stored, as dependence.
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

from game.core.constants import (
    GOOD_ID_BY_CODE,
    PROF_ENGINEER,
    PROF_LABORER,
    PROF_MACHINIST,
    TIER_POWER,
    TIER_RADIATOR,
)
from game.core.engine import SimulationCore
from game.economy.accounting import LOW_CASH_BUFFER_SHARE, stage7_accounting_and_dividends
from game.politics.independence import _compute_local_self_sufficiency_pct, compute_region_independence_metrics
from game.population.lifecycle import _stage8_apply_generations_and_migration_serial

ROOT = Path(__file__).resolve().parents[1]
S2035 = ROOT / "data" / "scenario_2035.json"
ALLOYS, STEEL = int(GOOD_ID_BY_CODE["goods.alloys"]), int(GOOD_ID_BY_CODE["goods.steel"])


@pytest.fixture()
def core():
    c = SimulationCore.load_scenario(S2035, seed=42)
    for _ in range(4):
        c.step_week()
    return c


def _residents(st, r) -> np.ndarray:
    return np.bincount(st.pop_profession[st.pop_region_id == r], weights=st.pop_size[st.pop_region_id == r], minlength=13)


def _plant(st, r, tier) -> int:
    return int(np.flatnonzero((st.bldg_region_id == r) & (st.bldg_tier == tier) & (st.bldg_level > 0))[0])


def _migrate(st, r) -> np.ndarray:
    """New residents by profession after one migration step (no births this week)."""
    st.pop_weekly_births[:] = 0
    st.current_week = 4 * (int(st.current_week) // 4 + 1)
    people, before = int(st.pop_size.sum()), _residents(st, r)
    _stage8_apply_generations_and_migration_serial(st)
    assert int(st.pop_size.sum()) == people
    return _residents(st, r) - before


# ---- 1. settlers ----

def test_bennu_gets_the_machinists_it_has_no_one_for(core):
    st = core.state
    r = st.region_code_to_idx["neo_bennu"]
    jobs = st.bldg_job_slots[st.bldg_region_id == r].sum(axis=0)
    short = jobs - _residents(st, r)
    assert max((PROF_ENGINEER, PROF_MACHINIST, PROF_LABORER), key=lambda q: short[q]) == PROF_MACHINIST
    came = _migrate(st, r)
    assert came[PROF_MACHINIST] > 0 and came.sum() == came[PROF_MACHINIST]


def test_a_base_with_no_open_worker_job_still_gets_the_largest_cohort(core):
    st = core.state
    r = st.region_code_to_idx["neo_bennu"]
    st.bldg_job_slots[st.bldg_region_id == r] = 0
    came = _migrate(st, r)
    assert came[PROF_LABORER] > 0 and came.sum() == came[PROF_LABORER]


def test_a_profession_earth_cannot_spare_is_not_waited_for(core):
    st = core.state
    r = st.region_code_to_idx["neo_bennu"]
    earth = (st.region_has_atmosphere[st.pop_region_id] == 1) & (
        st.region_owner_country_id[st.pop_region_id] == st.region_owner_country_id[r])
    st.pop_size[earth & (st.pop_profession == PROF_MACHINIST)] = 1200  # below the 1,250 a source cohort needs
    came = _migrate(st, r)
    assert came.sum() > 0 and came[PROF_MACHINIST] == 0


# ---- 2. wages ----

def _wage_step(st, b, cash_share: float) -> float:
    """Wage change of plant b over one profitable accounting step with open jobs, from this cash at the week's start."""
    st.bldg_cash_reserve[b] = cash_share * st.bldg_max_reserve[b]
    st.bldg_revenue[b], st.bldg_input_cost[b] = 1e5, 0.0
    st.bldg_employment_ratio[b] = np.float32(0.5)
    st.bldg_wage_rate[b], st.bldg_is_bankrupt[b] = 1.0, 0
    stage7_accounting_and_dividends(st)
    return float(st.bldg_wage_rate[b])


def test_a_space_plant_short_of_cash_does_not_raise_its_wage(core):
    st = core.state
    b = _plant(st, st.region_code_to_idx["neo_bennu"], TIER_POWER)
    assert _wage_step(st, b, LOW_CASH_BUFFER_SHARE - 0.01) == 1.0
    assert _wage_step(st, b, LOW_CASH_BUFFER_SHARE + 0.01) == pytest.approx(1.02)


def test_earth_plants_keep_the_old_wage_rule(core):
    st = core.state
    b = int(np.flatnonzero((st.region_has_atmosphere[st.bldg_region_id] == 1) & (st.bldg_level > 0) & (st.bldg_max_reserve > 0)
                           & (st.bldg_employed_by_prof.sum(axis=1) > 0) & (st.bldg_throttle > 0))[0])
    assert _wage_step(st, b, LOW_CASH_BUFFER_SHARE - 0.01) == pytest.approx(1.02)


# ---- 3. independence ----

def test_imported_radiator_alloys_and_habitat_steel_lower_self_sufficiency(core):
    st = core.state
    r = st.region_code_to_idx["asteroid_ceres"]
    people = float(st.pop_size[st.pop_region_id == r].sum())
    importing = _compute_local_self_sufficiency_pct(st, r, people)
    needs = np.isin(st.bldg_in_good_ids, (ALLOYS, STEEL)) & (st.bldg_region_id == r)[:, None]
    assert needs.any()
    # the same base when its own plant makes enough of both
    b = _plant(st, r, TIER_RADIATOR)
    st.bldg_out_good_ids[b, 2:4], st.bldg_out_qty_per_lvl[b, 2:4] = (ALLOYS, STEEL), 100.0
    making = _compute_local_self_sufficiency_pct(st, r, people)
    # two of the six life-support parts lose 65% of their value: 100 * 0.65 * 2 * 0.65 / 6
    assert making - importing == pytest.approx(100.0 * 0.65 * 2 * 0.65 / 6.0, abs=0.2)


def test_an_import_dependent_ceres_is_below_the_independence_line(core):
    st = core.state
    r = st.region_code_to_idx["asteroid_ceres"]
    assert compute_region_independence_metrics(st, r).capability_k < 65.0


# ---- the whole game ----

@pytest.mark.slow  # 9,000 weeks, about 40 s
def test_every_base_of_an_ai_off_game_lives_for_9000_weeks():
    c = SimulationCore.load_scenario(S2035, seed=1000)
    c.set_player_country(4)
    st = c.state
    bases = np.flatnonzero(st.region_has_atmosphere == 0)
    count = lambda: np.bincount(st.pop_region_id, weights=st.pop_size, minlength=st.region_id.shape[0])[bases]  # noqa: E731
    start, money = count(), c.get_total_system_money()
    for week in range(1, 9001):
        c.step_week()
        if week >= 1000 and week % 20 == 0:
            low = [st.region_idx_to_code[int(r)] for r, n, n0 in zip(bases, count(), start) if n < 1.5 * n0]
            assert not low, f"week {week}: {low}"
    assert c.get_total_system_money() == pytest.approx(money, abs=1.0)
