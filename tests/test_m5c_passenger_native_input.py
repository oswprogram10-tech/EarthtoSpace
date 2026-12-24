"""ETS-M5C-PASSENGER-STALE-VIEW-R1: the real window, its worker thread and real mouse input at 100, 125 and 150 %.

On Windows the clicks go through Windows itself (SetCursorPos and mouse_event), so what is made while the window is busy waits
in Windows' own queue. Elsewhere the same script runs with Qt events: it proves the script and the sizes, not Windows.
Each scale is a process of its own (QT_SCALE_FACTOR must be set before Qt starts)."""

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
         "held, moved, released on the loaded game", "pressed while busy, released on the loaded game")


def _child() -> None:
    sys.path[:0] = [str(ROOT), str(ROOT / "tests")]
    from PySide6.QtCore import QEvent, QObject, QPoint, QPointF, Qt
    from PySide6.QtGui import QMouseEvent
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication, QMessageBox

    import test_m5c_passenger_stale_view as P

    app = QApplication([])
    real = sys.platform == "win32" and app.platformName() == "windows"
    seen: list = []

    class Seen(QObject):
        def eventFilter(self, obj, event):  # noqa: N802
            if obj.isWidgetType() and obj.objectName().startswith("Settlement") and event.type() in (QEvent.Type.MouseButtonPress, QEvent.Type.MouseButtonDblClick,
                                                       QEvent.Type.MouseButtonRelease) and (event.spontaneous() or not real):
                seen.append(("release " if event.type() == QEvent.Type.MouseButtonRelease else "press ") + obj.objectName())
            return False

    watch = Seen()
    app.installEventFilter(watch)

    class Mouse:
        """The left button at one place of the screen (found while the button is shown there)."""

        def __init__(self, b) -> None:
            self.b, self.at = b, b.mapToGlobal(b.rect().center())
            self.ratio = b.devicePixelRatioF()

        def _windows(self, flag: int, dx: int = 0) -> None:
            import ctypes

            ctypes.windll.user32.SetCursorPos(int(self.at.x() * self.ratio) + dx, int(self.at.y() * self.ratio))
            if flag:
                ctypes.windll.user32.mouse_event(flag, 0, 0, 0, 0)
            time.sleep(0.03)

        def press(self) -> None:
            self._windows(0x0002) if real else QTest.mousePress(self.b, Qt.MouseButton.LeftButton)

        def release(self) -> None:
            self._windows(0x0004) if real else QTest.mouseRelease(self.b, Qt.MouseButton.LeftButton)

        def wiggle(self) -> None:
            for dx in (4, 0):
                self._windows(0, dx) if real else QTest.mouseMove(self.b, self.b.rect().center() + QPoint(dx, 0))
                P.settle(0.05)

        def click_unhandled(self) -> None:
            """Made now, handled only when the window's event loop turns again."""
            if real:
                self.press()
                self.release()
            else:
                P.post(self.b, "clicks")

    QMessageBox.warning = lambda *_a, **_k: None
    folder = Path(tempfile.mkdtemp())
    w = P.new_window()
    P.play_saves(w, folder)
    done: list = []
    w.worker.load_finished.connect(done.append)
    w.worker.start()
    P.wait(w.worker.isRunning)

    def load_shown(name: str) -> None:
        n = len(done)
        w.worker.request_load(str(folder / name))
        P.wait(lambda: len(done) > n)
        P.settle(0.3)

    def load_while_busy(name: str) -> None:
        """The worker loads, the window handles nothing: neither the announcement nor the new screen nor any input."""
        t = w.worker.timeline
        w.worker.request_load(str(folder / name))
        end = time.monotonic() + 120
        while w.worker.timeline == t and time.monotonic() < end:
            time.sleep(0.005)
        time.sleep(0.2)
        assert w.worker.timeline == t + 1

    def play_week() -> None:
        now = int(w.current_diff.tick.week)
        w.worker.request_step_once()
        P.wait(lambda: int(w.current_diff.tick.week) == now + 1)
        P.settle(0.1)

    out: dict = {"real windows input": real, "ratio": 0.0}
    w.show()
    w.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, True)
    w.show()
    w.raise_()
    w.activateWindow()
    P.settle(1.0)
    for act in P.ACTS:
        for case in CASES:
            load_shown(f"{act}_a.sgs")
            b = P.show_button(w, act)
            P.settle(0.3)
            m = Mouse(b)
            out["ratio"] = m.ratio
            assert not b.visibleRegion().isEmpty() and (not real or b.screen().geometry().contains(m.at)), (m.at, b.screen().geometry())
            before, n = P.voyages(w), len(done)
            seen.clear()
            if case.startswith("clicked"):
                m.click_unhandled()  # before the load, and again with everything of B waiting
                load_while_busy(f"{act}_b.sgs")
                m.click_unhandled()
                if case.endswith("late"):
                    time.sleep(1.0)
            elif case.startswith("held"):
                m.press()
                P.settle(0.1)
                assert b.isDown(), seen
                load_shown(f"{act}_b.sgs")
                if "moved" in case:
                    m.wiggle()
                m.release()
            else:
                load_while_busy(f"{act}_b.sgs")
                if real:
                    m.press()
                else:  # (QTest would handle it at once)
                    c = b.rect().center()
                    QApplication.postEvent(b, QMouseEvent(QEvent.Type.MouseButtonPress, QPointF(c), QPointF(b.mapToGlobal(c)),
                                                          Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton,
                                                          Qt.KeyboardModifier.NoModifier))
                P.wait(lambda: len(done) > n)
                P.settle(0.3)
                m.release()
            P.wait(lambda: len(done) > n)
            P.settle(0.5)
            # (a click handled while A was still shown ordered in A, under A's number; the worker drops that one, as before)
            got = {"old input": list(seen), "old orders": sum(c.timeline == w.worker.timeline for c in P.orders(w)), "week": int(w.current_diff.tick.week)}
            play_week()
            got["sent by old input"] = P.voyages(w)[len(before):] if P.voyages(w)[:len(before)] == before else "changed"
            now = P.voyages(w)
            b = P.show_button(w, act)
            P.settle(0.6)  # (no double click with the old input)
            m = Mouse(b)
            seen.clear()
            m.press()
            m.release()
            P.settle(0.3)
            got["new input"], got["new orders"] = list(seen), [(c.action, c.count) for c in P.orders(w)]
            play_week()
            got["sent by new input"] = P.voyages(w)[len(now):]
            out[f"{act}: {case}"] = got
    print("RESULT " + json.dumps(out), flush=True)
    w.worker.stop()
    os._exit(0)


@pytest.mark.parametrize("scale", ["1", "1.25", "1.5"])
def test_the_real_window_sends_only_the_people_ordered_in_the_loaded_game(scale):
    platform = "windows" if sys.platform == "win32" else "offscreen"
    env = dict(os.environ, QT_QPA_PLATFORM=platform, QT_SCALE_FACTOR=scale, PYTHONPATH=str(ROOT), PYTHONIOENCODING="utf-8")
    r = subprocess.run([sys.executable, __file__], cwd=ROOT, env=env, capture_output=True, text=True, encoding="utf-8", timeout=600)
    line = next((x for x in r.stdout.splitlines() if x.startswith("RESULT ")), None)
    assert line, r.stdout[-2000:] + r.stderr[-4000:]
    print(f"scale {scale} {line}")
    out = json.loads(line[7:])
    assert out.pop("real windows input") is (sys.platform == "win32") and out.pop("ratio") >= float(scale)
    assert len(out) == 2 * len(CASES)
    for case, v in out.items():
        name, one = ("SettlementDispatch", ["SETTLE", 200]) if case.startswith("send") else ("SettlementWithdraw", ["RETURN", 1])
        assert f"press {name}" in v["old input"] and f"release {name}" in v["old input"], (case, v)  # it did reach the button
        assert v["old orders"] == 0 and v["sent by old input"] == [], (case, v)
        assert v["new orders"] == [["dispatch", 200] if one[0] == "SETTLE" else ["withdraw", 1]], (case, v)
        assert v["sent by new input"] == [one], (case, v)


if __name__ == "__main__":
    _child()
