"""ETS-M5C-CONSTRUCTION-VIEW-SAFETY-R1: the old game's building table orders no construction in the loaded game.

Confirmed on independence R3 and by the Windows review: "증설" pressed on game A's region screen after game B was loaded, but
before B's screen arrived (or handled only after it was drawn), started a module at Shackleton in game B: 0 projects became 1
and the treasury and the private pool paid for it. The order carried the new load generation, so the worker let it through.
"""

from __future__ import annotations

import time

import pytest

pytest.importorskip("PySide6")
from PySide6.QtCore import QEvent, QPointF, Qt  # noqa: E402
from PySide6.QtGui import QKeyEvent, QMouseEvent  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from game.core.commands import BuildModuleCommand, ChangePMCommand  # noqa: E402
from game.core.persistence import save_simulation  # noqa: E402

from test_m5c_independence_command_safety import LUNA, _core, _load, _wait, _week, win  # noqa: E402,F401

MODULE = "building.space_hab_module"


@pytest.fixture(scope="module")
def two(tmp_path_factory):
    """Games A and B: the same regions and buildings, one week apart."""
    d = tmp_path_factory.mktemp("build")
    c = _core()
    save_simulation(c, d / "a.sgs")
    c.step_week()
    save_simulation(c, d / "b.sgs")
    (d / "bad.sgs").write_bytes(b"not a save")
    return d


def _settle() -> None:
    for _ in range(3):
        QApplication.processEvents()
    if QApplication.platformName() == "windows":  # (real windows: the barrier takes some turns more)
        end = time.monotonic() + 0.1
        while time.monotonic() < end:
            QApplication.processEvents()
            time.sleep(0.002)


def _show(w):
    """The region window on Shackleton's module, on screen of its own."""
    p = w.region_inspector
    p.set_selected_region(LUNA)
    p.setParent(None)
    p.resize(700, 900)
    tabs = p._tabs
    tabs.setCurrentIndex(next(i for i in range(tabs.count()) if tabs.widget(i).isAncestorOf(p._bldg_table)))
    p.show()
    _select(p)
    _settle()
    assert not p._btn_upgrade.visibleRegion().isEmpty() and p._btn_upgrade.isEnabled()
    return p


def _row(p) -> int:
    t = p._bldg_table
    return next(i for i in range(t.rowCount()) if t.item(i, 0).data(Qt.ItemDataRole.UserRole).key == MODULE)


def _select(p) -> None:
    p._bldg_table.selectRow(_row(p))


class Old:
    """The clicks (or the Space key) of a player on the screen shown when this was made."""

    def __init__(self, p, kind: str) -> None:
        self.p, self.kind = p, kind
        self.where = p._bldg_table.visualItemRect(p._bldg_table.item(_row(p), 0)).center()

    def __call__(self, *_) -> None:
        b = self.p._btn_upgrade
        if self.kind == "clicks":
            self._mouse(self.p._bldg_table.viewport(), self.where)
            self._mouse(b, b.rect().center())
        elif self.kind == "space key":
            for t in (QEvent.Type.KeyPress, QEvent.Type.KeyRelease):
                QApplication.postEvent(b, QKeyEvent(t, Qt.Key.Key_Space, Qt.KeyboardModifier.NoModifier))
        else:
            b.click()  # an old binding or a screen reader

    @staticmethod
    def _mouse(widget, pos) -> None:
        for t, held in ((QEvent.Type.MouseButtonPress, Qt.MouseButton.LeftButton),
                        (QEvent.Type.MouseButtonRelease, Qt.MouseButton.NoButton)):
            QApplication.postEvent(widget, QMouseEvent(t, QPointF(pos), QPointF(widget.mapToGlobal(pos)),
                                                       Qt.MouseButton.LeftButton, held, Qt.KeyboardModifier.NoModifier))


def _orders(w) -> list:
    return [c for c in list(w.worker._cmd_queue.queue) if isinstance(c, (BuildModuleCommand, ChangePMCommand))]


def _money(w) -> tuple:
    st = w.worker._core.state
    return float(st.country_treasury[0]), float(st.country_investment_pool[0])


def _projects(w) -> list:
    return [q for q in w.worker._core.state.construction_queue if q["module_key"] == MODULE]


@pytest.mark.parametrize("wait", [0.0, 0.3], ids=["at once", "handled late"])
@pytest.mark.parametrize("drawings", [0, 1, 2])
@pytest.mark.parametrize("made", ["on the old screen", "in the gap", "as the new rows came", "all three"])
@pytest.mark.parametrize("kind", ["clicks", "space key"])
def test_input_of_the_replaced_screen_builds_nothing(win, two, kind, made, drawings, wait):
    w = win
    assert _load(w, two / "b.sgs")
    _week(w)
    control, money = w.worker._core.state.compute_state_hash(), _money(w)
    assert _load(w, two / "a.sgs")
    p = _show(w)
    old = Old(p, kind)
    everything = made == "all three"
    if everything or made == "in the gap":
        w.worker.timeline_changed.connect(old)
    if everything or made == "as the new rows came":
        w.worker.state_diff_ready.connect(old)
    if everything or made == "on the old screen":
        old()
    assert _load(w, two / "b.sgs")
    if everything or made == "as the new rows came":
        w.worker.state_diff_ready.disconnect(old)
    for _ in range(drawings):
        p._bldg_table.viewport().repaint()
        time.sleep(wait)
    time.sleep(wait)
    _settle()
    assert _orders(w) == []
    _week(w)
    assert _projects(w) == [] and _money(w) == money
    assert w.worker._core.state.compute_state_hash() == control
    # and the player's own order on the loaded game's screen builds as before
    _select(p)
    Old(p, kind)()
    _settle()
    assert [(c.site_id, c.module_type_id, c.timeline) for c in _orders(w)] == [(LUNA, MODULE, w.worker.timeline)]
    _week(w)
    assert len(_projects(w)) == 1


def test_a_direct_press_between_the_announcement_and_the_new_screen_orders_nothing(win, two):
    """No mouse event to drop here: the shown screen itself is not the running game's."""
    w = win
    assert _load(w, two / "a.sgs")
    p = _show(w)
    old, seen = Old(p, "direct"), []

    def gap(_generation):
        seen.append(int(w.current_diff.tick.week))
        old()
        p._btn_pm.click()

    w.worker.timeline_changed.connect(gap)
    assert _load(w, two / "b.sgs")
    assert seen == [0] and _orders(w) == []


def test_the_same_with_the_worker_thread(win, two):
    w = win
    assert _load(w, two / "a.sgs")
    p = _show(w)
    old = Old(p, "clicks")
    w.worker.timeline_changed.connect(old, Qt.ConnectionType.QueuedConnection)
    done = []
    w.worker.load_finished.connect(done.append)
    w.worker.start()
    _wait(lambda: w.worker.isRunning())
    old()
    w.worker.request_load(str(two / "b.sgs"))
    _wait(lambda: done and w.current_diff.tick.week == 1)
    w.worker.request_step_once()
    _wait(lambda: w.current_diff.tick.week == 2)
    assert w.worker.stop()
    assert _projects(w) == []


@pytest.mark.parametrize("how", ["failed", "never asked"])
def test_a_failed_load_and_ordinary_weeks_keep_the_choice_and_the_order(win, two, how):
    w = win
    assert _load(w, two / "a.sgs")
    p = _show(w)
    if how == "failed":
        assert not _load(w, two / "bad.sgs")
    _week(w)
    _settle()
    r, b = p._selected_building()
    assert (r.region_id, b.key) == (LUNA, MODULE)
    Old(p, "space key")()
    _settle()
    assert len(_orders(w)) == 1
    _week(w)
    assert len(_projects(w)) == 1


def test_a_late_screen_of_the_replaced_game_is_not_shown(win, two):
    w = win
    assert _load(w, two / "a.sgs")
    old, p = w.current_diff, w.region_inspector
    assert _load(w, two / "b.sgs")
    p.update_state(old)
    assert p._diff.tick.week == 1


def test_a_window_not_on_screen_opens_behind_the_waiting_input_too(win, two):
    w = win
    assert _load(w, two / "a.sgs")
    p = w.region_inspector  # never shown
    p.set_selected_region(LUNA)
    _select(p)
    old = Old(p, "clicks")
    old()
    assert _load(w, two / "b.sgs")
    old()
    _settle()
    assert _orders(w) == [] and not p._gate.closed
    old()
    _settle()
    assert len(_orders(w)) == 1


def test_orders_still_work_when_the_building_table_is_empty_or_hidden_after_a_load(win, two):
    """The barrier opens by any drawn control; a panel drawn only later opens then."""
    w = win
    assert _load(w, two / "a.sgs")
    p = _show(w)
    p.hide()
    assert _load(w, two / "b.sgs")
    _settle()
    p.show()
    _settle()
    _select(p)
    Old(p, "clicks")()
    _settle()
    assert len(_orders(w)) == 1


@pytest.mark.parametrize("drawings", [0, 1, 2])
@pytest.mark.parametrize("made", ["on the old screen", "in the gap", "as the new screen came"])
def test_the_settlement_test_module_button_too(win, tmp_path, made, drawings):
    """The opt-in settlement tab orders the same module with one click (its own screen names the old game by itself)."""
    from test_m5b_construction_gesture_r5 import _Rig, _show_settlement

    r = _Rig(tmp_path)
    try:
        btn = _show_settlement(r)
        assert btn.isEnabled() and not btn.visibleRegion().isEmpty()

        def old(*_):
            Old._mouse(btn, btn.rect().center())

        if made == "in the gap":
            r.worker.timeline_changed.connect(old)
        elif made == "as the new screen came":
            r.worker.state_diff_ready.connect(old)
        else:
            old()
        assert r.worker._try_load(str(r.b_path), 0, 1) is not None
        if made == "as the new screen came":
            r.worker.state_diff_ready.disconnect(old)
        for _ in range(drawings):
            btn.repaint()
        _settle()
        assert r.queued_builds() == [] and btn.isEnabled()
        Old._mouse(btn, btn.rect().center())
        _settle()
        assert [(c.module_type_id, c.timeline) for c in r.queued_builds()] == [(MODULE, r.worker.timeline)]
    finally:
        r.close()
