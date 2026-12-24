"""ETS-M5C-INDEPENDENCE-COMMAND-SAFETY-R3: real Windows mouse input that waited in the operating system during a load.

The other tests queue Qt events. Here SendInput-style clicks go through Windows itself: made on game A's rows while the window is
busy, and handled only after game B's rows arrived (and, in one case, were already drawn). The same clicks made afterwards must
work, which also proves that Windows delivered the input."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
CASES = [f"{when}, {loop}" for loop in ("single turns", "running loop") for when in ("before the rows", "after the drawing", "after a long wait")]


def _child() -> None:
    import ctypes
    import dataclasses

    from PySide6.QtCore import QEvent, QEventLoop, QObject, Qt, QTimer
    from PySide6.QtWidgets import QApplication

    sys.path[:0] = [str(ROOT), str(ROOT / "tests")]
    from game.core.state_diff import build_state_diff
    from game.ui.panels.politics_panel import PoliticsPanel
    from test_m5c_independence_command_safety import LUNA, _core

    app = QApplication([])
    user = ctypes.windll.user32
    presses = []

    class Seen(QObject):
        def eventFilter(self, obj, event):  # noqa: N802
            if event.type() in (QEvent.Type.MouseButtonPress, QEvent.Type.MouseButtonDblClick) and event.spontaneous() \
                    and obj.isWidgetType():
                presses.append(type(obj).__name__)
            return False

    seen = Seen()
    app.installEventFilter(seen)

    def pump(seconds: float, running: bool = False) -> None:
        if running:
            loop = QEventLoop()
            QTimer.singleShot(int(seconds * 1000), loop.quit)
            loop.exec()
            return
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            app.processEvents()
            time.sleep(0.002)

    a = _core(crisis=LUNA)
    view_a = build_state_diff(a, player_country_id=0)
    a.step_week()
    view_b = build_state_diff(a, player_country_id=0)
    out = {}
    for n, case in enumerate(CASES):
        p, sent = PoliticsPanel(), []
        p.command_emitted.connect(sent.append)
        p.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, True)
        p.setGeometry(60, 60, 900, 900)
        p._tabs.setCurrentIndex(1)
        old, new = 10 * n + 1, 10 * n + 2
        p.expect_load_generation(old)
        p.update_state(dataclasses.replace(view_a, timeline=old))
        p.show()
        p.raise_()
        p.activateWindow()
        pump(1.0)
        t, b = p._colony_table, p._crisis_buttons[2]  # peaceful independence
        row = next(i for i in range(t.rowCount()) if t.item(i, 0).data(256) == LUNA)
        ratio = p.devicePixelRatioF()
        spots = [t.viewport().mapToGlobal(t.visualItemRect(t.item(row, 0)).center()), b.mapToGlobal(b.rect().center())]

        def clicks() -> None:
            for q in spots:
                user.SetCursorPos(int(q.x() * ratio), int(q.y() * ratio))
                user.mouse_event(0x0002, 0, 0, 0, 0)
                user.mouse_event(0x0004, 0, 0, 0, 0)
                time.sleep(0.03)  # (Windows puts it in this thread's queue; nothing handles it yet)

        presses.clear()
        clicks()
        p.expect_load_generation(new)
        p.update_state(dataclasses.replace(view_b, timeline=new))
        running = case.endswith("running loop")
        if not case.startswith("before"):
            t.viewport().repaint()
        if case.startswith("after a long wait"):
            time.sleep(1.0)
        pump(1.0, running)
        got = {"old presses": list(presses), "old orders": [c.choice for c in sent], "old selection": p._crisis_key is not None}
        presses.clear()
        clicks()
        pump(1.0, running)
        got |= {"new presses": list(presses), "new orders": [(c.choice, c.region_id == LUNA, c.timeline == new) for c in sent]}
        out[case] = got
        p.close()
    print("RESULT " + json.dumps(out), flush=True)
    os._exit(0)


@pytest.mark.skipif(sys.platform != "win32", reason="real Windows input")
def test_clicks_that_waited_in_windows_during_a_load_order_nothing():
    env = dict(os.environ, QT_QPA_PLATFORM="windows", PYTHONPATH=str(ROOT), PYTHONIOENCODING="utf-8")
    r = subprocess.run([sys.executable, __file__], cwd=ROOT, env=env, capture_output=True, text=True, encoding="utf-8", timeout=300)
    line = next((x for x in r.stdout.splitlines() if x.startswith("RESULT ")), None)
    assert line, r.stdout[-2000:] + r.stderr[-4000:]
    print(line)
    out = json.loads(line[7:])
    assert list(out) == list(CASES)
    if not any(v["old presses"] or v["new presses"] for v in out.values()):
        pytest.skip("this desktop delivers no mouse input to windows")
    for case, v in out.items():
        assert len(v["old presses"]) >= 2, (case, v)  # Windows did deliver the clicks made on the old screen
        assert v["old orders"] == [] and not v["old selection"], (case, v)
        assert v["new orders"] == [["PEACEFUL_INDEPENDENCE", True, True]], (case, v)


if __name__ == "__main__":
    _child()
