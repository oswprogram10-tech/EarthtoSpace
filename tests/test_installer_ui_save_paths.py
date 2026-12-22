"""Installer foundation: the save and load buttons of the real window and the real worker thread keep working with the new default folder.

Driven through MainWindow._on_save_clicked / _on_load_clicked (the dialog is answered like a person pressing Save/Open) and the
worker's own thread loop, for the three scenarios (2035, 1957, 1836). The bytes written must equal what the old writer
(Path.write_bytes) wrote for the same state; an explicit or old-style relative path must land exactly where it was typed."""

from __future__ import annotations

import os
import time
from pathlib import Path

import pytest

pytest.importorskip("PySide6")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication  # noqa: E402

from game import atomic_io, user_paths  # noqa: E402
from game.core.persistence import load_simulation, save_simulation  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
SCENARIOS = [(str(ROOT / "data/scenario_2035.json"), 2035), (str(ROOT / "data/scenario_1957.json"), 1957), (str(ROOT / "data/scenario_1836.json"), 1836)]


def _wait(app, cond, seconds=90.0):
    end = time.time() + seconds
    while not cond():
        app.processEvents()
        time.sleep(0.01)
        if time.time() > end:
            raise AssertionError("timed out waiting for the worker")


@pytest.fixture()
def app():
    return QApplication.instance() or QApplication([])


def _window(scenario):
    from game.ui.main_window import MainWindow

    return MainWindow(scenario, start_worker=True)


@pytest.mark.parametrize("scenario,year", SCENARIOS)
def test_default_save_load_round_trip_and_bytes_equal_the_old_writer(app, tmp_path, monkeypatch, scenario, year):
    from game.ui import main_window as mw

    monkeypatch.setenv(user_paths.ENV_USER_DATA, str(tmp_path / "ud"))
    monkeypatch.chdir(tmp_path)
    win = _window(scenario)
    try:
        offered = {}
        monkeypatch.setattr(mw.QFileDialog, "getSaveFileName", staticmethod(lambda *a, **k: offered.update(save=a[2]) or (a[2], "")))  # accept the proposal
        monkeypatch.setattr(mw.QFileDialog, "getOpenFileName", staticmethod(lambda *a, **k: offered.update(load_dir=a[2]) or (offered["save"], "")))
        saved, loaded = [], []
        win.worker.save_finished.connect(saved.append)
        win.worker.load_finished.connect(loaded.append)
        assert win.worker._paused  # the game is not ticking, so the state (and the bytes) cannot change between saves
        win._on_save_clicked()
        _wait(app, lambda: bool(saved))
        target = tmp_path / "ud" / "saves" / f"solaris_{year}.sgs"
        assert Path(offered["save"]) == target and target.is_file() and Path(saved[0]) == target
        assert not (tmp_path / "saves").exists()  # nothing was written to the old working-directory folder
        # same bytes as the old writer for the same state
        core = win.worker._core
        atomic_bytes = target.read_bytes()
        with monkeypatch.context() as old_writer:  # only this writer swap is undone afterwards, never the dialog answers
            old_writer.setattr(atomic_io, "atomic_write_bytes", lambda p, d, **k: Path(p).write_bytes(d) or Path(p))
            plain = save_simulation(core, tmp_path / "plain.sgs")
        assert atomic_bytes == plain.read_bytes() and len(atomic_bytes) > 100
        # load it back through the load button; its folder is the new one
        win._on_load_clicked()
        _wait(app, lambda: bool(loaded))
        assert Path(offered["load_dir"]) == target.parent
        assert load_simulation(target).state.current_week >= 0
    finally:
        win.worker.stop()
        win.close()


@pytest.mark.parametrize("scenario,year", SCENARIOS[:2])
def test_a_typed_relative_old_style_path_and_an_absolute_path_land_exactly_there(app, tmp_path, monkeypatch, scenario, year):
    from game.ui import main_window as mw

    monkeypatch.setenv(user_paths.ENV_USER_DATA, str(tmp_path / "ud"))
    monkeypatch.chdir(tmp_path)
    win = _window(scenario)
    try:
        saved = []
        win.worker.save_finished.connect(saved.append)
        for typed in ("saves/old_style.sgs", str(tmp_path / "elsewhere" / "한글.sgs")):
            monkeypatch.setattr(mw.QFileDialog, "getSaveFileName", staticmethod(lambda *a, _t=typed, **k: (_t, "")))
            n = len(saved)
            win._on_save_clicked()
            _wait(app, lambda: len(saved) > n)
            want = (tmp_path / typed) if not os.path.isabs(typed) else Path(typed)
            assert Path(saved[-1]).resolve() == want.resolve() and want.is_file()
        assert not (tmp_path / "ud" / "saves").exists() or not any((tmp_path / "ud" / "saves").iterdir())  # typed paths never touch the user folder
    finally:
        win.worker.stop()
        win.close()


def test_a_save_made_the_old_way_loads_in_the_worker_and_the_load_dialog_finds_old_saves(app, tmp_path, monkeypatch):
    """An .sgs written by the previous version (plain bytes, in a working-directory saves/ folder) opens as before."""
    from game.core.engine import SimulationCore
    from game.ui import main_window as mw

    monkeypatch.setenv(user_paths.ENV_USER_DATA, str(tmp_path / "ud"))
    monkeypatch.chdir(tmp_path)
    old = SimulationCore.load_scenario(str(ROOT / "data/scenario_2035.json"), seed=7)
    for _ in range(3):
        old.step_week()
    legacy = tmp_path / "saves" / "solaris_2035.sgs"
    legacy.parent.mkdir()
    with monkeypatch.context() as old_writer:
        old_writer.setattr(atomic_io, "atomic_write_bytes", lambda p, d, **k: Path(p).write_bytes(d) or Path(p))
        save_simulation(old, legacy)  # exactly the old way
    before = legacy.read_bytes()
    win = _window(str(ROOT / "data/scenario_2035.json"))
    try:
        seen, loaded = {}, []
        win.worker.load_finished.connect(loaded.append)
        monkeypatch.setattr(mw.QFileDialog, "getOpenFileName", staticmethod(lambda *a, **k: seen.update(dir=a[2]) or (str(legacy), "")))
        win._on_load_clicked()
        _wait(app, lambda: bool(loaded))
        assert seen["dir"] == str(tmp_path / "saves")  # the new folder is empty, so the dialog starts at the old saves
        assert win.worker._core.state.compute_state_hash() == old.state.compute_state_hash()
        assert legacy.read_bytes() == before  # loading never rewrites the file
    finally:
        win.worker.stop()
        win.close()
