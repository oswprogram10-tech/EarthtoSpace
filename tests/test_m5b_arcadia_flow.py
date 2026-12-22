"""ETS-M5B-ARCADIA-R1: the read-only Arcadia resupply recorder. Default OFF; ON it never changes the game or a save.

The contrast cases are the synthetic ones of tools/m5b_arcadia_flow.py (one paid cargo over the original route); the
rest is the normal 2035 game."""

from __future__ import annotations

import sys
from collections import deque
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

import game.core.engine  # noqa: E402,F401  (before game.space: a pre-existing import order quirk)
import m5b_arcadia_flow as tool  # noqa: E402
from game.core.constants import GOOD_ID_BY_CODE, LOCAL_ELECTRICITY, LOCAL_GOOD_OFFSET, STOCKPILE_OFFSET, TIER_POWER  # noqa: E402
from game.core.engine import SimulationCore  # noqa: E402
from game.core.persistence import SaveLoadError, load_simulation, save_simulation  # noqa: E402
from game.space import arcadia_flow as af  # noqa: E402

S2035 = ROOT / "data" / "scenario_2035.json"
EARTH_ARCADIA = 13  # edge index of LEO -> Arcadia


@pytest.fixture
def on(monkeypatch):
    monkeypatch.setenv(af.ENV_FLAG, "1")


def _keep_all(core):
    core.arcadia_flow.landed = deque(core.arcadia_flow.landed)
    return core


def _steps(core, n: int):
    for _ in range(n):
        core.step_week()
    return core


def _fuel_price(st, r: int) -> float:
    return float(st.market_current_price[int(st.region_market_id[r]), tool.FUEL])


def _facts(c: af.Cargo) -> tuple:
    return (c.cargo_id, c.good_id, c.qty, c.money, c.ordered_week, c.hub_week, c.wait_window, c.wait_capacity,
            c.left_week, c.landed_week, c.stored, c.overflow, c.departure_class())


# ------------------------------------------------------------------------------------------------ switch
@pytest.mark.parametrize("value", [None, "0", "", "true"])
def test_off_by_default_has_no_recorder_and_no_view(monkeypatch, value):
    from game.core.state_diff import build_state_diff

    if value is None:
        monkeypatch.delenv(af.ENV_FLAG, raising=False)
    else:
        monkeypatch.setenv(af.ENV_FLAG, value)
    core = _steps(SimulationCore.load_scenario(S2035, seed=42), 1)
    assert core.arcadia_flow is None and af.flow_view(core) is None
    assert build_state_diff(core, player_country_id=2).arcadia is None


@pytest.mark.parametrize("name", ["scenario_1957.json", "scenario_1836.json", "m1_scenario.json"])
def test_on_other_scenarios_have_no_recorder(on, name):
    path = ROOT / "data" / name
    if not path.is_file():
        pytest.skip(name)
    assert SimulationCore.load_scenario(path, seed=42).arcadia_flow is None


def test_on_changes_neither_the_state_nor_the_save_file(monkeypatch, tmp_path):
    out = []
    for flag in ("0", "1"):
        monkeypatch.setenv(af.ENV_FLAG, flag)
        core = _steps(SimulationCore.load_scenario(S2035, seed=777), 30)
        af.panel_html(af.flow_view(core))  # building the screen text writes nothing either
        out.append((core.get_state_hash(), save_simulation(core, tmp_path / f"{flag}.sgs").read_bytes()))
    assert out[0] == out[1]


# ------------------------------------------------------------------------------------------------ the original route
def test_route_window_and_capacity_are_the_scenarios_own(on):
    v = af.flow_view(SimulationCore.load_scenario(S2035, seed=42))
    first, last = v.legs
    assert (first.transit_weeks, first.synodic_weeks, first.capacity) == (1, 1, 2500.0)
    assert (last.transit_weeks, last.synodic_weeks, last.capacity) == (8, 112, 1200.0)
    assert v.window_weeks == ((-10, 34), (102, 146))
    assert v.order_now == (1, 1, 9)


def test_window_range_is_exactly_the_open_weeks(on):
    st = SimulationCore.load_scenario(S2035, seed=42).state
    ranges = [af.window_range(st, EARTH_ARCADIA, k) for k in range(4)]
    assert ranges == [(-10, 34), (102, 146), (214, 258), (326, 370)]
    for w in range(371):
        assert af.window_open(st, EARTH_ARCADIA, w) == any(a <= w <= b for a, b in ranges), w


# ------------------------------------------------------------------------------------------------ the contrast
@pytest.mark.parametrize("case,want", [
    #            ordered hub  window capacity left landed
    ("on_time", (20, 21, 0, 0, 21, 29)),
    ("window", (40, 41, 61, 0, 102, 110)),
    ("capacity", (20, 21, 0, 1, 22, 30)),
])
def test_same_cargo_on_time_window_closed_and_capacity_short(case, want):
    core, cid = tool.contrast_core(case)
    c = tool.finish_contrast(core, cid)
    assert (c.ordered_week, c.hub_week, c.wait_window, c.wait_capacity, c.left_week, c.landed_week) == want
    assert c.departure_class() == case
    assert c.transit_weeks == 8  # the wait is never inside the transit
    assert (c.qty, c.stored, c.overflow) == (100.0, 100.0, 0.0)


def test_waiting_cargo_is_not_stock_until_it_lands():
    core, cid = tool.contrast_core("window")
    col = tool.FUEL - STOCKPILE_OFFSET
    st = core.state
    r = af.base_region(st)
    while cid in core.arcadia_flow.open:
        tool._quiet(core, 100.0)
        before = float(st.region_stockpile[r, col])
        core.step_week()
        row = core.arcadia_flow.rows[-1].stock[tool.FUEL]
        if row[1] == 0.0:
            assert float(st.region_stockpile[r, col]) <= before
            assert core.arcadia_flow.open[cid].stage in af.OPEN_STAGES
    assert row[1] == 100.0 and row[6] == before + row[1] + row[2] - row[3]


def test_full_store_records_the_overflow():
    core, cid = tool.contrast_core("on_time")
    st = core.state
    for _ in range(12):
        st.region_stockpile[af.base_region(st)] = st.region_stockpile_max[af.base_region(st)]
        core.step_week()
    c = next(c for c in core.arcadia_flow.landed if c.cargo_id == cid)
    assert (c.stored, c.overflow) == (0.0, 100.0)


# ------------------------------------------------------------------------------------------------ the normal game
def test_two_windows_with_the_engines_own_numbers():
    """W270, AI off: the tool's whole check list (hash OFF = ON, arrivals = the engine's own count, the weekly store
    ledger, 8 weeks, open windows, people, no shortage)."""
    off = tool.play(42, "ai_off", 270, False)
    run = tool.play(42, "ai_off", 270, True)
    info, checks = run["judged"]
    assert off["hashes"] == run["hashes"]
    assert [name for name, ok in checks if not ok] == []
    for k in (1, 2):
        assert info["windows"][k]["window"]["landed"] > 0 and info["windows"][k]["capacity"]["landed"] > 0
    # why the recorder sits inside the step: a week-end reading misses deliveries whose ledger slot was reused
    assert info["missed_by_week_end_reading"] > 0


@pytest.mark.parametrize("mode", ["ai_all", "off_on"])
def test_same_seed_ai_on_and_ai_switched_on_midway(mode):
    off = tool.play(1000, mode, 262, False)
    run = tool.play(1000, mode, 262, True)
    info, checks = run["judged"]
    assert off["hashes"] == run["hashes"]
    assert [name for name, ok in checks if not ok] == []


def test_ai_off_and_switched_on_are_the_same_game_until_the_switch():
    a, b = (tool.play(42, m, 140, True, switch=100)["hashes"] for m in ("ai_off", "off_on"))
    assert a[:5] == b[:5] and a[5:] != b[5:]


def test_freight_is_the_existing_route_surcharge(on):
    from game.economy.market import compute_effective_surcharge, compute_latitude_multiplier, compute_phase_penalty

    core = SimulationCore.load_scenario(S2035, seed=42)
    st = core.state
    path = af._supply_path(st, af.base_region(st))
    port = int(st.edge_from_region[path[0]])
    n = 0
    for week in range(12):
        core.step_week()
        prop = float(st.market_current_price[int(st.region_market_id[port]), GOOD_ID_BY_CODE["goods.propellants"]])
        unit = 0.0
        for e in path:
            pp = compute_phase_penalty(week, int(st.edge_window_offset[e]), int(st.edge_synodic_weeks[e]))
            f = int(st.edge_from_region[e])
            lat = compute_latitude_multiplier(float(st.region_latitude[f])) if st.region_has_atmosphere[f] == 1 else 1.0
            unit += compute_effective_surcharge(float(st.edge_delta_v[e]), prop, 0.05, 1.0, pp) * lat
        for c in core.arcadia_flow.open.values():
            if c.ordered_week == week and c.path == path and c.to_store and c.origin == st.region_idx_to_code[port]:
                assert c.freight == pytest.approx(c.qty * unit, rel=1e-6)
                n += 1
    assert n > 0


def test_power_need_is_the_facilities_not_what_residents_buy(on):
    core = _steps(SimulationCore.load_scenario(S2035, seed=42), 4)
    supply, demand, short = core.arcadia_flow.rows[-1].systems[0]
    st = core.state
    here = np.flatnonzero(st.bldg_region_id == af.base_region(st))
    assert demand == pytest.approx(165.0) and supply > demand and short == 0.0
    assert len(here) == 6
    r = af.base_region(st)
    home = st.pop_order_good_qty[st.pop_region_id == r, LOCAL_GOOD_OFFSET + LOCAL_ELECTRICITY].sum()
    assert home > 0 and st.region_local_goods[r, LOCAL_ELECTRICITY, 1] == pytest.approx(demand + home)


def test_price_jump_alone_does_not_starve_arcadia(on):
    core = tool.new_core(1000, True)
    st = core.state
    r = af.base_region(st)
    jump = False
    for w in range(200):
        old_price = _fuel_price(st, r)
        tool.ai_week(core, "ai_all", w, 0)
        core.step_week()
        if w in (197, 198) and _fuel_price(st, r) > 3 * old_price:
            v = af.flow_view(core)
            assert next(g for g in v.goods if g.good_id == tool.FUEL).stock > 800
            assert v.facilities[0].input_ratio == pytest.approx(1.0)
            jump = True
        if w in (198, 199):
            assert af.flow_view(core).row.systems[0][2] == 0.0
            assert st.region_local_goods[r, LOCAL_ELECTRICITY, 3] == 0.0
    assert jump


def test_wages_people_and_cash_are_the_engines(on):
    core = _steps(SimulationCore.load_scenario(S2035, seed=42), 5)
    st, row = core.state, core.arcadia_flow.rows[-1]
    r = af.base_region(st)
    bs = np.asarray(st.bldg_region_id) == r
    assert row.wages_paid == pytest.approx(float(st.bldg_wages_paid[bs].sum())) and row.wages_paid > 0
    assert row.wages_unpaid == 0.0
    assert row.cash_close == pytest.approx(float((st.bldg_cash_reserve + st.bldg_reserved_cash)[bs].sum()))
    assert sum(row.residents) >= sum(row.employed) > 0
    assert row.owner_payout >= -1e-6


# ------------------------------------------------------------------------------------------------ save and resume
@pytest.mark.parametrize("save_week", [40, 41, 60, 102])
def test_save_before_departure_resumes_the_same_cargo(on, tmp_path, save_week):
    """Week 40: on the first leg. 41, 60, 102: waiting in LEO (102: the week the window opens)."""
    whole, cid = tool.contrast_core("window")
    want = _facts(tool.finish_contrast(whole, cid))
    core, cid2 = tool.contrast_core("window")
    assert cid2 == cid
    while int(core.state.current_week) < save_week:
        tool._quiet(core, 100.0)
        core.step_week()
    path = save_simulation(core, tmp_path / "before.sgs")
    again = _keep_all(load_simulation(path))
    c = again.arcadia_flow.open[cid]
    assert not c.partial and c.landed_week == -1
    assert _facts(tool.finish_contrast(again, cid)) == want
    assert again.get_state_hash() == whole.get_state_hash()


def test_save_in_transit_lands_once_with_its_history_marked_incomplete(on, tmp_path):
    whole, cid = tool.contrast_core("window")
    want = tool.finish_contrast(whole, cid)
    core, _ = tool.contrast_core("window")
    while int(core.state.current_week) < 105:
        tool._quiet(core, 100.0)
        core.step_week()
    again = _keep_all(load_simulation(save_simulation(core, tmp_path / "transit.sgs")))
    got = tool.finish_contrast(again, cid)
    assert (got.left_week, got.landed_week, got.stored, got.overflow) == \
        (want.left_week, want.landed_week, want.stored, want.overflow)
    assert got.partial and got.departure_class() == af.PARTIAL  # never shown as on time
    assert again.get_state_hash() == whole.get_state_hash()
    tool._quiet(again, 100.0)
    _steps(again, 3)
    assert [c.cargo_id for c in again.arcadia_flow.landed].count(cid) == 1 and cid not in again.arcadia_flow.open


@pytest.mark.parametrize("save_week", [5, 60, 104, 110])
def test_normal_game_resumed_has_the_same_later_deliveries(on, tmp_path, save_week):
    whole = _keep_all(SimulationCore.load_scenario(S2035, seed=42))
    _steps(whole, save_week)
    path = save_simulation(whole, tmp_path / "w.sgs")
    n = len(whole.arcadia_flow.landed)
    _steps(whole, 125 - save_week)
    want = list(whole.arcadia_flow.landed)[n:]
    for _ in range(2):  # the same save opened twice: the same deliveries, none carried over from the other opening
        again = _keep_all(load_simulation(path))
        assert again.arcadia_flow.totals.landed == 0
        _steps(again, 125 - save_week)
        got = list(again.arcadia_flow.landed)
        assert again.get_state_hash() == whole.get_state_hash() and again.arcadia_flow.error == ""
        assert [(c.cargo_id, c.left_week, c.landed_week, c.stored, c.overflow, c.money) for c in got] == \
            [(c.cargo_id, c.left_week, c.landed_week, c.stored, c.overflow, c.money) for c in want]
        assert len({c.cargo_id for c in got}) == len(got) > 0
        rec = again.arcadia_flow  # cargo already on its way when the save was opened counts as departed exactly once
        flying = [c for c in rec.open.values() if c.stage == af.LAST_LEG]
        assert all(t.landed <= t.count for t in rec.windows.values())
        assert sum(t.count for t in rec.windows.values()) == len(got) + len(flying) and not rec.lost
        assert [_facts(c) for c in got if not c.partial] == \
            [_facts(b) for a, b in zip(got, want) if not a.partial]


def test_failed_load_leaves_the_running_game_and_its_record(on, tmp_path):
    core = _steps(SimulationCore.load_scenario(S2035, seed=42), 20)
    good = save_simulation(core, tmp_path / "good.sgs").read_bytes()
    before = (core.get_state_hash(), af.panel_html(af.flow_view(core)))
    for name, data in (("cut", good[: len(good) // 2]), ("empty", b""), ("junk", b"not a save")):
        bad = tmp_path / f"{name}.sgs"
        bad.write_bytes(data)
        with pytest.raises(SaveLoadError):
            load_simulation(bad)
        assert (core.get_state_hash(), af.panel_html(af.flow_view(core))) == before


# ------------------------------------------------------------------------------------------------ failures
def test_a_recorder_error_stops_the_recorder_not_the_game(monkeypatch):
    monkeypatch.setenv(af.ENV_FLAG, "0")
    want = _steps(SimulationCore.load_scenario(S2035, seed=42), 10).get_state_hash()
    monkeypatch.setenv(af.ENV_FLAG, "1")

    def boom(self, st):
        raise ValueError("test")

    core = _steps(SimulationCore.load_scenario(S2035, seed=42), 5)
    monkeypatch.setattr(af.ArcadiaRecorder, "_after_market", boom)
    _steps(core, 5)
    assert core.get_state_hash() == want
    v = af.flow_view(core)
    assert v.error == "ValueError: test" and "화성 보급 기록을 멈췄습니다" in af.panel_html(v)


def test_a_starved_facility_is_named_and_the_power_gap_follows():
    """The store really holds only 35% of the week's fuel: the reactor gets 35%, and the week after the base is short of
    power on this tab and in the game's own row. (Before the space power fix this case came from a price jump that left
    the reactor short beside a full store; that no longer happens, tests/test_space_power_input_cash.py.)"""
    core = tool.new_core(1000, True)
    _steps(core, 10)
    st = core.state
    r = af.base_region(st)
    reactor_b = next(b for b in np.flatnonzero((st.bldg_region_id == r) & (st.bldg_tier == TIER_POWER))
                     if tool.FUEL in st.bldg_in_good_ids[b])
    need, price = float(st.bldg_submitted_in_qty[reactor_b].sum()), _fuel_price(st, r)
    v = af.flow_view(core)
    assert v.facilities[0].input_ratio == 1.0 and "만 받음" not in af.panel_html(v)
    st.region_stockpile[r, tool.FUEL - STOCKPILE_OFFSET] = 0.35 * need
    core.step_week()
    v = af.flow_view(core)
    reactor = v.facilities[0]
    fuel = next(g for g in v.goods if g.good_id == tool.FUEL)
    assert reactor.input_ratio == pytest.approx(0.35, abs=1e-3) and v.row.systems[0][2] == 0.0
    # the fuel is what is missing: the store is empty, the price stands still and the reactor could pay many times over
    assert fuel.stock == pytest.approx(0.0, abs=1e-6)
    assert _fuel_price(st, r) == pytest.approx(price, rel=0.01) and reactor.cash > 100 * need * price
    assert f"주의({reactor.name}): 지난주 필요한 재료의 35%만 받음" in af.panel_html(v)
    core.step_week()
    supply, demand, short = af.flow_view(core).row.systems[0]
    assert (supply, demand) == (pytest.approx(126.0, abs=0.01), pytest.approx(165.0))
    assert short == pytest.approx(0.236, abs=0.001)
    shown = st.region_local_goods[r, LOCAL_ELECTRICITY]  # what the region screen, the AI and independence read
    assert shown[0] == pytest.approx(supply) and shown[1] > demand and short <= shown[3] < short + 0.02


def test_lost_cargo_is_refunded_and_listed_apart(on):
    core, cid = tool.contrast_core("window")
    _steps(core, 5)
    st = core.state
    st.edge_capacity_max[EARTH_ARCADIA] = 0.0  # synthetic blockade: the existing rule loses the waiting cargo
    core.step_week()
    rec = core.arcadia_flow
    lost = [c for c in rec.lost if c.cargo_id == cid]
    assert len(lost) == 1 and lost[0].stage == af.LOST and rec.totals.lost >= 1
    assert cid not in rec.open and all(c.cargo_id != cid for c in rec.landed)
    assert "손실" in af.panel_html(af.flow_view(core))


def test_screen_text_keeps_the_separate_facts(on):
    core = _steps(SimulationCore.load_scenario(S2035, seed=42), 112)
    html = af.panel_html(af.flow_view(core))
    for word in ("운송 8주", "창 112주마다 반복", "제때 출발", "창 닫힘 대기", "용량 부족 대기", "아직 비축이 아님", "전력",
                 "폐열", "산소", "가공 식품", "실거주", "임금 지급", "운송비", "저장 파일에는 넣지 않습니다"):
        assert word in html, word
    assert "-0.0" not in html and "nan" not in html
