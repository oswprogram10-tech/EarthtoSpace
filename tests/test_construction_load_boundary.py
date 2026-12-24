"""A region inspector upgrade belongs to the game in which its gesture began."""

import os
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6")
from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMessageBox

from game.core.commands import AckJournalCommand, BuildModuleCommand, ChangePMCommand, SelectTechCommand
from game.core.persistence import save_simulation
from game.ui.main_window import MainWindow

SCENARIO = Path(__file__).resolve().parents[1] / "data" / "scenario_2035.json"
MODULE = "building.space_hab_module"


@pytest.fixture
def window(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(QMessageBox, "warning", lambda *_: None)
    w = MainWindow(str(SCENARIO), player_country_id=0, start_worker=False)
    try:
        save_simulation(w.worker._core, tmp_path / "a.sgs")
        step(w)
        save_simulation(w.worker._core, tmp_path / "b.sgs")
        load(w, tmp_path / "a.sgs")
        yield w
    finally:
        w.close()
        app.processEvents()


def load(w, path):
    assert w.worker._try_load(str(path), 0, 1) == 0
    QApplication.processEvents()  # M5C: the program's event loop turns before the player's next input


def step(w):
    w._on_state_diff(w.worker._execute_one_week(True, 1, 0))
    return w.worker._core.state.compute_state_hash()


def select_upgrade(w):
    panel = w.region_inspector
    panel.set_selected_region(w.worker._core.state.region_code_to_idx["luna_shackleton"])
    table = panel._bldg_table
    row = next(i for i in range(table.rowCount()) if table.item(i, 0).data(Qt.UserRole).key == MODULE)
    table.selectRow(row)
    assert panel._btn_upgrade.isEnabled()
    return panel._btn_upgrade


def projects(w):
    return [q for q in w.worker._core.state.construction_queue if q["module_key"] == MODULE]


@pytest.mark.parametrize("movement", ["still", "drift", "outside"])
def test_held_upgrade_cannot_be_rearmed_by_mouse_movement(window, tmp_path, movement):
    w = window
    button = select_upgrade(w)
    point = button.rect().center()
    QTest.mousePress(button, Qt.LeftButton, pos=point)
    assert button.isDown()
    load(w, tmp_path / "b.sgs")
    assert select_upgrade(w) is button
    if movement == "outside":
        QTest.mouseMove(button, QPoint(point.x(), -5))
    if movement != "still":
        QTest.mouseMove(button, point + QPoint(2, 0))
        QTest.mouseMove(button, point)
    QTest.mouseRelease(button, Qt.LeftButton, pos=point)
    assert not button.isDown() and w.worker._cmd_queue.empty()

    if movement == "outside":
        QTest.keyClick(button, Qt.Key_Space)
    else:
        QTest.mouseClick(button, Qt.LeftButton)
    assert w.worker._cmd_queue.qsize() == 1
    step(w)
    assert len(projects(w)) == 1


def test_successful_load_drops_queued_upgrade_and_keeps_saved_project(window, tmp_path):
    w = window
    b = tmp_path / "b.sgs"
    load(w, b)
    control = step(w)
    load(w, tmp_path / "a.sgs")
    select_upgrade(w).click()
    assert w.worker._cmd_queue.qsize() == 1
    load(w, b)
    assert step(w) == control
    select_upgrade(w).click()
    step(w)
    assert len(projects(w)) == 1
    project = tmp_path / "project.sgs"
    save_simulation(w.worker._core, project)
    building = projects(w)[0]["building_id"]
    level = w.worker._core.state.bldg_level[building]
    uninterrupted = [step(w) for _ in range(9)]
    load(w, project)
    assert [step(w) for _ in range(9)] == uninterrupted
    assert not projects(w)
    assert w.worker._core.state.bldg_level[building] == level + 1


def test_failed_load_keeps_the_queued_upgrade(window, tmp_path):
    w = window
    select_upgrade(w).click()
    before = w.worker.timeline
    bad = tmp_path / "bad.sgs"
    bad.write_bytes(b"invalid")
    assert w.worker._try_load(str(bad), 0, 1) is None
    assert w.worker.timeline == before
    step(w)
    assert len(projects(w)) == 1


def test_filter_keeps_command_order_and_unstamped_builds(window):
    worker = window.worker
    now = worker.timeline
    stale = BuildModuleCommand(0, 8, MODULE, timeline=now - 1)
    tool = BuildModuleCommand(0, 8, MODULE)
    fresh = BuildModuleCommand(0, 8, MODULE, timeline=now)
    assert fresh.to_log_key() == tool.to_log_key()
    keep = [ChangePMCommand(0, 1, "basic"), tool, SelectTechCommand(0, "tech.early_agi_systems"),
            AckJournalCommand(0, "entry", timeline=now), fresh]
    assert worker._drop_stale_upgrades([*keep[:2], stale, *keep[2:]]) == keep
