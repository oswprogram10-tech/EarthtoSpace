"""ETS-M46-R2-23 follow-up ①: only the overview tab's body scrolls, vertically, in a small window or at 125 %.

At the normal window size the overview text fits and no scroll bar is shown; when the tab area is small the vertical
scroll bar appears and reaches the last line; the horizontal one never appears. The title, the tab buttons and the
other tabs are not changed. Measured right after each change, without processing queued Qt events.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

import m46_1836_closeout_r2_23 as r2  # noqa: E402
from test_m5b_arcadia_ui import game_font  # noqa: E402,F401


# Windows offscreen needs the same Korean font as the game to measure wrapped lines.
@pytest.fixture
def rows(game_font):  # noqa: F811
    pytest.importorskip("PySide6")
    return r2.overview_check((0, 200, 120, 80))


def test_overview_scrolls_only_when_needed_and_reaches_the_last_line(rows):
    assert len(rows) == 16 and r2.overview_ok(rows)
    for r in rows:
        assert r["label_height"] == r["needed"] > 0, r
        assert not r["hbar_visible"]  # vertical only
        assert r["tabs"] == r2.OVERVIEW_TABS
    normal = [r for r in rows if r["tab_height"] == 0]
    assert all(r["content_fits"] and not r["vbar_visible"] for r in normal)  # normal window: no scroll bar
    long_small = [r for r in rows if r["shown"] == "map_detail_long" and r["tab_height"] in (200, 120, 80)]
    assert all(r["vbar_visible"] and r["scroll_max"] > 0 and r["last_line_reachable"] for r in long_small)
    tiny = [r for r in rows if r["tab_height"] == 80]
    assert all(r["vbar_visible"] for r in tiny)  # even a short overview scrolls in a tiny tab area
    # back from the long text to a short one: it shrinks and the scroll bar goes away again where it fits
    after = [r for r in rows if r["tab_height"] == 200]
    assert after[-1]["label_height"] == after[0]["label_height"] and not after[-1]["vbar_visible"]


def test_overview_at_125_percent_in_its_own_process():
    """QT_SCALE_FACTOR must be set before Qt starts, so this runs the same check in a fresh process."""
    pytest.importorskip("PySide6")
    env = dict(os.environ, QT_SCALE_FACTOR="1.25", QT_QPA_PLATFORM="offscreen")
    res = subprocess.run([sys.executable, str(ROOT / "tools" / "m46_1836_closeout_r2_23.py"), "--overview-check"],
                         cwd=ROOT, env=env, capture_output=True, text=True, timeout=600)
    lines = [ln for ln in res.stdout.splitlines() if ln.startswith("{")]
    assert res.returncode == 0 and len(lines) == 16, res.stdout[-2000:] + res.stderr[-2000:]
    assert all('"scale": "1.25"' in ln for ln in lines)


def test_overview_structure_title_and_other_tabs_unchanged():
    pytest.importorskip("PySide6")
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QApplication, QScrollArea, QTableWidget

    QApplication.instance() or QApplication([])
    from game.ui.main_window import MainWindow

    w = MainWindow(str(ROOT / "data" / "scenario_2035.json"), player_country_id=0, start_worker=False)
    try:
        insp = w.region_inspector
        ov = insp._tabs.widget(0)
        assert isinstance(ov, QScrollArea) and ov is insp._overview_scroll and insp._tabs.tabText(0) == "개요"
        assert ov.horizontalScrollBarPolicy() == Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        assert ov.verticalScrollBarPolicy() == Qt.ScrollBarPolicy.ScrollBarAsNeeded
        assert insp._overview_lbl.parentWidget() is ov.widget() and insp._overview_fit.labels == (insp._overview_lbl,)
        # the title stays outside the scrolled body; the other tabs keep their own widgets
        assert not ov.isAncestorOf(insp._title_lbl) and insp.isAncestorOf(insp._title_lbl)
        for i, table in ((1, insp._bldg_table), (2, insp._pop_table), (3, insp._local_table), (4, insp._log_table)):
            page = insp._tabs.widget(i)
            assert not isinstance(page, QScrollArea) and page.isAncestorOf(table) and isinstance(table, QTableWidget)
        assert insp._tabs.widget(insp._resources_tab_index) is insp._resources_scroll
        assert insp._tabs.widget(insp._relief_tab_index) is insp._relief_scroll
        insp.set_selected_region(0)
        assert insp.overview_text() == insp._overview_lbl.text() and insp.overview_text()
    finally:
        w.close()
