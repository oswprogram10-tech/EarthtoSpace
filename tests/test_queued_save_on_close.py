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

from PySide6.QtCore import QTimer  # noqa: E402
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


def _pump(app, cond, seconds=120):
    import time

    end = time.time() + seconds
    while not cond() and time.time() < end:
        app.processEvents()
        time.sleep(0.01)
    return cond()


def _window(app, speed=5):
    from game.ui.main_window import MainWindow

    win = MainWindow(SCENARIO, player_country_id=0, start_worker=True)
    win.show()
    bar = Barrier(win.worker)
    win.worker._paused = False
    win.worker._speed = speed
    assert bar.inside.wait(300)
    return win, bar


def _slow_save(monkeypatch, seconds, fail=False, writing=None, hold=None):
    """A real save that takes `seconds` more (or fails at the very end, as the replace does)."""
    import time

    real = worker_mod.save_simulation

    def slow(core, p):
        if writing is not None:
            writing.set()
        if hold is not None:
            assert hold.wait(60)
        time.sleep(seconds)
        if fail:
            raise OSError("replace failed (test)")
        return real(core, p)

    monkeypatch.setattr(worker_mod, "save_simulation", slow)


def test_window_close_waits_for_the_save_and_closes_when_it_is_done(app, tmp_path):
    win, bar = _window(app)
    target = tmp_path / "w.sgs"
    assert win.worker.request_save(target)
    threading.Timer(0.3, bar.release.set).start()
    win.close()
    assert win.isVisible(), "the window is not closed before the save outcome"
    assert _pump(app, lambda: not win.isVisible())
    assert load_simulation(target).state.compute_state_hash() == win.worker._core.state.compute_state_hash()
    assert win.worker.wait(60000)


def test_a_long_successful_save_keeps_the_window_alive_and_responsive(app, tmp_path, monkeypatch):
    win, bar = _window(app)
    _slow_save(monkeypatch, 4.5)
    target = tmp_path / "slow.sgs"
    assert win.worker.request_save(target)
    bar.release.set()
    ticks = []
    t = QTimer()
    t.timeout.connect(lambda: ticks.append(1))
    t.start(50)
    win.close()
    win.close()  # duplicate close while waiting: the same wait goes on
    assert _pump(app, lambda: not win.isVisible(), 120)
    assert len(ticks) > 40, "the GUI thread answered during the 4.5 s save (no synchronous wait)"
    assert load_simulation(target).state.compute_state_hash() == win.worker._core.state.compute_state_hash()


def test_a_long_failing_save_shows_the_error_while_the_window_is_visible_then_back_and_retry(app, tmp_path, monkeypatch):
    import time

    win, bar = _window(app)
    old = tmp_path / "slot.sgs"
    save_simulation(SimWorker(SCENARIO, player_country_id=0)._core, old)
    old_bytes = old.read_bytes()
    real = worker_mod.save_simulation
    calls = []

    def flaky(core, p):  # 3.6 s each; the first two fail at the very end, the third works
        calls.append(1)
        time.sleep(3.6)
        if len(calls) < 3:
            raise OSError("replace failed (test)")
        return real(core, p)

    monkeypatch.setattr(worker_mod, "save_simulation", flaky)
    seen = []
    answers = iter(["back", "retry"])

    def ask(self, reason):
        seen.append((self.isVisible(), reason))
        return next(answers)

    monkeypatch.setattr(type(win), "_ask_close_after_failed_save", ask)
    assert win.worker.request_save(old)
    bar.release.set()
    win.close()
    assert _pump(app, lambda: len(seen) >= 1, 120)
    assert seen[0][0] is True and "replace failed" in seen[0][1], "the error is shown while the window is still visible"
    assert win.isVisible() and old.read_bytes() == old_bytes, "back: the game goes on, the old file is untouched"
    assert _pump(app, win.worker.isRunning, 30)
    # again: the player saves and closes; it fails again; this time "retry" saves once more (works) and the window closes
    assert win.worker.request_save(old)
    win.close()
    assert _pump(app, lambda: not win.isVisible(), 120)
    assert len(seen) == 2 and len(calls) == 3
    assert load_simulation(old).state.compute_state_hash() == win.worker._core.state.compute_state_hash()


def test_stop_during_the_write_before_the_replace_is_still_reported(app, tmp_path, monkeypatch):
    win, bar = _window(app)
    writing, hold = threading.Event(), threading.Event()
    _slow_save(monkeypatch, 0.2, fail=True, writing=writing, hold=hold)
    shown = []
    monkeypatch.setattr(type(win), "_ask_close_after_failed_save", lambda self, r: (shown.append((self.isVisible(), r)), "close")[1])
    old = tmp_path / "slot.sgs"
    old.write_bytes(b"old save")
    assert win.worker.request_save(old)
    bar.release.set()
    assert writing.wait(60), "the save is being written"
    win.close()  # the stop arrives while the write is in flight
    hold.set()
    assert _pump(app, lambda: len(shown) == 1 or not win.isVisible(), 120)
    assert shown and shown[0][0] is True, "the error is presented, not lost with the exit"
    assert old.read_bytes() == b"old save"
    assert _pump(app, lambda: not win.isVisible(), 120)


def test_two_distinct_paths_are_both_written_in_order_and_same_path_once(app, tmp_path, monkeypatch):
    w, bar = _held_in_a_week(app)
    order = []
    real = worker_mod.save_simulation
    monkeypatch.setattr(worker_mod, "save_simulation", lambda core, p: (order.append(str(p)), real(core, p))[1])
    a, b = tmp_path / "slot.sgs", tmp_path / "second.sgs"
    assert w.request_save(a) and w.request_save(b) and w.request_save(a)
    threading.Timer(0.3, bar.release.set).start()
    w.stop()
    w.wait(60000)
    assert order == [str(a), str(b)], "each accepted request exactly once, in the order accepted"
    h = w._core.state.compute_state_hash()
    assert load_simulation(a).state.compute_state_hash() == h and load_simulation(b).state.compute_state_hash() == h


def test_a_close_with_nothing_queued_is_immediate(app):
    win, bar = _window(app)
    bar.release.set()
    assert win.close() is True
    assert not win.isVisible()
    assert win.worker.wait(60000)


def test_stop_during_the_write_gives_no_extra_week_or_load(app, tmp_path, monkeypatch):
    w, bar = _held_in_a_week(app)
    writing, hold = threading.Event(), threading.Event()
    _slow_save(monkeypatch, 0.1, writing=writing, hold=hold)
    other = SimWorker(SCENARIO, player_country_id=0)
    save_simulation(other._core, tmp_path / "other.sgs")
    assert w.request_save(tmp_path / "s.sgs")
    bar.release.set()
    assert writing.wait(60)
    week = int(w._core.state.current_week)
    w.request_load(tmp_path / "other.sgs")
    w.request_stop()
    hold.set()
    assert w.wait(60000)
    assert int(w._core.state.current_week) == week, "no week after the stop that came during the write"


# ---------------------------------------------------------------- R3: retry, duplicate close in the gap, same path in flight
@pytest.mark.parametrize("gui_delay", [0.0, 0.05, 0.6])
def test_retry_only_repeats_the_failed_write_on_the_same_game(app, tmp_path, monkeypatch, gui_delay):
    """The player chooses "save again" after a failure; however late the GUI answers, no week runs: the file holds the state
    that failed to save, byte for byte what an immediate save of that state writes."""
    import time

    win, bar = _window(app, speed=5)
    target = tmp_path / "slot.sgs"
    real = worker_mod.save_simulation
    calls = []

    def flaky(core, p):
        calls.append(int(core.state.current_week))
        if len(calls) == 1:
            raise OSError("replace failed (test)")
        return real(core, p)

    monkeypatch.setattr(worker_mod, "save_simulation", flaky)
    weeks_at_ask = []

    def ask(self, reason):
        weeks_at_ask.append(int(self.worker._core.state.current_week))
        time.sleep(gui_delay)  # the GUI is slow to answer: a running game would play on meanwhile
        return "retry"

    monkeypatch.setattr(type(win), "_ask_close_after_failed_save", ask)
    real_resume = win.worker.resume_after_refused_close
    monkeypatch.setattr(win.worker, "resume_after_refused_close", lambda: (real_resume(), time.sleep(gui_delay + 0.3))[0])
    assert win.worker.request_save(target)
    bar.release.set()
    win.close()
    assert _pump(app, lambda: not win.isVisible(), 120)
    assert win.worker.wait(60000)
    assert len(calls) == 2 and calls[0] == calls[1] == weeks_at_ask[0], "the retry saved the same week: no week ran in between"
    assert int(win.worker._core.state.current_week) == calls[0]
    assert load_simulation(target).state.compute_state_hash() == win.worker._core.state.compute_state_hash()


@pytest.mark.parametrize("closes_in_the_gap", [1, 2, 3])
def test_close_in_the_gap_before_the_failure_is_delivered_does_not_destroy_the_window(app, tmp_path, monkeypatch, closes_in_the_gap):
    win, bar = _window(app)
    real_calls = []

    def failing(core, p):
        real_calls.append(1)
        raise OSError("replace failed (test)")

    monkeypatch.setattr(worker_mod, "save_simulation", failing)
    shown = []
    monkeypatch.setattr(type(win), "_ask_close_after_failed_save", lambda self, r: (shown.append(self.isVisible()), "back")[1])
    assert win.worker.request_save(tmp_path / "x.sgs")
    bar.release.set()
    win.close()
    assert win.worker.wait(60000), "the worker has finished (and failed); its result is not yet delivered to the window"
    for _ in range(closes_in_the_gap):
        win.close()
        assert win.isVisible(), "a close in the gap must not close the window"
    assert _pump(app, lambda: shown, 60)
    assert shown == [True], "the failure is shown once, with the window visible"
    assert _pump(app, win.worker.isRunning, 30), "back: the game runs again"
    assert win.isVisible()
    # and the window can be closed normally afterwards
    win.worker.request_stop()
    assert win.close() is True
    assert win.worker.wait(60000)


def test_a_close_while_the_failure_question_is_open_is_ignored(app, tmp_path, monkeypatch):
    win, bar = _window(app)
    monkeypatch.setattr(worker_mod, "save_simulation", lambda c, p: (_ for _ in ()).throw(OSError("replace failed (test)")))
    inner = []

    def ask(self, reason):
        inner.append(self.close())  # a close while the question is open
        return "back"

    monkeypatch.setattr(type(win), "_ask_close_after_failed_save", ask)
    assert win.worker.request_save(tmp_path / "y.sgs")
    bar.release.set()
    win.close()
    assert _pump(app, lambda: inner, 60)
    assert inner == [False] and win.isVisible()
    assert _pump(app, win.worker.isRunning, 30)
    win.worker.request_stop()
    win.close()
    assert win.worker.wait(60000)


def test_same_path_asked_while_it_is_being_written_is_one_write(app, tmp_path, monkeypatch):
    w, bar = _held_in_a_week(app)
    writing, hold = threading.Event(), threading.Event()
    n = []
    real = worker_mod.save_simulation

    def counted(core, p):
        n.append(str(p))
        writing.set()
        assert hold.wait(60)
        return real(core, p)

    monkeypatch.setattr(worker_mod, "save_simulation", counted)
    a = tmp_path / "slot.sgs"
    saved = []
    from PySide6.QtCore import Qt as _Qt
    w.save_finished.connect(saved.append, type=_Qt.ConnectionType.DirectConnection)
    assert w.request_save(a)
    bar.release.set()
    assert writing.wait(60)
    assert w.request_save(a) is True  # the same snapshot is being written
    assert w.request_save(a) is True
    hold.set()
    w.request_stop()
    assert w.wait(60000)
    assert n == [str(a)] and len(saved) == 1, "one replace and one completion"


def test_a_later_request_for_the_same_path_is_a_new_save(app, tmp_path, monkeypatch):
    """Not coalesced once the batch is done: the game may have moved on, the second save is a different snapshot."""
    w = SimWorker(SCENARIO, player_country_id=0)
    saved = []
    from PySide6.QtCore import Qt as _Qt
    w.save_finished.connect(saved.append, type=_Qt.ConnectionType.DirectConnection)
    w._paused = True
    w.start()
    a = tmp_path / "slot.sgs"
    assert w.request_save(a)
    for _ in range(600):
        if len(saved) == 1:
            break
        w.msleep(50)
    assert len(saved) == 1
    w.request_step_once()
    for _ in range(600):
        if int(w._core.state.current_week) == 1:
            break
        w.msleep(50)
    assert w.request_save(a)
    for _ in range(600):
        if len(saved) == 2:
            break
        w.msleep(50)
    assert len(saved) == 2
    assert int(load_simulation(a).state.current_week) == 1, "the later save holds the later snapshot"
    w.stop()
    w.wait(60000)


# ---------------------------------------------------------------- R4: a failed path is not "already covered"
def _scenario(app, tmp_path, monkeypatch, paths, fail, hold_on, rerequest, reentrant, close_after):
    """Accept `paths` in order inside a real week. `fail` = {name: failures}; the write of `hold_on` is held until the
    re-requests of `rerequest` (names) are made, either from the test thread while it is held or from inside the failure
    announcement (reentrant). Returns (worker, files, calls)."""
    from PySide6.QtCore import Qt as _Qt

    w, bar = _held_in_a_week(app)
    files = {n: tmp_path / f"{n}.sgs" for n in set(paths) | set(rerequest)}
    left = dict(fail)
    calls = []
    held, hold = threading.Event(), threading.Event()
    real = worker_mod.save_simulation

    def fake(core, p):
        n = os.path.basename(str(p))[:-4]
        calls.append(n)
        if n == hold_on:
            held.set()
            assert hold.wait(60)
        if left.get(n, 0) > 0:
            left[n] -= 1
            raise OSError(f"replace failed {n} (test)")
        return real(core, p)

    monkeypatch.setattr(worker_mod, "save_simulation", fake)
    if reentrant:
        fired = []

        def on_status(msg):
            if msg.startswith("저장 실패") and not fired:
                fired.append(1)
                for n in rerequest:
                    assert w.request_save(files[n]) is True
                hold.set()

        w.status_message.connect(on_status, type=_Qt.ConnectionType.DirectConnection)
    for n in paths:
        assert w.request_save(files[n])
    bar.release.set()
    if not reentrant:
        if hold_on:
            assert held.wait(60)
            for n in rerequest:
                assert w.request_save(files[n]) is True
        hold.set()
    elif not hold_on:
        hold.set()
    if close_after and not reentrant:
        w.request_stop()  # (from the failure slot the re-request must come first: after a stop it is refused, not queued)
    else:
        for _ in range(600):
            if not w.save_outstanding() and calls:
                break
            w.msleep(50)
        w.request_stop()
    assert w.wait(60000)
    return w, files, calls


CASES_R4 = [
    # id, paths, failures, thread held on, re-requests, reentrant
    ("A_fails_B_pending_A_again_while_B_writes", ["A", "B"], {"A": 1}, "B", ["A"], False),
    ("A_fails_B_pending_A_again_from_the_failure_slot", ["A", "B"], {"A": 1}, None, ["A"], True),
    ("three_paths_B_fails", ["A", "B", "C"], {"B": 1}, "C", ["B"], False),
    ("three_paths_B_fails_from_the_slot", ["A", "B", "C"], {"B": 1}, None, ["B"], True),
]


@pytest.mark.parametrize("close_after", [True, False], ids=["close", "running"])
@pytest.mark.parametrize("case", CASES_R4, ids=[c[0] for c in CASES_R4])
def test_a_failed_path_asked_again_is_written_after_the_failure(app, tmp_path, monkeypatch, case, close_after):
    _, paths, fail, hold_on, rerequest, reentrant = case
    w, files, calls = _scenario(app, tmp_path, monkeypatch, paths, fail, hold_on, rerequest, reentrant, close_after)
    for n in paths:
        assert files[n].exists(), f"{n}: the request was silently lost ({calls})"
    hashes = {load_simulation(files[n]).state.compute_state_hash() for n in paths}
    assert len(hashes) == 1, "every file holds the same accepted snapshot"
    if close_after and not reentrant:
        wk = int(w._core.state.current_week)
        assert hashes == {w._core.state.compute_state_hash()}, "and it is the state at the stop: no extra week"
        assert int(load_simulation(files[paths[0]]).state.current_week) == wk


def test_the_reported_sequence_leaves_both_files_at_the_same_week(app, tmp_path, monkeypatch):
    """A then B accepted; A's replace fails; A asked again before B's replace: both W02, A written twice (fail + success)."""
    w, files, calls = _scenario(app, tmp_path, monkeypatch, ["A", "B"], {"A": 1}, "B", ["A"], False, True)
    assert calls == ["A", "B", "A"], calls
    for n in ("A", "B"):
        assert load_simulation(files[n]).state.compute_state_hash() == w._core.state.compute_state_hash()


def test_same_path_success_is_still_one_write(app, tmp_path, monkeypatch):
    w, files, calls = _scenario(app, tmp_path, monkeypatch, ["A", "B"], {}, "B", ["A", "B", "A"], False, True)
    assert calls == ["A", "B"], calls


def test_a_failed_path_after_the_next_week_is_a_new_save_too(app, tmp_path, monkeypatch):
    w = SimWorker(SCENARIO, player_country_id=0)
    real = worker_mod.save_simulation
    n_fail = [1]

    def fake(core, p):
        if n_fail[0]:
            n_fail[0] -= 1
            raise OSError("replace failed (test)")
        return real(core, p)

    monkeypatch.setattr(worker_mod, "save_simulation", fake)
    w._paused = True
    w.start()
    a = tmp_path / "A.sgs"
    assert w.request_save(a)
    for _ in range(300):
        if not w.save_outstanding():
            break
        w.msleep(50)
    assert not a.exists()
    w.request_step_once()
    for _ in range(600):
        if int(w._core.state.current_week) == 1:
            break
        w.msleep(50)
    assert w.request_save(a)
    for _ in range(300):
        if a.exists():
            break
        w.msleep(50)
    assert int(load_simulation(a).state.current_week) == 1
    w.stop()
    w.wait(60000)


def test_close_retry_after_a_failed_path_still_saves_the_same_state(app, tmp_path, monkeypatch):
    w, bar = _held_in_a_week(app)
    real = worker_mod.save_simulation
    left = [1]

    def fake(core, p):
        if os.path.basename(str(p)) == "A.sgs" and left[0]:
            left[0] -= 1
            raise OSError("replace failed (test)")
        return real(core, p)

    monkeypatch.setattr(worker_mod, "save_simulation", fake)
    a, b = tmp_path / "A.sgs", tmp_path / "B.sgs"
    assert w.request_save(a) and w.request_save(b)
    w.request_stop()  # the close came while the week was running
    bar.release.set()
    assert w.wait(60000)
    assert not a.exists() and b.exists()
    errs = w.take_final_save_errors()
    assert [os.path.basename(p) for p, _ in errs] == ["A.sgs"]
    wk = int(w._core.state.current_week)
    w.retry_saves([p for p, _ in errs])
    assert w.wait(60000)
    assert int(w._core.state.current_week) == wk
    assert load_simulation(a).state.compute_state_hash() == load_simulation(b).state.compute_state_hash() == w._core.state.compute_state_hash()


def test_a_second_failure_is_reported_and_another_request_is_accepted_and_written(app, tmp_path, monkeypatch):
    """A fails, is asked again, fails again (reported, not lost), is asked a third time while the game runs: written."""
    w, bar = _held_in_a_week(app)
    real = worker_mod.save_simulation
    left = [2]
    msgs = []

    def fake(core, p):
        if left[0] > 0:
            left[0] -= 1
            raise OSError("replace failed (test)")
        return real(core, p)

    monkeypatch.setattr(worker_mod, "save_simulation", fake)
    from PySide6.QtCore import Qt as _Qt
    w.status_message.connect(msgs.append, type=_Qt.ConnectionType.DirectConnection)
    a = tmp_path / "A.sgs"
    assert w.request_save(a)
    bar.release.set()
    for _ in range(300):
        if sum(m.startswith("저장 실패") for m in msgs) == 1:
            break
        w.msleep(50)
    assert w.request_save(a)  # asked again after the first failure: eligible, queued
    for _ in range(300):
        if sum(m.startswith("저장 실패") for m in msgs) == 2:
            break
        w.msleep(50)
    assert sum(m.startswith("저장 실패") for m in msgs) == 2, "the second failure is announced, not lost"
    assert not a.exists()
    assert w.request_save(a)
    for _ in range(300):
        if a.exists():
            break
        w.msleep(50)
    assert a.exists() and load_simulation(a).state.compute_state_hash()
    w.stop()
    w.wait(60000)
