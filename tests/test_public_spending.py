"""Government transfers (stage 7b): closed money flow, reserve floor, needs-based targeting."""

from __future__ import annotations

import numpy as np

from game.core.engine import SimulationCore
from game.economy.accounting import (
    PUBLIC_CASH_TARGET_WEEKS,
    stage7_public_spending,
)

SCENARIO = "data/scenario_2035.json"


def _poor_core() -> SimulationCore:
    core = SimulationCore.load_scenario(SCENARIO, seed=42)
    st = core.state
    # Every pop needs 100/week and holds no cash: all are below PUBLIC_CASH_TARGET_WEEKS of basket cost.
    st.pop_basket_target_cost[:] = 100.0
    st.pop_cash[:] = 0.0
    return core


def test_public_spending_conserves_money_and_reaches_only_own_pops():
    core = _poor_core()
    st = core.state
    usa = st.country_idx_to_code.index("USA")
    st.country_treasury[:] = 0.0
    st.country_treasury[usa] = 50_000_000.0
    money_before = st.total_system_money()

    spent = stage7_public_spending(st)

    assert spent[usa] > 0.0
    assert abs(st.total_system_money() - money_before) < 1e-3
    assert abs((50_000_000.0 - st.country_treasury[usa]) - spent[usa]) < 1e-3
    owner_of_pop = st.region_owner_country_id[st.pop_region_id]
    # Other countries have no treasury, so their pops receive nothing.
    assert np.all(st.pop_cash[owner_of_pop != usa] == 0.0)
    assert np.all(st.pop_cash[(owner_of_pop == usa) & (st.pop_size > 0)] > 0.0)
    # Nobody is topped up beyond the target.
    assert np.all(st.pop_cash <= PUBLIC_CASH_TARGET_WEEKS * st.pop_basket_target_cost + 1e-6)


def test_public_spending_keeps_infrastructure_reserve():
    core = _poor_core()
    st = core.state
    usa = st.country_idx_to_code.index("USA")
    # A tiny treasury is below the upkeep reserve for USA's space stations: nothing is paid out.
    st.country_treasury[usa] = 1_000.0
    spent = stage7_public_spending(st)
    assert spent[usa] == 0.0
    assert st.country_treasury[usa] == 1_000.0


def test_public_spending_skips_pops_with_enough_cash():
    core = _poor_core()
    st = core.state
    st.pop_cash[:] = PUBLIC_CASH_TARGET_WEEKS * st.pop_basket_target_cost + 1.0
    treasury_before = st.country_treasury.copy()
    spent = stage7_public_spending(st)
    assert np.all(spent == 0.0)
    assert np.array_equal(st.country_treasury, treasury_before)
