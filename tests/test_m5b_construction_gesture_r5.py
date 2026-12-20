"""ETS-M5B-LOAD-CONSTRUCTION-R5: a construction button pressed on game A and released after game B is shown orders
nothing.

Windows review of R4 ca0b40d (real Qt, 125%): right after asking for save B, the player presses "거주 모듈 건설 주문"
(settlement tab) or "증설 (+1 레벨)" (region inspector) while A is still on screen and releases at the same spot once B
is shown. A Qt button clicks on release, so the order was made with B's load generation: 4/4 wrong orders each (a
general building went level 2 -> 3, the test module was built by week 10). The buttons now remember the generation the
press began on and refuse a click of another generation; a held press is also cancelled when a load lands.

These tests drive the real buttons with real mouse/key events in the real window, its worker thread loading saves.
"""

from __future__ import annotations

import os

import numpy as np
import pytest

PySide6 = pytest.importorskip("PySide6")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import game.core.engine  # noqa: E402,F401  (engine before game.space)
from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from game.core.commands import BuildModuleCommand  # noqa: E402
from game.space import settlement as S  # noqa: E402
from test_m5b_construction_load_r4 import _control_week10, _Rig, _wait  # noqa: E402

KSC = 0  # Kennedy (USA), first building: the farm (an existing building the upgrade raises one level)


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def _show_settlement(r):
    r.w.show()
    pnl = r.w.space_agency_panel
    r.w.switch_panel(1)
    pnl._tabs.setCurrentIndex(pnl._settlement_tab_index)
    QApplication.instance().processEvents()
    return r.tab.hab_btn


def _show_upgrade(r):
    r.w.show()
    r.w._on_region_selected(KSC)  # (switches to the region panel)
    QApplication.instance().processEvents()
    ri = r.w.region_inspector
    ri._tabs.setCurrentIndex(1)
    ri._bldg_table.setCurrentCell(0, 0)
    QApplication.instance().processEvents()
    b = int(ri._bldg_table.item(0, 0).data(256).bldg_id)
    return ri._btn_upgrade, b


def _press_load_release(r, btn, path):
    """Press while A is on screen, the window loads ``path`` (shown), release at the same spot."""
    assert btn.isEnabled()
    QTest.mousePress(btn, Qt.MouseButton.LeftButton)
    assert btn.isDown()
    r.load(path)
    QApplication.instance().processEvents()
    assert not btn.isDown()  # the held press was cancelled when the loaded game reached the window
    QTest.mouseRelease(btn, Qt.MouseButton.LeftButton)
    QApplication.instance().processEvents()


def _bjobs(r, b):
    return [x for x in r.st().construction_queue if int(x.get("building_id", -1)) == b]


def test_r5_settlement_build_pressed_on_a_released_on_b_orders_nothing_4_of_4(app, tmp_path):
    r = _Rig(tmp_path)
    try:
        btn = _show_settlement(r)
        for k in range(4):  # (repeated loads)
            _press_load_release(r, btn, r.b_path)
            assert r.worker.timeline == k + 1 and r.w._ui_timeline == k + 1
            assert r.queued_builds() == [], k
            assert r.tab._pending is None and btn.isEnabled() and not btn.isDown()
        r.until_week(10)
        ctl = _control_week10(r.b_path, like=r.worker._core)
        assert r.hab_level() == 0 and r.hab_jobs() == []
        assert r.worker._core.get_state_hash() == ctl.get_state_hash()
        assert float(r.st().country_treasury[0]) == float(ctl.state.country_treasury[0])
        # the first normal click on B orders once and builds once
        QTest.mouseClick(btn, Qt.MouseButton.LeftButton)
        assert [c.timeline for c in r.queued_builds()] == [4] and not btn.isEnabled()
        r.week()
        assert len(r.hab_jobs()) == 1
        for _ in range(40):
            if r.hab_level() > 0:
                break
            assert len(r.hab_jobs()) <= 1
            r.week()
        r.week()
        assert r.hab_level() == 1 and r.hab_jobs() == []
    finally:
        r.close()


def test_r5_general_upgrade_pressed_on_a_released_on_b_orders_nothing_4_of_4(app, tmp_path):
    r = _Rig(tmp_path, variant="")  # the normal 2035 start (test OFF)
    try:
        assert r.st().m5b_settlement == {}
        btn, b = _show_upgrade(r)
        lvl0 = int(r.st().bldg_level[b])
        for k in range(4):
            _press_load_release(r, btn, r.b_path)
            assert r.queued_builds() == [], k
            assert not btn.isDown()
        r.until_week(10)
        ctl = _control_week10(r.b_path, like=r.worker._core)
        assert int(r.st().bldg_level[b]) == int(ctl.state.bldg_level[b]) == lvl0
        assert len(_bjobs(r, b)) == len([x for x in ctl.state.construction_queue if int(x.get("building_id", -1)) == b])
        assert r.worker._core.get_state_hash() == ctl.get_state_hash()
        # the first normal click on B: one order, one construction
        btn, b2 = _show_upgrade(r)
        assert b2 == b
        n0 = len(_bjobs(r, b))
        QTest.mouseClick(btn, Qt.MouseButton.LeftButton)
        assert [c.timeline for c in r.queued_builds()] == [4]
        r.week()
        assert len(_bjobs(r, b)) == n0 + 1
    finally:
        r.close()


def test_r5_general_upgrade_on_the_test_start_too(app, tmp_path):
    r = _Rig(tmp_path)
    try:
        btn, b = _show_upgrade(r)
        _press_load_release(r, btn, r.b_path)
        assert r.queued_builds() == []
        r.until_week(10)
        assert r.worker._core.get_state_hash() == _control_week10(r.b_path, like=r.worker._core).get_state_hash()
    finally:
        r.close()


def test_r5_keyboard_after_a_load_orders_normally(app, tmp_path):
    r = _Rig(tmp_path)
    try:
        btn = _show_settlement(r)
        _press_load_release(r, btn, r.b_path)
        assert r.queued_builds() == []
        btn.setFocus()
        QTest.keyClick(btn, Qt.Key.Key_Space)
        assert [c.timeline for c in r.queued_builds()] == [1]
        ubtn, b = _show_upgrade(r)
        ubtn.setFocus()
        n0 = len(_bjobs(r, b))
        QTest.keyClick(ubtn, Qt.Key.Key_Space)
        assert [c.timeline for c in r.queued_builds()] == [1, 1]
        r.week()
        assert len(r.hab_jobs()) == 1 and len(_bjobs(r, b)) == n0 + 1
    finally:
        r.close()


def test_r5_failed_load_keeps_the_press_and_the_queued_order(app, tmp_path):
    import game.ui.main_window as mw

    r = _Rig(tmp_path, variant="")
    orig = mw.QMessageBox.warning
    mw.QMessageBox.warning = lambda *a, **k: None  # the real dialog is modal
    try:
        btn, b = _show_upgrade(r)
        n0 = len(_bjobs(r, b))
        QTest.mouseClick(btn, Qt.MouseButton.LeftButton)  # an order already queued before the failed load
        bad = tmp_path / "broken.sav"
        bad.write_bytes(b"not a save")
        core0 = r.worker._core
        QTest.mousePress(btn, Qt.MouseButton.LeftButton)
        r.worker.request_load(bad)
        _wait(lambda: bool(r.failed))
        QApplication.instance().processEvents()
        QTest.mouseRelease(btn, Qt.MouseButton.LeftButton)
        assert r.worker._core is core0 and r.worker.timeline == 0
        assert [c.timeline for c in r.queued_builds()] == [0, 0]  # both go ahead (the same game)
        r.week()
        assert len(_bjobs(r, b)) >= n0 + 1  # (the engine judges the two orders as before)
        assert not any("적용하지 않았습니다" in m for m in r.msgs)
    finally:
        mw.QMessageBox.warning = orig
        r.close()


def test_r5_construction_saved_in_a_project_is_kept_through_the_gesture(app, tmp_path):
    r = _Rig(tmp_path)
    try:
        btn = _show_settlement(r)
        QTest.mouseClick(btn, Qt.MouseButton.LeftButton)
        r.week()
        assert len(r.hab_jobs()) == 1
        mid = tmp_path / "building.sav"
        r.save(mid)
        h = r.worker._core.get_state_hash()
        ubtn, _b = _show_upgrade(r)
        _press_load_release(r, ubtn, mid)  # a held upgrade press across loading the project
        assert r.queued_builds() == [] and r.worker._core.get_state_hash() == h and len(r.hab_jobs()) == 1
        for _ in range(40):
            if r.hab_level() > 0:
                break
            r.week()
        assert r.hab_level() == 1
    finally:
        r.close()


def test_r5_a_click_of_another_generation_than_its_press_is_refused(app, tmp_path):
    """The second guard alone: even if a click arrived for a press begun before the load (no cancel), the button
    checks the generation the press began on."""
    r = _Rig(tmp_path)
    try:
        ubtn, _b = _show_upgrade(r)
        ri = r.w.region_inspector
        ri._on_upgrade_pressed()  # press on generation 0
        ri._load_generation = 1  # (a load landed; the cancel is bypassed here on purpose)
        ri._on_upgrade_building()
        assert r.queued_builds() == []
        ri._load_generation = 0
        btn = _show_settlement(r)
        t = r.tab
        t._on_build_hab_pressed()
        import dataclasses

        t._view = dataclasses.replace(t._view, timeline=1)  # (the tab now shows generation 1)
        t._on_build_hab()
        assert r.queued_builds() == [] and btn.isEnabled()
    finally:
        r.close()
