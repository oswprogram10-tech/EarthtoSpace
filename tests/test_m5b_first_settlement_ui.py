"""ETS-M5B-SHACKLETON-FIRST-SETTLEMENT-R1: start dialog entry, worker start variant and the settlement tab."""

from __future__ import annotations

import os

import pytest

PySide6 = pytest.importorskip("PySide6")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import game.core.engine  # noqa: E402,F401  (engine before game.space)
from PySide6.QtWidgets import QApplication  # noqa: E402

from game.core.commands import BuildModuleCommand, SettlementCommand  # noqa: E402
from game.core.engine import SimulationCore  # noqa: E402
from game.core.state_diff import build_state_diff  # noqa: E402
from game.space import settlement as S  # noqa: E402

SCEN = "data/scenario_2035.json"


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def _labels(d):
    return [d._scen_combo.itemText(i) for i in range(d._scen_combo.count())]


def test_start_dialog_offers_the_test_start_only_when_opted_in(app, monkeypatch):
    from game.ui.country_select import CountrySelectDialog

    monkeypatch.delenv(S.ENV_FLAG, raising=False)
    d = CountrySelectDialog(scenario_path=SCEN)
    assert S.START_LABEL not in _labels(d) and d.selected_start_variant == ""
    assert d._list.count() == 6
    monkeypatch.setenv(S.ENV_FLAG, "1")
    d = CountrySelectDialog(scenario_path=SCEN)
    assert d.selected_start_variant == "" and d._list.count() == 6  # the normal 2035 start stays the default
    i = _labels(d).index(S.START_LABEL)
    d._scen_combo.setCurrentIndex(i)
    assert d.selected_start_variant == S.START_VARIANT and d.selected_scenario_path.name == "scenario_2035.json"
    assert d._list.count() == 1 and d._list.item(0).text().startswith("[USA]")
    d._accept_selected()
    assert d.selected_country_id == 0
    d._scen_combo.setCurrentIndex(0)
    assert d.selected_start_variant == "" and d._list.count() == 6


def test_worker_loads_the_test_start_only_when_asked(app):
    from game.ui.worker import SimWorker

    w = SimWorker(SCEN, 0)
    assert w._core.state.m5b_settlement == {}
    w2 = SimWorker(SCEN, 0, start_variant=S.START_VARIANT)
    assert w2._core.state.m5b_settlement["start_variant"] == S.START_VARIANT
    with pytest.raises(ValueError):
        SimWorker(SCEN, 0, start_variant="other")


def test_tab_hidden_off_and_drives_the_flow_on(app):
    from game.ui.panels.space_agency_panel import SpaceAgencyPanel

    pnl = SpaceAgencyPanel()
    off = SimulationCore.load_scenario(SCEN)
    pnl.update_state(build_state_diff(off, player_country_id=0))
    assert not pnl._tabs.isTabVisible(pnl._settlement_tab_index)

    core = SimulationCore.load_scenario(SCEN, m5b_settlement=True)
    core.set_player_country(0)
    tab = pnl.settlement_tab
    got = []
    pnl.command_emitted.connect(got.append)
    pnl.update_state(build_state_diff(core, player_country_id=0))
    assert pnl._tabs.isTabVisible(pnl._settlement_tab_index)
    assert tab.gate_lbls["HAB"].text().startswith("부족 ✗ [거주 공간]")
    assert not tab.send_btn.isEnabled() and "거주 모듈이 없습니다" in tab.preview_lbl.text()
    assert tab.hab_btn.isEnabled()
    tab.hab_btn.click()
    assert isinstance(got[-1], BuildModuleCommand) and got[-1].module_type_id == S.HAB_KEY
    assert not tab.hab_btn.isEnabled()  # one click until the next week's result
    core.enqueue_commands([got[-1]])
    hb = next(b for b in range(core.state.bldg_id.shape[0])
              if core.state.bldg_idx_to_key[b] == S.HAB_KEY and core.state.bldg_region_id[b] == S.site_region(core.state))
    while int(core.state.bldg_level[hb]) == 0:
        core.step_week()
        pnl.update_state(build_state_diff(core, player_country_id=0))
        assert not tab.hab_btn.isEnabled()  # under construction: no second order
    assert all(lbl.text().startswith("충족") for lbl in tab.gate_lbls.values())
    tab.count_spin.setValue(25)
    tab.prof_combo.setCurrentIndex(tab.prof_combo.findData(6))
    assert tab.send_btn.isEnabled() and tab.preview_lbl.text().startswith("보낼 수 있음")
    tab.send_btn.click()
    cmd = got[-1]
    assert isinstance(cmd, SettlementCommand) and cmd.action == "dispatch" and cmd.count == 25 and cmd.request_id
    assert not tab.send_btn.isEnabled()
    core.enqueue_commands([cmd])
    core.step_week()
    pnl.update_state(build_state_diff(core, player_country_id=0))
    assert tab.voy_table.rowCount() == 1 and "이동 중" in tab.voy_table.item(0, 5).text()
    assert tab.send_btn.isEnabled()
    tab.count_spin.setValue(500)
    tab.origin_combo.setCurrentIndex(0)
    assert not tab.send_btn.isEnabled() or tab.preview_lbl.text().startswith("보낼 수 있음")
    # another country's view: read only
    pnl.update_state(build_state_diff(core, player_country_id=1))
    assert not tab.send_btn.isEnabled() and "소유국(USA)만" in tab.owner_lbl.text()


def test_main_window_passes_the_start_variant(app):
    from game.ui.main_window import MainWindow

    win = MainWindow(scenario_path=SCEN, player_country_id=0, start_worker=False, start_variant=S.START_VARIANT)
    try:
        assert win.worker._core.state.m5b_settlement
        assert win.space_agency_panel._tabs.isTabVisible(win.space_agency_panel._settlement_tab_index)
    finally:
        win.worker.stop()
        win.close()
        app.processEvents()


# ------------------------------------------------------------------------------------------------ R2
import time  # noqa: E402

import numpy as np  # noqa: E402


def _built_core():
    core = SimulationCore.load_scenario(SCEN, seed=1000, m5b_settlement=True)
    core.set_player_country(0)
    st = core.state
    site = S.site_region(st)
    core.enqueue_commands([BuildModuleCommand(country_id=0, site_id=site, module_type_id=S.HAB_KEY)])
    hb = next(b for b in range(st.bldg_id.shape[0]) if st.bldg_idx_to_key[b] == S.HAB_KEY and st.bldg_region_id[b] == site)
    while int(st.bldg_level[hb]) == 0:
        core.step_week()
    return core


def test_r2_cut_route_shows_one_state_and_blocks_both_buttons(app):
    """Windows review (3): the engine refused with M5B_NO_ROUTE while the tab showed "보낼 수 있음" next to "경로 없음"
    with the button on."""
    from game.ui.panels.space_agency_panel import SpaceAgencyPanel

    core = _built_core()
    st = core.state
    site = S.site_region(st)
    core.enqueue_commands([SettlementCommand(country_id=0, action="dispatch", region_id=0, profession=6, count=5,
                                             request_id="seed")])
    while S.residents(st, site) < 5:
        core.step_week()
    pnl = SpaceAgencyPanel()
    tab = pnl.settlement_tab
    pnl.update_state(build_state_diff(core, player_country_id=0))
    tab.origin_combo.setCurrentIndex(tab.origin_combo.findData(0))
    tab.home_combo.setCurrentIndex(tab.home_combo.findData(0))
    tab.count_spin.setValue(5)
    tab.back_prof_combo.setCurrentIndex(tab.back_prof_combo.findData(6))
    assert tab.send_btn.isEnabled() and tab.back_btn.isEnabled()
    for e in range(st.edge_id.shape[0]):  # every edge touching the base loses its capacity: no route either way
        if site in (int(st.edge_from_region[e]), int(st.edge_to_region[e])):
            st.edge_capacity_max[e] = 0.0
    assert S.dispatch_check(st, 0, 0, 0, 6, 5)[0] == "M5B_NO_ROUTE"
    assert S.withdraw_check(st, 0, 0, 0, 6, 1)[0] == "M5B_NO_ROUTE"
    pnl.update_state(build_state_diff(core, player_country_id=0))
    assert not tab.send_btn.isEnabled() and not tab.back_btn.isEnabled()
    assert "경로 없음" in tab.preview_lbl.text() and "보낼 수 있음" not in tab.preview_lbl.text()
    assert "실제 수송 경로 없음" in tab.route_lbl.text()
    assert "경로 없음" in tab.back_lbl.text() and "귀환시킬 수 있음" not in tab.back_lbl.text()
    n = []
    tab.command_emitted.connect(n.append)
    tab._on_dispatch()
    tab._on_withdraw()
    assert n == []  # blocked, nothing sent
    # every origin's state on the screen is the engine's route answer
    v = build_state_diff(core, player_country_id=0).settlement
    for o, out_ok, back_ok in v.routes:
        assert out_ok == (S.route(st, o, site, 0) is not None) and back_ok == (S.route(st, site, o, 0) is not None)


def _wait(cond, secs=120.0):
    a = QApplication.instance()
    t = time.monotonic()
    while not cond():
        a.processEvents()
        if time.monotonic() - t > secs:
            raise AssertionError("timed out waiting for the worker")
        time.sleep(0.02)


class _Rig:
    """The real window (test start) with one machinist living at the base, its worker thread running paused."""

    def __init__(self, tmp_path):
        from game.ui.main_window import MainWindow

        self.w = w = MainWindow(scenario_path=SCEN, player_country_id=0, start_worker=False,
                                start_variant=S.START_VARIANT)
        self.worker = wk = w.worker
        core = wk._core
        st = core.state
        self.site = site = S.site_region(st)
        core.set_player_country(0)
        core.enqueue_commands([BuildModuleCommand(country_id=0, site_id=site, module_type_id=S.HAB_KEY)])
        core.enqueue_commands([SettlementCommand(country_id=0, action="dispatch", region_id=0, profession=4, count=1,
                                                 request_id="first")])
        for _ in range(60):
            core.step_week()
            if S.residents(st, site) == 1:
                break
        if S.residents(st, site) != 1:  # the module completes after the order was refused: send again
            core.enqueue_commands([SettlementCommand(country_id=0, action="dispatch", region_id=0, profession=4,
                                                     count=1, request_id="again")])
            for _ in range(60):
                core.step_week()
                if S.residents(st, site) == 1:
                    break
        assert S.residents(st, site) == 1
        self.saved, self.loaded, self.failed, self.msgs = [], [], [], []
        wk.save_finished.connect(self.saved.append)
        wk.load_finished.connect(self.loaded.append)
        wk.load_failed.connect(self.failed.append)
        wk.status_message.connect(self.msgs.append)
        self.week()
        wk.start()
        self.tab = w.space_agency_panel.settlement_tab
        self.b_path = tmp_path / "b_one_resident.sav"
        self.save(self.b_path)

    def st(self):
        return self.worker._core.state

    def week(self):
        self.w._on_state_diff(self.worker._execute_one_week(True, 1, 0))

    def save(self, p):
        n = len(self.saved)
        self.worker.request_save(p)
        _wait(lambda: len(self.saved) == n + 1)

    def load(self, p):
        n = len(self.loaded)
        self.worker.request_load(p)
        _wait(lambda: len(self.loaded) == n + 1)
        QApplication.instance().processEvents()

    def click_withdraw_one(self):
        t = self.tab
        t.home_combo.setCurrentIndex(t.home_combo.findData(0))
        t.back_prof_combo.setCurrentIndex(t.back_prof_combo.findData(4))
        t.back_spin.setValue(1)
        assert t.back_btn.isEnabled(), t.back_lbl.text()
        t.back_btn.click()
        assert not t.back_btn.isEnabled()

    def returns(self):
        return [v for v in self.st().m5b_settlement["voyages"] if v["kind"] == "RETURN"]

    def close(self):
        self.worker.stop()
        self.w.close()
        QApplication.instance().processEvents()


def test_r2_withdraw_queued_on_a_then_load_b_never_reaches_b(app, tmp_path):
    """Windows review (2): a return queued on A was applied to B after B was opened; with B's own order two left."""
    r = _Rig(tmp_path)
    try:
        r.click_withdraw_one()
        assert sum(isinstance(c, SettlementCommand) for c in list(r.worker._cmd_queue.queue)) == 1
        r.load(r.b_path)
        assert r.worker.timeline == 1 and r.loaded[-1].settlement.timeline == 1
        # the open form of A is gone: no waiting click, B's own state on the buttons
        t = r.tab
        assert t._pending is None and t.voy_table.currentRow() < 0 and "기다리는 중" not in t.back_lbl.text()
        assert t.back_prof_combo.currentIndex() == 0 and t.back_spin.value() == 1  # the typed values were reset
        r.week()
        assert r.returns() == [] and S.residents(r.st(), r.site) == 1
        assert any("불러온 게임에 적용하지 않았습니다" in m for m in r.msgs)
        # B's new order works normally: exactly one person goes home
        r.click_withdraw_one()
        for _ in range(12):
            r.week()
        rets = r.returns()
        assert len(rets) == 1 and rets[0]["n"] == 1 and rets[0]["request_id"].startswith("ui:")
        assert S.residents(r.st(), r.site) == 0
        b = np.flatnonzero(r.st().bldg_region_id == r.site)
        assert int(r.st().bldg_employed_by_prof[b].sum()) == 0
    finally:
        r.close()


def test_r2_failed_load_keeps_the_queued_order(app, tmp_path):
    import game.ui.main_window as mw

    r = _Rig(tmp_path)
    warned = []
    orig = mw.QMessageBox.warning
    mw.QMessageBox.warning = lambda *a, **k: warned.append(a[2])  # the real dialog is modal
    try:
        bad = tmp_path / "broken.sav"
        bad.write_bytes(b"not a save")
        core_before = r.worker._core
        r.click_withdraw_one()
        r.worker.request_load(bad)
        _wait(lambda: bool(r.failed))
        assert r.worker._core is core_before and r.worker.timeline == 0 and r.loaded == []
        for _ in range(12):
            r.week()
        rets = r.returns()
        assert len(rets) == 1 and rets[0]["n"] == 1 and S.residents(r.st(), r.site) == 0
        assert not any("적용하지 않았습니다" in m for m in r.msgs)
    finally:
        mw.QMessageBox.warning = orig
        r.close()
