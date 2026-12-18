"""ETS-M44 customs union: the stage 4 kernel settles the union through the existing buyer-surcharge and route paths.

Synthetic three-market states (X outsider, A and B members) driven through the real kernels. The common external
tariff here is an isolated synthetic test value (12.5 %), not a historical tariff.
"""

from __future__ import annotations

import numpy as np
import pytest

import game.core  # noqa: F401  (package init order)
from game.core.constants import (
    ESCROW_DELIVERED,
    ESCROW_IN_TRANSIT,
    GOOD_ID_BY_CODE,
    LAW_SLOT_TRADE,
    MARKET_GOOD_COUNT,
    STRATEGIC_MARKET_START,
    TIER_INDUSTRY,
    TRADE_LAW_FREE_TRADE,
    TRADE_LAW_MERCANTILISM,
)
from game.core.state import SimState
from game.diplomacy.customs_union import quote_duty
from game.economy.escrow import stage1_clear_escrows
from game.economy.market import CustomsUnionArrays, stage4_clear_markets_and_trade

G = GOOD_ID_BY_CODE["goods.clothes"]  # a general good (pooled weekly)
CET = 0.125
X, A, B = 0, 1, 2  # market == country == region row


def _three(price_b: float = 40.0) -> SimState:
    st = SimState.allocate(3, 0, 3, 3, 1, 1, 2, max_routes=16, max_escrows=64)
    st.country_treasury[:] = 100_000.0
    st.country_bureaucracy[:] = 100.0
    st.country_laws[:, LAW_SLOT_TRADE] = TRADE_LAW_MERCANTILISM  # law: export 5 %, import 15 %
    for k in range(3):
        st.market_owner_country_id[k] = k
        st.region_owner_country_id[k] = k
        st.region_market_id[k] = k
    st.market_base_price[:, G] = 40.0
    st.market_base_price[B, G] = price_b
    st.market_current_price[:, G] = st.market_base_price[:, G]
    # buyers in B: 20 units, plenty of cash
    st.pop_region_id[0] = B
    st.pop_size[0] = 1000
    st.pop_cash[0] = 100_000.0
    st.pop_order_good_qty[0, G] = 20.0
    st.bldg_is_bankrupt[0] = 1  # the one building slot is unused unless a test makes it A's producer
    st.bldg_level[0] = 0
    # edges X->A and A->B, one week, always open
    for e, (a, b) in enumerate(((X, A), (A, B))):
        st.edge_from_region[e] = a
        st.edge_to_region[e] = b
        st.edge_delta_v[e] = 0.5
        st.edge_transit_weeks[e] = 1
        st.edge_synodic_weeks[e] = 1
        st.edge_capacity_max[e] = 500.0
    return st


def _union(st: SimState, members=(A, B), scope_goods=None) -> CustomsUnionArrays:
    arr = CustomsUnionArrays.neutral(3, 3, st.escrow_status.shape[0])
    arr.union_cet = np.array([CET])
    arr.union_scope = np.zeros((1, MARKET_GOOD_COUNT), dtype=np.int8)
    arr.union_scope[0, :STRATEGIC_MARKET_START] = 1
    if scope_goods is not None:
        arr.union_scope[0, :] = 0
        for g in scope_goods:
            arr.union_scope[0, g] = 1
    for mk in members:
        arr.market_union[mk] = 0
    return arr


def _settle_b(st: SimState, customs: CustomsUnionArrays | None, union_qty: float = 0.0):
    """B receives 20 units this week (all arrivals), its buyers take all 20. Returns (duty the buyers settled,
    CET recorded). The duty is what the buyers paid above the clearing price; B's treasury receives it."""
    st.market_inbound_general_supply[B, G] = 20.0
    if customs is not None:
        customs.arrived_union[B, G] = union_qty
    t0, c0 = float(st.country_treasury[B]), float(st.pop_cash[0])
    m0 = st.total_system_money()
    stage4_clear_markets_and_trade(st, customs=customs)
    assert st.total_system_money() == pytest.approx(m0, abs=1e-6)  # closed money loop (goods are injected)
    assert float(st.pop_alloc_good_qty[0, G]) == pytest.approx(20.0)
    price = float(st.market_current_price[B, G])
    assert price == pytest.approx(float(st.market_base_price[B, G]))
    duty = (c0 - float(st.pop_cash[0])) - 20.0 * price
    assert float(st.country_treasury[B]) - t0 == pytest.approx(20.0 * price + duty)  # goods + duty to B
    return duty, (float(customs.cet_charged[B]) if customs is not None else 0.0)


@pytest.mark.parametrize("price,expected", [(40.0, 100.0), (80.0, 200.0)])
def test_price_only_control_quote_equals_settlement(price, expected):
    """User control: quantity 20, price 40/80, ad valorem 12.5 % -> quote and actual settlement 100/200."""
    assert quote_duty(20.0, price, CET) == pytest.approx(expected)
    st = _three(price)
    duty, cet = _settle_b(st, _union(st))
    assert duty == pytest.approx(expected)
    assert cet == pytest.approx(expected)


def test_member_import_pays_cet_instead_of_its_law_rate_non_member_unchanged():
    st = _three()
    duty_law, _ = _settle_b(st, None)
    assert duty_law == pytest.approx(20 * 40 * 0.15)  # B's own trade law, no union
    st2 = _three()
    duty_nm, cet_nm = _settle_b(st2, _union(st2, members=(X, A)))  # B not a member
    assert duty_nm == pytest.approx(duty_law) and cet_nm == 0.0
    st3 = _three()
    duty_cu, _ = _settle_b(st3, _union(st3))
    assert duty_cu == pytest.approx(20 * 40 * CET)


def test_union_status_arrivals_are_exempt_and_mixed_pays_only_on_the_rest():
    st = _three()
    duty, cet = _settle_b(st, _union(st), union_qty=20.0)
    assert duty == 0.0 and cet == 0.0
    st2 = _three()
    duty2, cet2 = _settle_b(st2, _union(st2), union_qty=5.0)
    assert duty2 == pytest.approx(15 * 40 * CET) and cet2 == pytest.approx(duty2)


def test_excluded_good_keeps_the_member_law_rate():
    st = _three()
    other = GOOD_ID_BY_CODE["goods.wood"]
    duty, cet = _settle_b(st, _union(st, scope_goods=(other,)), union_qty=20.0)
    assert duty == pytest.approx(20 * 40 * 0.15) and cet == 0.0  # union status is ignored outside the scope


def test_neutral_arrays_change_nothing():
    st, st2 = _three(), _three()
    stage4_clear_markets_and_trade(st)
    stage4_clear_markets_and_trade(st2, customs=CustomsUnionArrays.neutral(3, 3, st2.escrow_status.shape[0]))
    assert np.array_equal(st.country_treasury, st2.country_treasury)
    assert np.array_equal(st.pop_cash, st2.pop_cash)


# ----------------------------------------------------------------------------------- A -> B legs and transit
def _route_a_to_b(st: SimState) -> None:
    st.route_active[0] = 1
    st.route_exporter_market[0] = A
    st.route_importer_market[0] = B
    st.route_edge_id[0] = 1
    st.route_hop_count[0] = 1
    st.route_hop_edges[0, :] = -1
    st.route_hop_edges[0, 0] = 1
    st.route_origin_region[0] = A
    st.route_dest_region[0] = B
    st.route_good_id[0] = G
    st.route_volume[0] = 20.0


def _producer_in_a(st: SimState, qty: float) -> None:
    st.bldg_is_bankrupt[0] = 0
    st.bldg_region_id[0] = A
    st.bldg_tier[0] = TIER_INDUSTRY
    st.bldg_level[0] = 1
    st.bldg_out_good_ids[0, 0] = G
    st.bldg_out_qty_per_lvl[0, 0] = qty
    st.bldg_prev_tick_actual_output[0, 0] = qty


def _ship(st: SimState, customs: CustomsUnionArrays | None, from_x: float = 0.0, made_in_a: float = 0.0):
    """Week 0 at A: own production and/or an arrival from X with unknown status; route A->B ships.
    B wants 20 units but has nothing local yet. Returns (escrow slot, export duty A's treasury received; the goods money waits in escrow)."""
    if made_in_a:
        _producer_in_a(st, made_in_a)
    st.market_inbound_general_supply[A, G] = from_x
    _route_a_to_b(st)
    t_a = float(st.country_treasury[A])
    m0 = st.total_system_money()
    stage4_clear_markets_and_trade(st, customs=customs)
    assert st.total_system_money() == pytest.approx(m0, abs=1e-6)  # closed money loop (goods are injected)
    slots = np.nonzero(st.escrow_status == ESCROW_IN_TRANSIT)[0]
    assert slots.shape[0] == 1
    return int(slots[0]), float(st.country_treasury[A]) - t_a


def _arrive(st: SimState, customs: CustomsUnionArrays | None, slot: int) -> float:
    """Week 1 at B: the cargo arrives (stage 1); buyers take it. Returns the duty B collected."""
    st.current_week = 1
    flags = stage1_clear_escrows(st)
    assert flags[slot] == 1 and st.escrow_status[slot] == ESCROW_DELIVERED
    qty = float(st.escrow_qty[slot])
    if customs is not None:
        customs.cet_charged[:] = 0.0
        customs.arrived_union[:] = 0.0
        if customs.dispatch_union[slot] >= 0:  # what customs_union.take_arrivals does from the cargo record
            customs.arrived_union[B, G] += float(customs.dispatch_free_qty[slot])
        customs.dispatch_union[:] = -1
        customs.dispatch_free_qty[:] = 0.0
    st.route_active[:] = 0
    st.bldg_prev_tick_actual_output[:] = 0.0
    st.pop_order_good_qty[0, G] = qty
    st.pop_alloc_good_qty[:] = 0.0
    c0 = float(st.pop_cash[0])
    stage4_clear_markets_and_trade(st, customs=customs)
    assert float(st.pop_alloc_good_qty[0, G]) == pytest.approx(qty)
    return (c0 - float(st.pop_cash[0])) - qty * float(st.market_current_price[B, G])


def test_direct_internal_leg_no_export_duty_union_status_no_import_duty():
    st = _three()
    cu = _union(st)
    slot, exp_duty = _ship(st, cu, made_in_a=30.0)
    qty = float(st.escrow_qty[slot])
    assert qty > 0.0 and int(cu.dispatch_union[slot]) == 0  # own production only -> wholly free circulation
    assert float(cu.dispatch_free_qty[slot]) == pytest.approx(qty)
    p_a = float(st.market_current_price[A, G])
    assert exp_duty == 0.0  # no export duty on the internal leg
    assert float(cu.waived_export[A, B]) == pytest.approx(qty * p_a * 0.05)  # booked once, as the union's waiver
    assert _arrive(st, cu, slot) == 0.0


def test_direct_leg_without_union_pays_both_duties():
    st = _three()
    slot, exp_duty = _ship(st, None, made_in_a=30.0)
    qty = float(st.escrow_qty[slot])
    assert exp_duty == pytest.approx(qty * float(st.market_current_price[A, G]) * 0.05)
    duty_b = _arrive(st, None, slot)
    assert duty_b == pytest.approx(qty * float(st.market_current_price[B, G]) * 0.15)


def test_bonded_transit_x_a_b_pays_the_cet_once_at_b():
    st = _three()
    cu = _union(st)
    slot, exp_duty = _ship(st, cu, from_x=30.0)  # A's pool: arrival from X only, nobody in A buys
    qty = float(st.escrow_qty[slot])
    assert int(cu.dispatch_union[slot]) == -1  # all external, not cleared: no exemption inferred from departure A
    assert float(cu.dispatch_free_qty[slot]) == 0.0
    assert float(cu.cet_charged[A]) == 0.0  # nothing cleared through customs in A
    assert exp_duty == 0.0  # the internal leg still has no export duty
    duty_b = _arrive(st, cu, slot)
    assert duty_b == pytest.approx(quote_duty(qty, float(st.market_current_price[B, G]), CET))
    assert float(cu.cet_charged[B]) == pytest.approx(duty_b)


def test_mixed_pool_in_a_ships_its_free_share_and_b_taxes_only_the_external_rest():
    """A's pool: 30 own + 10 from X (not cleared), nobody in A buys. The cargo carries 3/4 free, 1/4 external.
    (Changed by ETS-M44-CUSTOMS-FIX: the first candidate shipped a mixed pool wholly as unknown status, so B taxed
    the cargo's union-origin units too and a partly sold pool was taxed twice in total.)"""
    st = _three()
    cu = _union(st)
    slot, _ = _ship(st, cu, from_x=10.0, made_in_a=30.0)
    qty = float(st.escrow_qty[slot])
    assert int(cu.dispatch_union[slot]) == 0 and float(cu.dispatch_free_qty[slot]) == pytest.approx(0.75 * qty)
    assert float(cu.cet_charged[A]) == 0.0
    assert _arrive(st, cu, slot) == pytest.approx(0.25 * qty * float(st.market_current_price[B, G]) * CET)


def test_export_from_non_member_into_member_pays_cet_and_law_export_duty():
    st = _three()
    cu = _union(st, members=(B,))  # A is outside the union, B in it
    slot, exp_duty = _ship(st, cu, made_in_a=30.0)
    qty = float(st.escrow_qty[slot])
    assert int(cu.dispatch_union[slot]) == -1
    assert exp_duty == pytest.approx(qty * float(st.market_current_price[A, G]) * 0.05)
    assert float(cu.waived_export.sum()) == 0.0
    assert _arrive(st, cu, slot) == pytest.approx(qty * float(st.market_current_price[B, G]) * CET)


def test_bilateral_waiver_and_union_not_booked_twice():
    """A bilateral treaty waiver in force on the same pair: the internal leg is booked once, as the union's."""
    st = _three()
    _producer_in_a(st, 30.0)
    _route_a_to_b(st)
    waiver = np.zeros((3, 3), dtype=np.int8)
    waiver[A, B] = waiver[B, A] = 1
    pair_waived = np.zeros((3, 3), dtype=np.float64)
    pair_charged = np.zeros((3, 3), dtype=np.float64)
    cu = _union(st)
    t_a = float(st.country_treasury[A])
    stage4_clear_markets_and_trade(st, export_waiver=waiver, waived_duty_out=pair_waived,
                                   charged_duty_out=pair_charged, customs=cu)
    slot = int(np.nonzero(st.escrow_status == ESCROW_IN_TRANSIT)[0][0])
    qty = float(st.escrow_qty[slot])
    assert float(st.country_treasury[A]) - t_a == 0.0  # no duty collected, and nothing discounted twice
    assert float(cu.waived_export[A, B]) == pytest.approx(qty * float(st.market_current_price[A, G]) * 0.05)
    assert float(pair_waived.sum()) == 0.0 and float(pair_charged.sum()) == 0.0


def test_free_trade_law_still_works_inside_union():
    st = _three()
    st.country_laws[:, LAW_SLOT_TRADE] = TRADE_LAW_FREE_TRADE
    cu = _union(st)
    slot, _ = _ship(st, cu, made_in_a=30.0)
    assert int(cu.dispatch_union[slot]) == 0


# ------------------------------------------------- the module glue in the engine's order on a synthetic state
def _glue_week(st: SimState) -> None:
    """customs_union calls exactly as SimulationCore.step_week makes them, around the real stage 1 and 4."""
    from game.diplomacy import customs_union as CU

    CU.advance_week_start(st)
    arrays = CU.market_arrays(st)
    flags = stage1_clear_escrows(st)
    CU.take_arrivals(st, flags, arrays)
    stage4_clear_markets_and_trade(st, customs=arrays[0])
    CU.record_week(st, arrays)
    st.current_week += 1
    assert CU.errors(st, st.m44_treaty[CU.KEY]) == []


def _union_in_force(st: SimState) -> None:
    from game.diplomacy import customs_union as CU
    from game.diplomacy import treaties as T

    T.enable(st)
    assert CU.apply(st, A, "cu_propose", invitees=(B,), cet_rate=CET, entry_delay=1, duration=12)[0] == T.OK
    assert CU.apply(st, B, "cu_sign", 1)[0] == T.OK
    st.current_week = 1
    assert CU.apply(st, A, "cu_ratify", 1)[0] == T.OK and CU.apply(st, B, "cu_ratify", 1)[0] == T.OK
    st.current_week = 2


@pytest.mark.parametrize("source", ["made_in_a", "bonded_from_x"])
def test_engine_order_glue_status_kept_in_transit_and_settled_once(source):
    from game.diplomacy import customs_union as CU

    st = _three()
    _union_in_force(st)
    if source == "made_in_a":
        _producer_in_a(st, 30.0)
    else:
        st.market_inbound_general_supply[A, G] = 30.0  # arrived from X this week, status unknown
    _route_a_to_b(st)
    _glue_week(st)  # week 2: entry into force, A ships to B
    b = st.m44_treaty[CU.KEY]
    u = b["unions"][0]
    assert u["status"] == CU.IN_FORCE and u["weeks_applied"] == 1
    slot = int(np.nonzero(st.escrow_status == ESCROW_IN_TRANSIT)[0][0])
    qty, cid = float(st.escrow_qty[slot]), int(st.escrow_cargo_id[slot])
    p_a = float(st.market_current_price[A, G])
    assert u["waived_total"] == pytest.approx(qty * p_a * 0.05)  # internal leg: export duty not collected, once
    assert b["cargo"] == ([[cid, 1, qty, 0.0]] if source == "made_in_a" else [])
    # week 3: the cargo arrives in B and B's buyers take it; nothing else moves
    st.route_active[:] = 0
    st.bldg_prev_tick_actual_output[:] = 0.0
    st.pop_order_good_qty[0, G] = qty
    st.pop_alloc_good_qty[:] = 0.0
    c0 = float(st.pop_cash[0])
    _glue_week(st)
    duty = (c0 - float(st.pop_cash[0])) - qty * float(st.market_current_price[B, G])
    u = st.m44_treaty[CU.KEY]["unions"][0]
    assert st.m44_treaty[CU.KEY]["cargo"] == []
    if source == "made_in_a":
        assert duty == 0.0 and u["union_qty_total"] == pytest.approx(qty) and u["cet_total"] == 0.0
    else:
        assert duty == pytest.approx(qty * float(st.market_current_price[B, G]) * CET)
        assert u["cet_total"] == pytest.approx(duty) and u["union_qty_total"] == 0.0
    assert u["weeks_applied"] == 2
    meas = st.m44_treaty[CU.KEY][CU.MEASURED]
    assert meas["week"] == 3 and [r[1] for r in meas["rows"]] == [int(st.country_uid[A]), int(st.country_uid[B])]
