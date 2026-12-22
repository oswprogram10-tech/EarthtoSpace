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


def test_the_tab_fits_the_panel(monkeypatch):
    w = _window(monkeypatch, on=True)
    try:
        w.resize(1460, 900)
        w.show()
        _week(w, 112)
        insp = w.region_inspector
        insp.set_selected_region(_region(w, "mars_arcadia"))
        assert insp.arcadia_tab.bring_to_front()
        _window.app.processEvents()
        tab = insp.arcadia_tab
        assert tab.widget().minimumSizeHint().width() <= 400
    finally:
        w.close()
