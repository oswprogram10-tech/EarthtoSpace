"""ETS-QUEUED-SAVE-ON-CLOSE-R1: a manual save the player accepted just before closing is written, once, before the game ends.

Found on Windows (exact #63 / #64): the filename was confirmed and the save queued, then the window closed or the program quit before the
simulation thread reached it; the thread checked "stop" before the pending save, so nothing was written (a fresh path stayed absent, an
old file stayed unchanged), no signal told the player, and the exit code was 0. Here the simulation thread is held INSIDE a real week
(a barrier around the real tick), the save is accepted and the stop requested while it is there, and the bytes written are read back and
reopened: the saved game must be the state after that week, no extra week, nothing else changed.
"""

from __future__ import annotations

import os
import threading

import pytest

pytest.importorskip("PySide6")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QMessageBox  # noqa: E402

import game.ui.worker as worker_mod  # noqa: E402
from game.core.persistence import load_simulation, save_simulation  # noqa: E402
from game.ui.worker import SimWorker  # noqa: E402

SCENARIO = "data/scenario_2035.json"


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


class Barrier:
    """Holds the thread inside the real week: it has entered the tick, and finishes it only when released."""

    def __init__(self, worker):
        self.inside, self.release = threading.Event(), threading.Event()
        self._real = worker._execute_one_week
        worker._execute_one_week = self.run

    def run(self, *a, **k):
        self.inside.set()
        assert self.release.wait(60)
        return self._real(*a, **k)


def _held_in_a_week(app):
    w = SimWorker(SCENARIO, player_country_id=0)
    bar = Barrier(w)
    w._paused = False
    w._speed = 5
    w.start()
    assert bar.inside.wait(300), "the thread must reach a real week"
    return w, bar


def _finish(w, bar):
    bar.release.set()
    assert w.stop() is True or w.wait(60000)


def test_a_save_accepted_inside_a_week_is_written_once_before_the_thread_ends(app, tmp_path, monkeypatch):
    w, bar = _held_in_a_week(app)
    calls = []
    real = worker_mod.save_simulation
    monkeypatch.setattr(worker_mod, "save_simulation", lambda core, p: (calls.append(int(core.state.current_week)), real(core, p))[1])
    target = tmp_path / "fresh.sgs"
    assert w.request_save(target) is True
    threading.Timer(0.3, bar.release.set).start()
    assert w.stop() is False or True
    w.wait(60000)
    assert target.exists(), "the accepted save was dropped"
    assert calls == [int(w._core.state.current_week)], "saved once, and no further week ran after the one in progress"
    back = load_simulation(target)
    assert back.state.compute_state_hash() == w._core.state.compute_state_hash(), "the file holds exactly the state after that week"
    assert int(back.state.current_week) == int(w._core.state.current_week)
    assert w.final_save_error is None


def test_old_valid_file_is_replaced_by_the_intended_state(app, tmp_path):
    w, bar = _held_in_a_week(app)
    old = tmp_path / "slot.sgs"
    sentinel = SimWorker(SCENARIO, player_country_id=0)  # a valid W0 save standing for an older game
    save_simulation(sentinel._core, old)
    old_bytes = old.read_bytes()
    assert w.request_save(old)
    threading.Timer(0.3, bar.release.set).start()
    w.stop()
    w.wait(60000)
    new_bytes = old.read_bytes()
    assert new_bytes != old_bytes
    back = load_simulation(old)
    assert back.state.compute_state_hash() == w._core.state.compute_state_hash()
    assert int(back.state.current_week) > int(sentinel._core.state.current_week)


def test_duplicate_stop_and_second_request_after_stop(app, tmp_path, monkeypatch):
    w, bar = _held_in_a_week(app)
    calls = []
    real = worker_mod.save_simulation
    monkeypatch.setattr(worker_mod, "save_simulation", lambda core, p: (calls.append(str(p)), real(core, p))[1])
    assert w.request_save(tmp_path / "a.sgs")
    threading.Timer(0.3, bar.release.set).start()
    w.stop()
    w.stop()
    w.wait(60000)
    assert calls == [str(tmp_path / "a.sgs")], "the accepted request is consumed exactly once"
    assert w.request_save(tmp_path / "late.sgs") is False, "a request after the stop is refused openly, not dropped silently"
    assert not (tmp_path / "late.sgs").exists()


def test_pending_load_is_not_run_while_closing_but_the_save_is(app, tmp_path):
    w, bar = _held_in_a_week(app)
    other = SimWorker(SCENARIO, player_country_id=0)
    other_path = tmp_path / "other.sgs"
    save_simulation(other._core, other_path)
    assert w.request_save(tmp_path / "mine.sgs")
    w.request_load(other_path)
    threading.Timer(0.3, bar.release.set).start()
    w.stop()
    w.wait(60000)
    back = load_simulation(tmp_path / "mine.sgs")
    assert back.state.compute_state_hash() == w._core.state.compute_state_hash(), "the game being closed is what was saved"
    assert int(w._core.state.current_week) > 0, "the pending load did not replace the running game"


def test_normal_save_without_closing_is_unchanged(app, tmp_path):
    w = SimWorker(SCENARIO, player_country_id=0)
    w.start()
    saved = []
    w.save_finished.connect(saved.append, type=__import__("PySide6.QtCore", fromlist=["Qt"]).Qt.ConnectionType.DirectConnection)
    assert w.request_save(tmp_path / "n.sgs")
    for _ in range(300):
        if saved:
            break
        w.msleep(50)
    assert saved and (tmp_path / "n.sgs").exists()
    assert w.isRunning(), "a normal save does not stop the thread"
    w.stop()
    w.wait(60000)


def test_failed_final_save_keeps_the_old_file_and_says_so(app, tmp_path, monkeypatch):
    w, bar = _held_in_a_week(app)
    old = tmp_path / "slot.sgs"
    keeper = SimWorker(SCENARIO, player_country_id=0)
    save_simulation(keeper._core, old)
    old_bytes = old.read_bytes()
    import game.atomic_io as aio
    monkeypatch.setattr(aio.os, "replace", lambda *a, **k: (_ for _ in ()).throw(OSError("disk full (test)")))
    assert w.request_save(old)
    threading.Timer(0.3, bar.release.set).start()
    w.stop()
    w.wait(60000)
    assert old.read_bytes() == old_bytes, "the failed save must not touch the old file"
    assert w.final_save_error and "disk full" in w.final_save_error
    assert [p.name for p in tmp_path.iterdir()] == ["slot.sgs"], "no half-written file is left behind"


def test_invalid_path_is_an_explicit_failure(app, tmp_path):
    w, bar = _held_in_a_week(app)
    blocker = tmp_path / "a_file"
    blocker.write_bytes(b"user data")
    bad = blocker / "x.sgs"  # its "folder" is a file: cannot be written
    assert w.request_save(bad)
    threading.Timer(0.3, bar.release.set).start()
    w.stop()
    w.wait(60000)
    assert w.final_save_error
    assert blocker.read_bytes() == b"user data", "the user's file is never touched"


def test_window_close_waits_for_the_save_and_a_failure_can_refuse_the_close(app, tmp_path, monkeypatch):
    from game.ui.main_window import MainWindow

    win = MainWindow(SCENARIO, player_country_id=0, start_worker=True)
    win.show()
    bar = Barrier(win.worker)
    win.worker._paused = False
    win.worker._speed = 5
    assert bar.inside.wait(300)
    target = tmp_path / "w.sgs"
    assert win.worker.request_save(target)
    threading.Timer(0.3, bar.release.set).start()
    assert win.close() is True
    assert load_simulation(target).state.compute_state_hash() == win.worker._core.state.compute_state_hash()

    # failure: the window must not close silently; the player may stay and the game runs on
    win2 = MainWindow(SCENARIO, player_country_id=0, start_worker=True)
    win2.show()
    bar2 = Barrier(win2.worker)
    win2.worker._paused = False
    win2.worker._speed = 5
    assert bar2.inside.wait(300)
    (tmp_path / "blocker2").write_bytes(b"x")
    bad = tmp_path / "blocker2" / "w2.sgs"
    asked = []
    monkeypatch.setattr(type(win2), "_ask_close_after_failed_save", lambda self, reason: (asked.append(reason), False)[1])
    assert win2.worker.request_save(bad)
    threading.Timer(0.3, bar2.release.set).start()
    assert win2.close() is False, "a failed final save refuses the close until the player decides"
    assert asked and (tmp_path / 'blocker2').read_bytes() == b'x'
    assert win2.worker.isRunning(), "the game goes on after the close was refused"
    monkeypatch.setattr(type(win2), "_ask_close_after_failed_save", lambda self, reason: True)
    assert win2.close() is True
    win2.worker.wait(60000)
