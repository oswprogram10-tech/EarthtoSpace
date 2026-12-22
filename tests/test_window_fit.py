"""The main window starts inside the free desktop area, and keeps 1460x900 wherever that fits."""

from __future__ import annotations

import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from game.ui.window_fit import TITLE_BAR, fit_to_screen, fitted  # noqa: E402

WANT, SMALLEST = (1460, 900), (1303, 777)  # smallest: the window with the explore page open


@pytest.mark.parametrize("area", [(0, 0, 1920, 1032), (0, 0, 2560, 1392), (0, 0, 1460, 900 + TITLE_BAR)])
def test_a_screen_that_holds_it_changes_nothing(area):
    assert fitted(WANT, SMALLEST, area) is None


@pytest.mark.parametrize("area", [(0, 0, 1536, 816), (0, 48, 1536, 816), (-1536, 0, 1536, 816), (0, 0, 1400, 1000)])
def test_a_smaller_screen_holds_the_whole_frame(area):
    x, y, w, h = fitted(WANT, SMALLEST, area)
    ax, ay, aw, ah = area
    assert ax <= x and ay <= y and x + w <= ax + aw and y + TITLE_BAR + h <= ay + ah
    assert w == min(1460, aw) and h == min(900, ah - TITLE_BAR)  # as large as the area allows


def test_as_wide_as_the_screen_the_client_area_starts_at_its_edge():
    """1920x1080 at 150 %: 1280x680 free. The frame's unseen left border hangs over, as with a snapped window."""
    x, y, w, h = fitted(WANT, (1263, 640), (0, 0, 1280, 680), side=7)
    assert (x + 7, w) == (0, 1280) and (y, h) == (0, 648)


def test_never_below_what_the_panels_need():
    x, y, w, h = fitted(WANT, SMALLEST, (0, 0, 1024, 600))
    assert (x, y, w, h) == (0, 0, *SMALLEST)


def test_applied_to_a_window():
    from PySide6.QtWidgets import QApplication, QMainWindow

    app = QApplication.instance() or QApplication([])
    w = QMainWindow()
    g = w.screen().availableGeometry()
    w.resize(g.width() + 50, g.height() + 50)
    fit_to_screen(w)
    assert (w.width(), w.height()) == (g.width(), g.height() - TITLE_BAR) and (w.x(), w.y()) == (g.x(), g.y())
    w.resize(200, 150)
    w.move(g.x() + 5, g.y() + 5)
    fit_to_screen(w)
    assert (w.width(), w.height(), w.x(), w.y()) == (200, 150, g.x() + 5, g.y() + 5)
    app.processEvents()
