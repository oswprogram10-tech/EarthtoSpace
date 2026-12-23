"""ETS-S32-CLOSE-LIFECYCLE: how the real game window leaves when the real event loop ends, one process per case.

    python tests/app_shutdown_probe.py <end> [--busy S] [--save FILE] [--run] [--twice]

Builds the game's MainWindow with its running simulation thread, runs the real ``app.exec()``, ends it the way ``end``
says, and then lets the window be deleted as build/m2_app.py does. Prints one JSON line just before that deletion; the
exit code (0, or a Qt abort) is the answer the caller needs. EARTHTOSPACE_ENGINE1=1 installs the explore entry too.

  close       the window's close (X button)
  quit        QApplication.quit() with the window shown: Qt closes the window first
  quit_hidden QApplication.quit() with the window hidden: no window is closed, so there is no close event
  refused     QApplication.quit() while the window refuses its close: the quit is called off and the game goes on; the
              window accepts 0.3 s later and the application is told to quit again
  exit3       QApplication.exit(3): what an error handler does; no close event either
--busy S: the simulation thread is inside one step that takes S more seconds (test-only stand-in for a slow step).
--save FILE: a save was asked for and is being written when the end comes. --run: weeks are running at full speed.
--twice: the window is closed and the application told to quit as well.
--check pending|late|cancelled (EARTHTOSPACE_ENGINE1=1 and a named EARTHTOSPACE_SKY_KERNEL_DIR): the explore entry was
opened and its background file check runs when the end comes: it obeys the end at once, its last read takes 0.8 s more,
or the player had already called it off. The loader is a SYNTHETIC stand-in: no sky file is read.
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "tests")]
ENDS = ("close", "quit", "quit_hidden", "refused", "exit3")


def synthetic_check(late_s: float):
    """Put a loader that never finishes by itself in the place of the real file check. Returns what happened to it."""
    from game.engine1.adapters import dated_sky as D

    seen = {"started": threading.Event(), "opened": 0, "closed": 0}

    def load_source(*_a, control=None, **_k):
        seen["opened"] += 1
        seen["started"].set()
        for _ in range(4000):
            if control is not None and control.cancelled:
                time.sleep(late_s)  # the read it is in
                seen["closed"] += 1
                raise D.LoadCancelled()
            time.sleep(0.005)
        raise RuntimeError("nobody called the check off")
    D.load_source = load_source
    return seen


def play(a) -> int:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QApplication

    from game.ui.main_window import MainWindow

    notes: list[str] = []

    class Keep(logging.Handler):
        def emit(self, record):
            notes.append(record.getMessage())
    logging.getLogger().addHandler(Keep())
    app = QApplication([])
    win = MainWindow(str(ROOT / "data" / "scenario_2035.json"), player_country_id=0, start_worker=True)
    if os.environ.get("EARTHTOSPACE_ENGINE1"):
        from game.engine1 import install
        install(win)
    win.show()
    seen = synthetic_check(0.8 if a.check == "late" else 0.0) if a.check else None
    if seen is not None:
        win.engine1.action.trigger()
        seen["started"].wait(30)
        if a.check == "cancelled":
            win.engine1.cancel_load()
    worker = win.worker
    inside, rep = threading.Event(), {"end": a.end, "close_events": 0}
    real_close = type(win).closeEvent

    def close_event(self, event):
        rep["close_events"] += 1
        if a.end == "refused" and rep["close_events"] == 1:
            event.ignore()
            return
        real_close(self, event)
    type(win).closeEvent = close_event
    if a.busy:
        def slow(*_a, **_k):
            inside.set()
            time.sleep(a.busy)
            rep["slow_step_ended"] = True
            return worker.request_initial_snapshot()
        worker._execute_one_week = slow
        worker.request_step_once()
    if a.save:
        import game.ui.worker as W
        real_save = W.save_simulation

        def save(core, path):
            inside.set()
            time.sleep(0.3)
            return real_save(core, path)
        W.save_simulation = save
        worker.request_save(a.save)
    if a.run:
        worker.set_speed(5)

    def end():
        if (a.busy or a.save) and not inside.is_set():
            QTimer.singleShot(5, end)
            return
        if a.run and worker._core.state.current_week < 3:
            QTimer.singleShot(5, end)
            return
        rep["t0"] = time.monotonic()
        if a.end == "close" or a.twice:
            win.close()
            rep["close_returned_s"] = round(time.monotonic() - rep["t0"], 3)
        if a.end == "quit_hidden":
            win.hide()
        if a.end == "refused":
            app.quit()

            def again():
                rep["after_refusal"] = {"thread": worker.isRunning(), "stop_asked": worker._stop_requested,
                                        "window": win.isVisible()}
                app.quit()
            QTimer.singleShot(300, again)
        elif a.end in ("quit", "quit_hidden") or a.twice:
            app.quit()
        elif a.end == "exit3":
            app.exit(3)
    QTimer.singleShot(0, end)
    code = app.exec()
    rep["exec_returned_s"] = round(time.monotonic() - rep.pop("t0"), 3)
    rep["thread_running_after_exec"] = worker.isRunning()
    rep["engine1_disposed"] = getattr(getattr(win, "engine1", None), "disposed", None)
    if seen is not None:
        rep["check"] = {"opened": seen["opened"], "closed": seen["closed"], "errors": win.engine1.dispose_errors,
                        "threads": [t.name for t in threading.enumerate() if t.name.startswith("engine1-sky-load")]}
    rep["week"] = int(worker._core.state.current_week)
    if a.save:  # what is on disk is the whole game that was running, not a part of it
        from game.core.persistence import load_simulation
        rep["save_is_the_game"] = (load_simulation(a.save).state.compute_state_hash()
                                   == worker._core.state.compute_state_hash())
    rep["notes"] = notes
    print("REPORT" + json.dumps(rep), flush=True)  # plain ASCII: a Windows pipe may not know Korean
    return int(code)  # like launch_m2_app(): the window, and its thread object with it, is deleted here


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("end", choices=ENDS)
    ap.add_argument("--busy", type=float, default=0.0)
    ap.add_argument("--save")
    ap.add_argument("--run", action="store_true")
    ap.add_argument("--twice", action="store_true")
    ap.add_argument("--check", choices=("pending", "late", "cancelled"))
    raise SystemExit(play(ap.parse_args()))
