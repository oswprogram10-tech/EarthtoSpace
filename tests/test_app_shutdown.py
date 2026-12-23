"""ETS-S32-CLOSE-LIFECYCLE: the game's simulation thread has ended before its window is deleted, however the game ends.

Found on Windows (native check of exact 6cf3335): a program told to quit with its window hidden ended with "QThread:
Destroyed while thread is still running" (0xC0000409), engine 1.0 off and on alike: only the window's close event
stopped the thread, and there is none then. The same abort followed exit(code), and a close during a step longer than
the 3 s a close waits. Each case below is one real process (tests/app_shutdown_probe.py): the exit code is the proof.
The slow step is a test-only stand-in (a sleep); nothing here needs sky or map files.
"""

from __future__ import annotations

import json
import logging
import os
import subprocess
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

pytest.importorskip("PySide6")
ROOT = Path(__file__).resolve().parents[1]
PROBE = ROOT / "tests" / "app_shutdown_probe.py"
TIMEOUT_S = 400  # the first played week of a new checkout compiles (Numba): 78 s here, usually 3 s
SLOW_S = 4.0  # longer than one stop() waits (3 s)
CASES = {
    "close": ("close",), "quit": ("quit",), "quit_hidden": ("quit_hidden",), "exit3": ("exit3",),
    "close_engine1": ("close",), "quit_engine1": ("quit",), "quit_hidden_engine1": ("quit_hidden",),
    "exit3_engine1": ("exit3",),
    "close_then_quit": ("close", "--twice"), "refused": ("refused",),
    "close_busy": ("close", "--busy", str(SLOW_S)), "quit_hidden_busy": ("quit_hidden", "--busy", str(SLOW_S)),
    "quit_hidden_playing": ("quit_hidden", "--run"),
    "close_saving": ("close", "--save"), "quit_hidden_saving": ("quit_hidden", "--save"),
}


def _run(name: str, folder: Path) -> dict:
    env = {k: v for k, v in os.environ.items() if not k.startswith("EARTHTOSPACE_")}
    env["QT_QPA_PLATFORM"] = "offscreen"
    if name.endswith("_engine1"):
        env["EARTHTOSPACE_ENGINE1"] = "1"
    args = [*CASES[name], *([str(folder / f"{name}.sav")] if CASES[name][-1] == "--save" else [])]
    try:
        r = subprocess.run([sys.executable, str(PROBE), *args], cwd=ROOT, env=env, capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=TIMEOUT_S)
    except subprocess.TimeoutExpired:
        return {"code": "the process did not end", "err": ""}
    line = next((x for x in r.stdout.splitlines() if x.startswith("REPORT")), "REPORT{}")
    return {"code": r.returncode, "err": r.stderr[-1500:], **json.loads(line[6:])}


@pytest.fixture(scope="module")
def ended(tmp_path_factory):
    folder = tmp_path_factory.mktemp("shutdown")
    with ThreadPoolExecutor(3) as pool:
        return dict(zip(CASES, pool.map(lambda n: _run(n, folder), CASES)))


@pytest.mark.parametrize("name", CASES)
def test_the_program_ends_cleanly_with_its_thread_ended(ended, name):
    got = ended[name]
    assert got["code"] == (3 if name.startswith("exit3") else 0), got
    assert got["thread_running_after_exec"] is False and "QThread" not in got["err"], got
    # ETS-QUEUED-SAVE-ON-CLOSE-R2: a close during an accepted save is first deferred (the window stays open until the save outcome),
    # then the window closes itself: two close events, like a refused close; the exit and the file are still checked below
    want = 0 if name.startswith(("quit_hidden", "exit3")) else 2 if name in ("refused", "close_saving") else 1
    assert got["close_events"] == want, got
    if name.endswith("_engine1"):
        assert got["engine1_disposed"] is True, got


def test_a_step_longer_than_the_wait_is_finished_not_killed(ended):
    close, quit_ = ended["close_busy"], ended["quit_hidden_busy"]
    for got in (close, quit_):
        assert got["slow_step_ended"] is True and got["exec_returned_s"] >= SLOW_S - 0.5, got
        assert len(got["notes"]) == 1 and "3.0초" in got["notes"][0], got  # the late end is said, once
    assert 2.9 <= close["close_returned_s"] < SLOW_S - 0.3, close  # the window itself does not wait for more than 3 s


def test_a_quit_the_window_refused_leaves_the_game_running(ended):
    assert ended["refused"]["after_refusal"] == {"thread": True, "stop_asked": False, "window": True}, ended["refused"]


def test_ends_without_a_long_step_say_nothing(ended):
    assert all(got["notes"] == [] for name, got in ended.items() if not name.endswith("_busy")), ended


def test_playing_and_saving_end_after_a_whole_step(ended):
    assert ended["quit_hidden_playing"]["week"] >= 3
    for name in ("close_saving", "quit_hidden_saving"):
        assert ended[name]["save_is_the_game"] is True, ended[name]


# ------------------------------------------------------------------ the pieces, in this process
@pytest.fixture()
def win(monkeypatch):
    monkeypatch.setenv("QT_QPA_PLATFORM", os.environ.get("QT_QPA_PLATFORM", "offscreen"))
    from PySide6.QtWidgets import QApplication

    from game.ui.main_window import MainWindow

    app = QApplication.instance() or QApplication([])
    w = MainWindow(str(ROOT / "data" / "scenario_2035.json"), player_country_id=0, start_worker=False)
    yield w
    w.worker.stop()
    w.worker.wait()
    w.close()
    w.deleteLater()
    app.processEvents()


def test_stop_says_whether_the_thread_ended_and_can_be_repeated(win, monkeypatch, caplog):
    import game.ui.worker as W

    worker, inside, go = win.worker, threading.Event(), threading.Event()
    assert worker.stop() is True  # never started
    worker._stop_requested = False

    def step(**_k):
        inside.set()
        go.wait(30)
        return worker.request_initial_snapshot()
    monkeypatch.setattr(worker, "_execute_one_week", step)
    monkeypatch.setattr(W, "STOP_WAIT_MS", 50)
    worker.request_step_once()
    worker.start()
    assert inside.wait(30)
    with caplog.at_level(logging.WARNING):
        assert worker.stop() is False and worker.stop() is False  # busy, not killed
    assert worker.isRunning() and len(caplog.records) == 2
    go.set()
    assert worker.wait(30000) and worker.stop() is True
    win._on_about_to_quit()  # after the end: nothing left to do, and again
    win._on_about_to_quit()


def test_quitting_waits_until_the_thread_really_ended(win, monkeypatch):
    import game.ui.worker as W

    worker, inside = win.worker, threading.Event()

    def step(**_k):
        inside.set()
        threading.Event().wait(0.4)
        return worker.request_initial_snapshot()
    monkeypatch.setattr(worker, "_execute_one_week", step)
    monkeypatch.setattr(W, "STOP_WAIT_MS", 20)
    worker.request_step_once()
    worker.start()
    assert inside.wait(30)
    assert win.close() and worker.isRunning()  # a close gives up waiting ...
    win._on_about_to_quit()  # ... the end of the program does not
    assert not worker.isRunning() and worker.isFinished()
