"""ETS-M44 ideology diplomacy in the real window (offscreen Qt, the game's own entry point and worker): the treaty
tab shows the very record the AI answers with, the unconnected actions (mediation included) are listed, nothing
widens the tab, and the session saves and resumes through the worker. SYNTHETIC leaders (test profile)."""

from __future__ import annotations

import json
import time

import pytest

import game.core  # noqa: F401
from game.diplomacy import ideology_diplomacy as ID
from game.diplomacy import treaties as T
from game.economy import farm_pilot as F
from game.politics import pol21 as P21

S1836 = "data/scenario_1836.json"
PRU = 4


@pytest.fixture(autouse=True)
def _no_env(monkeypatch):
    for k in (T.ENV_FLAG, F.ENV_FLAG, ID.ENV_FLAG, P21.ENV_FLAG, P21.ENV_PROFILE):
        monkeypatch.delenv(k, raising=False)


def _window(monkeypatch, tmp_path):
    pytest.importorskip("PySide6")
    from PySide6.QtWidgets import QApplication

    QApplication.instance() or QApplication([])
    prof = tmp_path / "synthetic_leaders.json"
    prof.write_text(json.dumps({"pol21_profile": 1, "leader": {
        "PRU": {"ig_landowners": "ideo.traditional_conservatism"},
        "FRA": {"ig_landowners": "ideo.classical_liberalism"}}}), encoding="utf-8")
    for k, v in ((T.ENV_FLAG, "1"), (P21.ENV_FLAG, "1"), (P21.ENV_PROFILE, str(prof)), (ID.ENV_FLAG, "1")):
        monkeypatch.setenv(k, v)
    from game.ui.main_window import MainWindow

    return MainWindow(S1836, player_country_id=PRU, start_worker=False)


def _wait(app, cond, secs=60.0):
    t = time.monotonic()
    while not cond():
        app.processEvents()
        if time.monotonic() - t > secs:
            raise AssertionError("timed out waiting for the worker")
        time.sleep(0.02)


def _select_treaty(pp, tid: int) -> None:
    for r in range(pp._treaty_table.rowCount()):
        it = pp._treaty_table.item(r, 0)
        if it is not None and it.data(256) == tid:
            pp._treaty_table.selectRow(r)
            pp._treaty_table.setCurrentCell(r, 0)
            return
    raise AssertionError(f"treaty {tid} not in the table")


def test_real_window_tab_shows_the_ai_record_and_save_resume(monkeypatch, tmp_path):
    from PySide6.QtWidgets import QApplication

    w = _window(monkeypatch, tmp_path)
    app = QApplication.instance()
    try:
        worker, pp = w.worker, w.politics_panel
        st = worker._core.state
        assert ID.is_on(st) and st.country_idx_to_code[PRU] == "PRU"
        fra = list(st.country_idx_to_code).index("FRA")

        def week():
            diff = worker._execute_one_week(True, 1, PRU)
            w._on_state_diff(diff)
            return diff

        diff = week()
        w.show()
        w.switch_panel(3)
        pp._tabs.setCurrentIndex(pp._treaty_tab_index)
        tv = diff.politics.treaties
        iv = tv.ideology
        assert iv is not None
        info = pp._treaty_ideo_info_lbl.text()
        assert pp._treaty_ideo_info_lbl.isVisibleTo(pp) and "중재: 엔진에 분쟁·중재 객체가 없고" in info
        assert "방위동맹(정본 배율 1): 미연결" in info and "비공개 이념 분포" in info
        # proposal preview: FRA's own evaluation of our proposal, the same record its AI will use
        i = pp._treaty_partner_combo.findData(fra)
        pp._treaty_partner_combo.setCurrentIndex(i)
        prev = iv.proposal(fra, PRU)
        assert prev.ideology_status == ID.MEASURED and prev.d is not None
        assert prev.text() in pp._treaty_partner_ideo_lbl.text()
        pp._treaty_delay_spin.setValue(1)
        pp._treaty_duration_spin.setValue(20)
        assert pp._treaty_propose_btn.isEnabled()
        pp._treaty_propose_btn.click()
        diff = week()  # proposed this week; FRA's AI answers next week
        tv = diff.politics.treaties
        t = next(x for x in tv.treaties if x.status == T.PROPOSED)
        rec = tv.ideology.treaty(fra, t.treaty_id)
        assert rec.decision in (ID.SIGN, ID.DECLINE)
        _select_treaty(pp, t.treaty_id)
        shown = pp._treaty_ideo_lbl.text()
        assert pp._treaty_ideo_lbl.isVisibleTo(pp) and rec.text() in shown and "FRA의 서명 평가" in shown
        # nothing in the ideology texts widens the tab: no horizontal scrolling at the default text size
        for _ in range(3):
            app.processEvents()
        area = pp._treaty_scroll
        assert area.widget().minimumSizeHint().width() <= area.viewport().width()
        diff = week()  # FRA's AI answered with the record's decision
        row = next(x for x in st.m44_treaty["treaties"] if x["id"] == t.treaty_id)
        assert row["status"] == (T.SIGNED if rec.decision == ID.SIGN else T.REJECTED)
        # save and resume through the worker's own loop, in the combined envelope
        path = tmp_path / "ideo.sav"
        saved, loaded = [], []
        worker.save_finished.connect(saved.append)
        worker.load_finished.connect(loaded.append)
        worker.start()
        worker.request_save(path)
        _wait(app, lambda: bool(saved))
        h = worker._core.state.compute_state_hash()
        worker.request_load(path)
        _wait(app, lambda: bool(loaded))
        worker.stop()
        st = worker._core.state
        assert st.compute_state_hash() == h and ID.is_on(st) and worker._core.player_country_id == PRU
        diff = week()
        assert diff.politics.treaties.ideology is not None
        assert pp._treaty_ideo_info_lbl.isVisibleTo(pp)
    finally:
        w.close()


def test_treaty_pilot_alone_hides_the_ideology_texts(monkeypatch):
    pytest.importorskip("PySide6")
    from PySide6.QtWidgets import QApplication

    QApplication.instance() or QApplication([])
    monkeypatch.setenv(T.ENV_FLAG, "1")
    from game.ui.main_window import MainWindow

    w = MainWindow(S1836, player_country_id=PRU, start_worker=False)
    try:
        w._on_state_diff(w.worker._execute_one_week(True, 1, PRU))
        w.show()
        pp = w.politics_panel
        pp._tabs.setCurrentIndex(pp._treaty_tab_index)
        assert not ID.is_on(w.worker._core.state)
        for lbl in (pp._treaty_ideo_info_lbl, pp._treaty_ideo_lbl, pp._treaty_partner_ideo_lbl):
            assert not lbl.isVisibleTo(pp)
    finally:
        w.close()
