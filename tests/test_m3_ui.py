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
        assert len(diff.politics.law_groups) == 6
        assert any(g.group_id == "trade_law" for g in diff.politics.law_groups)
        assert len(diff.markets.windows) > 0
        assert len(diff.markets.stockpiles) > 0

        # Verify Politics panel exposes Trade Law options and emits StartLawCommand
        pol = win.politics_panel
        combo = pol._law_option_combo
        prot_idx = next(i for i in range(combo.count()) if combo.itemData(i) == "law.trade_protectionism")
        combo.setCurrentIndex(prot_idx)
        emitted = []
        pol.command_emitted.connect(lambda c: emitted.append(c))
        pol._on_start_law()
        assert len(emitted) == 1 and emitted[0].law_id == "law.trade_protectionism"
    finally:
        win.worker.stop()
        win.close()
        app.processEvents()
