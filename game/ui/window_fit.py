"""Start size of the main window on a small desktop (1920x1080 at 125%: 1536x816 without the task bar).

The window asks for 1460x900. Where that fits nothing changes. Where it does not, the bottom of the window lay behind
the task bar or off the screen; it then starts as large as the free area allows, wholly inside it.
"""

from __future__ import annotations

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


def fit_to_screen(win) -> None:
    """Call before show()."""
    screen = win.screen()
    if screen is None:
        return
    g, m = screen.availableGeometry(), win.minimumSizeHint()
    side = SIDE_FRAME if QGuiApplication.platformName() == "windows" else 0
    r = fitted((win.width(), win.height()), (m.width(), m.height()), (g.x(), g.y(), g.width(), g.height()), side=side)
    if r is not None:
        win.resize(r[2], r[3])
        win.move(r[0], r[1])
