"""The six life-support bars of a space base's region window: nothing is cut, and heights and gaps follow the font and the
window. Only the layout is tested here; what the bars say comes from region_inspector._set_bar, unchanged."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

from test_m5b_arcadia_ui import _region, _week, _window, game_font  # noqa: F401  (tests/ is on sys.path under pytest)


def _settle():
    for _ in range(4):
        _window.app.processEvents()


def _font_px(w, px: int):
    from game.ui.theme import AEROSPACE_TELEMETRY_QSS as qss

    assert qss.count("font-size: 12px") == 1
    w.setStyleSheet(qss.replace("font-size: 12px", f"font-size: {px}px"))


def _open(monkeypatch, code: str = "mars_arcadia"):
    w = _window(monkeypatch, on=False)
    w.resize(1460, 900)
    w.show()
    _week(w)
    w.region_inspector.set_selected_region(_region(w, code))
    _settle()
    return w


def _check_whole(w, what) -> dict:
    """Every text and bar is completely visible, in order, inside the strip, and the strip is above the tabs."""
    from PySide6.QtCore import QRect, Qt

    insp = w.region_inspector
    strip = insp._space_strip
    below = 0
    for label, bar, *_ in insp._ls_bars:
        flags = int(Qt.TextFlag.TextWordWrap) | int(Qt.AlignmentFlag.AlignLeft)
        text = label.fontMetrics().boundingRect(QRect(0, 0, label.width(), 10_000), flags, label.text())
        assert text.width() <= label.width() and text.height() <= label.height(), (what, label.text(), label.size())
        full = bar.fontMetrics()
        assert full.height() + 2 <= bar.height() and full.horizontalAdvance("100%") + 2 <= bar.width(), (what, bar.size())
        assert strip.rect().contains(label.geometry()) and strip.rect().contains(bar.geometry()), what
        assert label.geometry().right() < bar.x() and label.y() >= below, what
        below = max(label.geometry().bottom(), bar.geometry().bottom()) + 1
    assert strip.geometry().bottom() < insp._tabs.y() and insp._tabs.geometry().bottom() <= insp.height(), what
    assert w._panel_host.width() == 420, what
    overview = insp._overview_lbl  # the first tab gave its height to the strip: its text is whole, or below by scrolling
    assert overview.height() >= overview.heightForWidth(overview.width()), what
    page = insp._tabs.widget(0)
    assert page.horizontalScrollBar().maximum() == 0, what
    assert page.verticalScrollBar().maximum() == page.widget().height() - page.viewport().height(), what
    label, bar = insp._ls_bars[0][:2]
    return {"strip": strip.height(), "bar": bar.height(), "margin": label.x(), "gap": insp._ls_bars[1][0].y()
            - label.geometry().bottom() - 1, "line": label.fontMetrics().height(), "tabs": insp._tabs.height()}


def test_nothing_is_cut_for_any_font_and_window_size(monkeypatch, game_font):  # noqa: F811
    w = _open(monkeypatch)
    try:
        got = {}
        for px in (10, 12, 15, 18, 24):
            _font_px(w, px)
            for size in ((1460, 900), (1, 1), (1920, 1080)):  # (1, 1): Qt stops at the smallest window it allows
                w.resize(*size)
                _settle()
                got[px, size] = _check_whole(w, (px, w.width(), w.height()))
        tall = [got[px, (1920, 1080)] for px in (10, 12, 15, 18, 24)]
        assert [g["bar"] for g in tall] == sorted({g["bar"] for g in tall})  # a larger letter, a higher bar
        assert tall[-1]["margin"] > tall[0]["margin"]
        low, high = got[12, (1, 1)], got[12, (1920, 1080)]
        assert low["bar"] < high["bar"] and low["gap"] < high["gap"] and low["margin"] < high["margin"]  # a low window
    finally:
        w.close()


def test_every_font_step_raises_the_bars_in_the_same_window(monkeypatch, game_font):  # noqa: F811
    """Codex, Windows 125 %: 15 and 18 px gave the same 27 px bar, the room lost to the font ate the larger letters."""
    w = _open(monkeypatch)
    try:
        for height in (760, 900, 1080):
            bars = []
            for px in range(10, 25):
                _font_px(w, px)
                _settle()  # the smallest window of the last font no longer counts
                w.resize(1920, height)  # a large font may need more: the window is then higher, never lower
                _settle()
                bars.append((w.height(), _check_whole(w, (px, height))["bar"]))
            for (h0, b0), (h1, b1) in zip(bars, bars[1:]):
                assert h1 >= h0 >= height and b1 > b0, (height, bars)
    finally:
        w.close()


def test_the_strip_does_not_raise_the_smallest_window_and_the_overview_scrolls(monkeypatch, game_font):  # noqa: F811
    w = _open(monkeypatch)
    try:
        insp = w.region_inspector
        for px in (10, 12, 15, 18, 24):
            _font_px(w, px)
            _settle()
            w.resize(1, 1)
            _settle()
            smallest = (w.width(), w.height())
            _check_whole(w, (px, smallest))
            page = insp._tabs.widget(0)
            assert insp._tabs.currentIndex() == 0 and page.viewport().height() >= 3 * insp._overview_lbl.fontMetrics().height()
            text = insp._overview_lbl.text()
            insp._overview_lbl.setText("<br>".join([text] * 6))  # more than fits: its last line can be reached
            _settle()
            _check_whole(w, (px, "long overview"))
            bar = page.verticalScrollBar()
            assert bar.maximum() > 0, px
            bar.setValue(bar.maximum())
            end = insp._overview_lbl.mapTo(page.viewport(), insp._overview_lbl.rect().bottomLeft()).y()
            assert 0 < end < page.viewport().height(), (px, end)
            insp._overview_lbl.setText(text)
            insp._space_strip.setVisible(False)
            _settle()
            assert (w.minimumSizeHint().width(), w.minimumSizeHint().height()) == smallest, px  # the same without it
            insp._space_strip.setVisible(True)
    finally:
        w.close()


def test_a_longer_text_grows_its_row_and_shrinks_back(monkeypatch, game_font):  # noqa: F811
    w = _open(monkeypatch)
    try:
        before = _check_whole(w, "before")
        label = w.region_inspector._ls_bars[1][0]
        short = label.text()
        label.setText("산소(O2): 12345678/23456789kg (적자 100% | 비축 987654321)")
        _settle()
        grown = _check_whole(w, "long")
        assert grown["strip"] > before["strip"] and grown["tabs"] < before["tabs"]
        label.setText(short)
        _settle()
        assert _check_whole(w, "short again") == before
    finally:
        w.close()


def test_every_space_base_has_the_strip_and_no_ground_region(monkeypatch, game_font):  # noqa: F811
    w = _open(monkeypatch)
    try:
        insp = w.region_inspector
        seen, unknown = {True: 0, False: 0}, []
        for region in _week(w).regions:
            insp.set_selected_region(int(region.region_id))
            _settle()
            known_base = region.is_space and not region.hidden
            assert insp._space_strip.isVisible() == known_base, region.region_id
            seen[known_base] += 1
            if known_base:
                _check_whole(w, region.region_id)
            elif region.is_space:
                unknown.append(region.code)
        assert seen[True] >= 2 and seen[False] >= 1, seen
        # ETS-M5C-POLICY-UI-TRUTH-R1: Brazil's asteroid base, unexplored, does not tell the player its supplies
        assert unknown == ["neo_bennu"]
    finally:
        w.close()


@pytest.mark.parametrize("scale", ["1", "1.25", "1.5", "2"])
def test_nothing_is_cut_at_a_screen_scale(scale, game_font):  # noqa: F811
    """Qt reads the scale once per process, so the font and window tests run again in its own process."""
    env = dict(os.environ, QT_QPA_PLATFORM="offscreen", QT_SCALE_FACTOR=scale, ETS_EXPECT_SCALE=scale)
    out = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", str(Path(__file__)), "-k",
                          "any_font_and_window or every_font_step or smallest_window or scale_is_on"], env=env, capture_output=True, text=True,
                         encoding="utf-8", errors="replace", timeout=300, cwd=Path(__file__).resolve().parents[1])
    assert out.returncode == 0 and "4 passed" in out.stdout, out.stdout[-3000:]


def test_the_screen_scale_is_on(game_font):  # noqa: F811
    expected = float(os.environ.get("ETS_EXPECT_SCALE", "0"))
    ratio = _window.app.primaryScreen().devicePixelRatio()
    assert ratio == expected if expected else ratio > 0
