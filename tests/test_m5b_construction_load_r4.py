"""ETS-M5B-LOAD-CONSTRUCTION-R4: a construction order clicked on one game never reaches a game opened after it.

Windows review of R2 db38581: "거주 모듈 건설 주문" clicked on save A, then save B opened before the week was played: at
B's week 10 the module existed (0 in the control run of B). The successful-load boundary of the R2 settlement orders now
covers construction orders: the window stamps each one with the load generation of the game on screen, the worker
drops those of a replaced game (queued in its command queue or still in flight from the UI thread), a failed load keeps
them, and orders made on the loaded game go through exactly once. Construction already recorded in a save is kept.
"""

from __future__ import annotations

import os
import time

import numpy as np
import pytest

PySide6 = pytest.importorskip("PySide6")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import game.core.engine  # noqa: E402,F401  (engine before game.space)
from PySide6.QtWidgets import QApplication  # noqa: E402

from game.core.commands import BuildModuleCommand, SettlementCommand  # noqa: E402
from game.core.persistence import load_simulation  # noqa: E402
from game.space import settlement as S  # noqa: E402

SCEN = "data/scenario_2035.json"


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def _wait(cond, secs=120.0):
    a = QApplication.instance()
    t = time.monotonic()
    while not cond():
        a.processEvents()
        if time.monotonic() - t > secs:
            raise AssertionError("timed out waiting for the worker")
        time.sleep(0.02)


class _Rig:
    """The real window on the test start (habitation module unbuilt), its worker thread running paused; save B is the
    untouched week-0 game."""

    def __init__(self, tmp_path, variant=S.START_VARIANT):
        from game.ui.main_window import MainWindow

        self.w = w = MainWindow(scenario_path=SCEN, player_country_id=0, start_worker=False, start_variant=variant)
        self.worker = wk = w.worker
        wk._core.set_player_country(0)
        self.saved, self.loaded, self.failed, self.msgs, self.order = [], [], [], [], []
        wk.save_finished.connect(self.saved.append)
        wk.load_finished.connect(self.loaded.append)
        wk.load_failed.connect(self.failed.append)
        wk.status_message.connect(self.msgs.append)
        # (the window's own handlers were connected first; these record the order the signals arrive in)
        wk.timeline_changed.connect(lambda t: self.order.append(("timeline", int(t))))
        wk.state_diff_ready.connect(lambda d: self.order.append(("diff", self.w._ui_timeline)))
        wk.start()
        self.tab = w.space_agency_panel.settlement_tab
        self.b_path = tmp_path / "b_week0.sav"
        self.save(self.b_path)

    def st(self):
        return self.worker._core.state

    def site(self):
        return S.site_region(self.st())

    def hab(self):
        st = self.st()
        return next(int(b) for b in np.flatnonzero(st.bldg_region_id == self.site()) if st.bldg_idx_to_key[b] == S.HAB_KEY)

    def hab_level(self):
        return int(self.st().bldg_level[self.hab()])

    def hab_jobs(self):
        return [x for x in self.st().construction_queue if int(x.get("building_id", -1)) == self.hab()]

    def week(self):
        self.w._on_state_diff(self.worker._execute_one_week(True, 1, 0))

    def until_week(self, n):
        while int(self.worker._core.current_week) < n:
            self.week()

    def save(self, p):
        k = len(self.saved)
        self.worker.request_save(p)
        _wait(lambda: len(self.saved) == k + 1)

    def load(self, p):
        k = len(self.loaded)
        self.worker.request_load(p)
        _wait(lambda: len(self.loaded) == k + 1)
        QApplication.instance().processEvents()

    def click_build(self):
        t = self.tab
        assert t.hab_btn.isEnabled(), t._view.hab_text if t._view else None
        t.hab_btn.click()
        assert not t.hab_btn.isEnabled()  # (waiting for the next week)

    def queued_builds(self):
        return [c for c in list(self.worker._cmd_queue.queue) if isinstance(c, BuildModuleCommand)]

    def close(self):
        self.worker.stop()
        self.w.close()
        QApplication.instance().processEvents()


def _control_week10(path, week=10, like=None):
    """B played to ``week`` with nobody clicking anything (the same weekly loop as the window's worker), opened in the
    same session kind as ``like`` (the test start's saves open only in a test-start session)."""
    from game.ai import evaluate_all_ai_countries
    from game.core.experiment_save import context_of

    core = load_simulation(path, experiment=context_of(like) if like is not None else None)
    core.set_player_country(0)
    while int(core.current_week) < week:
        n_c = int(core.state.country_id.shape[0])
        cmds = evaluate_all_ai_countries(core.create_snapshot(), [c for c in range(n_c) if c != 0])
        if cmds:
            core.enqueue_commands(cmds)
        core.step_week()
    return core


def test_r4_build_clicked_on_a_then_load_b_never_builds_on_b(app, tmp_path):
    r = _Rig(tmp_path)
    try:
        control = _control_week10(r.b_path, like=r.worker._core)
        assert int(control.state.bldg_level[r.hab()]) == 0  # the Windows control: no module at B's week 10
        r.click_build()
        q = r.queued_builds()
        assert len(q) == 1 and q[0].timeline == 0  # stamped with the game it was clicked on
        k0 = len(r.order)
        r.load(r.b_path)
        assert r.worker.timeline == 1 and r.w._ui_timeline == 1
        # the new generation reached the window before the loaded game's first diff (a click on B's first screen is
        # stamped as B's)
        after = r.order[k0:]
        first_diff = next(i for i, (kind, _t) in enumerate(after) if kind == "diff")
        assert ("timeline", 1) in after[:first_diff] and after[first_diff] == ("diff", 1)
        # B's form: no waiting click, the build button is B's (orderable, enabled)
        assert r.tab._pending is None and r.tab.hab_btn.isEnabled()
        r.week()
        assert r.hab_jobs() == [] and r.queued_builds() == []
        assert any("건설 주문 1건은 불러온 게임에 적용하지 않았습니다" in m for m in r.msgs)
        assert not any(cmd for cmd, _c in r.worker._core.last_command_rejections if isinstance(cmd, BuildModuleCommand))
        r.until_week(10)
        assert r.hab_level() == 0 and r.hab_jobs() == []
        # no deposit, no materials: the same game as B's control run, byte for byte
        assert r.worker._core.get_state_hash() == control.get_state_hash()
        assert float(r.st().country_treasury[0]) == pytest.approx(float(control.state.country_treasury[0]))
        # B's own order goes through exactly once
        n_drop = sum("적용하지 않았습니다" in m for m in r.msgs)
        r.click_build()
        assert [c.timeline for c in r.queued_builds()] == [1]
        r.week()
        assert len(r.hab_jobs()) == 1 and sum("적용하지 않았습니다" in m for m in r.msgs) == n_drop
        for _ in range(40):
            if r.hab_level() > 0:
                break
            r.week()
        assert r.hab_level() == 1 and r.hab_jobs() == []
        r.week()
        assert r.hab_level() == 1  # built once
    finally:
        r.close()


def test_r4_reloading_the_same_save_drops_the_pending_build_too(app, tmp_path):
    r = _Rig(tmp_path)
    try:
        a_path = tmp_path / "a_week0.sav"
        r.save(a_path)
        r.click_build()
        r.load(a_path)
        r.until_week(10)
        assert r.hab_level() == 0 and r.hab_jobs() == []
        assert r.worker._core.get_state_hash() == _control_week10(a_path, like=r.worker._core).get_state_hash()
    finally:
        r.close()


def test_r4_failed_load_keeps_the_game_and_its_pending_build(app, tmp_path):
    import game.ui.main_window as mw

    r = _Rig(tmp_path)
    orig = mw.QMessageBox.warning
    mw.QMessageBox.warning = lambda *a, **k: None  # the real dialog is modal
    try:
        bad = tmp_path / "broken.sav"
        bad.write_bytes(b"not a save")
        core0 = r.worker._core
        r.click_build()
        r.worker.request_load(bad)
        _wait(lambda: bool(r.failed))
        QApplication.instance().processEvents()
        assert r.worker._core is core0 and r.worker.timeline == 0 and r.w._ui_timeline == 0 and r.loaded == []
        assert len(r.queued_builds()) == 1 and not r.tab.hab_btn.isEnabled()  # the click still waits
        r.week()
        assert len(r.hab_jobs()) == 1 and not any("적용하지 않았습니다" in m for m in r.msgs)
        for _ in range(40):
            if r.hab_level() > 0:
                break
            r.week()
        assert r.hab_level() == 1  # A's normal construction to completion
    finally:
        mw.QMessageBox.warning = orig
        r.close()


def test_r4_construction_recorded_in_a_save_is_kept(app, tmp_path):
    """A save made while the module is being built opens with that construction and finishes it (the boundary only
    drops orders that were never played)."""
    r = _Rig(tmp_path)
    try:
        r.click_build()
        r.week()
        assert len(r.hab_jobs()) == 1
        mid = tmp_path / "building.sav"
        r.save(mid)
        job = dict(r.hab_jobs()[0])
        h = r.worker._core.get_state_hash()
        r.load(mid)
        assert r.worker._core.get_state_hash() == h and len(r.hab_jobs()) == 1
        assert r.hab_jobs()[0]["required_points"] == job["required_points"]
        for _ in range(40):
            if r.hab_level() > 0:
                break
            r.week()
        assert r.hab_level() == 1
    finally:
        r.close()


def test_r4_region_inspector_orders_are_stamped_and_dropped_the_same_way(app, tmp_path):
    """The other construction button (지역 정보 'upgrade') emits an unstamped order: the window stamps it."""
    r = _Rig(tmp_path)
    try:
        site = r.site()
        r.w.region_inspector.command_emitted.emit(BuildModuleCommand(country_id=0, site_id=site,
                                                                     module_type_id=S.HAB_KEY, priority_slot=1))
        q = r.queued_builds()
        assert len(q) == 1 and q[0].timeline == 0
        r.load(r.b_path)
        r.week()
        assert r.hab_jobs() == []
        r.w.region_inspector.command_emitted.emit(BuildModuleCommand(country_id=0, site_id=site,
                                                                     module_type_id=S.HAB_KEY, priority_slot=1))
        assert [c.timeline for c in r.queued_builds()] == [1]
        r.week()
        assert len(r.hab_jobs()) == 1
    finally:
        r.close()


def test_r4_only_window_build_orders_of_a_replaced_game_are_dropped(app, tmp_path):
    """AI and tool orders (timeline -1) and every other command keep their existing queue semantics."""
    r = _Rig(tmp_path)
    try:
        wk = r.worker
        wk._timeline = 3  # (as after three successful loads)
        keep = [BuildModuleCommand(0, 1, "building.x"), BuildModuleCommand(0, 1, "building.x", timeline=3),
                SettlementCommand(country_id=0, action="cancel", timeline=3)]
        drop = [BuildModuleCommand(0, 1, "building.x", timeline=2), BuildModuleCommand(0, 1, "building.x", timeline=0)]
        out = wk._drop_stale_journal_acks(keep[:1] + drop[:1] + keep[1:] + drop[1:])
        assert out == keep
        assert BuildModuleCommand(0, 1, "k", timeline=5).to_log_key() == BuildModuleCommand(0, 1, "k").to_log_key()
        wk._timeline = 0
    finally:
        r.close()


def test_r4_normal_2035_window_has_the_same_boundary(app, tmp_path):
    """Normal 2035 start (test OFF): the construction leak was general; an order clicked before a successful load is
    dropped there too, and the game itself is the untouched save."""
    r = _Rig(tmp_path, variant="")
    try:
        assert r.st().m5b_settlement == {}
        st = r.st()
        r_luna = int(st.region_code_to_idx["luna_shackleton"]) if "luna_shackleton" in st.region_code_to_idx else 0
        r.w.region_inspector.command_emitted.emit(BuildModuleCommand(country_id=0, site_id=r_luna,
                                                                     module_type_id=S.HAB_KEY, priority_slot=1))
        assert [c.timeline for c in r.queued_builds()] == [0]
        r.load(r.b_path)
        r.week()
        assert any("건설 주문 1건은 불러온 게임에 적용하지 않았습니다" in m for m in r.msgs)
        r.until_week(3)
        assert r.worker._core.get_state_hash() == _control_week10(r.b_path, 3, like=r.worker._core).get_state_hash()
    finally:
        r.close()
