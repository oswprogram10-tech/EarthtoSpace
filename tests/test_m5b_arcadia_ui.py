"""ETS-M5B-ARCADIA-R1: the "화성 보급(시험)" tab in the region window (offscreen). OFF: no tab at all; ON: only on the
2035 Arcadia base; every other region window, Shackleton included, keeps the same tabs and texts."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = Path(__file__).resolve().parents[1]
S2035 = str(ROOT / "data" / "scenario_2035.json")
TITLE = "화성 보급(시험)"
EUR = 2


def _window(monkeypatch, on: bool, scenario: str = S2035, player: int = EUR):
    pytest.importorskip("PySide6")
    import game.core.engine  # noqa: F401  (before game.space: a pre-existing import order quirk)
    from game.space import arcadia_flow as af
    from PySide6.QtWidgets import QApplication

    if on:
        monkeypatch.setenv(af.ENV_FLAG, "1")
    else:
        monkeypatch.delenv(af.ENV_FLAG, raising=False)
    _window.app = QApplication.instance() or QApplication([])
    from game.ui.main_window import MainWindow

    return MainWindow(scenario, player_country_id=player, start_worker=False)


def _week(w, n: int = 1):
    for _ in range(n):
        d = w.worker._execute_one_week(True, 1, EUR)
    w._on_state_diff(d)
    return d


def _region(w, code: str) -> int:
    return int(w.worker._core.state.region_code_to_idx[code])


def _all_tabs(insp) -> list[str]:
    return [insp._tabs.tabText(i) for i in range(insp._tabs.count())]


def _texts(insp) -> dict:
    tbl = lambda t: [[t.item(r, c).text() if t.item(r, c) else "" for c in range(t.columnCount())]
                     for r in range(t.rowCount())]
    t = insp._tabs
    return {"title": insp.title_text(), "overview": insp._overview_lbl.text(), "bldg": tbl(insp._bldg_table),
            "pop": tbl(insp._pop_table), "local": tbl(insp._local_table), "log": tbl(insp._log_table),
            "tabs": [t.tabText(i) for i in range(t.count()) if t.isTabVisible(i)]}


def test_off_has_no_tab(monkeypatch):
    w = _window(monkeypatch, on=False)
    try:
        d = _week(w)
        w.region_inspector.set_selected_region(_region(w, "mars_arcadia"))
        assert d.arcadia is None and w.region_inspector.arcadia_tab is None
        assert TITLE not in _all_tabs(w.region_inspector)
    finally:
        w.close()


def test_on_tab_only_on_arcadia_and_every_other_window_unchanged(monkeypatch):
    on = _window(monkeypatch, on=True)
    off = None
    try:
        _week(on, 2)
        off = _window(monkeypatch, on=False)
        _week(off, 2)
        a_insp, b_insp = on.region_inspector, off.region_inspector
        for code, r in sorted(on.worker._core.state.region_code_to_idx.items()):
            a_insp.set_selected_region(int(r))
            b_insp.set_selected_region(int(r))
            a, b = _texts(a_insp), _texts(b_insp)
            if code == "mars_arcadia":
                assert a_insp.arcadia_tab.shown and a["tabs"] == b["tabs"] + [TITLE]
                assert "8. 비용 원장" in a_insp.arcadia_tab.text()
                a["tabs"] = b["tabs"]
            else:
                assert not a_insp.arcadia_tab.shown and a_insp.arcadia_tab.text() == ""
            assert a == b, code
    finally:
        on.close()
        if off is not None:
            off.close()


def test_on_1957_never_shows_it(monkeypatch):
    w = _window(monkeypatch, on=True, scenario=str(ROOT / "data" / "scenario_1957.json"), player=0)
    try:
        d = w.worker._execute_one_week(True, 1, 0)
        w._on_state_diff(d)
        for r in w.worker._core.state.region_code_to_idx.values():
            w.region_inspector.set_selected_region(int(r))
            assert not w.region_inspector.arcadia_tab.shown
        assert d.arcadia is None
    finally:
        w.close()


def test_weekly_update_save_load_and_failed_load_in_the_tab(monkeypatch, tmp_path):
    from game.core.persistence import save_simulation

    w = _window(monkeypatch, on=True)
    import game.ui.main_window as mw

    warned = []
    monkeypatch.setattr(mw.QMessageBox, "warning", lambda *a, **k: warned.append(a[2]))  # the real dialog is modal
    try:
        insp = w.region_inspector
        insp.set_selected_region(_region(w, "mars_arcadia"))
        _week(w, 5)
        assert "최근 도착" not in insp.arcadia_tab.text()
        _week(w, 7)
        text = insp.arcadia_tab.text()
        assert "최근 도착" in text and "제때 출발" in text
        core = w.worker._core
        path = save_simulation(core, tmp_path / "w12.sgs")
        want = core.get_state_hash()

        bad = tmp_path / "cut.sgs"
        bad.write_bytes(path.read_bytes()[:200])
        assert w.worker._try_load(str(bad), EUR, 1) is None
        assert w.worker._core is core and core.get_state_hash() == want and insp.arcadia_tab.text() == text
        assert len(warned) == 1 and "현재 게임은 그대로 유지됩니다" in warned[0]

        assert w.worker._try_load(str(path), EUR, 1) == EUR
        assert w.worker._core is not core and w.worker._core.get_state_hash() == want
        _week(w)
        assert insp.arcadia_tab.shown and "이력 불완전" in insp.arcadia_tab.text()
    finally:
        w.close()


def _can_draw_korean() -> bool:
    from PySide6.QtGui import QFont, QFontMetrics

    font = QFont("Malgun Gothic")  # the first family of the game's own style (game/ui/theme.py)
    font.setPixelSize(12)
    return all(QFontMetrics(font).inFontUcs4(ord(ch)) for ch in "한0")


@pytest.fixture
def game_font():
    """The letters the real window draws with. Qt's offscreen platform on Windows sees no installed font: every letter
    is then an empty 12 px box ("0" and "i" as wide as "한") and the W112 tab asks for 546 px instead of 311. Load
    Malgun Gothic, the font of the real window, from the Windows font folder; no usable font is a failure, not a skip."""
    pytest.importorskip("PySide6")
    from PySide6.QtGui import QFontDatabase
    from PySide6.QtWidgets import QApplication

    _window.app = QApplication.instance() or QApplication([])
    added = []
    if not _can_draw_korean():
        folder = Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts"
        added = [QFontDatabase.addApplicationFont(str(folder / name)) for name in ("malgun.ttf", "malgunbd.ttf")
                 if (folder / name).is_file()]
    try:
        assert _can_draw_korean(), "no Korean font: the width of the tab cannot be measured (Linux: fonts-nanum)"
        yield
    finally:
        for font_id in added:
            if font_id >= 0:
                QFontDatabase.removeApplicationFont(font_id)


def _layout(w) -> dict:
    for _ in range(3):
        _window.app.processEvents()
    tab = w.region_inspector.arcadia_tab
    label = tab._lbl
    return {"panel": w._panel_host.width(), "view": tab.viewport().width(), "needs": tab.widget().minimumSizeHint().width(),
            "sideways": tab.horizontalScrollBar().maximum(), "down": tab.verticalScrollBar().maximum(),
            "content": tab.widget().height() - tab.viewport().height(),
            "text_cut": label.heightForWidth(label.width()) - label.height()}


def test_the_tab_fits_the_panel(monkeypatch, game_font):
    """The real window's conditions: its style, its 420 px panel, the W112 content, and what the player really sees."""
    w = _window(monkeypatch, on=True)
    from game.space import arcadia_flow as af  # after _window: the import order quirk noted there

    try:
        w.resize(1460, 900)
        w.show()
        _week(w, 112)
        insp = w.region_inspector
        insp.set_selected_region(_region(w, "mars_arcadia"))
        assert insp.arcadia_tab.bring_to_front()
        text = insp.arcadia_tab.text()
        for part in [f"<b>{n}. " for n in range(1, 9)] + ["유지</th>"] + [af.CLASS_KO[c] for c in
                                                                          (af.ON_TIME, af.WINDOW, af.CAPACITY)]:
            assert part in text, part  # every table, with the widest one (the store) and the three classes
        smallest = w.minimumSizeHint()
        for size in ((1460, 900), (smallest.width(), smallest.height())):
            w.resize(*size)
            got = _layout(w)
            assert got["panel"] == 420 and 300 < got["view"] < 420, (size, got)
            assert got["needs"] <= got["view"] and got["sideways"] == 0, (size, got)  # nothing to the right
            assert got["down"] == got["content"] > 0 and got["text_cut"] <= 0, (size, got)  # the rest is below, whole
    finally:
        w.close()


def test_the_width_check_sees_a_row_that_does_not_wrap(monkeypatch, game_font):
    w = _window(monkeypatch, on=True)
    try:
        w.resize(1460, 900)
        w.show()
        _week(w)
        insp = w.region_inspector
        insp.set_selected_region(_region(w, "mars_arcadia"))
        assert insp.arcadia_tab.bring_to_front() and _layout(w)["sideways"] == 0
        insp.arcadia_tab._lbl.setText("&nbsp;".join(["비축"] * 40))
        got = _layout(w)
        assert got["needs"] > got["view"] and got["sideways"] > 0, got
    finally:
        w.close()
