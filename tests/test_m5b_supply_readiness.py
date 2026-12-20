"""ETS-M5B-SHACKLETON-SUPPLY-R1: read-only supply readiness of the 2035 Shackleton base (opt-in, default OFF).

Covers: the switch (OFF builds nothing; ON only for the 2035 base), stock/available/reserve and the in-transit rule,
every status (uncrewed, actual depletion, zero stock, no data, no consumption, estimate), the cargo ledger states
(arriving, via, waiting, overdue, delivered, lost, outbound, another final destination), the measured net use (exports
and deliveries, a full store skipped), cautions (late, ambiguous, none), the session readings reset, the error guard,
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


def test_late_arrival_caution_zero_depletion_then_receipt():
    """Synthetic (late_arrival): caution -> zero -> actual depletion -> the real receipt."""
    import m5b_supply_synthetic as syn

    rows, _ = _run(syn.late_arrival(), 5)
    s = {v.week: ss["food"] for v, ss in rows}
    assert s[5].status == sr.STATUS_NO_DATA and s[5].caution == sr.CAUTION_NONE  # no basis yet: no caution
    assert s[6].status == sr.STATUS_ESTIMATE and s[6].caution == sr.CAUTION_LATE and "주의" in s[6].caution_text
    assert s[7].status == sr.STATUS_ZERO_STOCK and s[7].caution == sr.CAUTION_LATE
    assert s[8].status == sr.STATUS_DEPLETED and s[8].caution == sr.CAUTION_NONE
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
    assert rate is None and notes and "가득" in notes[0]
    t.ingest(view(3, 96.0, [rec]))
    rate, basis, _ = t.measured_rate("oxygen")
    assert rate == pytest.approx(4.0) and "W2→W3" in basis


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
