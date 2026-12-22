"""Power rules ON (game.economy.power_rules): a space base's power and heat-rejection plants keep buying their inputs
through a price jump (stage 3-4 cash). OFF keeps the old limit (test_industry_...).

Before: a building set aside 1.5 x last week's price for its inputs. The nuclear fuel price can jump more than fourfold
in a week, and a reactor with a full store and plenty of cash then got about a third of its fuel and the base lost power
the week after."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

from game.ai.controller import evaluate_all_ai_countries
from game.core.constants import (
    GOOD_ID_BY_CODE,
    LOCAL_ELECTRICITY,
    PROF_ENGINEER,
    STOCKPILE_OFFSET,
    TIER_INDUSTRY,
    TIER_LIFE_SUPPORT,
    TIER_POWER,
    TIER_RADIATOR,
)
from game.core.engine import SimulationCore
from game.core.state import SimState
from game.economy import power_rules
from game.economy.accounting import stage7_accounting_and_dividends
from game.economy.escrow import stage6_release_reserved_cash
from game.economy.market import stage4_clear_markets_and_trade
from game.economy.orders import stage3_aggregate_orders

ROOT = Path(__file__).resolve().parents[1]
FUEL = int(GOOD_ID_BY_CODE["goods.nuclear_fuel"])
PREV = 0.25  # last week's price as a share of the base price: the market floor


def _one_plant(tier: int, cash: float, wages: float = 0.0, rules: bool = True) -> SimState:
    """One plant needing 10 fuel a week from a store that holds just that; last week's price stood at the floor, and this week it is 4.6 times as high."""
    st = SimState.allocate(1, 0, 1, 1, 1, 0, 0)
    if rules:
        power_rules.enable(st)
    st.region_has_atmosphere[0] = 0
    st.region_stockpile_max[0, FUEL - STOCKPILE_OFFSET] = 10.0
    st.region_stockpile[0, FUEL - STOCKPILE_OFFSET] = 10.0
    st.bldg_tier[0] = tier
    st.bldg_in_good_ids[0, 0] = FUEL
    st.bldg_in_qty_per_lvl[0, 0] = 10.0
    st.bldg_cash_reserve[0] = cash
    if wages:
        st.bldg_employed_by_prof[0, PROF_ENGINEER] = 100
        st.bldg_wage_rate[0] = wages / 100.0
    st.market_prev_price[0, FUEL] = PREV * st.market_base_price[0, FUEL]
    return st


def _market_week(st) -> None:
    stage3_aggregate_orders(st)
    stage4_clear_markets_and_trade(st)


@pytest.mark.parametrize("tier", [TIER_RADIATOR, TIER_POWER])
def test_a_space_plant_with_cash_gets_its_whole_order_after_a_jump(tier):
    st = _one_plant(tier, cash=1e6)
    money = st.total_system_money()
    _market_week(st)
    price = float(st.market_current_price[0, FUEL])
    assert price == pytest.approx(4.6 * PREV * float(st.market_base_price[0, FUEL]))
    assert st.bldg_alloc_in_qty[0, 0] == pytest.approx(10.0)
    assert st.bldg_input_cost[0] == pytest.approx(10.0 * price)
    stage6_release_reserved_cash(st)
    assert st.bldg_reserved_cash[0] == 0.0
    assert st.bldg_cash_reserve[0] == pytest.approx(1e6 - 10.0 * price)
    stage7_accounting_and_dividends(st)  # a sale sits in the revenue column until here
    assert st.total_system_money() == pytest.approx(money, abs=1e-6)


@pytest.mark.parametrize("tier,earth,rules", [(TIER_INDUSTRY, 0, True), (TIER_LIFE_SUPPORT, 0, True), (TIER_POWER, 1, True),
                                              (TIER_POWER, 0, False), (TIER_RADIATOR, 0, False)])
def test_industry_life_support_earth_and_games_without_the_rules_keep_the_old_limit(tier, earth, rules):
    st = _one_plant(tier, cash=1e6, rules=rules)
    st.region_has_atmosphere[0] = earth
    limit = 1.5 * 10.0 * PREV * float(st.market_base_price[0, FUEL])
    _market_week(st)
    assert st.bldg_input_cost[0] == pytest.approx(limit) and st.bldg_alloc_in_qty[0, 0] < 9.0


def test_top_up_preserves_both_payroll_and_tax():
    st = _one_plant(TIER_POWER, cash=1e6)
    stage3_aggregate_orders(st)
    st.bldg_expected_wages[0] = 500.0
    st.bldg_expected_tax[0] = 100.0
    st.bldg_cash_reserve[0] = 601.0
    limit = float(st.bldg_reserved_cash[0]) + 1.0
    stage4_clear_markets_and_trade(st)
    assert st.bldg_input_cost[0] == pytest.approx(limit)
    assert st.bldg_cash_reserve[0] == 600.0
    assert 0 < st.bldg_alloc_in_qty[0, 0] < 10.0


def test_wages_stay_protected():
    st = _one_plant(TIER_POWER, cash=0.0, wages=500.0)
    bill = 10.0 * PREV * float(st.market_base_price[0, FUEL])  # at last week's price
    st.bldg_cash_reserve[0] = 500.0 + 1.6 * bill
    _market_week(st)
    assert st.bldg_input_cost[0] == pytest.approx(1.6 * bill)  # all it had beyond the wages, more than the old 1.5x
    assert st.bldg_cash_reserve[0] == pytest.approx(500.0)
    st = _one_plant(TIER_POWER, cash=0.0, wages=500.0)
    st.bldg_cash_reserve[0] = 500.0 + 0.5 * bill  # not even last week's bill: the order itself shrinks, as before
    _market_week(st)
    assert st.bldg_submitted_in_qty[0, 0] == pytest.approx(5.0)
    assert st.bldg_input_cost[0] <= 0.5 * bill + 1e-9 and st.bldg_cash_reserve[0] == pytest.approx(500.0)


@pytest.mark.parametrize("seed,ai", [(1000, True), (42, False)])
def test_2035_no_settled_base_loses_power_to_a_price_jump(monkeypatch, seed, ai):
    """Seed 1000 with the AI: fuel 225 -> 900 at W198. AI off: the first one came at W436 (Arcadia)."""
    import game.core.engine as eng

    stage2, short = eng.stage2_tiered_infrastructure, []

    def watched(st, *a, **k):  # read here: the market step later overwrites these rows
        out = stage2(st, *a, **k)
        for r in np.flatnonzero((st.region_has_atmosphere == 0) & (st.region_local_goods[:, LOCAL_ELECTRICITY, 3] > 1e-6)):
            if int(st.pop_size[st.pop_region_id == r].sum()) > 0:
                short.append((int(st.current_week), st.region_idx_to_code[r]))
        return out

    monkeypatch.setattr(eng, "stage2_tiered_infrastructure", watched)
    core = SimulationCore.load_scenario(ROOT / "data" / "scenario_2035.json", seed=seed, m5b_power=True)
    st = core.state
    worst_jump = 1.0
    for _ in range(260 if ai else 480):
        if ai:
            core.enqueue_commands(evaluate_all_ai_countries(core.create_snapshot(), list(range(st.country_id.shape[0]))))
        old = st.market_current_price[:, FUEL].copy()
        core.step_week()
        worst_jump = max(worst_jump, float((st.market_current_price[:, FUEL] / old).max()))
        fed = (st.bldg_level > 0) & (st.bldg_is_bankrupt == 0) & (st.bldg_tier <= TIER_POWER)
        fed &= st.region_has_atmosphere[st.bldg_region_id] == 0
        assert float(st.bldg_min_input_ratio[fed].min()) > 0.995
    assert worst_jump > 3.0  # the price still jumps (the market rule is unchanged); the bases just ride it out
    assert short == []


def test_saving_just_before_the_jump_and_a_second_run_give_the_same_game(tmp_path):
    from game.core.experiment_save import context_of
    from game.core.persistence import load_simulation, save_simulation

    def run(core, weeks):
        for _ in range(weeks):
            core.enqueue_commands(
                evaluate_all_ai_countries(core.create_snapshot(), list(range(core.state.country_id.shape[0])))
            )
            core.step_week()

    first = SimulationCore.load_scenario(ROOT / "data" / "scenario_2035.json", seed=1000, m5b_power=True)
    first.set_player_country(0)  # an opt-in save records its player country
    run(first, 197)
    loaded = load_simulation(save_simulation(first, tmp_path / "before_the_jump.sav"), experiment=context_of(first))
    second = SimulationCore.load_scenario(ROOT / "data" / "scenario_2035.json", seed=1000, m5b_power=True)
    run(first, 13)
    run(loaded, 13)
    run(second, 210)
    assert first.get_state_hash() == loaded.get_state_hash() == second.get_state_hash()
