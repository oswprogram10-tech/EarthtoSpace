"""ETS-M5B-SHACKLETON-SUPPLY-R1: read-only supply readiness of the 2035 Shackleton base (opt-in, default OFF).

Covers: the switch (OFF builds nothing; ON only for the 2035 base), stock/available/reserve and the in-transit rule,
every status (uncrewed, O2/H2O actual depletion, food available 0 twice, zero stock, no data, no consumption, estimate), the cargo ledger states
(arriving, via, waiting, overdue, delivered, lost, outbound, another final destination), the measured net use (exports
and deliveries; R2: any interval where overflow was possible, a gap or a vanished ledger entry is left out), cautions (late, ambiguous, none), the session readings reset, the error guard,
and that building the view changes nothing in the game (state hash, save bytes). Synthetic starts:
tools/m5b_supply_synthetic.py (named in each test).
"""

from __future__ import annotations

import hashlib
import sys
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

from game.core.constants import GOOD_ID_BY_CODE, STOCKPILE_OFFSET  # noqa: E402
from game.core.engine import SimulationCore  # noqa: E402
from game.core.persistence import load_simulation, save_simulation  # noqa: E402
from game.core.state_diff import build_state_diff  # noqa: E402
from game.space import supply_readiness as sr  # noqa: E402

S2035 = ROOT / "data" / "scenario_2035.json"
S1957 = ROOT / "data" / "scenario_1957.json"
S1836 = ROOT / "data" / "scenario_1836.json"
FOOD_SP = GOOD_ID_BY_CODE["goods.packaged_food"] - STOCKPILE_OFFSET


def _core(path=S2035, seed=1000) -> SimulationCore:
    return SimulationCore.load_scenario(path, seed=seed)


def _run(core, weeks, tracker=None):
    """Readings of the base for `weeks` weeks (the reading before each step), as the window takes them."""
    tracker = tracker if tracker is not None else sr.SupplyTracker()
    out = []
    for _ in range(weeks):
        v = sr.supply_view(core.state)
        tracker.ingest(v)
        out.append((v, {s.key: s for s in sr.readiness(v, tracker)}))
        core.step_week()
    return out, tracker


def _status(rows, week, key):
    return next(s for v, ss in rows if v.week == week for k, s in ss.items() if k == key)


# ------------------------------------------------------------------------------------------------ switch / scope
def test_default_off_builds_nothing(monkeypatch):
    monkeypatch.delenv(sr.ENV_FLAG, raising=False)
    core = _core()
    assert build_state_diff(core).supply is None
    core.step_week()
    assert build_state_diff(core).supply is None


@pytest.mark.parametrize("path", [S1957, S1836])
def test_on_but_not_2035_has_no_view(monkeypatch, path):
    monkeypatch.setenv(sr.ENV_FLAG, "1")
    core = _core(path)
    assert sr.base_region(core.state) == -1
    assert build_state_diff(core).supply is None


def test_on_2035_view_is_the_shackleton_base_by_code(monkeypatch):
    monkeypatch.setenv(sr.ENV_FLAG, "1")
    core = _core()
    v = build_state_diff(core).supply
    st = core.state
    assert v is not None and v.region_code == "luna_shackleton" and v.region_id == st.region_code_to_idx["luna_shackleton"]
    assert [i.key for i in v.items] == ["food", "water", "oxygen"]  # grain only when held or awaited
    # a display name change does not move it
    st.region_display_names[v.region_id] = "아무 이름"
    assert sr.supply_view(st).region_id == v.region_id
    assert sr.is_base_summary("luna_shackleton", 2035) and not sr.is_base_summary("luna_shackleton", 1957)
    assert not sr.is_base_summary("luna_tranquillitatis", 2035)


# ------------------------------------------------------------------------------------------------ stock / ledger
def test_stock_is_the_game_stock_and_cargo_is_never_added():
    core = _core()
    core.step_week()  # week 1: food cargo #13 arriving, food cargo #6 leaving
    st = core.state
    r = sr.base_region(st)
    v = sr.supply_view(st)
    food = next(i for i in v.items if i.key == "food")
    assert food.stock == pytest.approx(float(st.region_stockpile[r, FOOD_SP]))
    assert food.capacity == pytest.approx(float(st.region_stockpile_max[r, FOOD_SP]))
    assert food.reserve == pytest.approx(0.20 * food.capacity)
    assert food.available == pytest.approx(max(0.0, food.stock - food.reserve))
    kinds = {c.cargo_id: c.status for c in food.cargo}
    assert sr.CARGO_ARRIVING in kinds.values() and sr.CARGO_OUTBOUND in kinds.values()
    arriving = next(c for c in food.cargo if c.status == sr.CARGO_ARRIVING)
    assert arriving.dest_code == "luna_shackleton" and arriving.in_stock_week == arriving.eta_week + 1
    out = next(c for c in food.cargo if c.status == sr.CARGO_OUTBOUND)
    assert out.origin_code == "luna_shackleton" and out.dest_code != "luna_shackleton"
    # the stock does not contain either: next week the arriving cargo is in, as the ledger says
    stock1 = food.stock
    core.step_week()
    food2 = next(i for i in sr.supply_view(st).items if i.key == "food")
    got = next(c for c in food2.cargo if c.cargo_id == arriving.cargo_id)
    assert got.status == sr.CARGO_DELIVERED and got.in_stock_week == int(st.current_week)
    assert food2.stock == pytest.approx(stock1 + arriving.qty - 6.9, abs=0.5)  # + receipt - one week of use


def test_tank_rows_use_the_games_life_support_records():
    core = _core()
    core.step_week()
    st = core.state
    r = sr.base_region(st)
    o2 = next(i for i in sr.supply_view(st).items if i.key == "oxygen")
    assert o2.reserve == 0.0 and o2.available == pytest.approx(float(st.region_stockpile[r, 10]))
    assert o2.last_demand == pytest.approx(float(st.region_local_goods[r, 0, 1]))
    assert o2.has_producer and o2.rule_rate < 0  # the base makes O2: the rule alone does not give the net use


def test_food_reserve_is_really_unusable_by_residents():
    """The reserve the panel excludes is the market's: with no cargo, residents never buy below 20% of capacity."""
    core = _core()
    st = core.state
    r = sr.base_region(st)
    cap = float(st.region_stockpile_max[r, FOOD_SP])
    st.region_stockpile[r, FOOD_SP] = 0.20 * cap + 4.0
    st.escrow_status[(st.escrow_dest_region == r)] = -1  # synthetic: no cargo to the base
    for _ in range(3):
        core.step_week()
        assert float(st.region_stockpile[r, FOOD_SP]) >= 0.20 * cap - 1e-6


def test_cargo_for_another_final_destination_is_not_listed():
    core = _core()
    for _ in range(3):
        core.step_week()
    st = core.state
    r = sr.base_region(st)
    v = sr.supply_view(st)
    listed = {c.cargo_id for i in v.items for c in i.cargo}
    for i in np.flatnonzero((st.escrow_status == 0) & (st.escrow_dest_region != r) & (st.escrow_origin_region != r)):
        assert int(st.escrow_cargo_id[i]) not in listed


def test_ledger_states_via_waiting_arriving_delivered():
    rows, _ = _run(_core(), 7)
    food = {v.week: ss["food"] for v, ss in rows}
    assert [c.cargo_id for c in food[2].unknown_eta] == [47] and food[2].unknown_eta[0].status == sr.CARGO_VIA
    assert food[3].unknown_eta[0].status == sr.CARGO_WAITING and food[3].next_arrival is None
    assert "예정 미상" in food[3].arrival_text
    assert food[5].next_arrival.cargo_id == 47 and food[5].next_arrival.in_stock_week == 6
    assert any(c.cargo_id == 47 for c in food[6].receipts) and food[6].next_arrival is None


def test_lost_cargo_is_shown_lost_and_never_counted():
    import m5b_supply_synthetic as syn

    rows, _ = _run(syn.lost_cargo(), 3)
    food = {v.week: ss["food"] for v, ss in rows}
    assert [c.cargo_id for c in food[3].lost] == [47]
    assert food[3].next_arrival is None and not any(c.cargo_id == 47 for c in food[3].receipts)
    assert "손실" in sr.panel_html(rows[-1][0], tuple(rows[-1][1].values()))


def test_overdue_is_not_a_known_arrival():
    line = sr.CargoLine(cargo_id=9, status=sr.CARGO_OVERDUE, qty=5.0, eta_week=3, in_stock_week=-1, hop=0, path_len=1,
                        origin_code="a", dest_code="luna_shackleton")
    it = sr.ItemReading(key="food", good_code="goods.packaged_food", name="가공 식품", unit="단위", stock=320.0,
                        capacity=100.0, reserve=20.0, available=300.0, rule_rate=-1.0, rule_basis="", last_demand=-1.0,
                        last_used=-1.0, deficit_ratio=0.0, has_producer=False, cargo=(line,))
    v = sr.SupplyView(week=5, start_year=2035, region_id=8, region_code="luna_shackleton", region_name="x", pop=10,
                      items=(it,))
    s = sr.readiness(v)[0]
    assert s.next_arrival is None and s.unknown_eta == (line,) and s.status == sr.STATUS_NO_DATA


# ------------------------------------------------------------------------------------------------ statuses
def test_real_game_no_data_then_estimate_and_no_consumption():
    rows, _ = _run(_core(), 6)
    assert _status(rows, 0, "food").status == sr.STATUS_NO_DATA  # first reading: nothing to measure yet
    assert _status(rows, 0, "food").weeks < 0
    food5 = _status(rows, 5, "food")
    assert food5.status == sr.STATUS_ESTIMATE and food5.rate == pytest.approx(6.9, abs=0.2)
    assert food5.weeks == pytest.approx(food5.available / food5.rate)
    # the life-support plant keeps the tanks: measured net use <= 0, no depletion estimated
    assert _status(rows, 2, "oxygen").status == sr.STATUS_NO_CONSUMPTION and _status(rows, 2, "oxygen").rate < 0


def test_exports_are_not_counted_as_use():
    """Week 0 -> 1 the base ships 293 food out (cargo #6): the use measured is the residents' ~7, not 300."""
    rows, _ = _run(_core(), 2)
    food1 = _status(rows, 1, "food")
    assert food1.rate == pytest.approx(7.0, abs=0.5)
    assert sum(c.qty for c in food1.outbound) == pytest.approx(293.0, abs=0.5)


def test_real_game_week1_same_week_arrival_is_ambiguous():
    rows, _ = _run(_core(), 2)
    food1 = _status(rows, 1, "food")
    assert food1.status == sr.STATUS_ZERO_STOCK and food1.available == 0.0 and food1.stock > 0.0
    assert food1.next_arrival.in_stock_week - 1 == 1  # arrives in the next step = the projected shortfall step
    assert food1.caution == sr.CAUTION_AMBIGUOUS and "모호" in food1.caution_text


def test_late_arrival_caution_zero_twice_then_receipt():
    """Synthetic (late_arrival): caution -> zero -> zero in two readings (R2: not called depletion) -> the receipt."""
    import m5b_supply_synthetic as syn

    rows, _ = _run(syn.late_arrival(), 5)
    s = {v.week: ss["food"] for v, ss in rows}
    assert s[5].status == sr.STATUS_NO_DATA and s[5].caution == sr.CAUTION_NONE  # no basis yet: no caution
    assert s[6].status == sr.STATUS_ESTIMATE and s[6].caution == sr.CAUTION_LATE and "주의" in s[6].caution_text
    assert s[7].status == sr.STATUS_ZERO_STOCK and s[7].caution == sr.CAUTION_LATE
    # R2: packaged food is never "actual depletion" (residents substitute grain/fish): only the observation itself;
    # the cargo arriving at the next step's start = the same step as the projected zero -> ambiguous, as at W1.
    assert s[8].status == sr.STATUS_ZERO_TWICE and s[8].status_text == "가공식품 가용량 0 (연속 두 관측)"
    assert s[8].caution == sr.CAUTION_AMBIGUOUS and "가공식품만" in s[8].caution_text
    assert s[9].status == sr.STATUS_ESTIMATE and s[9].receipts[0].cargo_id == 47 and s[9].receipts[0].in_stock_week == 9


def test_no_caution_without_a_known_arrival():
    import m5b_supply_synthetic as syn

    rows, _ = _run(syn.oxygen_rule(), 1)
    o2 = _status(rows, 0, "oxygen")
    assert o2.status == sr.STATUS_ESTIMATE and o2.weeks == pytest.approx(3000.0 / 1950.0)
    assert o2.next_arrival is None and o2.caution == sr.CAUTION_NONE and "알려진 예정 도착 없음" in o2.arrival_text


def test_oxygen_rule_basis_and_recorded_depletion():
    """Synthetic (oxygen_rule): no O2 maker -> the game's rule (1 per resident per week) gives the estimate at once;
    two weeks later the tank is dry and the game records the shortage."""
    import m5b_supply_synthetic as syn

    rows, _ = _run(syn.oxygen_rule(), 3)
    o2 = {v.week: ss["oxygen"] for v, ss in rows}
    assert o2[0].rate == pytest.approx(rows[0][0].pop) and "게임 규칙" in o2[0].basis_text
    assert o2[2].status == sr.STATUS_DEPLETED and "부족" in o2[2].status_text


def test_uncrewed_base():
    import m5b_supply_synthetic as syn

    rows, _ = _run(syn.uncrewed(), 2)
    for v, ss in rows:
        assert v.pop == 0
        assert all(s.status == sr.STATUS_UNCREWED and s.weeks < 0 and s.caution == "" for s in ss.values())


def test_zero_stock_vs_depleted_for_tanks():
    import m5b_supply_synthetic as syn

    core = syn.oxygen_rule()
    st = core.state
    r = sr.base_region(st)
    st.region_stockpile[r, 10] = 1950.0  # exactly one week: next reading is 0 with no shortage recorded yet
    rows, _ = _run(core, 3)
    assert _status(rows, 1, "oxygen").status == sr.STATUS_ZERO_STOCK and _status(rows, 1, "oxygen").stock == 0.0
    assert _status(rows, 2, "oxygen").status == sr.STATUS_DEPLETED


# ------------------------------------------------------------------------------------------------ readings
def test_full_store_interval_is_skipped():
    def view(week, stock, cargo=()):
        it = sr.ItemReading(key="oxygen", good_code="local.oxygen", name="산소", unit="kg", stock=stock, capacity=100.0,
                            reserve=0.0, available=stock, rule_rate=-1.0, rule_basis="", last_demand=0.0,
                            last_used=0.0, deficit_ratio=0.0, has_producer=True, cargo=tuple(cargo))
        return sr.SupplyView(week=week, start_year=2035, region_id=8, region_code="luna_shackleton", region_name="x",
                             pop=5, items=(it,))
    rec = sr.CargoLine(cargo_id=1, status=sr.CARGO_DELIVERED, qty=80.0, eta_week=1, in_stock_week=2, hop=0,
                       path_len=1, origin_code="a", dest_code="luna_shackleton")
    t = sr.SupplyTracker()
    t.ingest(view(1, 50.0))
    t.ingest(view(2, 100.0, [rec]))  # delivered 80 into 50 -> full: what spilled is unknown
    rate, _basis, notes = t.measured_rate("oxygen")
    assert rate is None and notes and notes[0].startswith("W02→W03:") and "넘쳐" in notes[0]
    t.ingest(view(3, 96.0, [rec]))
    rate, basis, _ = t.measured_rate("oxygen")
    assert rate == pytest.approx(4.0) and "W03→W04" in basis


# ------------------------------------------------------------------------------------------------ R2 (Windows HOLD)
FOOD_GID = GOOD_ID_BY_CODE["goods.packaged_food"]
BANNED_FOOD_WORDS = ("고갈", "구매 불가", "살 수 있는 양이 0", "쓸 수 없음")


def _pure(key, week, stock, cap, cargo=(), reserve=0.0, pop=1950):
    it = sr.ItemReading(key=key, good_code="x", name=key, unit="u", stock=stock, capacity=cap, reserve=reserve,
                        available=max(0.0, stock - reserve), rule_rate=-1.0, rule_basis="", last_demand=0.0,
                        last_used=0.0, deficit_ratio=0.0, has_producer=True, cargo=tuple(cargo))
    return sr.SupplyView(week=week, start_year=2035, region_id=8, region_code="luna_shackleton", region_name="x",
                         pop=pop, items=(it,))


def _line(cid, status, qty, in_wk, eta=None):
    return sr.CargoLine(cargo_id=cid, status=status, qty=qty, eta_week=(in_wk - 1) if eta is None else eta,
                        in_stock_week=in_wk, hop=0, path_len=1, origin_code="leo", dest_code="luna_shackleton")


def _food_text(view, tracker):
    rows = {x.key: x for x in sr.readiness(view, tracker)}
    return rows["food"], sr.panel_html(view, tuple(rows.values()))


def test_r2_real_food_cap_and_draw_interval_is_unknown_not_298():
    """Windows HOLD case 1 (real engine): W1 packaged food 1499/1500, cargo #13 manifest 292.98018 delivered, the store
    takes only 1 (the rest is dropped unrecorded), residents buy 6.91070 -> 1493.08930. R1 showed 298.89088/week and
    4.0 weeks because the store was not full at the end. R2: overflow was possible -> the interval is left out ->
    unknown (no data), never zero; the receipt shows the manifest with the credit unconfirmed."""
    core = _core()
    st = core.state
    r = sr.base_region(st)
    core.step_week()
    st.region_stockpile[r, FOOD_SP] = 1499.0  # synthetic: the Windows reproduction's start
    t = sr.SupplyTracker()
    v1 = sr.supply_view(st)
    t.ingest(v1)
    nxt = next(c for c in next(i for i in v1.items if i.key == "food").cargo if c.status == sr.CARGO_ARRIVING)
    assert nxt.cargo_id == 13 and nxt.qty == pytest.approx(292.98018, abs=1e-5) and nxt.in_stock_week == 2
    core.step_week()
    v2 = sr.supply_view(st)
    t.ingest(v2)
    food2 = next(i for i in v2.items if i.key == "food")
    assert food2.stock == pytest.approx(1493.08930, abs=1e-5)  # 1499 + 1 credited - 6.91070 bought
    rate, basis, notes = t.measured_rate("food")
    assert rate is None and "믿을 수 있는 관측 구간이 없음" in basis
    assert len(notes) == 1 and notes[0].startswith("W02→W03:") and "1,499.0 + 원장 화물량 293.0 > 저장 용량 1,500" in notes[0]
    st2, html = _food_text(v2, t)
    assert st2.status == sr.STATUS_NO_DATA and st2.weeks < 0 and st2.rate is None
    assert "298" not in html and "4.0주" not in html
    assert st2.receipts[0].cargo_id == 13 and st2.receipt_credit == (sr.CREDIT_OVERFLOW_POSSIBLE,)
    assert "화물 #13 원장 화물량 293.0단위" in html and "비축 반영량 미확인(넘침 가능)" in html
    # the next ordinary week is reliable again: only W2->W3 counts (the residents' real ~6.9)
    core.step_week()
    v3 = sr.supply_view(st)
    t.ingest(v3)
    rate, basis, _ = t.measured_rate("food")
    food3 = next(i for i in v3.items if i.key == "food")
    assert rate == pytest.approx(food2.stock - food3.stock, abs=1e-9) and rate == pytest.approx(6.9, abs=0.2)
    assert "W03→W04 중 믿을 수 있는 1주" in basis


def test_r2_oxygen_cap_and_draw_is_unknown_not_3440():
    """Windows HOLD case 2: O2 39990/40000, manifest 1500 delivered (10 credited), 1950 used -> 38050. R1: 3440."""
    t = sr.SupplyTracker()
    t.ingest(_pure("oxygen", 1, 39990.0, 40000.0))
    t.ingest(_pure("oxygen", 2, 38050.0, 40000.0, [_line(5, sr.CARGO_DELIVERED, 1500.0, 2)]))
    rate, _basis, notes = t.measured_rate("oxygen")
    assert rate is None and notes and "39,990.0 + 원장 화물량 1,500.0 > 저장 용량 40,000" in notes[0]
    row = sr.readiness(t.samples[-1], t)[0]
    assert row.status == sr.STATUS_NO_DATA and row.weeks < 0 and row.receipt_credit == (sr.CREDIT_OVERFLOW_POSSIBLE,)
    # a later ordinary week: exactly that week's use
    t.ingest(_pure("oxygen", 3, 36100.0, 40000.0, [_line(5, sr.CARGO_DELIVERED, 1500.0, 2)]))
    rate, basis, _ = t.measured_rate("oxygen")
    assert rate == 1950.0 and "W03→W04" in basis


def test_r2_delivery_that_fits_stays_trusted_with_the_exact_rate():
    """Negative control: stock before + manifest <= capacity -> the whole manifest provably went in."""
    t = sr.SupplyTracker()
    t.ingest(_pure("oxygen", 1, 38000.0, 40000.0))
    t.ingest(_pure("oxygen", 2, 37550.0, 40000.0, [_line(5, sr.CARGO_DELIVERED, 1500.0, 2)]))  # 39500 <= 40000
    rate, basis, notes = t.measured_rate("oxygen")
    assert rate == 1950.0 and notes == () and "W02→W03" in basis
    assert sr.readiness(t.samples[-1], t)[0].receipt_credit == (sr.CREDIT_FULL,)
    # exactly at the capacity is still provably whole
    t2 = sr.SupplyTracker()
    t2.ingest(_pure("oxygen", 1, 38500.0, 40000.0))
    t2.ingest(_pure("oxygen", 2, 38050.0, 40000.0, [_line(6, sr.CARGO_DELIVERED, 1500.0, 2)]))
    assert t2.measured_rate("oxygen")[0] == 1950.0


def test_r2_no_delivery_interval_is_trusted_and_gaps_or_vanished_cargo_are_not():
    t = sr.SupplyTracker()
    t.ingest(_pure("oxygen", 1, 1000.0, 40000.0))
    t.ingest(_pure("oxygen", 2, 990.0, 40000.0))
    assert t.measured_rate("oxygen")[0] == 10.0  # ordinary week, no cargo
    # a gap of two weeks: what went in or spilled in between is not observable -> left out
    t.ingest(_pure("oxygen", 4, 970.0, 40000.0))
    rate, basis, notes = t.measured_rate("oxygen")
    assert rate == 10.0 and "W02→W03 중 믿을 수 있는 1주" in basis and notes[0].startswith("W03→W05:")
    # an arriving cargo whose ledger slot was reused before the next reading: delivered or lost is unknown
    t3 = sr.SupplyTracker()
    t3.ingest(_pure("oxygen", 1, 500.0, 40000.0, [_line(9, sr.CARGO_ARRIVING, 300.0, 2)]))
    t3.ingest(_pure("oxygen", 2, 790.0, 40000.0))
    rate, _b, notes = t3.measured_rate("oxygen")
    assert rate is None and "사라져" in notes[0]
    assert sr.readiness(t3.samples[-1], t3)[0].status == sr.STATUS_NO_DATA
    # a receipt in such a week: the credit is unverifiable (not "overflow possible": it fitted the store)
    t4 = sr.SupplyTracker()
    t4.ingest(_pure("oxygen", 1, 500.0, 40000.0, [_line(9, sr.CARGO_ARRIVING, 300.0, 2), _line(10, sr.CARGO_ARRIVING, 50.0, 2)]))
    t4.ingest(_pure("oxygen", 2, 840.0, 40000.0, [_line(10, sr.CARGO_DELIVERED, 50.0, 2)]))
    row = sr.readiness(t4.samples[-1], t4)[0]
    assert t4.measured_rate("oxygen")[0] is None and row.receipt_credit == (sr.CREDIT_UNKNOWN,)
    assert "비축 반영량 미확인(직전 주 관측·원장 기록으로 확인 불가)" in sr.panel_html(t4.samples[-1], (row,))


def test_r2_packaged_food_substitute_false_alarm_is_not_depletion():
    """Windows HOLD case 3 (real engine): packaged food 300 (= reserve), a 5-unit delivery, residents buy those 5 -> 300.
    Both readings: available 0. Grain is fully covered and fish substitutes: never "actual depletion", never "cannot
    buy"; only "가공식품 가용량 0 (연속 두 관측)". The 5 bought are measured as use (exact)."""
    core = _core()
    st = core.state
    r = sr.base_region(st)
    core.step_week()
    st.region_stockpile[r, FOOD_SP] = 300.0  # synthetic: exactly the emergency reserve
    i13 = int(np.flatnonzero(st.escrow_cargo_id == 13)[0])
    st.escrow_qty[i13] = 5.0  # synthetic: a 5-unit cargo arriving in the next step
    t = sr.SupplyTracker()
    v1 = sr.supply_view(st)
    t.ingest(v1)
    s1, html1 = _food_text(v1, t)
    assert s1.status == sr.STATUS_ZERO_STOCK and s1.status_text == "가공식품 가용량 0 (이번 관측)"
    core.step_week()
    pops = np.flatnonzero((st.pop_region_id == r) & (st.pop_size > 0))
    assert float(st.pop_alloc_good_qty[pops, FOOD_GID].sum()) == pytest.approx(5.0)  # the residents did buy
    assert float(st.region_stockpile[r, FOOD_SP]) == pytest.approx(300.0)
    v2 = sr.supply_view(st)
    t.ingest(v2)
    s2, html2 = _food_text(v2, t)
    assert s2.status == sr.STATUS_ZERO_TWICE and s2.status_text == "가공식품 가용량 0 (연속 두 관측)"
    assert s2.status != sr.STATUS_DEPLETED and s2.rate == pytest.approx(5.0)
    assert s2.receipt_credit == (sr.CREDIT_FULL,) and "비축 반영량: 전량(넘침 불가 확인)" in html2
    food_block = html2.split("<br><br>")[1]
    for word in BANNED_FOOD_WORDS:
        assert word not in food_block and word not in html1
    assert "곡물·가공식품·생선을 서로 대체함" in food_block and "전체 식량 부족·생존 판단이 아님" in food_block


def test_r2_food_estimate_is_a_packaged_food_trend_only_and_tanks_keep_their_words():
    rows, _ = _run(_core(), 6)
    food5 = _status(rows, 5, "food")
    assert food5.status == sr.STATUS_ESTIMATE
    assert food5.status_text == f"가공식품 비축 추세 기준 약 {food5.weeks:,.1f}주 (가공식품만 — 전체 식량·생존 판단 아님)"
    import m5b_supply_synthetic as syn

    o2 = _status(_run(syn.oxygen_rule(), 1)[0], 0, "oxygen")
    assert o2.status_text == f"예상 유지 약 {o2.weeks:,.1f}주" and not any("식량 바구니" in n for n in o2.notes)


def test_r2_grain_row_uses_its_own_words():
    t = sr.SupplyTracker()
    for wk in (1, 2):
        t.ingest(_pure("grain", wk, 300.0, 1500.0, reserve=300.0))
    g = sr.readiness(t.samples[-1], t)[0]
    assert g.status == sr.STATUS_ZERO_TWICE and g.status_text == "곡물 가용량 0 (연속 두 관측)"


def test_tracker_restarts_after_a_load_or_a_week_back():
    core = _core()
    _rows, t = _run(core, 3)
    assert len(t.samples) == 3
    v = sr.supply_view(core.state)
    import dataclasses

    t.ingest(dataclasses.replace(v, timeline=1))
    assert len(t.samples) == 1
    t.ingest(dataclasses.replace(v, timeline=1, week=1))
    assert [s.week for s in t.samples] == [1]


def test_error_guard_never_raises(monkeypatch):
    monkeypatch.setenv(sr.ENV_FLAG, "1")

    def boom(_st):
        raise RuntimeError("시험 오류")
    monkeypatch.setattr(sr, "supply_view", boom)
    d = build_state_diff(_core())
    assert d.supply is not None and "보급 화면 계산 오류" in d.supply.error
    assert sr.panel_html(d.supply, ()) == d.supply.error


# ------------------------------------------------------------------------------------------------ read-only
def _hash(core) -> str:
    return core.state.compute_state_hash() if hasattr(core.state, "compute_state_hash") else core.compute_state_hash()


def test_building_the_view_changes_nothing(monkeypatch, tmp_path):
    from game.ai.controller import evaluate_all_ai_countries

    def run(flag: bool):
        if flag:
            monkeypatch.setenv(sr.ENV_FLAG, "1")
        else:
            monkeypatch.delenv(sr.ENV_FLAG, raising=False)
        core = _core(seed=42)
        n_c = int(core.state.country_id.shape[0])
        for _ in range(12):
            snap = core.create_snapshot()
            cmds = evaluate_all_ai_countries(snap, list(range(1, n_c)))
            if cmds:
                core.enqueue_commands(cmds)
            core.step_week()
            d = build_state_diff(core, player_country_id=0)
            assert (d.supply is not None) is flag
            if flag:
                sr.readiness(d.supply, sr.SupplyTracker())
        p = save_simulation(core, tmp_path / f"s_{int(flag)}.sgs")
        return _hash(core), hashlib.sha256(Path(p).read_bytes()).hexdigest()

    off, on = run(False), run(True)
    assert off == on


def test_save_and_reopen_keeps_ledger_view(tmp_path, monkeypatch):
    monkeypatch.setenv(sr.ENV_FLAG, "1")
    core = _core()
    for _ in range(5):
        core.step_week()
    v0 = sr.supply_view(core.state)
    p = save_simulation(core, tmp_path / "w5.sgs")
    v1 = sr.supply_view(load_simulation(p).state)
    assert v0 == v1  # same stock, reserve, cargo states after reopening
    # a reopened game has no readings of earlier weeks: the food row says so instead of estimating
    s = {x.key: x for x in sr.readiness(v1, sr.SupplyTracker())}
    assert s["food"].status == sr.STATUS_NO_DATA and s["food"].next_arrival.cargo_id == 47
