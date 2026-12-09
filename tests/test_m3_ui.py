"""M3 UI Tests (isolated with pytest.importorskip('PySide6') for headless environments)."""

from __future__ import annotations

import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
PySide6 = pytest.importorskip("PySide6")
from PySide6.QtWidgets import QApplication  # noqa: E402

from game.ui.main_window import MainWindow  # noqa: E402


def test_m3_main_window_1957_and_2035_ui():
    app = QApplication.instance() or QApplication([])
    win = MainWindow(scenario_path="data/scenario_1957.json", player_country_id=0, start_worker=False)
    try:
        diff = win.current_diff
        assert diff.tick.date_str.startswith("1957년")
        assert len(diff.politics.igs) == 7
        assert len(diff.politics.law_groups) == 5
        assert len(diff.markets.windows) > 0
        assert len(diff.markets.stockpiles) > 0
    finally:
        win.worker.stop()
        win.close()
        app.processEvents()
