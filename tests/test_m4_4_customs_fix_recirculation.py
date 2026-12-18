"""ETS-M44-CUSTOMS-FIX P1: a mixed pool re-circulates through the union and every external unit pays the CET once.

Windows review finding: own production 10 and an external arrival 10 mixed in member A, A's buyers took 10 and the
remaining 10 were re-exported to member B. A charged the CET on 5 external units (23.4375) and B then charged it on
all 10 re-exported units (75): 15 external units taxed where only 10 existed.

Here the real stage 1/4 kernels and the customs_union module glue run in SimulationCore.step_week's order on a
synthetic chain X (outsider) -> A -> B -> C (members). Each cargo carries its free-circulation and not-yet-cleared
external quantities, each market's buyers pay the CET on the external units they actually buy, and the whole chain
taxes exactly the 10 external units, whatever A and B buy and with or without a bilateral treaty on A-B. The CET is
an isolated synthetic test value (12.5 %), not a historical tariff.
"""

from __future__ import annotations

import copy
import json

import numpy as np
import pytest

import game.core  # noqa: F401  (package init order)
from game.core.constants import (
    ESCROW_IN_TRANSIT,
    GOOD_ID_BY_CODE,
    LAW_SLOT_TRADE,
    TIER_INDUSTRY,
    TRADE_LAW_MERCANTILISM,
)
from game.core.state import SimState
from game.diplomacy import customs_union as CU
from game.diplomacy import treaties as T
from game.economy.escrow import stage1_clear_escrows
from game.economy.market import stage4_clear_markets_and_trade

G = GOOD_ID_BY_CODE["goods.clothes"]
CET = 0.125
X, A, B, C = 0, 1, 2, 3  # market == country == region row; pop k lives in A, B, C (k = 0, 1, 2)
OWN_A, FROM_X = 10.0, 10.0


def _chain() -> SimState:
    st = SimState.allocate(4, 0, 4, 4, 1, 3, 3, max_routes=16, max_escrows=64)
    st.country_treasury[:] = 100_000.0
    st.country_bureaucracy[:] = 100.0
    st.country_laws[:, LAW_SLOT_TRADE] = TRADE_LAW_MERCANTILISM  # law: export 5 %, import 15 %
    for k in range(4):
        st.market_owner_country_id[k] = k
        st.region_owner_country_id[k] = k
        st.region_market_id[k] = k
    st.market_base_price[:, G] = 40.0
    st.market_current_price[:, G] = 40.0
    for p, r in enumerate((A, B, C)):
        st.pop_region_id[p] = r
        st.pop_size[p] = 1000
        st.pop_cash[p] = 100_000.0
    st.bldg_is_bankrupt[0] = 0  # A's producer of G
    st.bldg_region_id[0] = A
    st.bldg_tier[0] = TIER_INDUSTRY
    st.bldg_level[0] = 1
    st.bldg_out_good_ids[0, 0] = G
    for e, (a, b) in enumerate(((X, A), (A, B), (B, C))):
        st.edge_from_region[e] = a
        st.edge_to_region[e] = b
        st.edge_delta_v[e] = 0.5
        st.edge_transit_weeks[e] = 1
        st.edge_synodic_weeks[e] = 1
        st.edge_capacity_max[e] = 500.0
    T.enable(st)
    assert CU.apply(st, A, "cu_propose", invitees=(B, C), cet_rate=CET, entry_delay=1, duration=12)[0] == T.OK
    assert CU.apply(st, B, "cu_sign", 1)[0] == T.OK and CU.apply(st, C, "cu_sign", 1)[0] == T.OK
    st.current_week = 1
    for c in (A, B, C):
        assert CU.apply(st, c, "cu_ratify", 1)[0] == T.OK
    st.current_week = 2
    return st


def _route(st: SimState, exp: int, imp: int, edge: int) -> None:
    st.route_active[:] = 0
    st.route_active[0] = 1
    st.route_exporter_market[0] = exp
    st.route_importer_market[0] = imp
    st.route_edge_id[0] = edge
    st.route_hop_count[0] = 1
    st.route_hop_edges[0, :] = -1
    st.route_hop_edges[0, 0] = edge
    st.route_origin_region[0] = exp
    st.route_dest_region[0] = imp
    st.route_good_id[0] = G
    st.route_volume[0] = 50.0


def _week(st: SimState, waiver=None, waived=None, charged=None) -> dict:
    """One week in the engine's order (customs_union calls around the real stage 1 and stage 4). Returns what the
    week settled per market: units bought, price, CET the buyers paid, money the buyers paid."""
    CU.advance_week_start(st)
    arrays = CU.market_arrays(st)
    flags = stage1_clear_escrows(st)
    CU.take_arrivals(st, flags, arrays)
    st.pop_alloc_good_qty[:] = 0.0
    cash0 = st.pop_cash.copy()
    tr0 = st.country_treasury.copy()
    st.bldg_revenue[:] = 0.0  # last week's revenue (paid out in stage 7, which this synthetic loop does not run)
    m0 = st.total_system_money()
    stage4_clear_markets_and_trade(st, customs=arrays[0], export_waiver=waiver, waived_duty_out=waived,
                                   charged_duty_out=charged)
    # closed money loop (goods are injected): A's producer revenue this week waits in bldg_revenue for stage 7
    assert st.total_system_money() + float(st.bldg_revenue.sum()) == pytest.approx(m0, abs=1e-6)
    CU.record_week(st, arrays)
    st.current_week += 1
    assert CU.errors(st, st.m44_treaty[CU.KEY]) == []
    out = {}
    for p, mk in enumerate((A, B, C)):
        out[mk] = {"bought": float(st.pop_alloc_good_qty[p, G]), "price": float(st.market_current_price[mk, G]),
                   "cet": float(arrays[0].cet_charged[mk]), "paid": float(cash0[p] - st.pop_cash[p]),
                   "treasury": float(st.country_treasury[mk] - tr0[mk])}
    return out


def _cargo(st: SimState, expect: bool = True) -> tuple[int, float]:
    slots = np.nonzero(st.escrow_status == ESCROW_IN_TRANSIT)[0]
    assert slots.shape[0] == (1 if expect else 0)
    return (int(slots[0]), float(st.escrow_qty[int(slots[0])])) if expect else (-1, 0.0)


def _run_chain(a_buys: float, b_buys: float, bilateral: bool = False, roundtrip_at: int = -1):
    """Week 2: X's 10 units arrive in A (not cleared), A makes 10; A's buyers take a_buys; the rest goes to B.
    Week 3: B's buyers take b_buys of the cargo; the rest goes to C. Week 4: C's buyers take the cargo."""
    st = _chain()
    waiver = waived = charged = None
    if bilateral:  # a bilateral treaty in force on A-B as well
        waiver = np.zeros((4, 4), dtype=np.int8)
        waiver[A, B] = waiver[B, A] = 1
        waived, charged = np.zeros((4, 4)), np.zeros((4, 4))
    weeks, records = [], []
    # week 2 at A
    st.market_inbound_general_supply[A, G] = FROM_X  # arrived from X this week: external, not cleared
    st.bldg_out_qty_per_lvl[0, 0] = OWN_A
    st.bldg_prev_tick_actual_output[0, 0] = OWN_A
    st.pop_order_good_qty[0, G] = a_buys
    st.pop_order_good_qty[1, G] = 50.0  # B wants more than it can get: import need
    _route(st, A, B, 1)
    weeks.append(_week(st, waiver, waived, charged))
    slot, q_ab = _cargo(st)
    records.append(copy.deepcopy(st.m44_treaty[CU.KEY]["cargo"]))
    if roundtrip_at == 2:
        st.m44_treaty = json.loads(json.dumps(st.m44_treaty))
        assert T.errors(st) == []
    # week 3 at B
    st.bldg_prev_tick_actual_output[0, 0] = 0.0
    st.bldg_out_qty_per_lvl[0, 0] = 0.0
    st.pop_order_good_qty[0, G] = 0.0
    st.pop_order_good_qty[1, G] = b_buys
    st.pop_order_good_qty[2, G] = 50.0
    _route(st, B, C, 2)
    weeks.append(_week(st, waiver, waived, charged))
    slot, q_bc = _cargo(st, expect=b_buys < q_ab - 1e-9)
    records.append(copy.deepcopy(st.m44_treaty[CU.KEY]["cargo"]))
    if roundtrip_at == 3:
        st.m44_treaty = json.loads(json.dumps(st.m44_treaty))
        assert T.errors(st) == []
    # week 4 at C
    st.route_active[:] = 0
    st.pop_order_good_qty[1, G] = 0.0
    st.pop_order_good_qty[2, G] = q_bc
    weeks.append(_week(st, waiver, waived, charged))
    assert not np.any(st.escrow_status == ESCROW_IN_TRANSIT)
    return st, weeks, records, (q_ab, q_bc), (waived, charged)


@pytest.mark.parametrize("a_buys,b_buys", [(10.0, 4.0), (0.0, 0.0), (6.0, 0.0), (0.0, 7.0), (14.0, 2.0)])
@pytest.mark.parametrize("bilateral", [False, True])
def test_every_external_unit_pays_the_cet_once_along_the_chain(a_buys, b_buys, bilateral):
    st, weeks, records, (q_ab, q_bc), (waived, charged) = _run_chain(a_buys, b_buys, bilateral)
    w2, w3, w4 = weeks
    supply_a = OWN_A + FROM_X
    ext_share_a = FROM_X / supply_a
    # quantities: what A sold and shipped, what B sold and shipped, what C took; nothing left anywhere
    assert w2[A]["bought"] == pytest.approx(a_buys) and q_ab == pytest.approx(supply_a - a_buys)
    assert w3[B]["bought"] == pytest.approx(b_buys) and q_bc == pytest.approx(q_ab - b_buys)
    assert w4[C]["bought"] == pytest.approx(q_bc)
    assert w2[A]["bought"] + w3[B]["bought"] + w4[C]["bought"] == pytest.approx(OWN_A + FROM_X)
    # the cargo records: free (union-origin) and external, not cleared, in the pool's proportion, summing to qty
    uid = 1
    assert records[0] == [[records[0][0][0], uid, pytest.approx(q_ab * (1 - ext_share_a)),
                           pytest.approx(q_ab * ext_share_a)]]
    assert records[1] == [[records[1][0][0], uid, pytest.approx(q_bc * (1 - ext_share_a)),
                           pytest.approx(q_bc * ext_share_a)]]
    # duty: each market's buyers pay the CET on the external units they buy there, at their own price
    ext_units = 0.0
    for w, mk, bought in ((w2, A, a_buys), (w3, B, b_buys), (w4, C, q_bc)):
        r = w[mk]
        assert r["cet"] == pytest.approx(bought * ext_share_a * r["price"] * CET)
        assert r["paid"] == pytest.approx(bought * r["price"] + r["cet"])  # goods + duty, nothing more
        ext_units += r["cet"] / (r["price"] * CET) if r["cet"] else 0.0
    assert ext_units == pytest.approx(FROM_X)  # the 10 external units, each once
    # the ledger: CET booked equals what buyers paid; free arrivals booked are the cargo free parts
    u = st.m44_treaty[CU.KEY]["unions"][0]
    assert u["cet_total"] == pytest.approx(w2[A]["cet"] + w3[B]["cet"] + w4[C]["cet"])
    assert u["union_qty_total"] == pytest.approx((q_ab + q_bc) * (1 - ext_share_a))
    # internal legs: no export duty; the duty not collected booked once, as the union's, never as the treaty's
    assert u["waived_total"] > 0.0
    if bilateral:
        assert float(waived.sum()) == 0.0 and float(charged.sum()) == 0.0
    assert st.m44_treaty[CU.KEY]["cargo"] == []


def test_review_case_numbers_once_not_fifteen_units():
    """The review case: own 10 + external 10 in A, A's buyers take 10, the other 10 go to B and are bought there.
    Before the fix: A 5 units (23.4375 at A's price 37.5) + B all 10 units = 15 external units taxed."""
    st, weeks, records, (q_ab, _q_bc), _ = _run_chain(10.0, 10.0)
    w2, w3, _w4 = weeks
    assert q_ab == pytest.approx(10.0)
    assert w2[A]["cet"] == pytest.approx(5.0 * w2[A]["price"] * CET)
    assert w3[B]["cet"] == pytest.approx(5.0 * w3[B]["price"] * CET)  # not 10 units
    assert w2[A]["cet"] / (w2[A]["price"] * CET) + w3[B]["cet"] / (w3[B]["price"] * CET) == pytest.approx(10.0)
    assert records[0][0][2:] == [pytest.approx(5.0), pytest.approx(5.0)]


@pytest.mark.parametrize("at", [2, 3])
def test_save_roundtrip_mid_chain_settles_the_same(at):
    """The block through JSON (what a save writes) while a mixed cargo is in transit: same duty, same records."""
    _st0, base, rec0, q0, _ = _run_chain(6.0, 3.0)
    _st1, again, rec1, q1, _ = _run_chain(6.0, 3.0, roundtrip_at=at)
    assert again == base and rec1 == rec0 and q1 == q0


def test_legacy_two_field_cargo_rows_load_as_wholly_free():
    """The first candidate wrote [cargo id, union] only for a pool wholly in free circulation: such a row loads as
    [id, union, qty, 0.0]; rows naming no cargo in transit stay and are refused."""
    st = _chain()
    st.market_inbound_general_supply[A, G] = 0.0
    st.bldg_out_qty_per_lvl[0, 0] = OWN_A
    st.bldg_prev_tick_actual_output[0, 0] = OWN_A
    st.pop_order_good_qty[1, G] = 50.0
    _route(st, A, B, 1)
    _week(st)
    slot, q = _cargo(st)
    cid = int(st.escrow_cargo_id[slot])
    assert st.m44_treaty[CU.KEY]["cargo"] == [[cid, 1, pytest.approx(q), 0.0]]
    raw = copy.deepcopy(st.m44_treaty)
    raw[CU.KEY]["cargo"] = [[cid, 1]]
    assert T.decode(raw, st)[CU.KEY]["cargo"] == [[cid, 1, q, 0.0]]
    raw[CU.KEY]["cargo"] = [[cid + 999, 1]]
    with pytest.raises(T.TreatyPilotError):
        T.decode(raw, st)


@pytest.mark.parametrize("bad", [
    lambda r, q: [r[0], r[1], r[2] + 1.0, r[3]],  # more than the cargo holds
    lambda r, q: [r[0], r[1], 0.0, q],  # a row with nothing free is never written
    lambda r, q: [r[0], r[1], q + 1.0, -1.0],  # negative external part
    lambda r, q: [r[0], r[1], float("nan"), r[3]],
    lambda r, q: [r[0], r[1], r[2]],  # three fields
])
def test_damaged_cargo_quantities_are_refused(bad):
    st = _chain()
    st.market_inbound_general_supply[A, G] = FROM_X
    st.bldg_out_qty_per_lvl[0, 0] = OWN_A
    st.bldg_prev_tick_actual_output[0, 0] = OWN_A
    st.pop_order_good_qty[1, G] = 50.0
    _route(st, A, B, 1)
    _week(st)
    _slot, q = _cargo(st)
    raw = copy.deepcopy(st.m44_treaty)
    row = raw[CU.KEY]["cargo"][0]
    raw[CU.KEY]["cargo"] = [bad(row, q)]
    with pytest.raises(T.TreatyPilotError):
        T.decode(raw, st)


@pytest.mark.parametrize("transit,left_before_arrival", [(2, False), (6, True)])
def test_status_at_actual_delivery_decides(transit, left_before_arrival):
    """A free cargo A->B: B gives notice right after dispatch (leaves 4 weeks later). Arriving before B leaves, the
    free part is exempt; arriving after, B is outside the union and charges its own law rate on all of it (the
    record is dropped on delivery, never kept for later)."""
    st = _chain()
    st.edge_transit_weeks[1] = transit
    st.bldg_out_qty_per_lvl[0, 0] = OWN_A
    st.bldg_prev_tick_actual_output[0, 0] = OWN_A
    st.pop_order_good_qty[1, G] = 50.0
    _route(st, A, B, 1)
    _week(st)  # week 2: A ships its own production
    slot, q = _cargo(st)
    eta = int(st.escrow_eta_week[slot])
    assert eta == 2 + transit
    assert CU.apply(st, B, "cu_leave", 1)[0] == T.OK  # notice in week 3, leaves in week 7
    st.route_active[:] = 0
    st.bldg_prev_tick_actual_output[0, 0] = 0.0
    st.pop_order_good_qty[1, G] = 0.0
    paid = None
    while int(st.current_week) <= eta:
        if int(st.current_week) == eta:
            st.pop_order_good_qty[1, G] = q
        r = _week(st)
        if r[B]["bought"] > 0.0:
            paid = r[B]
    b_member = next(m for m in st.m44_treaty[CU.KEY]["unions"][0]["members"] if m["uid"] == int(st.country_uid[B]))
    assert (b_member["status"] == CU.M_LEFT) == left_before_arrival
    assert paid is not None and paid["bought"] == pytest.approx(q)
    duty = paid["paid"] - q * paid["price"]
    if left_before_arrival:
        assert duty == pytest.approx(q * paid["price"] * 0.15) and paid["cet"] == 0.0
    else:
        assert duty == 0.0 and paid["cet"] == 0.0
    assert st.m44_treaty[CU.KEY]["cargo"] == []


def test_measure_text_tells_no_measurement_from_a_measured_zero():
    """ETS-M44-CUSTOMS-FIX P2, the detail text the treaty tab shows for each member."""
    from game.diplomacy.customs_union import CustomsView, MemberRow, member_measure_text

    def row(status=CU.M_IN_FORCE, covered=True, why=""):
        return MemberRow(7, "AAA", 0, status, CU.M_STATUS_KO[status], 0, 0, 0, -1, -1, 1, ("r",), (), covered, why)

    none_yet = CustomsView((), measured_week=-1)
    assert member_measure_text(none_yet, 1, row()) == "실측: 미측정(아직 측정한 주가 없음)"
    cv = CustomsView((), measured_week=9, measured={(1, 7): (0.0, 0.0, 0.0)})
    assert member_measure_text(cv, 1, row()) == ("9주 실측: 대외관세 0.0, 역내 유통분 도착 0.0, 면제 수출세 0.0 "
                                                 "(측정함: 실제 0)")
    cv2 = CustomsView((), measured_week=9, measured={(1, 7): (12.5, 0.0, 0.0)})
    assert member_measure_text(cv2, 1, row()).endswith("면제 수출세 0.0")
    assert member_measure_text(cv, 2, row(CU.M_SIGNED)) == "실측: 미측정(서명 · 발효 회원만 측정)"
    assert member_measure_text(cv, 2, row(covered=False, why="교역법 고립주의")) == \
        "실측: 미측정(교역법 고립주의 · 측정 대상 아님)"
    assert member_measure_text(cv, 2, row()) == "실측: 미측정(9주에 이 동맹의 이행 기록 없음)"
