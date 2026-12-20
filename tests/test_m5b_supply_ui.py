"""ETS-M5B-SHACKLETON-SUPPLY-R1: the supply tab in the region window (offscreen). OFF: no tab at all; ON: the tab only
on the 2035 Shackleton base, Earth and other bodies keep exactly the same tabs and texts."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = Path(__file__).resolve().parents[1]
S2035 = str(ROOT / "data" / "scenario_2035.json")


def _app():
    pytest.importorskip("PySide6")
    from PySide6.QtWidgets import QApplication

    return QApplication.instance() or QApplication([])


def _window(monkeypatch, on: bool, scenario: str = S2035):
    # R2: import the engine before game.space (game.space.leases <-> game.core.engine is circular when game.space is
    # imported first, a pre-existing quirk); without this the file failed when run on its own.
    import game.core.engine  # noqa: F401
    from game.space import supply_readiness as sr

    if on:
        monkeypatch.setenv(sr.ENV_FLAG, "1")
    else:
        monkeypatch.delenv(sr.ENV_FLAG, raising=False)
    _app()
    from game.ui.main_window import MainWindow

    return MainWindow(scenario, player_country_id=0, start_worker=False)


def _tabs(insp) -> list[tuple[str, bool]]:
    t = insp._tabs
    return [(t.tabText(i), t.isTabVisible(i)) for i in range(t.count())]


def _visible(insp) -> list[str]:
    return [name for name, vis in _tabs(insp) if vis]


def _region(w, code: str) -> int:
    return int(w.worker._core.state.region_code_to_idx[code])


def _texts(insp) -> dict:
    tbl = lambda t: [[t.item(r, c).text() if t.item(r, c) else "" for c in range(t.columnCount())]
                     for r in range(t.rowCount())]
    return {"title": insp.title_text(), "overview": insp._overview_lbl.text(), "bldg": tbl(insp._bldg_table),
            "pop": tbl(insp._pop_table), "local": tbl(insp._local_table), "log": tbl(insp._log_table),
            "tabs": _visible(insp), "strip": insp.space_strip_visible}


def test_off_has_no_supply_tab(monkeypatch):
    w = _window(monkeypatch, on=False)
    try:
        insp = w.region_inspector
        assert all(name != "보급(시험)" for name, _ in _tabs(insp))
        assert w.current_diff is None or w.current_diff.supply is None
        diff = w.worker._execute_one_week(True, 1, 0)
        assert diff.supply is None
        w._on_state_diff(diff)
        insp.set_selected_region(_region(w, "luna_shackleton"))
        assert not insp.supply_tab_visible() and insp.supply_text() == ""
    finally:
        w.close()


def test_on_tab_only_on_shackleton_and_other_windows_unchanged(monkeypatch):
    on = _window(monkeypatch, on=True)
    off = None
    try:
        d_on = on.worker._execute_one_week(True, 1, 0)
        on._on_state_diff(d_on)
        insp = on.region_inspector
        shk = _region(on, "luna_shackleton")
        insp.set_selected_region(shk)
        assert insp.supply_tab_visible() and insp.show_supply_tab()
        txt = insp.supply_text()
        assert "달 남극 섀클턴 기지" in txt and "가공 식품" in txt and "산소(O2)" in txt and "정제수(H2O)" in txt
        assert "운송 중인 화물은 지금 비축에 더하지 않습니다" in txt and "근거 시점" in txt

        off = _window(monkeypatch, on=False)
        d_off = off.worker._execute_one_week(True, 1, 0)
        off._on_state_diff(d_off)
        for code in ("earth_usa_ksc", "luna_tranquillitatis", "mars_arcadia", "earth_leo_hub", "luna_shackleton"):
            if code not in on.worker._core.state.region_code_to_idx:
                continue
            r = _region(on, code)
            insp.set_selected_region(r)
            off.region_inspector.set_selected_region(r)
            a, b = _texts(insp), _texts(off.region_inspector)
            if code == "luna_shackleton":
                assert a["tabs"] == b["tabs"] + ["보급(시험)"]
                a["tabs"] = b["tabs"]
            else:
                assert not insp.supply_tab_visible()
            assert a == b, code
    finally:
        on.close()
        if off is not None:
            off.close()


def test_on_1957_never_shows_the_tab(monkeypatch):
    w = _window(monkeypatch, on=True, scenario=str(ROOT / "data" / "scenario_1957.json"))
    try:
        d = w.worker._execute_one_week(True, 1, 0)
        assert d.supply is None
        w._on_state_diff(d)
        w.region_inspector.set_selected_region(_region(w, "luna_shackleton"))
        assert not w.region_inspector.supply_tab_visible()
    finally:
        w.close()


def test_weekly_updates_turn_arrival_into_receipt_in_the_tab(monkeypatch):
    w = _window(monkeypatch, on=True)
    try:
        insp = w.region_inspector
        insp.set_selected_region(_region(w, "luna_shackleton"))
        seen = {}
        for _ in range(7):
            d = w.worker._execute_one_week(True, 1, 0)
            w._on_state_diff(d)
            seen[int(d.tick.week)] = insp.supply_text()
        assert "다음 알려진 도착: 화물 #13" in seen[1] and "모호" in seen[1]
        assert "화물 #13 원장 화물량 293.0단위: 실제 입고(원장)" in seen[2] and "전량(넘침 불가 확인)" in seen[2]
        assert "화물 #47" in seen[3] and "발사 창 대기" in seen[3]
        assert "다음 알려진 도착: 화물 #47" in seen[5]
        assert "화물 #47 원장 화물량 454.5단위: 실제 입고(원장)" in seen[6] and "가공식품 비축 추세 기준 약" in seen[6]
    finally:
        w.close()
