"""ETS-M5C-POLITY-FOUNDATION-R1: the preview tab of the politics screen (offscreen). OFF: no tab, every other tab the
same; ON: one more read-only tab with no button, on all three scenarios."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = Path(__file__).resolve().parents[1]
SCENARIOS = ("scenario_1836.json", "scenario_1957.json", "scenario_2035.json")


def _window(monkeypatch, on: bool, scenario: str):
    pytest.importorskip("PySide6")
    from PySide6.QtWidgets import QApplication

    global _APP
    _APP = QApplication.instance() or QApplication([])
    import game.core.engine  # noqa: F401
    from game.politics import polity_foundation as pf

    monkeypatch.setenv(pf.ENV_FLAG, "1" if on else "0")
    from game.ui.main_window import MainWindow

    return MainWindow(str(ROOT / "data" / scenario), player_country_id=0, start_worker=False)


def _panel(w):
    from game.ui.panels.politics_panel import PoliticsPanel

    return w.findChild(PoliticsPanel)


def _tabs(panel):
    t = panel._tabs
    return [(t.tabText(i), t.isTabVisible(i)) for i in range(t.count())]


@pytest.mark.parametrize("scenario", SCENARIOS)
def test_off_has_no_tab_and_on_adds_exactly_one(monkeypatch, scenario):
    from game.politics import polity_foundation as pf

    off = _window(monkeypatch, False, scenario)
    try:
        d = off.worker._execute_one_week(True, 1, 0)
        off._on_state_diff(d)
        assert d.polity is None and _panel(off)._polity_tab is None
        off_tabs, off_width = _tabs(_panel(off)), off.minimumSizeHint().width()
    finally:
        off.close()
    on = _window(monkeypatch, True, scenario)
    try:
        d = on.worker._execute_one_week(True, 1, 0)
        on._on_state_diff(d)
        assert _tabs(_panel(on)) == off_tabs + [(pf.TAB_TITLE, True)]
        assert on.minimumSizeHint().width() == off_width <= 1364
        tab = _panel(on)._polity_tab
        assert "실제 미적용" in tab.banner_lbl.text()
        for i in range(tab.page_combo.count()):
            tab.page_combo.setCurrentIndex(i)
            assert len(tab.body.toPlainText()) > 40, tab.page_combo.itemText(i)
    finally:
        on.close()


def test_the_tab_is_read_only(monkeypatch):
    from PySide6.QtWidgets import QAbstractButton, QLineEdit

    w = _window(monkeypatch, True, "scenario_2035.json")
    try:
        sent = []
        w.worker.enqueue_command = lambda *a, **k: sent.append(a)
        w._on_state_diff(w.worker._execute_one_week(True, 1, 0))
        tab = _panel(w)._polity_tab
        assert not tab.findChildren(QAbstractButton) and not tab.findChildren(QLineEdit)
        assert tab.body.isReadOnly() and not tab.body.openLinks()
        for i in range(tab.page_combo.count()):
            tab.page_combo.setCurrentIndex(i)
        assert sent == []
    finally:
        w.close()


def test_a_new_week_does_not_move_the_reader(monkeypatch):
    w = _window(monkeypatch, True, "scenario_2035.json")
    from PySide6.QtWidgets import QApplication

    from game.ui.panels.polity_tab import PolityTab

    tab = PolityTab()
    try:
        tab.resize(400, 300)
        tab.show()
        tab.page_combo.setCurrentIndex(2)  # settlements: the population text changes from week to week
        tab.update_view(w.worker._execute_one_week(True, 1, 0).polity)
        QApplication.processEvents()
        bar = tab.body.verticalScrollBar()
        assert bar.maximum() > 0 and tab.body.horizontalScrollBar().maximum() == 0
        bar.setValue(bar.maximum() // 2)
        pos = bar.value()
        tab.update_view(w.worker._execute_one_week(True, 1, 0).polity)
        QApplication.processEvents()
        assert bar.value() == pos > 0
    finally:
        tab.close()
        w.close()


def test_a_display_error_is_said_in_the_tab_and_the_game_goes_on(monkeypatch):
    from game.politics import polity_foundation as pf

    w = _window(monkeypatch, True, "scenario_2035.json")
    try:
        monkeypatch.setattr(pf, "view", lambda *_a: 1 / 0)
        d = w.worker._execute_one_week(True, 1, 0)
        w._on_state_diff(d)
        tab = _panel(w)._polity_tab
        assert d.polity.error and "게임 진행에는 영향이 없습니다" in tab.body.toPlainText()
        monkeypatch.undo()
        monkeypatch.setenv(pf.ENV_FLAG, "1")
        w._on_state_diff(w.worker._execute_one_week(True, 1, 0))
        assert "기업 0번" in tab.body.toPlainText()
    finally:
        w.close()
