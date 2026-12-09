"""Unit tests for Phase 3: game/population baskets, qualifications, and lifecycle."""

from __future__ import annotations

import numpy as np

from game.core.constants import (
    GOOD_ID_BY_CODE,
    LOCAL_OXYGEN,
    PROF_ACADEMIC,
    PROF_CAPITALIST,
    PROF_CLERK,
    PROF_ENGINEER,
    PROF_MACHINIST,
    PROF_QUAL_MULT,
    PROF_UNEMPLOYED,
)
from game.core.state import SimState
from game.population.baskets import stage3_compute_pop_orders
from game.population.lifecycle import stage6_life_support_judgment, stage8_pops_lifecycle
from game.population.qualifications import compute_weekly_qual_cap, stage8_qualifications_and_hiring


def test_8_baskets_substitution_and_budget_scaling():
    st = SimState.allocate(1, 0, 1, 1, 2, 1, 0, era=5)
    st.region_has_atmosphere[0] = 1
    grain_id = GOOD_ID_BY_CODE["goods.grain"]
    pfood_id = GOOD_ID_BY_CODE["goods.packaged_food"]
    st.bldg_out_good_ids[0, 0] = grain_id
    st.bldg_prev_tick_actual_output[0, 0] = 500.0
    st.region_stockpile[0, grain_id - 47] = 500.0
    st.region_stockpile_max[0, grain_id - 47] = 1000.0
    st.region_stockpile[0, pfood_id - 47] = 500.0
    st.region_stockpile_max[0, pfood_id - 47] = 1000.0

    # Make grain very cheap ($10) and packaged_food expensive ($60) -> grain share dominates
    st.market_prev_price[0, grain_id] = 10.0
    st.market_prev_price[0, pfood_id] = 60.0

    st.pop_region_id[0] = 0
    st.pop_size[0] = 1000
    st.pop_sol[0] = 12.0
    st.pop_cash[0] = 100_000.0

    stage3_compute_pop_orders(st)
    assert st.pop_order_good_qty[0, grain_id] > st.pop_order_good_qty[0, pfood_id]
    # SoL >= 10 unlocks basket 2 (luxury food) and basket 7 (mobility)
    assert st.pop_order_good_qty[0, GOOD_ID_BY_CODE["goods.meat"]] > 0.0

    # Budget constraint scales orders down proportionally
    st.pop_cash[0] = 50.0
    stage3_compute_pop_orders(st)
    # Total cost at prev_price should be <= pop_cash (+ tiny float rounding)
    est_cost = float(np.sum(st.pop_order_good_qty[0, :57] * st.market_prev_price[0, :57]))
    assert est_cost <= 50.0 + 1e-6


def test_13_professions_qualification_formula_and_wage_priority():
    cap_clerk = compute_weekly_qual_cap(1000.0, 0.8, 2, 10, PROF_CLERK, PROF_QUAL_MULT)
    expected_clerk = 1000.0 * (0.002 + 0.008 * 0.8 + 0.003 * 2.0 + 0.005 * 1.0) * 1.00
    assert abs(cap_clerk - expected_clerk) < 1e-9

    cap_eng = compute_weekly_qual_cap(1000.0, 0.8, 2, 10, PROF_ENGINEER, PROF_QUAL_MULT)
    assert abs(cap_eng - expected_clerk * 0.45) < 1e-9

    cap_cap = compute_weekly_qual_cap(1000.0, 0.8, 2, 10, PROF_CAPITALIST, PROF_QUAL_MULT)
    assert abs(cap_cap - expected_clerk * 0.15) < 1e-9

    # Wage-ordered hiring: building 1 pays $20, building 0 pays $5 -> building 1 hires first
    st = SimState.allocate(1, 0, 1, 1, 2, 2, 0)
    st.region_edu_inst_lvl[0] = 5
    st.region_uni_levels[0] = 10
    st.bldg_region_id[:] = 0
    st.bldg_wage_rate[0] = 5.0
    st.bldg_wage_rate[1] = 20.0
    st.bldg_job_slots[0, PROF_ENGINEER] = 50
    st.bldg_job_slots[1, PROF_ENGINEER] = 10
    st.bldg_employment_ratio[:] = 0.0

    st.pop_region_id[:] = 0
    st.pop_profession[0] = PROF_UNEMPLOYED
    st.pop_size[0] = 2000
    st.pop_literacy[0] = 1.0
    st.pop_profession[1] = PROF_ENGINEER
    st.pop_size[1] = 100
    st.pop_literacy[1] = 1.0

    stage8_qualifications_and_hiring(st)
    assert st.bldg_employed_by_prof[1, PROF_ENGINEER] == 10  # highest-wage building filled completely first


def test_oxygen_depletion_mortality_and_radical_spike():
    st = SimState.allocate(1, 0, 1, 1, 0, 1, 0)
    st.region_has_atmosphere[0] = 0
    st.region_stockpile[0, 10] = 0.0  # 0 oxygen
    st.region_stockpile[0, 11] = 5000.0
    st.pop_region_id[0] = 0
    st.pop_size[0] = 5000
    st.pop_radical_ratio[0] = 0.02
    st.pop_basket_target_cost[0] = 100.0
    st.pop_basket_spent[0] = 100.0

    stage6_life_support_judgment(st)
    assert st.region_local_goods[0, LOCAL_OXYGEN, 3] == 1.0

    stage8_pops_lifecycle(st)
    assert st.region_weekly_deaths[0] > 0
    assert st.pop_radical_ratio[0] > 0.20
    assert st.pop_size[0] < 5000
