"""ETS-M5C-VOYAGE-CANCEL-STALE-VIEW-R1: the real window, its worker thread and real mouse input at 100, 125 and 150 %.

As test_m5c_passenger_native_input.py: on Windows the clicks go through Windows itself (SetCursorPos and mouse_event) and wait
in its queue while the window is busy; elsewhere the same order runs with Qt events and proves the script, not Windows."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
CASES = ("clicked while the window was busy", "clicked while busy, handled late", "held, released on the loaded game",
         "held, moved, released on the loaded game")


def _child() -> None:
    sys.path[:0] = [str(ROOT), str(ROOT / "tests")]
    from PySide6.QtCore import QEvent, QObject, QPoint, Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication, QMessageBox

    import test_m5c_voyage_cancel_stale_view as V

    app = QApplication([])
    real = sys.platform == "win32" and app.platformName() == "windows"
    QMessageBox.warning = lambda *_a, **_k: None
    folder = Path(tempfile.mkdtemp())
    w = V.new_window()
    V.play_waiting_saves(w, folder)
    tab = V.tab_of(w)
    names = {tab.voy_table.viewport(): "row", tab.cancel_btn: "cancel"}
    kinds = {QEvent.Type.MouseButtonPress: "press", QEvent.Type.MouseButtonDblClick: "press",
             QEvent.Type.MouseButtonRelease: "release"}
    seen: list = []

    class Seen(QObject):
        def eventFilter(self, obj, event):  # noqa: N802
            if event.type() in kinds and obj.isWidgetType() and obj in names and (event.spontaneous() or not real):
                seen.append(f"{kinds[event.type()]} {names[obj]}")
            return False

    watch = Seen()
    app.installEventFilter(watch)

    class Mouse:
        """The left button at one spot of a widget, its place on the screen found while it is shown there."""

        def __init__(self, b, spot: QPoint) -> None:
            self.b, self.spot, self.at, self.ratio = b, spot, b.mapToGlobal(spot), b.devicePixelRatioF()
            assert b.visibleRegion().contains(spot), (names[b], spot)
            assert not real or b.screen().geometry().contains(self.at), (names[b], self.at, b.screen().geometry())

        def _windows(self, flag: int, dx: int = 0) -> None:
            import ctypes

            ctypes.windll.user32.SetCursorPos(int(self.at.x() * self.ratio) + dx, int(self.at.y() * self.ratio))
            if flag:
                ctypes.windll.user32.mouse_event(flag, 0, 0, 0, 0)
            time.sleep(0.03)

        def press(self) -> None:
            self._windows(0x0002) if real else QTest.mousePress(self.b, V.LEFT, V.NONE, self.spot)

        def release(self) -> None:
            self._windows(0x0004) if real else QTest.mouseRelease(self.b, V.LEFT, V.NONE, self.spot)

        def wiggle(self) -> None:
            for dx in (4, 0):
                self._windows(0, dx) if real else QTest.mouseMove(self.b, self.spot + QPoint(dx, 0))
                V.settle(0.05)

        def click_unhandled(self) -> None:
            """Made now, handled only when the window's event loop turns again."""
            if real:
                self.press()
                self.release()
            else:
                V.post_click(self.b, self.spot)

    done: list = []
    w.worker.load_finished.connect(done.append)
    w.worker.start()
    V.wait(w.worker.isRunning)

    def load_shown(name: str) -> None:
        n = len(done)
        w.worker.request_load(str(folder / name))
        V.wait(lambda: len(done) > n)
        V.settle(0.3)

    def play_week() -> None:
        now = int(w.current_diff.tick.week)
        w.worker.request_step_once()
        V.wait(lambda: int(w.current_diff.tick.week) == now + 1)
        V.settle(0.1)

    def spots() -> tuple:
        viewport, cancel = V.show_cancel(w)
        V.settle(0.6)  # (no double click with what came before)
        return Mouse(viewport, V.row_spot(w)), Mouse(cancel, cancel.rect().center())

    w.show()
    w.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, True)
    w.show()
    w.raise_()
    w.activateWindow()
    V.settle(1.0)
    out: dict = {"real windows input": real}
    for case in CASES:
        load_shown("turn_a.sgs")
        row, cancel = spots()
        out["ratio"] = row.ratio
        row.press()
        row.release()
        V.settle(0.1)
        assert tab.cancel_btn.isEnabled(), seen
        time.sleep(0.6)
        n, t = len(done), w.worker.timeline
        seen.clear()
        if case.startswith("clicked"):
            w.worker.request_load(str(folder / "turn_b.sgs"))
            end = time.monotonic() + 120
            while w.worker.timeline == t and time.monotonic() < end:
                time.sleep(0.005)  # the window handles nothing: neither the loaded game nor any input
            time.sleep(0.2)
            row.click_unhandled()
            cancel.click_unhandled()
            if case.endswith("late"):
                time.sleep(1.0)
            V.wait(lambda: len(done) > n)
        else:
            cancel.press()
            V.settle(0.1)
            assert tab.cancel_btn.isDown(), seen
            load_shown("turn_b.sgs")
            tab.voy_table.selectRow(0)  # (as the arrow keys do while the mouse is still held)
            if "moved" in case:
                cancel.wiggle()
            cancel.release()
        V.settle(0.5)
        got = {"old input": list(seen), "old orders": len(V.orders(w)), "week": int(w.current_diff.tick.week)}
        before = [v["kind"] for v in V.records(w)]
        play_week()
        got["people"] = [before, [v["kind"] for v in V.records(w)]]

        load_shown("turn_b.sgs")
        row, cancel = spots()
        for m in (row, cancel):
            m.press()
            m.release()
            V.settle(0.2)
        got["new orders"] = [(c.action, c.voyage_id) for c in V.orders(w)]
        play_week()
        got["after the new order"] = [v["kind"] for v in V.records(w)]
        out[case] = got
    print("RESULT " + json.dumps(out), flush=True)
    w.worker.stop()
    os._exit(0)


@pytest.mark.parametrize("scale", ["1", "1.25", "1.5"])
def test_the_real_window_cancels_only_the_movement_chosen_in_the_loaded_game(scale):
    platform = "windows" if sys.platform == "win32" else "offscreen"
    env = dict(os.environ, QT_QPA_PLATFORM=platform, QT_SCALE_FACTOR=scale, PYTHONPATH=str(ROOT), PYTHONIOENCODING="utf-8")
    r = subprocess.run([sys.executable, __file__], cwd=ROOT, env=env, capture_output=True, text=True, encoding="utf-8", timeout=600)
    line = next((x for x in r.stdout.splitlines() if x.startswith("RESULT ")), None)
    assert line, r.stdout[-2000:] + r.stderr[-4000:]
    print(f"scale {scale} {line}")
    out = json.loads(line[7:])
    assert out.pop("real windows input") is (sys.platform == "win32") and out.pop("ratio") >= float(scale)
    assert list(out) == list(CASES)
    for case, v in out.items():
        for name in (("row", "cancel") if case.startswith("clicked") else ("cancel",)):
            assert f"press {name}" in v["old input"] and f"release {name}" in v["old input"], (case, v)  # it did get there
        assert v["old orders"] == 0 and v["people"] == [["SETTLE"], ["SETTLE"]], (case, v)
        assert v["new orders"] == [["cancel", 1]], (case, v)
        assert sorted(v["after the new order"]) == ["RETURN", "SETTLE"], (case, v)


if __name__ == "__main__":
    _child()
