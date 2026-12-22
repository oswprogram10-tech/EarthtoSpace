"""UI-ACC-R1: four places where the 1.0 screens said something the engine's state does not.

(A) Another country's public site: the expand (+1) and PM buttons were on, and the order came back next week as
    UNAUTHORIZED_REGION. They are now off with a Korean reason, by the engine's own rule, and the handlers refuse a
    direct call too. The player's own site and a site not yet explored are as before.
(B) Internal transport (also services, comms): stage 2 never rewrites its demand and stage 4 skips a region with no
    orders, so the row kept an earlier week's demand and a 100 % shortage. The screen now says "수요 없음" when
    nobody orders it this week; a shortage with orders this week is shown as before.
(C) A building with its market inputs short showed its facility efficiency (power/heat) as if it ran at it. Now both:
    the facility's efficiency and this week's actual rate (employment x efficiency x input fill).
(D) An owned tech showed this week's quote (which falls as others own it) as its cost. Now the target cost the
    engine recorded when it was completed, or that it was not recorded.

The engine's arrays are not changed by any of this: a check here and the separate 3 starts x AI on/off run.
"""

from __future__ import annotations

import os
from pathlib import Path

import numpy as np
import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6")
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QMessageBox

from game.core.commands import BuildModuleCommand, ChangePMCommand
from game.core.constants import LOCAL_GOOD_OFFSET, LOCAL_SERVICES, LOCAL_TRANSPORTATION
from game.core.engine import SimulationCore
from game.core.state_diff import BuildingSummary, build_state_diff, completed_tech_cost
from game.politics.polity_foundation import site_shown
from game.ui.panels.region_inspector import (
    RegionInspectorPanel,
    building_efficiency_text,
    building_efficiency_tip,
    foreign_site_reason,
)
from game.ui.panels.space_agency_panel import SpaceAgencyPanel, tech_cost_text, tech_cost_tip

DATA = Path(__file__).resolve().parents[1] / "data"


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def window(app, monkeypatch):
    from game.ui.main_window import MainWindow

    monkeypatch.setattr(QMessageBox, "warning", lambda *_: None)
    w = MainWindow(str(DATA / "scenario_2035.json"), player_country_id=0, start_worker=False)  # USA
    try:
        yield w
    finally:
        w.close()
        app.processEvents()


def _select(w, code: str):
    st = w.worker._core.state
    r = st.region_code_to_idx[code]
    w.region_inspector.set_selected_region(r)
    return r


def _emitted(panel):
    got: list = []
    panel.command_emitted.connect(got.append)
    return got


# ---------------------------------------------------------------------------------------------------- (A)
def test_a_another_countrys_public_site_has_the_building_orders_off_with_the_reason(window):
    w, panel = window, window.region_inspector
    st = w.worker._core.state
    r = _select(w, "asteroid_psyche")
    assert st.country_idx_to_code[int(st.region_owner_country_id[r])] == "IDN" and st.region_explored[r] != 0
    assert panel._bldg_table.rowCount() > 0  # a public site: its buildings are listed
    assert not panel._btn_upgrade.isEnabled() and not panel._btn_pm.isEnabled()
    why = panel.building_actions_reason()
    assert why == "IDN의 거점입니다: 증설·생산 방식 전환은 이곳을 다스리는 나라만 할 수 있습니다."
    assert panel._btn_upgrade.toolTip() == why and panel._btn_pm.toolTip() == why
    assert panel._bldg_reason_lbl.text() == why and not panel._bldg_reason_lbl.isHidden()
    # the handlers reached directly (not through the off buttons) send nothing
    got = _emitted(panel)
    for row in range(panel._bldg_table.rowCount()):
        panel._bldg_table.selectRow(row)
        panel._on_upgrade_building()
        panel._on_toggle_pm()
    assert got == [] and w.worker._cmd_queue.empty()


def test_a_the_engine_refuses_exactly_those_orders(window):
    """The rule the buttons follow is the engine's: the same orders, sent anyway, are refused as unauthorised."""
    core = window.worker._core
    st = core.state
    r = st.region_code_to_idx["asteroid_psyche"]
    b = int(np.flatnonzero(st.bldg_region_id == r)[0])
    core.enqueue_commands([
        BuildModuleCommand(country_id=0, site_id=r, module_type_id=str(st.bldg_idx_to_key[b]), priority_slot=1),
        ChangePMCommand(country_id=0, facility_id=b, target_pm_id="pm.advanced"),
    ])
    core.step_week()
    reasons = sorted(reason for _c, reason in core.last_command_rejections)
    assert reasons == ["UNAUTHORIZED_FACILITY", "UNAUTHORIZED_REGION"]


def test_a_the_players_own_site_is_as_before(window):
    w, panel = window, window.region_inspector
    st = w.worker._core.state
    r = _select(w, "luna_shackleton")
    assert int(st.region_owner_country_id[r]) == 0
    assert panel._btn_upgrade.isEnabled() and panel._btn_pm.isEnabled()
    assert panel.building_actions_reason() == "" and panel._bldg_reason_lbl.isHidden()
    got = _emitted(panel)
    panel._bldg_table.selectRow(0)
    panel._on_upgrade_building()
    panel._on_toggle_pm()
    assert [type(c) for c in got] == [BuildModuleCommand, ChangePMCommand]
    assert got[0].site_id == r and got[0].country_id == 0


def test_a_a_click_on_the_own_site_still_queues_and_the_foreign_one_never_does(window):
    w, panel = window, window.region_inspector
    _select(w, "asteroid_psyche")
    panel._btn_upgrade.click()
    assert w.worker._cmd_queue.empty()
    _select(w, "luna_shackleton")
    panel._bldg_table.selectRow(0)
    panel._btn_upgrade.click()
    assert w.worker._cmd_queue.qsize() == 1


def test_a_another_countrys_earth_region_too_and_the_rule_survives_a_week(window):
    w, panel = window, window.region_inspector
    st = w.worker._core.state
    foreign = next(r for r in range(st.region_id.shape[0])
                   if st.region_has_atmosphere[r] == 1 and int(st.region_owner_country_id[r]) not in (0, -1)
                   and np.any(st.bldg_region_id == r))
    panel.set_selected_region(foreign)
    assert not panel.building_actions_enabled and panel.building_actions_reason()
    w._on_state_diff(w.worker._execute_one_week(True, 1, 0))  # the weekly update keeps it
    assert not panel.building_actions_enabled and panel.building_actions_reason()
    _select(w, "luna_shackleton")
    assert panel.building_actions_enabled and panel.building_actions_reason() == ""


def test_a_a_site_not_yet_explored_is_left_as_it_was(window):
    w, panel = window, window.region_inspector
    st = w.worker._core.state
    hidden = [r for r in range(st.region_id.shape[0]) if not site_shown(st, 0, r)]
    assert hidden
    panel.set_selected_region(hidden[0])
    assert "미탐사" in panel.title_text()
    assert panel._bldg_table.rowCount() == 0  # nothing about its buildings or owner is shown
    assert panel.building_actions_enabled and panel.building_actions_reason() == ""  # as before this change
    assert panel._bldg_reason_lbl.isHidden()


def test_a_reason_text_cases():
    class R:
        def __init__(self, owner, tag="", hidden=False):
            self.owner_country_id, self.owner_tag, self.hidden = owner, tag, hidden

    assert foreign_site_reason(None, 0) == ""
    assert foreign_site_reason(R(0, "USA"), 0) == ""
    assert foreign_site_reason(R(5, "IDN", hidden=True), 0) == ""
    assert foreign_site_reason(R(5, "IDN"), 0).startswith("IDN의 거점입니다")
    assert foreign_site_reason(R(-1), 0) == "다스리는 나라가 없는 곳이라 증설·생산 방식 전환을 할 수 없습니다."


# ---------------------------------------------------------------------------------------------------- (B)
def _region_with_pops(st):
    return next(r for r in range(st.region_id.shape[0]) if np.any((st.pop_region_id == r) & (st.pop_size > 0)))


def test_b_no_order_this_week_reads_no_demand_not_a_full_shortage(app):
    core = SimulationCore.load_scenario(str(DATA / "scenario_1836.json"), seed=1000)
    core.step_week()
    core.step_week()
    st = core.state
    gid = LOCAL_GOOD_OFFSET + LOCAL_TRANSPORTATION
    live = st.pop_size > 0
    order = np.zeros(st.region_id.shape[0])
    np.add.at(order, st.pop_region_id[live], st.pop_order_good_qty[live, gid])
    stale = [r for r in range(st.region_id.shape[0])
             if order[r] <= 0 and st.region_local_goods[r, LOCAL_TRANSPORTATION, 1] > 0]
    assert stale, "the 1836 start has regions whose transport row is an earlier week's"
    h0 = st.compute_state_hash()
    rlg0 = st.region_local_goods.copy()
    d = build_state_diff(core, 0)
    assert st.compute_state_hash() == h0 and np.array_equal(st.region_local_goods, rlg0)  # read only
    r = stale[0]
    reg = next(x for x in d.regions if x.region_id == r)
    lg = next(x for x in reg.local_goods if x.good_idx == LOCAL_TRANSPORTATION)
    assert lg.no_current_demand and lg.demand > 0  # the engine's row is kept as it is
    panel = RegionInspectorPanel()
    panel.update_state(d)
    panel.set_selected_region(r)
    t = panel._local_table
    row = next(i for i in range(t.rowCount()) if t.item(i, 0).text() == lg.name)
    assert t.item(row, 2).text() == "수요 없음" and t.item(row, 4).text() == "—"
    # every region with an order this week: not marked, and its row's demand is this week's order
    for x in d.regions:
        for e in x.local_goods:
            if e.good_idx == LOCAL_TRANSPORTATION and order[x.region_id] > 0:
                assert not e.no_current_demand and e.demand == pytest.approx(order[x.region_id])


def test_b_a_real_shortage_this_week_is_still_shown():
    core = SimulationCore.load_scenario(str(DATA / "scenario_2035.json"), seed=1000)
    st = core.state
    r = _region_with_pops(st)
    for lg in (LOCAL_TRANSPORTATION, LOCAL_SERVICES):
        gid = LOCAL_GOOD_OFFSET + lg
        rows = np.flatnonzero((st.pop_region_id == r) & (st.pop_size > 0))
        st.pop_order_good_qty[rows, gid] = 0.0
        st.region_local_goods[r, lg, 1], st.region_local_goods[r, lg, 3] = 50.0, 1.0
        e = next(x for x in next(x for x in build_state_diff(core, 0).regions if x.region_id == r).local_goods
                 if x.good_idx == lg)
        assert e.no_current_demand  # nobody orders it this week
        st.pop_order_good_qty[rows[0], gid] = 50.0  # an order this week, the same row: a shortage, shown
        e = next(x for x in next(x for x in build_state_diff(core, 0).regions if x.region_id == r).local_goods
                 if x.good_idx == lg)
        assert not e.no_current_demand and e.deficit_ratio == 1.0
    panel = RegionInspectorPanel()
    panel.update_state(build_state_diff(core, 0))
    panel.set_selected_region(r)
    t = panel._local_table
    shown = {t.item(i, 0).text(): (t.item(i, 2).text(), t.item(i, 4).text()) for i in range(t.rowCount())}
    assert shown["내부 수송"] == ("50.0", "100.0%") and shown["행정·서비스"] == ("50.0", "100.0%")


# ---------------------------------------------------------------------------------------------------- (C)
def _b(**k):
    base = dict(bldg_id=1, key="building.x", name="x", tier=2, level=1, active_pm=0, efficiency=1.0,
                employment_ratio=1.0, cash_reserve=0.0, profit=0.0, is_bankrupt=False)
    base.update(k)
    return BuildingSummary(**base)


def test_c_efficiency_cell_separates_the_facility_from_what_it_ran_at():
    assert building_efficiency_text(_b(input_ratio=0.0, inputs_needed=3, inputs_received=0)) == (
        "설비 100%\n실가동 0%\n투입 부족")
    tip = building_efficiency_tip(_b(input_ratio=0.0, inputs_needed=3, inputs_received=0))
    assert "필요 3종 중 0종 받음" in tip and "이번 주 실가동(고용 × 설비 × 투입재): 0%" in tip
    assert building_efficiency_text(_b(input_ratio=0.5, inputs_needed=1, inputs_received=1,
                                       employment_ratio=0.8)) == "설비 100%\n실가동 40%\n투입 부족"
    # inputs received in full, no market inputs, or not running at all: the single figure, as before
    assert building_efficiency_text(_b(input_ratio=1.0, inputs_needed=2, inputs_received=2)) == "100%"
    assert building_efficiency_text(_b(input_ratio=1.0, inputs_needed=0)) == "100%"
    assert building_efficiency_text(_b(efficiency=0.0, is_bankrupt=True, input_ratio=0.0, inputs_needed=1)) == "0%"
    assert "시장 투입재: 없음" in building_efficiency_tip(_b())


def test_c_the_ceres_ice_plant_without_its_input(app):
    """The engine's state of a week the plant received none of its input (taken from a real 2035 run: week 18)."""
    core = SimulationCore.load_scenario(str(DATA / "scenario_2035.json"), seed=1000)
    st = core.state
    b = next(b for b in range(st.bldg_id.shape[0]) if str(st.bldg_idx_to_key[b]) == "building.space_isru_plant"
             and str(st.region_idx_to_code[int(st.bldg_region_id[b])]) == "asteroid_ceres")
    slot = next(k for k in range(4) if 0 <= int(st.bldg_in_good_ids[b, k]) < 57 and st.bldg_in_qty_per_lvl[b, k] > 0)
    st.bldg_alloc_in_qty[b, slot] = 0.0
    st.bldg_min_input_ratio[b] = 0.0
    st.bldg_efficiency[b] = 1.0
    st.bldg_employment_ratio[b] = 1.0
    d = build_state_diff(core, int(st.region_owner_country_id[int(st.bldg_region_id[b])]))
    panel = RegionInspectorPanel()
    panel.update_state(d)
    panel.set_selected_region(int(st.bldg_region_id[b]))
    t = panel._bldg_table
    row = next(i for i in range(t.rowCount()) if t.item(i, 0).data(Qt.UserRole).bldg_id == b)
    assert t.item(row, 4).text() == "설비 100%\n실가동 0%\n투입 부족"
    assert "필요 1종 중 0종 받음" in t.item(row, 4).toolTip()


# ---------------------------------------------------------------------------------------------------- (D)
def test_d_completed_cost_is_the_recorded_one_not_this_weeks_quote(app):
    core = SimulationCore.load_scenario(str(DATA / "scenario_1957.json"), seed=1000)
    st = core.state
    T = 1  # tech.solid_state_semiconductors, base 3000, frontier x12
    assert st.research_frontier_cost_mult == 12.0
    c, other = 0, 1
    st.country_tech_owned[c, T] = 1
    st.country_tech_progress[c, T] = 36000.0  # what advance_research_week writes for the first to finish
    assert completed_tech_cost(st, c, T) == 36000.0
    st.country_tech_owned[other, T] = 1  # a follower finishes: the leader's quote falls, its record does not
    st.country_tech_progress[other, T] = 32400.0
    d = build_state_diff(core, c)
    t = next(t for t in d.space_agency.techs if t.idx == T)
    assert t.cost == 32400.0 and t.cost_at_completion == 36000.0
    assert tech_cost_text(t) == "완료 · 당시 36,000"
    assert "완료 당시 목표 비용: 36,000" in tech_cost_tip(t) and "현재 견적: 32,400" in tech_cost_tip(t)
    panel = SpaceAgencyPanel()
    panel.update_state(d)
    row = next(i for i in range(panel._tech_table.rowCount()) if panel._tech_table.item(i, 0).data(256) == t.tech_id)
    assert panel._tech_table.item(row, 3).text() == "완료 · 당시 36,000"


def test_d_a_tech_owned_from_the_start_says_it_was_not_recorded():
    core = SimulationCore.load_scenario(str(DATA / "scenario_1957.json"), seed=1000)
    st = core.state
    start = [(c, t) for c in range(st.country_id.shape[0]) for t in range(st.country_tech_owned.shape[1])
             if st.country_tech_owned[c, t]]
    assert start and all(completed_tech_cost(st, c, t) == -1.0 for c, t in start)  # progress 999999 is no cost
    c, t = start[0]
    e = next(x for x in build_state_diff(core, c).space_agency.techs if x.idx == t)
    assert tech_cost_text(e) == "완료 · 당시 비용 미기록" and "기록되지 않음" in tech_cost_tip(e)
    # not owned: progress / this week's quote, as before
    n = next(x for x in build_state_diff(core, c).space_agency.techs if not x.owned)
    assert tech_cost_text(n) == f"{n.progress:.0f}/{n.cost:.0f}" and completed_tech_cost(st, c, n.idx) == -1.0


def test_d_without_frontier_costs_the_cost_never_moved():
    core = SimulationCore.load_scenario(str(DATA / "scenario_2035.json"), seed=1000)
    st = core.state
    assert st.research_frontier_cost_mult <= 1.0
    from game.space.tech import TECH_SPECS

    owned = [(c, t) for c in range(st.country_id.shape[0]) for t in range(len(TECH_SPECS)) if st.country_tech_owned[c, t]]
    assert owned and all(completed_tech_cost(st, c, t) == -1.0 for c, t in owned)  # R2: 2035's techs are all start grants (999999): no cost recorded
    c, t = owned[0]  # a tech that research completed in play (progress at or above its cost, below the grant sentinel): the base cost
    st.country_tech_progress[c, t] = TECH_SPECS[t].cost + 7.0
    assert completed_tech_cost(st, c, t) == TECH_SPECS[t].cost
    st.country_tech_progress[c, t] = 0.0  # owned with no progress at all: not recorded either
    assert completed_tech_cost(st, c, t) == -1.0


def test_d_a_real_1957_run_records_each_countrys_own_completion():
    """A real run (AI on, seed 1000): each country that completes the tech keeps its own cost, which the screen shows
    after others finish and the quote falls."""
    from game.ai import evaluate_all_ai_countries

    core = SimulationCore.load_scenario(str(DATA / "scenario_1957.json"), seed=1000)
    st = core.state
    T, seen = 1, {}
    for _ in range(112):
        core.enqueue_commands(evaluate_all_ai_countries(core.create_snapshot(), list(range(st.country_id.shape[0]))))
        core.step_week()
        for c in range(st.country_id.shape[0]):
            if st.country_tech_owned[c, T] and c not in seen:
                seen[c] = completed_tech_cost(st, c, T)
    assert len(seen) >= 2 and len(set(seen.values())) == len(seen)  # each its own, all different
    first = max(seen, key=seen.get)  # the first to finish paid the most
    e = next(x for x in build_state_diff(core, first).space_agency.techs if x.idx == T)
    assert e.cost < seen[first] and tech_cost_text(e) == f"완료 · 당시 {seen[first]:,.0f}"
