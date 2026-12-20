"""ETS-M5B-LOAD-CONSTRUCTION-R6: a construction press begun on game A never orders on game B, even if the mouse moves.

Windows review of R5 7280e12 (real Qt, 125%):
1. Right after asking for save B, the player presses "거주 모듈 건설 주문" (settlement tab) or "증설 (+1 레벨)" (region
   inspector) while A is still on screen.
2. B is shown. R5 cancels the held press, and a still release orders nothing.
3. But if the held mouse moves 2 px and back, Qt sets the button down again and re-emits ``pressed`` while B is shown.
   R5 took that as a new press of B, and the release ordered: 4/4 for both buttons.

R6 keeps the generation of the physical mouse press until its release (game/ui/construction_press.py). A cancelled
press stays cancelled: its moves do not press the button again, and a click of another generation is refused.

The gestures go through the window (``QTest`` on the ``QWindow``): Qt's own mouse grab sends the moves and the release
to the pressed button, as for a real mouse.
"""

from __future__ import annotations

import os

import pytest

PySide6 = pytest.importorskip("PySide6")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import game.core.engine  # noqa: E402,F401  (engine before game.space)
from PySide6.QtCore import QPoint, Qt  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from test_m5b_construction_gesture_r5 import _bjobs, _show_settlement, _show_upgrade  # noqa: E402
from test_m5b_construction_load_r4 import _control_week10, _Rig, _wait  # noqa: E402

L = Qt.MouseButton.LeftButton
NM = Qt.KeyboardModifier.NoModifier


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def _pe():
    QApplication.instance().processEvents()


class _Mouse:
    """One physical left-button gesture on ``btn``, sent to its window (Qt routes it, the grab included)."""

    def __init__(self, btn):
        self.btn = btn
        self.win = btn.window().windowHandle()
        assert self.win is not None

    def at(self, dx=0, dy=0):
        return self.btn.mapTo(self.btn.window(), self.btn.rect().center()) + QPoint(dx, dy)

    def outside(self):
        return self.btn.mapTo(self.btn.window(), QPoint(self.btn.width() + 40, self.btn.height() // 2))

    def press(self):
        QTest.mousePress(self.win, L, NM, self.at())
        _pe()

    def move(self, p):
        QTest.mouseMove(self.win, p)
        _pe()

    def release(self, p=None):
        QTest.mouseRelease(self.win, L, NM, self.at() if p is None else p)
        _pe()

    def click(self):
        self.press()
        self.release()


def _press_load_wiggle_release(r, btn, path, *, out_and_back=False):
    """Press on A, B is loaded (shown), the held mouse moves 2 px and back (or off the button and back), release
    at the first spot. Returns whether the button was down at each step."""
    m = _Mouse(btn)
    assert btn.isEnabled()
    m.press()
    seen = {"press": btn.isDown()}
    r.load(path)
    _pe()
    seen["loaded"] = btn.isDown()
    if out_and_back:
        m.move(m.outside())
        m.move(m.at())
    else:
        m.move(m.at(2, 0))
        m.move(m.at())
    seen["moved_back"] = btn.isDown()
    m.release()
    return seen


def _hab_build_once(r):
    r.week()
    assert len(r.hab_jobs()) == 1
    for _ in range(40):
        if r.hab_level() > 0:
            break
        assert len(r.hab_jobs()) <= 1
        r.week()
    r.week()
    assert r.hab_level() == 1 and r.hab_jobs() == []


def _same_as_control(r, ctl):
    assert r.worker._core.get_state_hash() == ctl.get_state_hash()
    st, cs = r.st(), ctl.state
    assert float(st.country_treasury[0]) == float(cs.country_treasury[0])  # cost
    assert (st.region_stockpile == cs.region_stockpile).all()  # materials in stock
    assert st.escrow_cargo_id.tolist() == cs.escrow_cargo_id.tolist()  # materials on the way
    assert (st.bldg_level == cs.bldg_level).all()  # facilities
    assert len(st.construction_queue) == len(cs.construction_queue)


def test_r6_settlement_press_load_move_move_release_orders_nothing_4_of_4(app, tmp_path):
    r = _Rig(tmp_path)
    try:
        btn = _show_settlement(r)
        for k in range(4):
            seen = _press_load_wiggle_release(r, btn, r.b_path)
            assert seen == {"press": True, "loaded": False, "moved_back": False}, (k, seen)
            assert r.worker.timeline == k + 1
            assert r.queued_builds() == [], k
            assert r.tab._pending is None and btn.isEnabled()
        r.until_week(10)
        ctl = _control_week10(r.b_path, like=r.worker._core)
        assert r.hab_level() == 0 and r.hab_jobs() == []
        _same_as_control(r, ctl)
        # the first new click on B: one order, built once
        _Mouse(btn).click()
        assert [c.timeline for c in r.queued_builds()] == [4] and not btn.isEnabled()
        _hab_build_once(r)
    finally:
        r.close()


def test_r6_general_upgrade_press_load_move_move_release_orders_nothing_4_of_4(app, tmp_path):
    r = _Rig(tmp_path, variant="")  # the normal 2035 start (test OFF)
    try:
        btn, b = _show_upgrade(r)
        lvl0 = int(r.st().bldg_level[b])
        for k in range(4):
            seen = _press_load_wiggle_release(r, btn, r.b_path)
            assert seen == {"press": True, "loaded": False, "moved_back": False}, (k, seen)
            assert r.queued_builds() == [], k
        r.until_week(10)
        ctl = _control_week10(r.b_path, like=r.worker._core)
        assert int(r.st().bldg_level[b]) == lvl0
        _same_as_control(r, ctl)
        btn, b2 = _show_upgrade(r)
        assert b2 == b
        n0 = len(_bjobs(r, b))
        _Mouse(btn).click()
        assert [c.timeline for c in r.queued_builds()] == [4]
        r.week()
        assert len(_bjobs(r, b)) == n0 + 1
    finally:
        r.close()


def test_r6_out_of_the_button_and_back_after_a_load_orders_nothing_both_buttons(app, tmp_path):
    r = _Rig(tmp_path)
    try:
        btn = _show_settlement(r)
        for k in range(4):
            seen = _press_load_wiggle_release(r, btn, r.b_path, out_and_back=True)
            assert not seen["loaded"] and not seen["moved_back"] and r.queued_builds() == [], (k, seen)
        ubtn, b = _show_upgrade(r)
        for k in range(4):
            seen = _press_load_wiggle_release(r, ubtn, r.b_path, out_and_back=True)
            assert not seen["loaded"] and not seen["moved_back"] and r.queued_builds() == [], (k, seen)
        r.until_week(10)
        _same_as_control(r, _control_week10(r.b_path, like=r.worker._core))
    finally:
        r.close()


def test_r6_out_and_back_without_a_load_still_orders_once(app, tmp_path):
    """Normal Qt behaviour is kept: off the button and back, then release on it, clicks (in the same game)."""
    r = _Rig(tmp_path)
    try:
        btn = _show_settlement(r)
        m = _Mouse(btn)
        m.press()
        m.move(m.outside())
        assert not btn.isDown()
        m.move(m.at(2, 0))
        assert btn.isDown()
        m.release()
        assert [c.timeline for c in r.queued_builds()] == [0]
        ubtn, b = _show_upgrade(r)
        m = _Mouse(ubtn)
        m.press()
        m.move(m.outside())
        m.release(m.outside())  # released off the button: no click
        assert [c.timeline for c in r.queued_builds()] == [0]
        m.press()
        m.move(m.outside())
        m.move(m.at())
        m.release()
        assert [c.timeline for c in r.queued_builds()] == [0, 0]
    finally:
        r.close()


def test_r6_still_release_keyboard_and_accessibility_after_a_load(app, tmp_path):
    r = _Rig(tmp_path)
    try:
        btn = _show_settlement(r)
        ubtn, b = _show_upgrade(r)
        # still release (R5) on both buttons
        for bt in (btn, ubtn):
            if bt is btn:
                _show_settlement(r)
            else:
                _show_upgrade(r)
            m = _Mouse(bt)
            m.press()
            r.load(r.b_path)
            _pe()
            m.release()
            assert r.queued_builds() == []
        # Space held across a load: its release clicks nothing
        ubtn.setFocus()
        QTest.keyPress(ubtn, Qt.Key.Key_Space)
        assert ubtn.isDown()
        r.load(r.b_path)
        _pe()
        QTest.keyRelease(ubtn, Qt.Key.Key_Space)
        assert r.queued_builds() == [] and r.worker.timeline == 3
        # then a new Space press on B orders, and so does an accessibility click()
        QTest.keyClick(ubtn, Qt.Key.Key_Space)
        assert [c.timeline for c in r.queued_builds()] == [3]
        _show_settlement(r)
        btn.click()
        assert [c.timeline for c in r.queued_builds()] == [3, 3]
        n0 = len(_bjobs(r, b))
        r.week()
        assert len(r.hab_jobs()) == 1 and len(_bjobs(r, b)) == n0 + 1
    finally:
        r.close()


def test_r6_failed_load_keeps_the_press_and_the_queued_order(app, tmp_path):
    import game.ui.main_window as mw

    r = _Rig(tmp_path, variant="")
    orig = mw.QMessageBox.warning
    mw.QMessageBox.warning = lambda *a, **k: None  # the real dialog is modal
    try:
        btn, b = _show_upgrade(r)
        n0 = len(_bjobs(r, b))
        m = _Mouse(btn)
        m.click()  # an order already queued before the failed load
        bad = tmp_path / "broken.sav"
        bad.write_bytes(b"not a save")
        core0 = r.worker._core
        m.press()
        r.worker.request_load(bad)
        _wait(lambda: bool(r.failed))
        _pe()
        assert btn.isDown()  # nothing replaced the game: the press stays
        m.move(m.at(2, 0))
        m.move(m.at())
        m.release()
        assert r.worker._core is core0 and r.worker.timeline == 0
        assert [c.timeline for c in r.queued_builds()] == [0, 0]
        r.week()
        assert len(_bjobs(r, b)) >= n0 + 1
        assert not any("적용하지 않았습니다" in x for x in r.msgs)
    finally:
        mw.QMessageBox.warning = orig
        r.close()


def test_r6_construction_saved_in_a_project_is_kept_through_the_moving_gesture(app, tmp_path):
    r = _Rig(tmp_path)
    try:
        btn = _show_settlement(r)
        _Mouse(btn).click()
        r.week()
        assert len(r.hab_jobs()) == 1
        mid = tmp_path / "building.sav"
        r.save(mid)
        h = r.worker._core.get_state_hash()
        ubtn, _b = _show_upgrade(r)
        _press_load_wiggle_release(r, ubtn, mid)
        assert r.queued_builds() == [] and r.worker._core.get_state_hash() == h and len(r.hab_jobs()) == 1
        for _ in range(40):
            if r.hab_level() > 0:
                break
            r.week()
        assert r.hab_level() == 1
    finally:
        r.close()


def test_r6_a_pressed_resent_during_the_same_press_keeps_the_press_generation(app, tmp_path):
    """The guard alone: no cancel and no move filter involved; Qt's re-sent pressed is replayed by hand."""
    r = _Rig(tmp_path)
    try:
        ubtn, _b = _show_upgrade(r)
        ri = r.w.region_inspector
        g = ri._upgrade_guard
        m = _Mouse(ubtn)
        m.press()  # physical press on generation 0
        assert g.mouse_held
        ri._load_generation = 1  # (a load landed; the cancel is bypassed here on purpose)
        ubtn.pressed.emit()  # what Qt emits when the held mouse comes back onto the button
        m.release()
        assert r.queued_builds() == []
        ri._load_generation = 0
        btn = _show_settlement(r)
        t = r.tab
        import dataclasses

        m = _Mouse(btn)
        m.press()
        t._view = dataclasses.replace(t._view, timeline=1)  # (the tab now shows generation 1)
        btn.pressed.emit()
        m.release()
        assert r.queued_builds() == [] and btn.isEnabled()
    finally:
        r.close()
