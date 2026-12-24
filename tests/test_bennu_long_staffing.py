"""Bennu (neo_bennu, 2035) slowly lost its oxygen: every new engineer went to the reactor, none to the radiators.

A colony grows by about one person at a time. The share of one worker in proportion to each building's vacancy rounds to 0
everywhere, and the rest used to be handed out in building index order, so the first building (the reactor) got them all.
By week ~850 it made more heat than the unstaffed radiators could reject, life support ran at 83%, and the oxygen and
water tanks were empty at week 1,085 (2,325 -> 1,796 people). The usual 1,000-week check ended just before that.
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

from game.ai import evaluate_all_ai_countries
from game.core.constants import LOCAL_THERMAL, PROF_ENGINEER, STOCKPILE_OFFSET, GOOD_ID_BY_CODE
from game.core.engine import SimulationCore
from game.population.qualifications import stage8_qualifications_and_hiring

SCENARIO = Path(__file__).resolve().parents[1] / "data" / "scenario_2035.json"
WEEKS = 1300
# A settlement may never fall this far below its own earlier peak (the defect: 23.7%, seen with AI off and AI on).
MAX_DROP_FROM_PEAK = 0.10
TANKS = [GOOD_ID_BY_CODE[c] - STOCKPILE_OFFSET for c in ("local.oxygen", "local.water")]


def _bennu(st) -> tuple[int, np.ndarray]:
    r = int(st.region_code_to_idx["neo_bennu"])
    return r, np.flatnonzero(st.bldg_region_id == r)


def _add_engineers_one_by_one(n: int) -> tuple[object, np.ndarray, np.ndarray]:
    """Bennu's own start, then ``n`` weeks with one more engineer each: the hiring step alone, nothing else moves."""
    st = SimulationCore.load_scenario(SCENARIO, seed=42).state
    r, b = _bennu(st)
    cohort = int(np.flatnonzero((st.pop_region_id == r) & (st.pop_profession == PROF_ENGINEER))[0])
    stage8_qualifications_and_hiring(st)  # the start's own idle engineers
    before = st.bldg_employed_by_prof[b, PROF_ENGINEER].copy()
    for _ in range(n):
        st.pop_size[cohort] += 1
        stage8_qualifications_and_hiring(st)
    return st, b, st.bldg_employed_by_prof[b, PROF_ENGINEER] - before


def test_engineers_arriving_one_at_a_time_are_not_all_sent_to_the_first_building():
    st, b, got = _add_engineers_one_by_one(150)
    assert got.sum() == 150  # everybody is hired once, nobody twice
    filled = st.bldg_employed_by_prof[b, PROF_ENGINEER] / st.bldg_job_slots[b, PROF_ENGINEER]
    # Even staffing: no facility is more than one person's share fuller than another.
    assert filled.max() - filled.min() <= 1.0 / st.bldg_job_slots[b, PROF_ENGINEER].min() + 1e-9, filled


def test_hiring_never_exceeds_jobs_or_people():
    st, b, _ = _add_engineers_one_by_one(700)  # more people than Bennu has engineer jobs
    r, _ = _bennu(st)
    slots = st.bldg_job_slots[b, PROF_ENGINEER]
    assert (st.bldg_employed_by_prof[b, PROF_ENGINEER] <= slots).all()
    assert st.bldg_employed_by_prof[b].sum() <= st.pop_size[st.pop_region_id == r].sum()


def _run(all_ai: bool, seed: int):
    core = SimulationCore.load_scenario(SCENARIO, seed=seed)
    st = core.state
    n_r = int(st.region_id.shape[0])
    space = np.flatnonzero(st.region_has_atmosphere == 0)
    r, _ = _bennu(st)
    countries = list(range(int(st.country_id.shape[0])))
    money0 = core.get_total_system_money()
    start = peak = np.bincount(st.pop_region_id, weights=st.pop_size, minlength=n_r)
    drop, drop_week = np.zeros(n_r), np.zeros(n_r, dtype=int)
    tank_low, hot_weeks = np.inf, 0
    for w in range(1, WEEKS + 1):
        if all_ai:
            core.enqueue_commands(evaluate_all_ai_countries(core.create_snapshot(), countries))
        core.step_week()
        pop = np.bincount(st.pop_region_id, weights=st.pop_size, minlength=n_r)
        peak = np.maximum(peak, pop)
        d = 1.0 - pop / np.maximum(peak, 1.0)
        drop_week[d > drop] = w
        drop = np.maximum(drop, d)
        tank_low = min(tank_low, float(st.region_stockpile[r, TANKS].min()))
        hot_weeks += float(st.region_local_goods[r, LOCAL_THERMAL, 3]) > 0.0
    fell = {st.region_idx_to_code[i]: (round(float(drop[i]), 3), int(drop_week[i]))
            for i in space.tolist() if start[i] > 0 and drop[i] > MAX_DROP_FROM_PEAK}
    return core, money0, fell, tank_low, hot_weeks


def test_every_settlement_holds_1300_weeks_without_ai():
    """No AI commands. The seeds give the same run here (nothing random happens without commands), so one is enough."""
    core, money0, fell, tank_low, hot_weeks = _run(False, 42)
    assert not fell, f"settlements fell below their peak (share, week): {fell}"
    assert tank_low > 0.0  # Bennu's oxygen and water never run out
    assert hot_weeks == 0  # and its radiators keep up with its reactor
    assert core.get_total_system_money() == pytest.approx(money0, rel=1e-9)  # closed account
    assert float(core.state.region_stockpile.min()) >= 0.0


@pytest.mark.slow
@pytest.mark.parametrize("seed", [42, 777, 1000])
def test_every_settlement_holds_1300_weeks_with_ai(seed):
    core, money0, fell, tank_low, _hot = _run(True, seed)
    assert not fell, f"settlements fell below their peak (share, week): {fell}"
    assert tank_low > 0.0
    assert core.get_total_system_money() <= money0 * (1.0 + 1e-9)  # AI missions spend money, nothing creates it


@pytest.mark.slow
def test_same_seed_same_state_after_1300_weeks():
    a, b = (_run(False, 42)[0].get_state_hash() for _ in range(2))
    assert a == b
