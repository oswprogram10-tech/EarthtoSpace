"""ETS-M5C-FREIGHT-UI-R2: the new freight headings and the stage line are not cut, at 100 / 125 / 150 % and in a narrow panel.

Native Windows review of R1 (real Malgun Gothic, 100 / 125 / 150 %): the two new column headings "대표 경로 예상 단가" and
"추진 단계 참고 지수" need 122 px at 100 % and were cut in 108 of 108 cases (panel widths 360 and 1024); at 360 px the stage line had
328 px while the flag-9 stage needs 345 (flag 13: 330, flag 16: 381). Fixed in the display only:

  * the headings get the width their text needs, measured with the header's own font (``column_fit.keep_headers_fitted``); the
    mode stays Interactive, a column the user dragged is never changed again, a panel too narrow for every column scrolls sideways;
  * the stage line wraps and keeps the height its text needs at its width.

Measured with the game's real theme (AEROSPACE_TELEMETRY_QSS) and a font scaled for 125 % / 150 % (the offscreen platform does not
scale; the real DPI stays a native Windows check). No game value, calculation, technology effect or ledger is touched.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests"))

from test_m5b_arcadia_ui import game_font  # noqa: E402,F401
from test_m5c_civil_freight_ui_truth import CONDITIONS, PROPULSION_TIERS, USA, _run  # noqa: E402

from game.core.state_diff import build_state_diff  # noqa: E402

SCALES = {"100%": 12, "125%": 15, "150%": 18}  # the theme's 12 px base font, scaled
WIDTHS = (360, 1024)
# (attribute, column, tab index): the three tables that carry the new headings
HEADINGS = (("_route_table", 4, 1), ("_edge_table", 3, 1), ("_win_table", 4, 2))
LONG = ("대표 경로 예상 단가", "추진 단계 참고 지수")


@pytest.fixture(scope="module")
def diffs():
    return {name: build_state_diff(_run(flag, 2), player_country_id=USA) for name, (flag, _t) in CONDITIONS.items()}


@pytest.fixture(scope="module")
def app():
    pytest.importorskip("PySide6")
    from PySide6.QtWidgets import QApplication

    return QApplication.instance() or QApplication([])


def _themed(app, diff, px: int, width: int):
    """The panel at exactly ``width`` px, as the review measured it (the panel's own minimum width is wider than 360 px, so it is
    placed in a host by geometry, not by a layout, and the host is what is shown)."""
    from PySide6.QtWidgets import QWidget

    from game.ui.panels.market_logistics_panel import MarketLogisticsPanel
    from game.ui.theme import AEROSPACE_TELEMETRY_QSS as qss

    assert qss.count("font-size: 12px") == 1
    host = QWidget()
    host.setStyleSheet(qss.replace("font-size: 12px", f"font-size: {px}px"))
    host.resize(width, 720)
    p = MarketLogisticsPanel(host)
    p.setGeometry(0, 0, width, 720)
    host.show()
    p.update_state(diff)
    for _ in range(6):
        app.processEvents()
    p._host = host  # kept alive with the panel; closing the panel closes the host
    p.close = host.close  # type: ignore[method-assign]
    return p


def _tab(p, app, index: int):
    from PySide6.QtWidgets import QTabWidget

    p.findChild(QTabWidget).setCurrentIndex(index)
    for _ in range(4):
        app.processEvents()


def _need_independent(table, col: int) -> int:
    from PySide6.QtGui import QFontMetrics

    hdr = table.horizontalHeader()
    return QFontMetrics(hdr.font()).horizontalAdvance(table.horizontalHeaderItem(col).text())


@pytest.mark.parametrize("scale", sorted(SCALES))
@pytest.mark.parametrize("width", WIDTHS)
def test_new_headings_get_the_width_their_text_needs(game_font, app, diffs, scale, width):
    from game.ui.column_fit import header_width

    p = _themed(app, diffs["none"], SCALES[scale], width)
    try:
        seen = []
        for attr, col, tab in HEADINGS:
            _tab(p, app, tab)
            table = getattr(p, attr)
            hdr = table.horizontalHeader()
            text = table.horizontalHeaderItem(col).text()
            assert text in LONG
            raw = _need_independent(table, col)
            assert hdr.sectionSize(col) >= raw + 8, (attr, scale, width, hdr.sectionSize(col), raw)  # independent measure
            assert hdr.sectionSize(col) >= header_width(table, col)
            seen.append(raw)
        # the check is real: the heading is wider than the style's default section at 150 % (it was cut before the fix)
        if scale == "150%":
            assert max(seen) > p._edge_table.horizontalHeader().defaultSectionSize()
    finally:
        p.close()


@pytest.mark.parametrize("scale", sorted(SCALES))
def test_a_narrow_panel_scrolls_sideways_and_the_last_column_can_be_reached(game_font, app, diffs, scale):
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest

    p = _themed(app, diffs["none"], SCALES[scale], 360)
    try:
        for attr, col, tab in HEADINGS:
            _tab(p, app, tab)
            table = getattr(p, attr)
            hdr, hbar = table.horizontalHeader(), table.horizontalScrollBar()
            last = table.columnCount() - 1
            total = sum(hdr.sectionSize(c) for c in range(table.columnCount()))
            if total > table.viewport().width():
                assert hbar.maximum() > 0, (attr, total, table.viewport().width())  # the table scrolls instead of cutting
            # keyboard: the End key moves to the last column and scrolls it into view
            assert table.rowCount() > 0
            table.setFocus()
            table.setCurrentCell(0, 0)
            QTest.keyClick(table, Qt.Key.Key_End)
            for _ in range(3):
                app.processEvents()
            assert table.currentColumn() == last
            right = hdr.sectionViewportPosition(last) + hdr.sectionSize(last)
            assert hdr.sectionViewportPosition(last) >= 0 and right <= table.viewport().width() + 1, (attr, right)
            # mouse / scroll bar: scrolled to the far left, the new heading starts at the left edge or is reachable by the bar
            hbar.setValue(0)
            hbar.setValue(hbar.maximum())
            assert hdr.sectionViewportPosition(col) + hdr.sectionSize(col) >= 0
    finally:
        p.close()


def test_a_column_the_user_resized_is_kept(game_font, app, diffs):
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest

    p = _themed(app, diffs["none"], SCALES["100%"], 1024)
    try:
        _tab(p, app, 1)
        table = p._edge_table
        hdr = table.horizontalHeader()
        fitted = hdr.sectionSize(3)
        QTest.mousePress(hdr.viewport(), Qt.MouseButton.LeftButton)  # the user drags the column's edge ...
        hdr.resizeSection(3, 60)
        QTest.mouseRelease(hdr.viewport(), Qt.MouseButton.LeftButton)
        assert hdr.sectionSize(3) == 60 < fitted and table._header_fit.user_columns() == {3}
        p.update_state(diffs["dt_fusion"])  # new data, the stage changes ...
        from game.ui.theme import AEROSPACE_TELEMETRY_QSS as qss

        p.setStyleSheet(qss.replace("font-size: 12px", "font-size: 18px"))  # ... and the font grows (another DPI)
        for _ in range(8):
            app.processEvents()
        assert hdr.sectionSize(3) == 60  # the user's width is never overridden
        # a column the user did not touch still fits its heading after the same font change
        other = p._win_table
        _tab(p, app, 2)
        assert other.horizontalHeader().sectionSize(4) >= _need_independent(other, 4) + 8
    finally:
        p.close()


@pytest.mark.parametrize("name", list(CONDITIONS))
@pytest.mark.parametrize("scale", sorted(SCALES))
@pytest.mark.parametrize("width", WIDTHS)
def test_stage_line_wraps_and_keeps_the_height_its_text_needs(game_font, app, diffs, name, scale, width):
    from PySide6.QtGui import QFontMetrics

    p = _themed(app, diffs[name], SCALES[scale], width)
    try:
        _tab(p, app, 2)
        lbl = p._prop_tier_lbl
        tier = PROPULSION_TIERS[CONDITIONS[name][1]][0]
        assert lbl.text() == f"추진 기술 단계 · 실제 운임 미반영: {tier}" and lbl.wordWrap()
        need_h = lbl.heightForWidth(lbl.width())
        assert need_h > 0 and lbl.height() >= need_h and lbl.minimumHeight() >= need_h, (name, scale, width, lbl.height(), need_h)
        one_line = QFontMetrics(lbl.font()).lineSpacing()
        lines = round(need_h / one_line)
        text_w = QFontMetrics(lbl.font()).horizontalAdvance(lbl.text())
        if text_w > lbl.width():
            assert lines >= 2, (name, scale, width, text_w, lbl.width())  # wider than the line: it wrapped, it was not cut
        assert lbl.geometry().right() <= lbl.parentWidget().width() and lbl.geometry().bottom() <= lbl.parentWidget().height()
        assert lbl.toolTip() and "실제 화물 운임·결제액은 바뀌지 않습니다" in lbl.toolTip()
    finally:
        p.close()


def test_the_stage_line_of_the_longest_stage_wraps_where_its_text_is_wider_than_the_line(game_font, app, diffs):
    """At 150 % the longest stage is wider than a 360 px panel's line (and fits a 1024 px one): it wraps there, not here."""
    from PySide6.QtGui import QFontMetrics

    narrow = _themed(app, diffs["dt_fusion"], SCALES["150%"], 360)
    wide = _themed(app, diffs["dt_fusion"], SCALES["150%"], 1024)
    try:
        for p in (narrow, wide):
            _tab(p, app, 2)
        ln, lw = narrow._prop_tier_lbl, wide._prop_tier_lbl
        step = QFontMetrics(ln.font()).lineSpacing()
        text_w = QFontMetrics(ln.font()).horizontalAdvance(ln.text())
        assert text_w > ln.width() and ln.height() >= 2 * step - 2, (text_w, ln.width(), ln.height(), step)
        assert text_w <= lw.width() and lw.height() < 2 * step, (text_w, lw.width(), lw.height(), step)
    finally:
        narrow.close()
        wide.close()


def test_tooltips_keyboard_focus_and_tab_order_still_work(game_font, app, diffs):
    from game.ui.panels import market_logistics_panel as m
    from PySide6.QtCore import Qt

    p = _themed(app, diffs["none"], SCALES["125%"], 360)
    try:
        for attr, col, tab in HEADINGS:
            table = getattr(p, attr)
            tip = table.horizontalHeaderItem(col).toolTip()
            assert tip == (m.ROUTE_UNIT_TIP if attr == "_route_table" else m.REF_INDEX_TIP)
            assert table.focusPolicy() != Qt.FocusPolicy.NoFocus
        # Tab from the route table reaches the edge table (the headings did not take over the focus chain)
        _tab(p, app, 1)
        p.activateWindow()
        for _ in range(4):
            app.processEvents()
        p._route_table.setFocus()
        reached = []
        for _ in range(6):
            p.window().focusNextPrevChild(True)
            w = p.window().focusWidget()
            reached.append(w)
            if w is p._edge_table:
                break
        assert p._edge_table in reached
    finally:
        p.close()
