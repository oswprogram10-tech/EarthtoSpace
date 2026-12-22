"""UI-ACC R2: the two Windows HOLD findings of UI-ACC R1 (6e2d0b2). UI text only: no engine value, policy, AI, tech effect or save
changes; every state hash and save is what it was (tests/test_ui_content_accuracy_r1.py and the focused suites keep running)."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

pytest.importorskip("PySide6")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import Qt
from PySide6.QtGui import QFont, QFontMetrics
from PySide6.QtWidgets import QApplication

import game.core.engine  # noqa: F401
from game.core.engine import SimulationCore
from game.core.state_diff import START_GRANT_PROGRESS, build_state_diff, completed_tech_cost
from game.space.tech import TECH_SPECS
from game.ui.panels.region_inspector import RegionInspectorPanel
from game.ui.panels.space_agency_panel import SpaceAgencyPanel, tech_cost_text, tech_cost_tip

DATA = Path(__file__).resolve().parents[1] / "data"


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


# ---------------------------------------------------------------------------------------------------- 1. start grants
def test_2035_start_grants_are_never_given_a_completion_cost():
    """The 20 techs each 2035 country holds from the start carry the loader's 999999: no cost was paid or recorded, so the
    screen must say so, not the base cost (2,500 ...) that the unchanged-cost branch used to return."""
    core = SimulationCore.load_scenario(str(DATA / "scenario_2035.json"), seed=1000)
    st = core.state
    assert st.research_frontier_cost_mult <= 1.0  # the branch that used to answer base for everything owned
    total = 0
    for c in range(int(st.country_id.shape[0])):
        owned = [t for t in range(len(TECH_SPECS)) if st.country_tech_owned[c, t]]
        total += len(owned)
        assert all(float(st.country_tech_progress[c, t]) == START_GRANT_PROGRESS for t in owned)
        assert all(completed_tech_cost(st, c, t) == -1.0 for t in owned)
        for e in (x for x in build_state_diff(core, c).space_agency.techs if x.owned):
            assert e.cost_at_completion == -1.0
            assert tech_cost_text(e) == "완료 · 당시 비용 미기록" and "기록되지 않음" in tech_cost_tip(e)
    assert total >= 20


def test_a_tech_research_completed_in_a_game_without_frontier_costs_keeps_its_base_cost_and_the_rest_is_not_recorded():
    core = SimulationCore.load_scenario(str(DATA / "scenario_2035.json"), seed=1000)
    st = core.state
    c, t = 0, next(t for t in range(len(TECH_SPECS)) if st.country_tech_owned[0, t])
    base = float(TECH_SPECS[t].cost)
    st.country_tech_progress[c, t] = base + 12.0  # finished by research: the weekly update leaves the overshoot
    assert completed_tech_cost(st, c, t) == base
    st.country_tech_progress[c, t] = 0.0  # owned by some other path with nothing recorded
    assert completed_tech_cost(st, c, t) == -1.0
    st.country_tech_progress[c, t] = START_GRANT_PROGRESS
    assert completed_tech_cost(st, c, t) == -1.0


def test_1957_real_completions_are_preserved():
    """A real 1957 run: every country that completes the first frontier tech keeps its own recorded cost (the multiplier
    path is untouched): 36,000 / 32,400 / 28,800 / 25,200 for a base of 3,000 (x12, each follower's catch-up)."""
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
    assert len(seen) >= 2 and sorted(seen.values(), reverse=True)[0] == 36000.0 and set(seen.values()) <= {36000.0, 32400.0, 28800.0, 25200.0}
    for c in seen:  # the start grants of the same game are still "not recorded"
        for e in (x for x in build_state_diff(core, c).space_agency.techs if x.owned and x.idx != T):
            assert (e.cost_at_completion == -1.0) == (float(st.country_tech_progress[c, e.idx]) >= START_GRANT_PROGRESS)


def test_the_research_window_row_says_not_recorded_for_a_2035_start_tech(app):
    core = SimulationCore.load_scenario(str(DATA / "scenario_2035.json"), seed=1000)
    d = build_state_diff(core, 0)
    panel = SpaceAgencyPanel()
    panel.update_state(d)
    owned = [t for t in d.space_agency.techs if t.owned]
    assert owned
    for t in owned:
        row = next(i for i in range(panel._tech_table.rowCount()) if panel._tech_table.item(i, 0).data(256) == t.tech_id)
        assert panel._tech_table.item(row, 3).text() == "완료 · 당시 비용 미기록"
        assert "2,500" not in panel._tech_table.item(row, 3).text()


# ---------------------------------------------------------------------------------------------------- 2. the Ceres efficiency cell
def _ceres_panel_without_input():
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
    return panel, t, row


@pytest.mark.parametrize("scale", [1.0, 1.25, 1.5])
@pytest.mark.parametrize("width", [900, 360])
def test_both_key_figures_of_the_ceres_cell_are_shown_whole_at_100_125_150_percent_and_a_narrow_window(app, scale, width):
    panel, t, row = _ceres_panel_without_input()
    f = QFont(t.font())
    f.setPointSizeF(f.pointSizeF() * scale)
    for w in (panel, t, t.horizontalHeader()):
        w.setFont(f)
    panel.resize(width, 800)
    panel.show()
    t.resizeColumnsToContents()
    t.resizeRowsToContents()
    QApplication.processEvents()
    text = t.item(row, 4).text()
    lines = text.split("\n")
    assert lines[0] == "설비 100%" and lines[1] == "실가동 0%" and lines[2] == "투입 부족"  # each key figure on its own line
    fm = QFontMetrics(t.font())
    pad = 2 * t.style().pixelMetric(t.style().PixelMetric.PM_FocusFrameHMargin) + 4
    assert t.columnWidth(4) >= max(fm.horizontalAdvance(x) for x in lines) + pad  # no line is cut by the column
    assert t.rowHeight(row) >= 3 * fm.lineSpacing()  # and the row is tall enough for the three lines
    assert t.horizontalHeader().sectionResizeMode(4).name == "Fixed"  # R3: width from the font metrics, not the style's size hint
    assert "필요 1종 중 0종 받음" in t.item(row, 4).toolTip()  # the explanation stays in the tooltip
    panel.close()
