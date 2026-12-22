"""ETS-M46-R2-23 (follow-up): the region window's other scrolled text tabs use the same sizing as the resource tab.

Relief procurement (M4-5 pilot, two wrapped texts: the current order above the controls, the history below them) and
supply (M5B pilot, one text) take their full height at once on every text change, without any queued Qt event being
processed, shrink back for a shorter text, and a small tab scrolls to the last line. Offscreen Qt; the texts are the
pilots' own, plus long multi-line texts put in their place to test the sizing alone.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parents[1]

SHORT = "구호 상태: 발주 없음"
LONG = "<br>".join(f"<b>긴 줄 {i}</b> — " + "여러 번 줄바꿈되는 아주 긴 안내 문구입니다 " * 5 for i in range(6))
MID = "<br>".join(f"발주 {i}: 곡물 3,000 · 출고 대기 · 배급 용량 1,000" for i in range(3))


def _app():
    pytest.importorskip("PySide6")
    from PySide6.QtWidgets import QApplication

    return QApplication.instance() or QApplication([])


def _fits(fit) -> list[str]:
    """Problems of every label of one tab, measured right now (no event processed since the change)."""
    sc = fit._scroll
    bad = []
    for lb in fit.labels:
        need = fit.needed_height_now(lb) if lb.text() else 0
        if lb.height() < need:
            bad.append(f"{lb.objectName()}: {lb.height()} < {need}")
    last = fit.labels[-1]
    bottom = last.geometry().bottom() + 1 + sc.widget().layout().contentsMargins().bottom()
    if sc.verticalScrollBar().maximum() + sc.viewport().height() < bottom:
        bad.append(f"last line {bottom} beyond reach {sc.verticalScrollBar().maximum()}+{sc.viewport().height()}")
    return bad


def _relief_window(monkeypatch):
    import game.core.engine  # noqa: F401
    from game.economy import relief_pilot as R

    monkeypatch.setenv(R.ENV_FLAG, "1")
    app = _app()
    from game.ui.main_window import MainWindow

    w = MainWindow(str(ROOT / "data" / "scenario_1836.json"), player_country_id=4, start_worker=False)
    w.show()
    w._on_state_diff(w.worker.request_initial_snapshot())
    app.processEvents()
    return w, list(w.worker._core.state.region_idx_to_code).index(R.DISASTER_REGION_CODE)


@pytest.mark.parametrize("tab_height", [0, 200, 150])
def test_relief_tab_both_texts_take_their_height_at_once(monkeypatch, tab_height):
    from game.ui.panels import region_inspector as ri_mod

    w, posen = _relief_window(monkeypatch)
    try:
        ri = w.region_inspector
        ri._tabs.setCurrentIndex(ri._relief_tab_index)
        if tab_height:
            ri._tabs.setFixedHeight(tab_height)
        _app().processEvents()
        ri.set_selected_region(posen)  # the pilot's own texts
        assert ri.relief_tab_visible() and "홍수 예보" in ri.relief_text()
        assert _fits(ri._relief_fit) == []
        seq = [(SHORT, ""), (LONG, MID), (SHORT, ""), (MID, LONG), (LONG, LONG), (SHORT, MID)]
        heights = []
        for cur, hist in seq:
            monkeypatch.setattr(ri_mod, "relief_status_text", lambda *a, t=cur: t)
            monkeypatch.setattr(ri_mod, "relief_history_text", lambda *a, t=hist: t)
            ri.set_selected_region(posen)
            assert _fits(ri._relief_fit) == [], (cur[:10], hist[:10])
            heights.append((ri._relief_lbl.height(), ri._relief_hist_lbl.height()))
        assert heights[0][0] == heights[2][0] < heights[1][0]  # grows and shrinks back
        if tab_height == 150:
            assert ri._relief_scroll.verticalScrollBar().maximum() > 0  # the small tab scrolls
    finally:
        w.close()


def test_relief_tab_real_texts_over_many_regions_without_events(monkeypatch):
    w, _ = _relief_window(monkeypatch)
    try:
        ri = w.region_inspector
        ri._tabs.setCurrentIndex(ri._relief_tab_index)
        ri._tabs.setFixedHeight(180)
        _app().processEvents()
        st = w.worker._core.state
        rows = [r for r in range(st.region_id.shape[0]) if int(st.region_owner_country_id[r]) == 4][:15]
        for r in rows:
            ri.set_selected_region(r)
            assert _fits(ri._relief_fit) == [], r
    finally:
        w.close()


def _supply_window(monkeypatch):
    import game.core.engine  # noqa: F401
    from game.space import supply_readiness as sr

    monkeypatch.setenv(sr.ENV_FLAG, "1")
    app = _app()
    from game.ui.main_window import MainWindow

    w = MainWindow(str(ROOT / "data" / "scenario_2035.json"), player_country_id=0, start_worker=False)
    w.show()
    w._on_state_diff(w.worker._execute_one_week(True, 1, 0))
    app.processEvents()
    return w, int(w.worker._core.state.region_code_to_idx["luna_shackleton"])


@pytest.mark.parametrize("tab_height", [0, 150])
def test_supply_tab_text_takes_its_height_at_once(monkeypatch, tab_height):
    from game.space import supply_readiness as sr

    w, shk = _supply_window(monkeypatch)
    try:
        insp = w.region_inspector
        insp.set_selected_region(shk)
        assert insp.supply_tab_visible() and insp._supply_fit is not None
        insp._tabs.setCurrentIndex(insp._supply_tab_index)
        if tab_height:
            insp._tabs.setFixedHeight(tab_height)
        _app().processEvents()
        insp.set_selected_region(shk)  # the pilot's own text
        assert "달 남극 섀클턴 기지" in insp.supply_text() and _fits(insp._supply_fit) == []
        heights = []
        for text in (SHORT, LONG, SHORT, MID, LONG):
            monkeypatch.setattr(sr, "panel_html", lambda *a, t=text: t)
            insp.set_selected_region(shk)
            assert _fits(insp._supply_fit) == [], text[:10]
            heights.append(insp._supply_lbl.height())
        assert heights[0] == heights[2] < heights[3] < heights[1] == heights[4]
        if tab_height:
            assert insp._supply_fit._scroll.verticalScrollBar().maximum() > 0  # the small tab scrolls (LONG)
    finally:
        w.close()


def test_supply_tab_off_has_no_fit_and_resource_tab_still_fits(monkeypatch):
    from game.space import supply_readiness as sr

    monkeypatch.delenv(sr.ENV_FLAG, raising=False)
    _app()
    from game.ui.main_window import MainWindow

    w = MainWindow(str(ROOT / "data" / "scenario_2035.json"), player_country_id=0, start_worker=False)
    try:
        insp = w.region_inspector
        assert insp._supply_fit is None and insp._supply_lbl is None
        assert insp._resources_fit.labels == (insp._resources_lbl,)
        assert insp._relief_fit.labels == (insp._relief_lbl, insp._relief_hist_lbl)
    finally:
        w.close()
