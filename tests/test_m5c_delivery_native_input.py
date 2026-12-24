"""ETS-M5C-D04-SETTLEMENT-A R2: real Windows mouse and keyboard input on the contract window, at 100, 125 and 150 %.

Pressed through Windows on "계약 끝내기" of contract 1; a week passes (or a save is loaded) and contract 1 is gone; released
through Windows. The same for clicks that waited in Windows while the window was busy. Then a normal choice and click."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
CASES = ("held mouse", "waiting click", "held space key", "held over a load")


def _child() -> None:
    import ctypes

    from PySide6.QtCore import QEvent, QObject, Qt
    from PySide6.QtWidgets import QApplication

    sys.path[:0] = [str(ROOT)]
    from tests.test_m5c_delivery_press import Game

    app = QApplication([])
    user = ctypes.windll.user32
    seen = []

    class Seen(QObject):
        def eventFilter(self, obj, event):  # noqa: N802
            if obj.isWidgetType() and event.spontaneous() and event.type() in (
                    QEvent.Type.MouseButtonPress, QEvent.Type.MouseButtonRelease, QEvent.Type.KeyPress, QEvent.Type.KeyRelease):
                seen.append(event.type().name)
            return False

    watch = Seen()
    app.installEventFilter(watch)

    def pump(seconds: float = 0.5) -> None:
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            app.processEvents()
            time.sleep(0.002)

    out = {}
    for case in CASES:
        g = Game()
        g.week()  # W2: contract 1 is in its last week
        g.fill()  # (once it is gone, oxygen could be signed for again: a stray click would show as an order too)
        d = g.dlg
        d.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, True)
        d.move(80, 80)
        d.show()
        d.raise_()
        d.activateWindow()
        pump(1.0)

        def at(b) -> None:
            q, k = b.mapToGlobal(b.rect().center()), b.devicePixelRatioF()
            user.SetCursorPos(int(q.x() * k), int(q.y() * k))

        def mouse(*flags) -> None:
            for f in flags:
                user.mouse_event(f, 0, 0, 0, 0)
                time.sleep(0.03)

        assert d.contract.currentData() == 1
        seen.clear()
        if case == "held space key":
            d.end_button.setFocus()
            pump(0.2)
            user.keybd_event(0x20, 0x39, 0, 0)
        else:
            at(d.end_button)
            mouse(0x0002, *((0x0004,) if case == "waiting click" else ()))
        if case != "waiting click":
            pump()
        down = d.end_button.isDown()
        if case == "held over a load":
            g.timeline = 2
            g.panel.set_load_generation(2)
            g.show_now()
        else:
            g.week()
        pump(0.2)
        if case == "held space key":
            user.keybd_event(0x20, 0x39, 0x0002, 0)
        elif case != "waiting click":
            mouse(0x0004)
        pump()
        got = {"input": list(seen), "down": down, "old orders": [c.contract_id for c in g.sent],
               "ratio": d.devicePixelRatioF()}
        if case == "held over a load":
            d = g.panel.open_delivery_dialog()
            d.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, True)
            d.move(80, 80)
            d.show()
            d.raise_()
            d.activateWindow()
        d.contract.setCurrentIndex(d.contract.findData(2))
        pump(0.6)
        if case == "held space key":
            d.end_button.setFocus()
            pump(0.2)
            user.keybd_event(0x20, 0x39, 0, 0)
            user.keybd_event(0x20, 0x39, 0x0002, 0)
        else:
            at(d.end_button)
            mouse(0x0002, 0x0004)
        pump()
        out[case] = got | {"new orders": [[c.contract_id, c.timeline] for c in g.sent]}
        d.close()
        g.panel.close()
        pump(0.1)
    print("RESULT " + json.dumps(out), flush=True)
    os._exit(0)


@pytest.mark.skipif(sys.platform != "win32", reason="real Windows input")
@pytest.mark.parametrize("scale", ["1", "1.25", "1.5"])
def test_real_input_held_or_waiting_while_the_contract_expires_orders_nothing(scale):
    env = dict(os.environ, QT_QPA_PLATFORM="windows", QT_SCALE_FACTOR=scale, PYTHONPATH=str(ROOT), PYTHONIOENCODING="utf-8")
    r = subprocess.run([sys.executable, __file__], cwd=ROOT, env=env, capture_output=True, text=True, encoding="utf-8",
                       timeout=300)
    line = next((x for x in r.stdout.splitlines() if x.startswith("RESULT ")), None)
    assert line, r.stdout[-2000:] + r.stderr[-4000:]
    print(scale, line)
    out = json.loads(line[7:])
    assert list(out) == list(CASES)
    if not any(v["input"] for v in out.values()):
        pytest.skip("this desktop delivers no input to windows")
    for case, v in out.items():
        # Windows did deliver the press (and the release, unless the load had closed the window under the mouse by then)
        kind = "Key" if case == "held space key" else "MouseButton"
        want = [kind + "Press", kind + "Release"]
        assert v["input"] == want or (case == "held over a load" and v["input"] == want[:1]), (case, v)
        assert v["down"] == (case != "waiting click") and v["ratio"] == float(scale), (case, v)
        assert v["old orders"] == [], (case, v)
        assert v["new orders"] == [[2, 2 if case == "held over a load" else 1]], (case, v)


if __name__ == "__main__":
    _child()
