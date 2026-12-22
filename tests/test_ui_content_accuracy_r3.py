"""UI-ACC R3: the six default-screen cuts of the R2 Windows review (the Ceres efficiency column auto-sized to 65 x 50 logical px
when 100 are needed; the technology progress column cut at 100/125/150 % when 160 are needed). The widths now come from the font
metrics of the widest line (game/ui/column_fit.py); a window too small for every column scrolls sideways instead of cutting a
cell or forcing a bigger panel. Display only: no economic or game data, no save, no policy changes."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

pytest.importorskip("PySide6")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import Qt
from PySide6.QtGui import QFont, QFontMetrics
from PySide6.QtWidgets import QApplication, QHeaderView, QTableWidget, QTableWidgetItem

import game.core.engine  # noqa: F401
from game.core.engine import SimulationCore
from game.core.state_diff import build_state_diff
from game.ui.column_fit import column_width, fit_column, keep_columns_fitted
from game.ui.panels.region_inspector import EFFICIENCY_COL_FLOOR, RegionInspectorPanel
from game.ui.panels.space_agency_panel import TECH_PROGRESS_COL_FLOOR, SpaceAgencyPanel, tech_cost_text

from tests.test_ui_content_accuracy_r2 import _ceres_panel_without_input

DATA = Path(__file__).resolve().parents[1] / "data"
PAD = 20


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def _scale(widgets, scale):
    for w in widgets:
        f = QFont(w.font())
        f.setPointSizeF(f.pointSizeF() * scale)
        w.setFont(f)


def _fits(table, col):
    """Every line of every cell of the column, and its header, is narrower than the column (font metrics of the table itself)."""
    fm = QFontMetrics(table.font())
    w = table.columnWidth(col)
    for row in range(table.rowCount()):
        it = table.item(row, col)
        if it is not None:
            assert max(fm.horizontalAdvance(x) for x in it.text().split("\n")) + PAD <= w, (row, it.text(), w)
            assert table.rowHeight(row) >= (it.text().count("\n") + 1) * fm.lineSpacing()
    return w


def _can_reach_everything(table):
    """The columns may be wider than the viewport: then the table scrolls (nothing hidden, no forced panel growth)."""
    total = sum(table.columnWidth(c) for c in range(table.columnCount()))
    sb = table.horizontalScrollBar()
    return total <= table.viewport().width() or (table.horizontalScrollBarPolicy() != Qt.ScrollBarPolicy.ScrollBarAlwaysOff and sb.maximum() > 0)


# ---------------------------------------------------------------------------------------------------- the two columns on the real screens
@pytest.mark.parametrize("scale", [1.0, 1.25, 1.5])
@pytest.mark.parametrize("width", [380, 900])  # 380: the default panel width; 900: the reviewer's enlarged panel
def test_the_ceres_efficiency_column_has_the_width_its_text_needs_from_the_start(app, scale, width):
    panel, t, row = _ceres_panel_without_input()
    _scale((panel, t, t.horizontalHeader()), scale)
    panel.resize(width, 800)
    panel.show()
    QApplication.processEvents()
    t._column_fit.refit()  # what the show/font events do; the panel was not resized by the user
    QApplication.processEvents()
    w = _fits(t, 4)
    assert w >= EFFICIENCY_COL_FLOOR  # the 100 logical px the reviewer measured
    assert t.horizontalHeader().sectionResizeMode(4) == QHeaderView.ResizeMode.Fixed  # a drag cannot cut it again
    assert _can_reach_everything(t)
    panel.close()


@pytest.mark.parametrize("scale", [1.0, 1.25, 1.5])
@pytest.mark.parametrize("width", [380, 900])
@pytest.mark.parametrize("scenario", ["scenario_2035", "scenario_1957"])
def test_the_technology_progress_column_shows_start_grants_and_real_completion_costs_whole(app, scale, width, scenario):
    core = SimulationCore.load_scenario(str(DATA / f"{scenario}.json"), seed=1000)
    st = core.state
    if scenario == "scenario_1957":  # a real recorded completion too (what advance_research_week writes)
        st.country_tech_owned[0, 1] = 1
        st.country_tech_progress[0, 1] = 36000.0
    d = build_state_diff(core, 0)
    panel = SpaceAgencyPanel()
    panel.update_state(d)
    t = panel._tech_table
    _scale((panel, t, t.horizontalHeader()), scale)
    panel.resize(width, 800)
    panel.show()
    QApplication.processEvents()
    t._column_fit.refit()
    texts = {t.item(i, 3).text() for i in range(t.rowCount())}
    assert "완료 · 당시 비용 미기록" in texts and (scenario == "scenario_2035" or "완료 · 당시 36,000" in texts)
    w = _fits(t, 3)
    assert w >= TECH_PROGRESS_COL_FLOOR and _can_reach_everything(t)
    panel.close()


# ---------------------------------------------------------------------------------------------------- the helper, at its boundaries
@pytest.mark.parametrize("floor", [65, 99, 100, 160])
@pytest.mark.parametrize("text", ["짧음", "설비 100%\n실가동 0%\n투입 부족", "완료 · 당시 비용 미기록", "완료 · 당시 36,000", "매우 긴 번역 문구가 들어오는 경우 " * 3,
                                  "A very long translated sentence that the column must still hold whole in the font " * 2])
def test_column_width_is_the_floor_or_the_text_whichever_is_larger(app, floor, text):
    t = QTableWidget(2, 2)
    t.setHorizontalHeaderLabels(["a", "효율"])
    t.setItem(0, 1, QTableWidgetItem(text))
    t.setItem(1, 1, QTableWidgetItem("x"))
    fm = QFontMetrics(t.font())
    need = max(fm.horizontalAdvance(x) for x in text.split("\n")) + PAD
    w = fit_column(t, 1, floor)
    assert w == t.columnWidth(1) >= max(floor, need)
    assert (w == floor) or w >= need  # exactly the floor when the text is shorter, the text's width otherwise
    assert t.rowHeight(0) >= (text.count("\n") + 1) * fm.lineSpacing()


def test_a_column_follows_a_font_change_a_new_row_and_a_window_resize(app):
    t = QTableWidget(1, 2)
    t.setHorizontalHeaderLabels(["a", "b"])
    t.setItem(0, 1, QTableWidgetItem("설비 100%\n실가동 0%"))
    keep_columns_fitted(t, {1: 100})
    t.show()
    t._column_fit.refit()
    w1 = _fits(t, 1)
    _scale((t, t.horizontalHeader()), 1.5)  # the font grows: the FontChange event fits it again
    QApplication.processEvents()
    w2 = _fits(t, 1)
    assert w2 >= w1
    t.setRowCount(2)
    t.setItem(1, 1, QTableWidgetItem("완료 · 당시 비용 미기록 그리고 더 긴 줄"))
    t._column_fit.refit()
    w3 = _fits(t, 1)
    assert w3 > w2
    for width in (65, 99, 100, 160, 380, 900):  # the window shrinks and grows: the column keeps its width, the table scrolls
        t.resize(width, 300)
        QApplication.processEvents()
        assert t.columnWidth(1) == w3 and _can_reach_everything(t)
    t.close()


def test_the_reviewers_two_measures_are_inside_the_widths(app):
    """Windows measured 100 logical px (efficiency) and 160 (technology progress) as the least that shows the text."""
    assert EFFICIENCY_COL_FLOOR == 100 and TECH_PROGRESS_COL_FLOOR == 160
    core = SimulationCore.load_scenario(str(DATA / "scenario_2035.json"), seed=1000)
    panel = SpaceAgencyPanel()
    panel.update_state(build_state_diff(core, 0))
    assert panel._tech_table.columnWidth(3) >= 160


def test_the_widths_survive_a_reload_of_the_same_game_state(app, tmp_path):
    """Save and resume: the screen is rebuilt from the state; the column widths come out the same (no state is involved)."""
    from game.core.persistence import load_simulation, save_simulation

    core = SimulationCore.load_scenario(str(DATA / "scenario_2035.json"), seed=1000)
    p1 = SpaceAgencyPanel()
    p1.update_state(build_state_diff(core, 0))
    again = load_simulation(save_simulation(core, tmp_path / "s.sav"))
    p2 = SpaceAgencyPanel()
    p2.update_state(build_state_diff(again, 0))
    assert p1._tech_table.columnWidth(3) == p2._tech_table.columnWidth(3)
    assert [p1._tech_table.item(i, 3).text() for i in range(p1._tech_table.rowCount())] == \
           [p2._tech_table.item(i, 3).text() for i in range(p2._tech_table.rowCount())]
