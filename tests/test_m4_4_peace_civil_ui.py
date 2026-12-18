"""ETS-M44 peace agreement (civil implementation) in the real window (offscreen Qt, the game's own entry point and
worker): the treaty list shows it with the shared action buttons and reasons, the read-only detail separates legal
sovereignty / de facto control / temporary civil administration, and it saves and resumes through the worker.
SYNTHETIC terms; the other party's steps are given as commands (the AI never answers a peace agreement)."""

from __future__ import annotations

import time

import numpy as np
import pytest

import game.core  # noqa: F401
from game.core.commands import ProposePeaceAgreementCommand, TreatyActionCommand
from game.diplomacy import peace_civil as PC
from game.diplomacy import treaties as T
from game.economy import farm_pilot as F

S1836 = "data/scenario_1836.json"
PRU = 4


@pytest.fixture(autouse=True)
def _no_env(monkeypatch):
    for k in (T.ENV_FLAG, F.ENV_FLAG, "ETS_POL21_EXPERIMENT", "ETS_POL21_PROFILE"):
        monkeypatch.delenv(k, raising=False)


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


def test_real_window_peace_agreement_detail_buttons_and_save_resume(monkeypatch, tmp_path):
    pytest.importorskip("PySide6")
    from PySide6.QtWidgets import QApplication

    QApplication.instance() or QApplication([])
    monkeypatch.setenv(T.ENV_FLAG, "1")
    from game.ui.main_window import MainWindow

    w = MainWindow(S1836, player_country_id=PRU, start_worker=False)
    app = QApplication.instance()
    try:
        worker, pp = w.worker, w.politics_panel
        st = worker._core.state
        assert st.country_idx_to_code[PRU] == "PRU"
        fra = list(st.country_idx_to_code).index("FRA")
        pr_pop = np.asarray(st.pop_region_id)[np.asarray(st.pop_size) > 0]
        fr = next(int(r) for r in np.nonzero(np.asarray(st.region_owner_country_id) == fra)[0] if r in pr_pop)
        pr = next(int(r) for r in np.nonzero(np.asarray(st.region_owner_country_id) == PRU)[0] if r in pr_pop)

        def week(cmds=()):
            worker._core.enqueue_commands(list(cmds))
            diff = worker._execute_one_week(True, 1, PRU)
            w._on_state_diff(diff)
            return diff

        week()
        w.show()
        w.switch_panel(3)
        pp._tabs.setCurrentIndex(pp._treaty_tab_index)
        week([ProposePeaceAgreementCommand(
            country_id=PRU, partner_country_id=fra, entry_delay_weeks=1, duration_weeks=16, reparation_payer_id=fra,
            reparation_amount=500.0, reparation_count=2, reparation_interval_weeks=4, grant_funder_id=PRU,
            grant_region_ids=(fr, pr), grant_weekly=20.0, grant_weeks=4, admin_country_id=PRU,
            admin_region_ids=(fr,))])
        t = st.m44_treaty["treaties"][-1]
        tid = t["id"]
        assert t["type"] == T.TREATY_TYPE_PEACE
        _select_treaty(pp, tid)
        assert "평화협정(민간 이행)" in pp._treaty_table.item(pp._treaty_table.currentRow(), 1).text()
        assert pp._peace_lbl.isVisibleTo(pp) and "1회차 발효 예약 후 결정: 지급 예정" in pp._peace_lbl.text()
        assert pp._treaty_buttons["withdraw"].isEnabled() and not pp._treaty_buttons["ratify"].isEnabled()
        week([TreatyActionCommand(country_id=fra, treaty_id=tid, action="sign")])
        _select_treaty(pp, tid)
        assert pp._treaty_buttons["ratify"].isEnabled()
        pp._treaty_buttons["ratify"].click()  # the player's own step through the screen
        week([TreatyActionCommand(country_id=fra, treaty_id=tid, action="ratify")])
        assert t["status"] == T.RATIFIED
        while t["status"] != T.IN_FORCE:
            week()
        week()
        _select_treaty(pp, tid)
        text = pp._peace_lbl.text()
        assert "법적 주권 FRA · 사실상 통제 FRA (점령 모델 없음" in text and "임시 민간 행정 PRU 임시 민간 행정 유효" in text
        assert "기한 내 지급" in text and "민간 복구 지원금 지급" in text
        assert not pp._treaty_buttons["terminate"].isEnabled()
        assert T.REASON_KO["M44P_NO_UNILATERAL_END"] in pp._treaty_reason_lbl.text()
        for _ in range(3):
            app.processEvents()
        area = pp._treaty_scroll
        assert area.widget().minimumSizeHint().width() <= area.viewport().width()  # the detail never widens the tab
        # save and resume through the worker's own loop: nothing is paid twice
        n_led = len(st.m44_treaty[PC.KEY]["ledger"])
        path = tmp_path / "peace.sav"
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
        assert st.compute_state_hash() == h and len(st.m44_treaty[PC.KEY]["ledger"]) == n_led
        t = next(x for x in st.m44_treaty["treaties"] if x["id"] == tid)
        while t["status"] == T.IN_FORCE:
            week()
        a = PC._agreement(st, tid)
        assert [c["status"] for c in a["contracts"]] == [PC.PAID, PC.PAID]
        pays = [r["contract"] for r in st.m44_treaty[PC.KEY]["ledger"] if r["event"] == "PAYMENT"]
        assert pays == [0, 1]
        grants = [r for r in st.m44_treaty[PC.KEY]["ledger"] if r["event"] == "GRANT"]
        assert len(grants) == 4 * 2 and len({(r["week"], r["region_uid"]) for r in grants}) == 8
        assert T.errors(st) == []
    finally:
        w.close()
