"""ETS-M5B-SOLID-WORLD-EXPANSION-R1: the normal 2035 window keeps working when a base is founded while it is open
(offscreen). There is no own screen for the new worlds yet; the general region window and lists must simply show the row."""

from __future__ import annotations

import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import game.core.engine  # noqa: E402,F401
from game.core.commands import FrontierCommand  # noqa: E402
from game.core.engine import SimulationCore  # noqa: E402
from game.space import frontier as F  # noqa: E402
from tools import m5b_solid_worlds_flow as flow  # noqa: E402


def test_window_shows_a_base_founded_while_it_is_open():
    pytest.importorskip("PySide6")
    from PySide6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication([])
    from game.ui.main_window import MainWindow

    core = SimulationCore.load_scenario(flow.SCENARIO, seed=1000, m5b_frontier=str(flow.FIXTURE))
    core.set_player_country(2)
    core.enqueue_commands([FrontierCommand(country_id=2, action="survey", body_id="phobos", request_id="t")])
    while F.FLYING == flow._status(core.state, "phobos") or not flow._status(core.state, "phobos"):
        core.step_week()
    assert flow._status(core.state, "phobos") == F.DONE
    w = MainWindow(str(flow.SCENARIO), player_country_id=2, start_worker=False)
    try:
        w.worker._core = core
        w._on_state_diff(w.worker._execute_one_week(True, 1, 2))
        n = int(core.state.region_id.shape[0])
        core.enqueue_commands([FrontierCommand(country_id=2, action="found", body_id="phobos", request_id="t")])
        for _ in range(50):
            w._on_state_diff(w.worker._execute_one_week(True, 1, 2))
            app.processEvents()
        assert core.state.region_id.shape[0] == n + 1
        r = F.site_region(core.state, "phobos")
        w.region_inspector.set_selected_region(r)
        app.processEvents()
        assert "포보스" in w.region_inspector.title_text() + w.region_inspector._overview_lbl.text()
        assert w.region_inspector._bldg_table.rowCount() >= 1
        w.resize(1280, 800)
        assert not w.grab().isNull()
    finally:
        w.close()
