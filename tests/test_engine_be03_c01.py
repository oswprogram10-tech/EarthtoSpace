"""ENGINE-BE03-C01: essential utilities reserve enough cash for a Stage-4 price spike.

Stage 3 prices the order at the t-2 price and reserves 1.5x of it. When the Stage-4 clearing price
jumps to the 1.75x-base cap, a life-support plant with plenty of cash and a region with plenty of
stock still bought only ~22% of its ice (2035, seed 42, neo_bennu, week 998: 83 deaths).
The fix reserves up to the worst buyer price for tier <= TIER_LIFE_SUPPORT in airless regions, capped by
spendable cash. Earth (atmosphere) utilities keep the old 1.5x rule.

These tests drive the real Stage 3 -> Stage 4 -> Stage 6 release path on a one-region state and check
that nothing is created: no free goods, no money outside the ledger, no purchase beyond cash or stock.
"""

from __future__ import annotations

import numpy as np
import pytest

from game.core.constants import (
    GOOD_ID_BY_CODE,
    LAW_SLOT_TRADE,
    OWNER_COUNTRY,
    STOCKPILE_OFFSET,
    TIER_INDUSTRY,
    TIER_LIFE_SUPPORT,
    TIER_POWER,
    TRADE_LAW_FREE_TRADE,
    TRADE_LAW_ISOLATIONISM,
    TRADE_LAW_MERCANTILISM,
    TRADE_LAW_PROTECTIONISM,
    encode_owner_entity_id,
)
from game.core.state import SimState
from game.economy.accounting import verify_invariants
from game.economy.escrow import stage6_release_reserved_cash
from game.economy.market import _trade_law_tariffs, compute_clearing_price, stage4_clear_markets_and_trade
from game.economy.orders import (
    CLEARING_PRICE_CAP_MULT,
    ESSENTIAL_RESERVE_PRICE_MULT,
    MAX_IMPORT_TARIFF_RATE,
    stage3_aggregate_orders,
)

ICE = GOOD_ID_BY_CODE["goods.water_ice"]
ICE_SP = ICE - STOCKPILE_OFFSET
STEEL = GOOD_ID_BY_CODE["goods.steel"]
ICE_PER_WEEK = 8.0
STOCK_CAP = 1000.0
LOW_PRICE_FRAC = 0.26  # bottom of the observed bang-bang cycle (Stage 3 sees this t-2 price)


def _state(tiers, *, stock: float, cash, prev_price_frac: float = LOW_PRICE_FRAC, qty=ICE_PER_WEEK, atmosphere: int = 0) -> SimState:
    """One region (airless unless atmosphere=1) with its own market; every building takes `qty` ice a week."""
    n = len(tiers)
    st = SimState.allocate(1, 0, 1, 1, n, 0, 0, era=5)
    st.country_treasury[0] = 100_000.0
    st.country_laws[0, LAW_SLOT_TRADE] = TRADE_LAW_FREE_TRADE
    st.market_owner_country_id[0] = 0
    st.region_has_atmosphere[0] = atmosphere
    st.region_owner_country_id[0] = 0
    st.region_market_id[0] = 0
    st.region_stockpile[0, ICE_SP] = stock
    st.region_stockpile_max[0, ICE_SP] = STOCK_CAP
    cash = list(cash) if isinstance(cash, (list, tuple)) else [cash] * n
    qty = list(qty) if isinstance(qty, (list, tuple)) else [qty] * n
    for b, tier in enumerate(tiers):
        st.bldg_region_id[b] = 0
        st.bldg_owner_entity_id[b] = encode_owner_entity_id(OWNER_COUNTRY, 0)
        st.bldg_tier[b] = tier
        st.bldg_level[b] = 1
        st.bldg_cash_reserve[b] = cash[b]
        st.bldg_max_reserve[b] = 1_000_000.0
        st.bldg_in_good_ids[b, 0] = ICE
        st.bldg_in_qty_per_lvl[b, 0] = qty[b]
    st.market_prev_price[0, ICE] = prev_price_frac * st.market_base_price[0, ICE]
    return st


def _run_stage3_to_6(st: SimState) -> dict:
    goods0 = st.snapshot_all_goods()
    money0 = st.total_system_money()
    cash0 = st.bldg_cash_reserve.copy()
    stage3_aggregate_orders(st)
    reserved = st.bldg_reserved_cash.copy()
    orders = st.bldg_submitted_in_qty[:, 0].copy()
    stage4_clear_markets_and_trade(st)
    price = float(st.market_current_price[0, ICE])
    stage6_release_reserved_cash(st)
    # Stage 4 also pays space utility upkeep contracts (treasury -> bldg_revenue); Stage 7 turns that
    # revenue into building cash. We stop before Stage 7, so count it as money still in the books.
    verify_invariants(st, goods0, money0 - float(st.bldg_revenue.sum()))
    return {
        "cash0": cash0,
        "reserved": reserved,
        "orders": orders,
        "price": price,
        "bought": st.bldg_alloc_in_qty[:, 0].copy(),
        "paid": st.bldg_input_cost.copy(),
        "cash1": st.bldg_cash_reserve.copy(),
    }


def _old_reservation(st_prev_price: float, qty: float, spendable: float) -> float:
    """The pre-fix Stage-3 reservation (orders.py before ENGINE-BE03-C01), for comparison."""
    desired = qty * st_prev_price
    if desired > spendable:
        return spendable
    return min(spendable, 1.5 * desired)


def test_reserve_multiplier_matches_the_worst_stage4_buyer_price():
    """If market.py changes its price cap or tariffs, the reservation ceiling must follow."""
    base = 50.0
    assert compute_clearing_price(base, 0.0, 1e12) == pytest.approx(CLEARING_PRICE_CAP_MULT * base)
    rates = [_trade_law_tariffs(law)[2] for law in (TRADE_LAW_FREE_TRADE, TRADE_LAW_MERCANTILISM, TRADE_LAW_PROTECTIONISM, TRADE_LAW_ISOLATIONISM)]
    assert max(rates) == pytest.approx(MAX_IMPORT_TARIFF_RATE)
    assert ESSENTIAL_RESERVE_PRICE_MULT == pytest.approx(CLEARING_PRICE_CAP_MULT * (1.0 + MAX_IMPORT_TARIFF_RATE))


def test_price_spike_with_enough_cash_and_stock_buys_the_full_order():
    """The C01 case: t-2 price at the floor, Stage-4 price at the cap, cash and stock are plentiful."""
    st = _state([TIER_LIFE_SUPPORT], stock=150.0, cash=10_000.0)
    base = float(st.market_base_price[0, ICE])
    r = _run_stage3_to_6(st)
    assert r["price"] == pytest.approx(1.75 * base)  # the spike really happened
    # Before the fix only 1.5 x t-2 cost was reserved: 22% of the order at the spike price.
    old = _old_reservation(LOW_PRICE_FRAC * base, ICE_PER_WEEK, 10_000.0)
    assert old / r["price"] < 0.25 * ICE_PER_WEEK
    assert r["orders"][0] == pytest.approx(ICE_PER_WEEK)  # order quantity is not changed by the fix
    assert r["bought"][0] == pytest.approx(ICE_PER_WEEK)
    assert r["paid"][0] == pytest.approx(ICE_PER_WEEK * r["price"])
    assert r["cash1"][0] == pytest.approx(r["cash0"][0] - r["paid"][0])  # one payment, rest returned
    assert st.bldg_reserved_cash[0] == 0.0
    assert st.region_stockpile[0, ICE_SP] == pytest.approx(150.0 - ICE_PER_WEEK)


def test_spike_without_enough_cash_buys_only_what_cash_pays_for():
    st = _state([TIER_LIFE_SUPPORT], stock=150.0, cash=5.0 * 50.0)
    r = _run_stage3_to_6(st)
    assert r["reserved"][0] == pytest.approx(r["cash0"][0])  # capped by cash, no credit
    assert r["bought"][0] == pytest.approx(r["cash0"][0] / r["price"])
    assert r["bought"][0] < ICE_PER_WEEK
    assert r["cash1"][0] >= -1e-9
    assert r["cash1"][0] == pytest.approx(r["cash0"][0] - r["paid"][0])


def test_zero_cash_buys_nothing():
    st = _state([TIER_LIFE_SUPPORT], stock=150.0, cash=0.0)
    r = _run_stage3_to_6(st)
    assert r["reserved"][0] == 0.0
    assert r["bought"][0] == 0.0
    assert r["cash1"][0] == 0.0
    assert st.region_stockpile[0, ICE_SP] == 150.0


def test_expected_wages_are_never_reserved_for_inputs():
    st = _state([TIER_LIFE_SUPPORT], stock=150.0, cash=0.0)
    st.bldg_employed_by_prof[0, 0] = 10
    st.bldg_wage_rate[0] = 30.0
    wages = 10 * 30.0
    st.bldg_cash_reserve[0] = wages + 200.0
    r = _run_stage3_to_6(st)
    assert r["reserved"][0] == pytest.approx(200.0)
    assert r["paid"][0] <= 200.0 + 1e-9
    assert r["cash1"][0] >= wages - 1e-9


def test_no_stock_buys_nothing_and_returns_the_whole_reservation():
    st = _state([TIER_LIFE_SUPPORT], stock=0.0, cash=10_000.0)
    r = _run_stage3_to_6(st)
    assert r["reserved"][0] > 0.0
    assert r["bought"][0] == 0.0
    assert r["paid"][0] == 0.0
    assert r["cash1"][0] == r["cash0"][0]
    assert st.bldg_reserved_cash[0] == 0.0


def test_stock_below_demand_sells_only_the_stock():
    st = _state([TIER_LIFE_SUPPORT], stock=3.0, cash=10_000.0)
    r = _run_stage3_to_6(st)
    assert r["bought"][0] == pytest.approx(3.0)
    assert st.region_stockpile[0, ICE_SP] == pytest.approx(0.0)
    assert r["cash1"][0] == pytest.approx(r["cash0"][0] - 3.0 * r["price"])


def test_price_drop_keeps_the_old_reservation():
    """t-2 price at the cap, Stage-4 price falls: the old 1.5x buffer is larger, so nothing changes."""
    st = _state([TIER_LIFE_SUPPORT], stock=900.0, cash=10_000.0, prev_price_frac=1.75)
    base = float(st.market_base_price[0, ICE])
    r = _run_stage3_to_6(st)
    assert r["reserved"][0] == pytest.approx(_old_reservation(1.75 * base, ICE_PER_WEEK, 10_000.0))
    assert r["price"] < 1.75 * base
    assert r["bought"][0] == pytest.approx(ICE_PER_WEEK)


def test_two_life_support_plants_share_short_stock_without_creating_any():
    st = _state([TIER_LIFE_SUPPORT, TIER_LIFE_SUPPORT], stock=10.0, cash=10_000.0)
    r = _run_stage3_to_6(st)
    assert r["bought"].sum() == pytest.approx(10.0)
    assert r["bought"][0] == pytest.approx(5.0)
    assert r["bought"][1] == pytest.approx(5.0)
    assert st.region_stockpile[0, ICE_SP] == pytest.approx(0.0)


def test_two_life_support_plants_both_fill_when_stock_and_cash_allow():
    st = _state([TIER_LIFE_SUPPORT, TIER_POWER], stock=150.0, cash=10_000.0)
    r = _run_stage3_to_6(st)
    assert r["bought"] == pytest.approx([ICE_PER_WEEK, ICE_PER_WEEK])


def test_industry_reservation_is_unchanged_and_cannot_take_the_emergency_reserve():
    """Industry keeps the old 1.5x rule; below the 20% emergency reserve only utilities may draw."""
    st = _state([TIER_LIFE_SUPPORT, TIER_INDUSTRY], stock=150.0, cash=10_000.0)
    base = float(st.market_base_price[0, ICE])
    r = _run_stage3_to_6(st)
    assert r["reserved"][1] == pytest.approx(_old_reservation(LOW_PRICE_FRAC * base, ICE_PER_WEEK, 10_000.0))
    assert r["bought"][0] == pytest.approx(ICE_PER_WEEK)
    assert r["bought"][1] == 0.0
    assert r["cash1"][1] == r["cash0"][1]


def test_general_good_input_also_reserves_up_to_the_ceiling():
    st = _state([TIER_LIFE_SUPPORT, TIER_INDUSTRY], stock=150.0, cash=10_000.0)
    for b in range(2):
        st.bldg_in_good_ids[b, 0] = STEEL
        st.bldg_in_qty_per_lvl[b, 0] = 4.0
    st.market_prev_price[0, STEEL] = 0.3 * st.market_base_price[0, STEEL]
    stage3_aggregate_orders(st)
    base = float(st.market_base_price[0, STEEL])
    assert st.bldg_reserved_cash[0] == pytest.approx(4.0 * base * ESSENTIAL_RESERVE_PRICE_MULT)
    assert st.bldg_reserved_cash[1] == pytest.approx(4.0 * 0.3 * base * 1.5)
    assert st.bldg_submitted_in_qty[:, 0] == pytest.approx([4.0, 4.0])


def test_reservation_is_identical_for_identical_states():
    a = _state([TIER_LIFE_SUPPORT, TIER_INDUSTRY, TIER_LIFE_SUPPORT], stock=12.0, cash=[700.0, 10_000.0, 10_000.0])
    b = _state([TIER_LIFE_SUPPORT, TIER_INDUSTRY, TIER_LIFE_SUPPORT], stock=12.0, cash=[700.0, 10_000.0, 10_000.0])
    _run_stage3_to_6(a)
    _run_stage3_to_6(b)
    assert a.compute_state_hash() == b.compute_state_hash()
    assert np.array_equal(a.bldg_cash_reserve, b.bldg_cash_reserve)


def test_earth_utilities_keep_the_old_reservation():
    """Only airless regions get the price-ceiling reservation; an Earth plant reserves 1.5x the t-2 cost."""
    st = _state([TIER_LIFE_SUPPORT, TIER_POWER], stock=150.0, cash=10_000.0, atmosphere=1)
    base = float(st.market_base_price[0, ICE])
    stage3_aggregate_orders(st)
    old = _old_reservation(LOW_PRICE_FRAC * base, ICE_PER_WEEK, 10_000.0)
    assert st.bldg_reserved_cash[0] == pytest.approx(old)
    assert st.bldg_reserved_cash[1] == pytest.approx(old)
