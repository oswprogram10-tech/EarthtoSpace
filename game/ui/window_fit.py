"""Start size of the main window on a small desktop (1920x1080 at 125%: 1536x816 without the task bar).

The window asks for 1460x900. Where that fits nothing changes. Where it does not, the bottom of the window lay behind
the task bar or off the screen; it then starts as large as the free area allows, wholly inside it.

On Windows the frame is only known once the window is there, and Qt rounds its place to whole logical pixels: at 125 % of
the system and 150 % of the game the guess below left the window 2 screen pixels over the left edge. The window is therefore
measured once after it is shown or restored, in screen pixels, and moved by what is really missing (``KeepInside``).
"""

from __future__ import annotations

from PySide6.QtCore import QEvent, QObject, QTimer
from PySide6.QtGui import QGuiApplication

TITLE_BAR = 32  # logical px above the client area on Windows 10/11 (31 at 125%); the frame is not known before show()
SIDE_FRAME = 7  # logical px of the unseen resize border left of the client area on Windows 10/11 (8 at 100 %, 7.3 at 150 %)


def fitted(want: tuple[int, int], smallest: tuple[int, int], area: tuple[int, int, int, int],
           title: int = TITLE_BAR, side: int = 0) -> tuple[int, int, int, int] | None:
    """(x, y, width, height) to start with, or None when ``want`` fits ``area`` (x, y, width, height) as it is.
    x, y are the frame's corner; the size is the client area's and never goes below ``smallest``. The client area starts
    ``side`` to the right of the frame's corner: without that a window as wide as the area lost its right edge."""
    ax, ay, aw, ah = area
    if want[0] <= aw and want[1] + title <= ah:
        return None
    w = max(smallest[0], min(want[0], aw))
    h = max(smallest[1], min(want[1], ah - title))
    return ax + max(0, (aw - w) // 2) - side, ay + max(0, (ah - title - h) // 2), w, h


def missing(low: int, high: int, area_low: int, area_high: int) -> int:
    """How far low..high must move along one axis to lie in the area; what is longer than the area starts at its edge."""
    if low < area_low or high - low > area_high - area_low:
        return area_low - low
    return min(0, area_high - high)


def correction(client, frame, area, limit: int | None = None) -> tuple[int, int]:
    """(dx, dy) that brings the window into ``area``; all are (left, top, right, bottom) in screen pixels. Sideways the
    client area counts (the frame's border there is unseen), downwards the title bar and the client area. More than
    ``limit`` along an axis is no rounding: the player put the window there, and it stays."""
    move = (missing(client[0], client[2], area[0], area[2]), missing(frame[1], client[3], area[1], area[3]))
    return tuple(d if limit is None or abs(d) <= limit else 0 for d in move)


class _WindowsPort:
    """The real place of a window and of its monitor's free area. Screen pixels throughout: Qt runs per-monitor DPI aware,
    so neither the scale nor a monitor left of or above the first one needs a conversion."""

    def __init__(self) -> None:
        import ctypes
        from ctypes import wintypes as t

        class MonitorInfo(ctypes.Structure):
            _fields_ = [("cbSize", t.DWORD), ("rcMonitor", t.RECT), ("rcWork", t.RECT), ("dwFlags", t.DWORD)]

        u = ctypes.WinDLL("user32")
        for name, result, args in (
                ("GetClientRect", t.BOOL, [t.HWND, ctypes.POINTER(t.RECT)]),
                ("GetWindowRect", t.BOOL, [t.HWND, ctypes.POINTER(t.RECT)]),
                ("ClientToScreen", t.BOOL, [t.HWND, ctypes.POINTER(t.POINT)]),
                ("MonitorFromWindow", t.HMONITOR, [t.HWND, t.DWORD]),
                ("GetMonitorInfoW", t.BOOL, [t.HMONITOR, ctypes.POINTER(MonitorInfo)]),
                ("SetWindowPos", t.BOOL, [t.HWND, t.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, t.UINT])):
            f = getattr(u, name)
            f.restype, f.argtypes = result, args
        self._u, self._t, self._info, self._ref = u, t, MonitorInfo, ctypes.byref
        self._info_size = ctypes.sizeof(MonitorInfo)

    def bounds(self, hwnd: int):
        """(client, frame, free area), or None when Windows does not tell."""
        u, ref = self._u, self._ref
        c, f, at, m = self._t.RECT(), self._t.RECT(), self._t.POINT(0, 0), self._info(cbSize=self._info_size)
        if not (u.GetClientRect(hwnd, ref(c)) and u.ClientToScreen(hwnd, ref(at)) and u.GetWindowRect(hwnd, ref(f))
                and u.GetMonitorInfoW(u.MonitorFromWindow(hwnd, 2), ref(m))):  # 2: the nearest monitor
            return None
        w = m.rcWork
        return ((at.x, at.y, at.x + c.right, at.y + c.bottom), (f.left, f.top, f.right, f.bottom),
                (w.left, w.top, w.right, w.bottom))

    def move(self, hwnd: int, x: int, y: int) -> None:
        self._u.SetWindowPos(hwnd, None, x, y, 0, 0, 0x0215)  # NOSIZE, NOZORDER, NOACTIVATE, NOOWNERZORDER


class KeepInside(QObject):
    """One measurement, and at most one move, after the window is shown, restored or given a new native window. It does not
    listen to moves, so its own move cannot call it again and a window the player drags is left alone."""

    WHEN = (QEvent.Type.Show, QEvent.Type.WindowStateChange, QEvent.Type.WinIdChange)

    def __init__(self, win, port) -> None:
        super().__init__(win)
        self._win, self._port, self._placed = win, port, False
        self._soon = QTimer(self, singleShot=True, interval=0)  # the events come before Windows has put the window in place
        self._soon.timeout.connect(self._check)
        win.installEventFilter(self)

    def eventFilter(self, obj, event) -> bool:  # noqa: N802 - Qt API
        soon = getattr(self, "_soon", None)  # None while Python takes the closed game apart
        if soon is not None and event.type() in self.WHEN:
            soon.start()
        return False

    def _check(self) -> None:
        win = self._win
        if not win.isVisible() or win.isMinimized() or win.isMaximized() or win.isFullScreen():
            return
        hwnd = int(win.winId())
        got = self._port.bounds(hwnd)
        if got is None:
            return
        client, frame, area = got
        # at the start nobody has moved the window; later only an error smaller than its own unseen border is put right
        dx, dy = correction(client, frame, area, client[0] - frame[0] if self._placed else None)
        self._placed = True
        if dx or dy:
            self._port.move(hwnd, frame[0] + dx, frame[1] + dy)


def fit_to_screen(win) -> None:
    """Call before show()."""
    if QGuiApplication.platformName() == "windows" and win.findChild(KeepInside) is None:
        KeepInside(win, _WindowsPort())
    screen = win.screen()
    if screen is None:
        return
    g, m = screen.availableGeometry(), win.minimumSizeHint()
    side = SIDE_FRAME if QGuiApplication.platformName() == "windows" else 0
    r = fitted((win.width(), win.height()), (m.width(), m.height()), (g.x(), g.y(), g.width(), g.height()), side=side)
    if r is not None:
        win.resize(r[2], r[3])
        win.move(r[0], r[1])
