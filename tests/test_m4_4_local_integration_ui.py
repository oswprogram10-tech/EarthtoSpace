"""ETS-M44 local integration in the real window (offscreen Qt, the game's own entry point and worker): with the
political experiment, the civil block, the treaty pilot and the ideology switch on together, the politics screen
shows both test tabs; the treaty tab shows the ideology evaluation (the record the AI reads) for a trade proposal and
the civil implementation detail, without an ideology evaluation, for a peace agreement; the session saves and
resumes through the worker as the combined kind. SYNTHETIC terms; no real 1836 data is claimed."""

from __future__ import annotations

import time

import msgpack
import numpy as np
import pytest
import zstandard as zstd

import game.core  # noqa: F401
from game.core import experiment_save as XS
from game.core.commands import ProposePeaceAgreementCommand, ProposeTreatyCommand
from game.diplomacy import ideology_diplomacy as ID
from game.diplomacy import treaties as T
from game.economy import farm_pilot as F
from game.politics import civil_transition as CT
from game.politics import pol21 as P21

S1836 = "data/scenario_1836.json"
PRU = 4


@pytest.fixture(autouse=True)
def _no_env(monkeypatch):
    for k in (T.ENV_FLAG, F.ENV_FLAG, ID.ENV_FLAG, P21.ENV_FLAG, P21.ENV_PROFILE, CT.ENV_FLAG, CT.ENV_EXPIRY_AUDIT):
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


def test_real_window_combined_session_tabs_records_and_save_resume(monkeypatch, tmp_path):
    pytest.importorskip("PySide6")
    from PySide6.QtWidgets import QApplication

    QApplication.instance() or QApplication([])
    for k in (P21.ENV_FLAG, CT.ENV_FLAG, T.ENV_FLAG, ID.ENV_FLAG):
        monkeypatch.setenv(k, "1")
    from game.ui.main_window import MainWindow

    w = MainWindow(S1836, player_country_id=PRU, start_worker=False)
    app = QApplication.instance()
    try:
        worker, pp = w.worker, w.politics_panel
        st = worker._core.state
        assert st.country_idx_to_code[PRU] == "PRU" and CT.is_on(st) and ID.is_on(st)
        fra = list(st.country_idx_to_code).index("FRA")
        pr_pop = np.asarray(st.pop_region_id)[np.asarray(st.pop_size) > 0]
        fr = next(int(r) for r in np.nonzero(np.asarray(st.region_owner_country_id) == fra)[0] if r in pr_pop)

        def week(cmds=()):
            worker._core.enqueue_commands(list(cmds))
            diff = worker._execute_one_week(True, 1, PRU)
            w._on_state_diff(diff)
            return diff

        week()
        w.show()
        w.switch_panel(3)
        assert pp._tabs.isTabVisible(pp._civil_tab_index) and pp._tabs.isTabVisible(pp._treaty_tab_index)
        pp._tabs.setCurrentIndex(pp._treaty_tab_index)
        week([ProposePeaceAgreementCommand(
            country_id=PRU, partner_country_id=fra, entry_delay_weeks=1, duration_weeks=16, reparation_payer_id=fra,
            reparation_amount=500.0, reparation_count=2, reparation_interval_weeks=4, grant_funder_id=PRU,
            grant_region_ids=(fr,), grant_weekly=20.0, grant_weeks=4, admin_country_id=PRU, admin_region_ids=(fr,)),
            ProposeTreatyCommand(country_id=PRU, partner_country_id=fra, clause_id=T.CLAUSE_EXPORT_DUTY_WAIVER,
                                 entry_delay_weeks=4, duration_weeks=52)])
        peace = next(t for t in st.m44_treaty["treaties"] if t["type"] == T.TREATY_TYPE_PEACE)
        trade = next(t for t in st.m44_treaty["treaties"] if T.CLAUSE_EXPORT_DUTY_WAIVER in t["clauses"])
        _select_treaty(pp, peace["id"])
        assert pp._peace_lbl.isVisibleTo(pp) and not pp._treaty_ideo_lbl.isVisibleTo(pp)
        assert "평화협정" in pp._peace_lbl.text() and pp._treaty_ideo_lbl.text() == ""
        _select_treaty(pp, trade["id"])
        assert pp._treaty_ideo_lbl.isVisibleTo(pp) and not pp._peace_lbl.isVisibleTo(pp)
        iv = worker._core.create_snapshot().treaty.ideology
        for c in (PRU, fra):
            assert iv.treaty(c, trade["id"]).text() in pp._treaty_ideo_lbl.text()
        assert ID.PEACE_NOT_CONNECTED_KO in pp._treaty_ideo_info_lbl.text()
        for _ in range(3):
            app.processEvents()
        area = pp._treaty_scroll
        assert area.widget().minimumSizeHint().width() <= area.viewport().width()  # the detail never widens the tab
        # save and resume through the worker's own loop as the combined kind
        path = tmp_path / "combined.sav"
        saved, loaded = [], []
        worker.save_finished.connect(saved.append)
        worker.load_finished.connect(loaded.append)
        worker.start()
        worker.request_save(path)
        _wait(app, lambda: bool(saved))
        env = msgpack.unpackb(zstd.ZstdDecompressor().decompress(path.read_bytes()), raw=False)
        assert env["__experiment_version__"] == XS.EXPERIMENT_VERSION_CIVIL_TREATY
        assert env[ID.ENVELOPE_KIND_KEY] == XS.KIND_CIVIL_TREATY
        h = worker._core.state.compute_state_hash()
        worker.request_load(path)
        _wait(app, lambda: bool(loaded))
        worker.stop()
        assert worker._core.state.compute_state_hash() == h
        week()
        assert pp._tabs.isTabVisible(pp._civil_tab_index) and pp._tabs.isTabVisible(pp._treaty_tab_index)
    finally:
        w.close()
