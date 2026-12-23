"""ETS-FREIGHT-R3-MEANINGFUL-WRAP: a wrapped stage line never leaves an orphan like "6+)" on its last line.

Native Windows review of R2 (92880528): the stage lines no longer clip (48/48), but in 8 of 48 cases the label "(Era 6+)" broke
inside the parenthetical and "6+)" stood alone on the last line (100 % at four sizes, and 125/150 % at the window minimum
1234 x 450 and at 1280 x 640). The break is allowed at the space in "(Era 6+)". The label now draws the spaces INSIDE parentheses as
no-break spaces, so the whole "(Era 6+)" moves down together; ``text()`` and the accessible name stay the plain text (normal
spaces), the previous header fitting, user resizing, height and overflow rules are untouched. Display only.
"""

from __future__ import annotations

import os
import re
import sys
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests"))

from test_m5b_arcadia_ui import game_font  # noqa: E402,F401
from test_m5c_civil_freight_ui_clip import SCALES, _tab, _themed  # noqa: E402
from test_m5c_civil_freight_ui_truth import CONDITIONS, PROPULSION_TIERS, USA, _run  # noqa: E402

from game.core.state_diff import build_state_diff  # noqa: E402

NBSP = "\u00a0"
ERA = re.compile(r"\(Era[^)]*\)")
LABEL_WIDTHS = (316, 328)  # the label's width in a 360 px panel without / with the scroll bar (328 - 12)
HOSTS = {316: 348, 328: 360}  # host width that gives those label widths in the test harness (32 px of margins)


@pytest.fixture(scope="module")
def app():
    pytest.importorskip("PySide6")
    from PySide6.QtWidgets import QApplication

    return QApplication.instance() or QApplication([])


@pytest.fixture(scope="module")
def diffs():
    return {name: build_state_diff(_run(flag, 2), player_country_id=USA) for name, (flag, _t) in CONDITIONS.items()}


def _lines(text: str, font, width: int) -> list[str]:
    """The lines Qt breaks ``text`` into at ``width`` px (word wrap), as a list of strings."""
    from PySide6.QtGui import QTextLayout, QTextOption

    lay = QTextLayout(text, font)
    opt = QTextOption()
    opt.setWrapMode(QTextOption.WrapMode.WordWrap)
    lay.setTextOption(opt)
    lay.beginLayout()
    out: list[str] = []
    while True:
        ln = lay.createLine()
        if not ln.isValid():
            break
        ln.setLineWidth(width)
        out.append(text[ln.textStart() : ln.textStart() + ln.textLength()].rstrip())
    lay.endLayout()
    return out


def _split_parenthetical(lines: list[str]) -> bool:
    """True when some "(Era ...)" is cut across lines, or a line starts with the tail of one ("6+)")."""
    joined = " ".join(l.replace(NBSP, " ") for l in lines)
    for m in ERA.finditer(joined):
        if not any(m.group(0) in l.replace(NBSP, " ") for l in lines):
            return True
    return any(re.match(r"^[^\s(]*\)", l.replace(NBSP, " ")) for l in lines[1:])


def _tier(name: str) -> str:
    return PROPULSION_TIERS[CONDITIONS[name][1]][0]


# ------------------------------------------------------------------------------------------- text preservation
def test_the_helper_changes_only_spaces_inside_parentheses():
    from game.ui.panels.market_logistics_panel import keep_parentheticals_together as keep

    s = "추진 기술 단계 · 실제 운임 미반영: D-He3 핵융합 토치 (Era 6+)"
    out = keep(s)
    assert out == "추진 기술 단계 · 실제 운임 미반영: D-He3 핵융합 토치 (Era" + NBSP + "6+)"
    assert out.replace(NBSP, " ") == s and len(out) == len(s)
    assert keep("no parenthesis here") == "no parenthesis here" and keep("(a b) c (d e)") == f"(a{NBSP}b) c (d{NBSP}e)"
    for name in CONDITIONS:  # every stage name of the game keeps its letters
        t = f"추진 기술 단계 · 실제 운임 미반영: {_tier(name)}"
        assert keep(t).replace(NBSP, " ") == t


@pytest.mark.parametrize("name", list(CONDITIONS))
def test_text_name_and_meaning_are_unchanged(game_font, app, diffs, name):
    from PySide6.QtGui import QAccessible

    p = _themed(app, diffs[name], SCALES["100%"], 360)
    try:
        _tab(p, app, 2)
        lbl = p._prop_tier_lbl
        plain = f"추진 기술 단계 · 실제 운임 미반영: {_tier(name)}"
        assert lbl.text() == plain  # what callers and the R1/R2 tests read: normal spaces, exactly as before
        assert lbl.displayed_text().replace(NBSP, " ") == plain  # what is drawn: same letters
        assert lbl.accessibleName() == plain  # the accessible name has normal spaces
        iface = QAccessible.queryAccessibleInterface(lbl)
        assert iface is not None and iface.text(QAccessible.Text.Name) == plain
        assert lbl.wordWrap() and "실제 화물 운임·결제액은 바뀌지 않습니다" in lbl.toolTip()
    finally:
        p.close()


# ---------------------------------------------------------------------------------------- no orphan, any width
@pytest.mark.parametrize("scale", sorted(SCALES))
def test_no_parenthetical_is_ever_split_at_any_label_width(game_font, app, diffs, scale):
    """Every width from 150 to 520 px (the two review widths 316 and 328 are inside it), all four stages, the real label font."""
    p = _themed(app, diffs["dt_fusion"], SCALES[scale], 360)
    try:
        _tab(p, app, 2)
        font = p._prop_tier_lbl.font()
        bad_plain = 0
        for name in CONDITIONS:
            plain = f"추진 기술 단계 · 실제 운임 미반영: {_tier(name)}"
            from game.ui.panels.market_logistics_panel import keep_parentheticals_together as keep

            shown = keep(plain)
            for w in range(150, 521):
                lines = _lines(shown, font, w)
                assert not _split_parenthetical(lines), (name, scale, w, lines)
                assert lines[-1].replace(NBSP, " ") != "6+)"
                bad_plain += _split_parenthetical(_lines(plain, font, w))
        assert bad_plain > 0  # the check is real: the plain text does leave a tail like "6+)" at some widths
    finally:
        p.close()


@pytest.mark.parametrize("scale", sorted(SCALES))
@pytest.mark.parametrize("label_w", LABEL_WIDTHS)
@pytest.mark.parametrize("name", list(CONDITIONS))
def test_the_final_line_at_the_review_widths_keeps_the_whole_parenthetical(game_font, app, diffs, name, label_w, scale):
    p = _themed(app, diffs[name], SCALES[scale], HOSTS[label_w])
    try:
        _tab(p, app, 2)
        lbl = p._prop_tier_lbl
        assert lbl.contentsRect().width() == label_w, (lbl.contentsRect().width(), label_w)
        lines = _lines(lbl.displayed_text(), lbl.font(), label_w)
        era = ERA.search(_tier(name)).group(0)
        assert any(era in l.replace(NBSP, " ") for l in lines)  # the whole "(Era n)" is on one line
        assert not _split_parenthetical(lines) and lines[-1].replace(NBSP, " ") != "6+)"
        # vertical height and overflow are the R2 rules, unchanged: the label is as tall as its text needs and stays inside its page
        need = lbl.heightForWidth(lbl.width())
        assert lbl.height() >= need and lbl.minimumHeight() >= need
        assert lbl.geometry().right() <= lbl.parentWidget().width() and lbl.geometry().bottom() <= lbl.parentWidget().height()
    finally:
        p.close()


# ------------------------------------------------------------------------------- the real window, minimum and 1280 x 640
@pytest.mark.parametrize("size", ["minimum", "1280x640"])
def test_in_the_real_window_at_the_minimum_and_1280x640_no_stage_line_is_split(game_font, app, size):
    import game.core.engine  # noqa: F401
    from game.ui.main_window import MainWindow

    w = MainWindow(str(ROOT / "data" / "scenario_2035.json"), player_country_id=USA, start_worker=False)
    try:
        w.show()
        m = w.minimumSizeHint()
        w.resize(m.width(), m.height()) if size == "minimum" else w.resize(1280, 640)
        st = w.worker._core.state
        seen_split = []
        for name, (flag, _tier_idx) in CONDITIONS.items():
            for f in (9, 13, 16):
                st.country_tech_owned[USA, f] = 0
            if flag is not None:
                st.country_tech_owned[USA, flag] = 1
            w._on_state_diff(w.worker._execute_one_week(True, 1, USA))
            w.switch_panel(2)
            from PySide6.QtWidgets import QTabWidget

            w.market_panel.findChild(QTabWidget).setCurrentIndex(2)
            for _ in range(6):
                app.processEvents()
            lbl = w.market_panel._prop_tier_lbl
            assert lbl.text() == f"추진 기술 단계 · 실제 운임 미반영: {_tier(name)}"
            width = lbl.contentsRect().width()
            lines = _lines(lbl.displayed_text(), lbl.font(), width)
            seen_split.append(_split_parenthetical(lines))
            assert lbl.height() >= lbl.heightForWidth(lbl.width())  # the R2 height rule still holds
            page = w._panel_stack.currentWidget()
            assert lbl.mapTo(page.viewport(), lbl.rect().bottomRight()).x() <= page.viewport().width() + 1 or page.horizontalScrollBar().maximum() > 0
        assert not any(seen_split)
    finally:
        w.close()
