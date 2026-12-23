"""ETS-M5-SHARED-UI-R2: the window is measured after it is shown or restored and moved into the monitor's free area.

Windows review of R1 (bb4f698), system at 125 % and the game at 150 %: the client area of the normal and the restored window
lay at [-2, 1918) of a free area [0, 1920), because the frame there is 9 screen pixels wide while the start place assumed 7
logical ones. The rules are checked everywhere with a stand-in for Windows; the last tests use real Windows windows."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from game.ui import window_fit  # noqa: E402
from game.ui.window_fit import KeepInside, correction, fit_to_screen  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]


def _rects(client, side=9, title=39):
    """(client, frame) of a Windows window: unseen borders left, right and below, a title bar above."""
    x0, y0, x1, y1 = client
    return client, (x0 - side, y0 - title, x1 + side, y1 + side)


def test_the_reviewed_window_moves_two_pixels():
    client, frame = _rects((-2, 39, 1918, 1011))
    assert correction(client, frame, (0, 0, 1920, 1020)) == (2, 0) == correction(client, frame, (0, 0, 1920, 1020), 9)


@pytest.mark.parametrize("ax, ay", [(0, 0), (-1920, 0), (-2560, -1440), (1920, -300), (0, -1080)])
@pytest.mark.parametrize("off", [(-3, 0), (3, 0), (0, -4), (0, 4), (-2, 5), (0, 0)])
def test_any_monitor_and_any_side_and_a_second_look_finds_nothing(ax, ay, off):
    area = (ax, ay, ax + 1920, ay + 1020)
    client, frame = _rects((ax + off[0], ay + 39 + off[1], ax + 1920 + off[0], ay + 1020 + off[1]))
    assert correction(client, frame, area) == (-off[0], -off[1])
    client, frame = (tuple(v - off[i % 2] for i, v in enumerate(r)) for r in (client, frame))
    assert correction(client, frame, area) == (0, 0)


def test_what_is_larger_than_the_area_starts_at_its_corner():
    area = (-1024, 0, 0, 728)
    client, frame = _rects((-1030, 45, 200, 900))
    assert correction(client, frame, area) == (6, -6)
    client, frame = _rects((-1024, 39, 206, 894))
    assert correction(client, frame, area) == (0, 0)


def test_a_window_the_player_pushed_out_stays():
    client, frame = _rects((-300, 500, 1100, 1300))
    assert correction(client, frame, (0, 0, 1920, 1020), 9) == (0, 0)
    assert correction(client, frame, (0, 0, 1920, 1020)) == (300, -280)


class Port:
    """Windows as the review saw it: every restore puts the window back on Qt's rounded place."""

    def __init__(self, area=(0, 0, 1920, 1020), left=-2):
        self.area, self.left, self.looks, self.moves = area, left, 0, []
        self.put_back()

    def put_back(self):
        ax, ay, bx, by = self.area
        self.rects = _rects((ax + self.left, ay + 39, bx + self.left, by - 9))

    def bounds(self, hwnd):
        self.looks += 1
        return (*self.rects, self.area)

    def move(self, hwnd, x, y):
        self.moves.append((x, y))
        c, f = self.rects
        dx, dy = x - f[0], y - f[1]
        self.rects = tuple((r[0] + dx, r[1] + dy, r[2] + dx, r[3] + dy) for r in (c, f))


@pytest.fixture
def win():
    from PySide6.QtWidgets import QApplication, QMainWindow

    app = QApplication.instance() or QApplication([])
    w = QMainWindow()
    w.resize(400, 300)

    def settle():
        for _ in range(4):
            app.processEvents()

    yield w, settle
    w.close()


@pytest.mark.parametrize("area", [(0, 0, 1920, 1020), (-2560, -200, 0, 1160)])
def test_one_move_per_showing_and_none_in_between(win, area):
    w, settle = win
    port = Port(area)
    KeepInside(w, port)
    w.show()
    settle()
    assert port.rects[0][0] == area[0] and len(port.moves) == 1
    looks = port.looks
    for i in range(5):  # moving, resizing and becoming active ask for nothing
        w.move(10 * i, 5)
        w.resize(400 + i, 300)
        w.activateWindow()
        settle()
    assert (port.looks, len(port.moves)) == (looks, 1)
    for n in range(2, 5):
        w.showMaximized()
        settle()
        assert port.looks == looks  # a maximized window is not touched
        port.put_back()
        w.showNormal()
        settle()
        looks = port.looks
        assert port.rects[0][0] == area[0] and len(port.moves) == n
    w.showMinimized()
    settle()
    assert port.looks == looks
    w.showNormal()  # still in its place: looked at, not moved
    settle()
    assert port.looks > looks and len(port.moves) == 4


def test_a_dragged_window_is_restored_where_it_was(win):
    w, settle = win
    port = Port()
    KeepInside(w, port)
    w.show()
    settle()
    port.left = -400
    w.showMaximized()
    settle()
    port.put_back()
    w.showNormal()
    settle()
    assert port.rects[0][0] == -400 and len(port.moves) == 1


def test_a_right_place_or_no_answer_moves_nothing(win):
    w, settle = win
    port = Port(left=0)
    KeepInside(w, port)
    w.show()
    settle()
    assert port.looks and not port.moves
    port.bounds = lambda hwnd: None
    w.showMaximized()
    w.showNormal()
    settle()
    assert not port.moves


def test_only_windows_gets_it(win, monkeypatch):
    from PySide6.QtGui import QGuiApplication

    w, _ = win
    if QGuiApplication.platformName() != "windows":
        monkeypatch.setattr(window_fit, "_WindowsPort", lambda: pytest.fail("asked Windows on another platform"))
        fit_to_screen(w)
        assert w.findChild(KeepInside) is None
    monkeypatch.setattr(window_fit, "_WindowsPort", Port)
    monkeypatch.setattr(window_fit.QGuiApplication, "platformName", staticmethod(lambda: "windows"))
    fit_to_screen(w)
    fit_to_screen(w)
    assert len(w.findChildren(KeepInside)) == 1


# --- real windows ---------------------------------------------------------------------------------------------------

def _native(kind: str) -> dict:
    """Run in a process of its own with QT_SCALE_FACTOR set. The places are read with GetWindowInfo, not with the calls the
    game uses."""
    import ctypes
    from ctypes import wintypes as t

    from PySide6.QtWidgets import QApplication, QMainWindow

    class Info(ctypes.Structure):
        _fields_ = [("cbSize", t.DWORD), ("rcWindow", t.RECT), ("rcClient", t.RECT), ("dwStyle", t.DWORD), ("dwExStyle", t.DWORD),
                    ("dwWindowStatus", t.DWORD), ("cx", t.UINT), ("cy", t.UINT), ("atom", t.WORD), ("version", t.WORD)]

    u = ctypes.WinDLL("user32")
    u.GetWindowInfo.argtypes = [t.HWND, ctypes.POINTER(Info)]
    u.SetWindowPos.argtypes = [t.HWND, t.HWND, *[ctypes.c_int] * 4, t.UINT]
    app = QApplication([])
    assert app.platformName() == "windows"
    if kind == "game":
        from game.ui.main_window import MainWindow

        w = MainWindow(str(ROOT / "data" / "scenario_2035.json"), start_worker=False)
    else:
        w = QMainWindow()
        w.setMinimumSize(300, 200)
        w.resize(9000, 9000)
    moves, found, port = [], [], window_fit._WindowsPort
    move, bounds = port.move, port.bounds

    def counted_move(self, hwnd, x, y):
        moves.append([x, y])
        move(self, hwnd, x, y)

    def noted_bounds(self, hwnd):
        found.append(bounds(self, hwnd))
        return found[-1]

    port.move, port.bounds = counted_move, noted_bounds

    def at():
        for _ in range(30):
            app.processEvents()
        i = Info(cbSize=ctypes.sizeof(Info))
        assert u.GetWindowInfo(int(w.winId()), ctypes.byref(i))
        c, f = i.rcClient, i.rcWindow
        return {"client": [c.left, c.top, c.right, c.bottom], "frame": [f.left, f.top, f.right, f.bottom], "moves": len(moves)}

    area = t.RECT()
    u.SystemParametersInfoW(0x30, 0, ctypes.byref(area), 0)
    fit_to_screen(w)
    out = {"dpr": w.devicePixelRatioF(), "area": [area.left, area.top, area.right, area.bottom], "guess": [w.x(), w.y()]}
    w.show()
    out["normal"] = at()
    for n in ("1", "2"):
        w.showMaximized()
        out["maximized" + n] = at()
        w.showNormal()
        out["restored" + n] = at()
    f = out["restored2"]["frame"]
    u.SetWindowPos(int(w.winId()), None, f[0] - 200, f[1], 0, 0, 0x15)  # as a player drags it
    out["dragged"] = at()
    w.showMaximized()
    at()
    w.showNormal()
    out["dragged restored"] = at()
    out["before the correction"] = found[0]  # (client, frame, free area) where the start place alone put the window
    w.close()
    return out


@pytest.mark.skipif(sys.platform != "win32", reason="real Windows windows")
@pytest.mark.parametrize("kind, scale", [*(("plain", s) for s in ("1", "1.2", "1.25", "1.5", "1.75", "2")), ("game", "1"), ("game", "1.5")])
def test_real_windows_window(kind, scale):
    env = dict(os.environ, QT_QPA_PLATFORM="windows", QT_SCALE_FACTOR=scale, PYTHONPATH=str(ROOT), PYTHONIOENCODING="utf-8")
    r = subprocess.run([sys.executable, __file__, kind], cwd=ROOT, env=env, capture_output=True, text=True, encoding="utf-8", timeout=600)
    assert r.returncode == 0, r.stdout[-2000:] + r.stderr[-4000:]
    got = json.loads(r.stdout.strip().splitlines()[-1])
    print(json.dumps(got))
    a = got["area"]
    for name in ("normal", "restored1", "restored2"):
        c, f = got[name]["client"], got[name]["frame"]
        assert (a[0] <= c[0] and c[2] <= a[2]) or (c[2] - c[0] > a[2] - a[0] and c[0] == a[0]), (name, got)
        assert (a[1] <= f[1] and c[3] <= a[3]) or (c[3] - f[1] > a[3] - a[1] and f[1] == a[1]), (name, got)
    assert got["restored1"]["client"] == got["restored2"]["client"] == got["normal"]["client"], got
    assert got["maximized1"]["client"] == got["maximized2"]["client"] and got["maximized1"]["moves"] == got["normal"]["moves"], got
    assert got["restored2"]["moves"] <= 3, got  # at most one for each showing
    assert got["dragged restored"]["client"] == got["dragged"]["client"], got


if __name__ == "__main__":
    print(json.dumps(_native(sys.argv[1])))
