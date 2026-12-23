"""ETS-M5C-NEGOTIATION-SELECTION-GUARD-R1: a crisis answer on the politics screen goes only to the one colony row the
player really selected, and only while it has an active crisis.

Native P1 (main #59 45dfc7a, 2035 seed 42, active crisis): with no row selected, or after Ctrl-click deselection, the
screen fell back to the first / the Qt "current" row and sent REGION 6 (LEO) or REGION 8 (Shackleton); in the default
NATIONAL mode both sites went 35 -> 90, and the save kept it. Real mouse clicks here (QTest), not handler calls only.
"""

from __future__ import annotations

import dataclasses
from pathlib import Path

import numpy as np
import pytest

pytest.importorskip("PySide6")

from PySide6.QtCore import QItemSelectionModel, Qt  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from game.core.commands import ResolveIndependenceCommand  # noqa: E402
from game.core.constants import LAW_SLOT_COLONY  # noqa: E402
from game.core.engine import SimulationCore  # noqa: E402
from game.core.persistence import load_simulation, save_simulation  # noqa: E402
from game.core.state_diff import build_state_diff  # noqa: E402
from game.politics import independence as ind  # noqa: E402
from game.politics.registry import effective_law  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
BUTTONS = {"GRANT_AUTONOMY": "자치권 확대", "FEDERAL_COMPACT": "행성 연방 협정",
           "PEACEFUL_INDEPENDENCE": "평화 독립 승인", "CRACKDOWN": "무력 진압"}


@pytest.fixture(scope="module")
def app():
    import os
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    return QApplication.instance() or QApplication([])


@pytest.fixture(params=["NATIONAL", "REGION"])
def mode(request, monkeypatch):
    monkeypatch.setenv(ind.REGIONAL_AUTONOMY_FLAG, "1" if request.param == "REGION" else "0")
    return request.param


def _core(crises=("earth_leo_hub", "luna_shackleton"), week: int = 5) -> SimulationCore:
    core = SimulationCore.load_scenario(ROOT / "data" / "scenario_2035.json", seed=42)
    st = core.state
    st.current_week = week
    for code in crises:
        r = st.region_code_to_idx[code]
        st.region_crisis_weeks[r] = 26
        st.independence_crises.append({
            "region_id": r, "region_name": code, "country_id": int(st.region_owner_country_id[r]), "country_tag": "USA",
            "will_w": 80.0, "capability_k": 70.0, "opened_week": week - 3, "stage": 1})
    return core


class Screen:
    def __init__(self, core):
        from game.ui.panels.politics_panel import PoliticsPanel
        self.core = core
        self.panel = PoliticsPanel()
        self.panel.resize(1400, 1000)
        self.panel.show()
        self.sent: list = []
        self.panel.command_emitted.connect(
            lambda c: self.sent.append(c) if isinstance(c, ResolveIndependenceCommand) else None)
        self.refresh()
        self._show_independence_tab()

    def _show_independence_tab(self):
        from PySide6.QtWidgets import QTabWidget
        for t in self.panel.findChildren(QTabWidget):
            for i in range(t.count()):
                if self.panel._colony_table in t.widget(i).findChildren(type(self.panel._colony_table)):
                    t.setCurrentIndex(i)
        QApplication.processEvents()

    @property
    def table(self):
        return self.panel._colony_table

    def refresh(self, diff=None):
        self.panel.update_state(diff if diff is not None else build_state_diff(self.core, player_country_id=0))
        QApplication.processEvents()

    def row_of(self, code):
        rid = self.core.state.region_code_to_idx[code]
        return next(i for i in range(self.table.rowCount()) if self.table.item(i, 0).data(256) == rid)

    def click_row(self, code, ctrl=False):
        t = self.table
        rect = t.visualItemRect(t.item(self.row_of(code), 0))
        QTest.mouseClick(t.viewport(), Qt.MouseButton.LeftButton,
                         Qt.KeyboardModifier.ControlModifier if ctrl else Qt.KeyboardModifier.NoModifier,
                         rect.center())
        QApplication.processEvents()

    def button(self, choice):
        return next(b for b in self.panel._crisis_buttons if b.text() == BUTTONS[choice])

    def press_all(self):
        """Mouse-click every crisis button, then call the handler directly as well (as an old binding would)."""
        for choice in BUTTONS:
            b = self.button(choice)
            QTest.mouseClick(b, Qt.MouseButton.LeftButton)
            self.panel._on_resolve_crisis(choice)
        QApplication.processEvents()

    def enabled(self):
        return [b.isEnabled() for b in self.panel._crisis_buttons]

    def close(self):
        self.panel.close()
        QApplication.processEvents()


def _picture(st):
    return (st.country_laws.copy(), st.lawovr_region_uid.copy(), [dict(c) for c in st.independence_crises],
            st.region_crisis_weeks.copy())


def _same(a, b):
    return (np.array_equal(a[0], b[0]) and np.array_equal(a[1], b[1]) and a[2] == b[2]
            and np.array_equal(a[3], b[3]))


def _a(core, code):
    return ind.compute_region_independence_metrics(core.state, core.state.region_code_to_idx[code]).autonomy_a


def _nothing_happens(s: Screen, before):
    """Nothing was sent; a week with whatever was sent leaves the colony law and the crises as they were."""
    assert s.sent == []
    assert _same(_picture(s.core.state), before)
    assert (_a(s.core, "earth_leo_hub"), _a(s.core, "luna_shackleton")) == (35.0, 35.0)


# ------------------------------------------------------------------ the reported clicks now send nothing


def test_no_row_selected_sends_nothing(app, mode):
    s = Screen(_core())
    try:
        before = _picture(s.core.state)
        assert s.table.selectionModel().selectedRows() == []
        assert s.enabled() == [False] * 4
        assert "하나 고르세요" in s.panel._crisis_hint_lbl.text()
        s.press_all()
        _nothing_happens(s, before)
    finally:
        s.close()


def test_ctrl_click_deselection_sends_nothing(app, mode):
    s = Screen(_core())
    try:
        before = _picture(s.core.state)
        s.click_row("luna_shackleton")
        assert s.enabled() == [True] * 4
        s.click_row("luna_shackleton", ctrl=True)
        assert s.table.selectionModel().selectedRows() == []
        assert s.table.currentRow() == s.row_of("luna_shackleton")  # the Qt current row the old code fell back to
        assert s.enabled() == [False] * 4
        s.press_all()
        _nothing_happens(s, before)
    finally:
        s.close()


def test_a_colony_without_an_active_crisis_sends_nothing(app, mode):
    s = Screen(_core(crises=("luna_shackleton",)))
    try:
        before = _picture(s.core.state)
        s.click_row("earth_leo_hub")
        assert s.enabled() == [False] * 4
        assert "위기가 없습니다" in s.panel._crisis_hint_lbl.text()
        s.press_all()
        _nothing_happens(s, before)
    finally:
        s.close()


def test_no_active_crisis_at_all_sends_nothing(app, mode):
    s = Screen(_core(crises=()))
    try:
        before = _picture(s.core.state)
        for code in ("earth_leo_hub", "luna_shackleton"):
            s.click_row(code)
            assert s.enabled() == [False] * 4
            s.press_all()
        _nothing_happens(s, before)
    finally:
        s.close()


def test_two_selected_rows_send_nothing(app, mode):
    s = Screen(_core())
    try:
        before = _picture(s.core.state)
        sm, m = s.table.selectionModel(), s.table.model()
        for code in ("earth_leo_hub", "luna_shackleton"):  # the view allows one; the model is forced to two here
            sm.select(m.index(s.row_of(code), 0),
                      QItemSelectionModel.SelectionFlag.Select | QItemSelectionModel.SelectionFlag.Rows)
        QApplication.processEvents()
        assert len(sm.selectedRows()) == 2
        assert s.enabled() == [False] * 4
        s.press_all()
        _nothing_happens(s, before)
    finally:
        s.close()


def test_the_view_keeps_one_selection_with_ctrl_clicks(app):
    s = Screen(_core())
    try:
        s.click_row("earth_leo_hub")
        s.click_row("luna_shackleton", ctrl=True)
        assert [i.row() for i in s.table.selectionModel().selectedRows()] == [s.row_of("luna_shackleton")]
    finally:
        s.close()


def test_a_stale_row_under_a_kept_selection_sends_nothing(app, mode):
    """The selected row's item now names another region (or another uid): the selection key no longer matches."""
    s = Screen(_core())
    try:
        before = _picture(s.core.state)
        s.click_row("luna_shackleton")
        it = s.table.item(s.row_of("luna_shackleton"), 0)
        it.setData(257, int(it.data(257)) + 1)  # no selection signal: the screen must check at the click
        s.press_all()
        it.setData(257, int(it.data(257)) - 1)
        it.setData(256, s.core.state.region_code_to_idx["earth_leo_hub"])
        s.press_all()
        leo = s.table.item(s.row_of("earth_leo_hub"), 0)  # now exactly another valid row: LEO's id and uid
        it.setData(257, int(leo.data(257)))
        s.press_all()
        _nothing_happens(s, before)
    finally:
        s.close()


def test_the_other_player_view_does_not_inherit_the_selection(app, mode):
    s = Screen(_core())
    try:
        before = _picture(s.core.state)
        s.click_row("luna_shackleton")
        foreign = next(c for c in range(1, len(s.core.state.country_idx_to_code))
                       if build_state_diff(s.core, player_country_id=c).politics.colonies)
        s.refresh(build_state_diff(s.core, player_country_id=foreign))
        assert s.table.selectionModel().selectedRows() == [] and s.enabled() == [False] * 4
        s.press_all()
        _nothing_happens(s, before)
    finally:
        s.close()


# ------------------------------------------------------------------ refresh keeps the same region, or nothing


def test_refresh_follows_the_region_not_the_row_index(app, mode):
    s = Screen(_core())
    try:
        s.click_row("luna_shackleton")
        d = build_state_diff(s.core, player_country_id=0)
        moved = dataclasses.replace(d, politics=dataclasses.replace(
            d.politics, colonies=tuple(reversed(d.politics.colonies))))
        s.refresh(moved)
        assert [i.row() for i in s.table.selectionModel().selectedRows()] == [s.row_of("luna_shackleton")]
        assert s.row_of("luna_shackleton") == 0  # the row index the region had is now LEO's
        QTest.mouseClick(s.button("GRANT_AUTONOMY"), Qt.MouseButton.LeftButton)
        luna = s.core.state.region_code_to_idx["luna_shackleton"]
        assert [(c.region_id, c.choice) for c in s.sent] == [(luna, "GRANT_AUTONOMY")]
    finally:
        s.close()


def test_refresh_with_a_different_uid_drops_the_selection(app, mode):
    s = Screen(_core())
    try:
        before = _picture(s.core.state)
        s.click_row("luna_shackleton")
        d = build_state_diff(s.core, player_country_id=0)
        luna = s.core.state.region_code_to_idx["luna_shackleton"]
        other = tuple(dataclasses.replace(c, region_uid=c.region_uid + 7) if c.region_id == luna else c
                      for c in d.politics.colonies)
        s.refresh(dataclasses.replace(d, politics=dataclasses.replace(d.politics, colonies=other)))
        assert s.table.selectionModel().selectedRows() == [] and s.enabled() == [False] * 4
        s.press_all()
        _nothing_happens(s, before)
    finally:
        s.close()


def test_an_ordinary_weekly_refresh_keeps_a_valid_selection(app, mode):
    s = Screen(_core())
    try:
        s.click_row("luna_shackleton")
        s.refresh()
        s.refresh()
        assert s.enabled() == [True] * 4
        assert [i.row() for i in s.table.selectionModel().selectedRows()] == [s.row_of("luna_shackleton")]
    finally:
        s.close()


# ------------------------------------------------------------------ the valid answer is unchanged, and saved


def test_a_selected_shackleton_answer_keeps_its_approved_scope_and_effect(app, mode, tmp_path):
    s = Screen(_core())
    try:
        luna = s.core.state.region_code_to_idx["luna_shackleton"]
        leo = s.core.state.region_code_to_idx["earth_leo_hub"]
        s.click_row("luna_shackleton")
        QTest.mouseClick(s.button("FEDERAL_COMPACT"), Qt.MouseButton.LeftButton)
        assert [(c.region_id, c.choice, c.scope) for c in s.sent] == [(luna, "FEDERAL_COMPACT", mode)]
        s.core.enqueue_commands(list(s.sent))
        s.core.step_week()
        st = s.core.state
        expect_leo = 35.0 if mode == "REGION" else 90.0  # NATIONAL: the approved M3 national answer reaches both
        assert (_a(s.core, "luna_shackleton"), _a(s.core, "earth_leo_hub")) == (90.0, expect_leo)
        assert int(st.country_laws[0, LAW_SLOT_COLONY]) == (1 if mode == "REGION" else 3)
        assert [int(c["region_id"]) for c in st.independence_crises] == [leo]
        s.refresh()  # Shackleton's crisis is over: the kept selection no longer enables the buttons
        assert s.enabled() == [False] * 4

        again = load_simulation(save_simulation(s.core, tmp_path / "a.sgs"))
        assert effective_law(again.state, luna, LAW_SLOT_COLONY) == 3
        assert effective_law(again.state, leo, LAW_SLOT_COLONY) == (1 if mode == "REGION" else 3)
        reopened = Screen(again)  # reopen: nothing selected, nothing sent, LEO's open crisis untouched
        try:
            before = _picture(again.state)
            assert reopened.enabled() == [False] * 4
            reopened.press_all()
            assert reopened.sent == [] and _same(_picture(again.state), before)
        finally:
            reopened.close()
    finally:
        s.close()


def test_keyboard_and_current_cell_selection_still_work(app, mode):
    """Old controls: selecting with the keyboard or setCurrentCell is a real selection and still answers."""
    s = Screen(_core())
    try:
        s.table.setFocus()
        s.table.setCurrentCell(s.row_of("earth_leo_hub"), 0)
        QTest.keyClick(s.table, Qt.Key.Key_Down)
        QApplication.processEvents()
        assert [i.row() for i in s.table.selectionModel().selectedRows()] == [s.row_of("luna_shackleton")]
        QTest.mouseClick(s.button("CRACKDOWN"), Qt.MouseButton.LeftButton)
        luna = s.core.state.region_code_to_idx["luna_shackleton"]
        assert [(c.region_id, c.choice, c.scope) for c in s.sent] == [(luna, "CRACKDOWN", mode)]
    finally:
        s.close()


def test_a_selected_row_that_goes_away_leaves_no_selection_qt_might_pick(app, mode):
    """Qt moves its current row, and in single selection selects it, when the current row is removed."""
    s = Screen(_core())
    try:
        before = _picture(s.core.state)
        s.click_row("luna_shackleton")
        d = build_state_diff(s.core, player_country_id=0)
        luna = s.core.state.region_code_to_idx["luna_shackleton"]
        s.refresh(dataclasses.replace(d, politics=dataclasses.replace(
            d.politics, colonies=tuple(c for c in d.politics.colonies if c.region_id != luna))))
        assert s.table.rowCount() == 1
        assert s.table.selectionModel().selectedRows() == [] and s.enabled() == [False] * 4
        s.press_all()
        _nothing_happens(s, before)
    finally:
        s.close()
