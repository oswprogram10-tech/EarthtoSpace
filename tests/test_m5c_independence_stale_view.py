"""ETS-M5C-INDEPENDENCE-COMMAND-SAFETY-R2: the old game's independence screen is no screen of the loaded game.

Independent Windows review of R1 (81a3e62): after a successful load the window learns the new load generation a moment
before it gets the loaded game's first screen. R1 dropped only the selection then; the old rows stayed, could be selected
again, and the answer was stamped with the NEW generation, so "peaceful independence" given on game A's row released
Shackleton in game B (owner 0 -> 6, 6 -> 7 countries). A and B here are both American, with the same Shackleton (same id
and uid) in crisis. The clicks are made exactly in that moment: in a slot connected after the window's own.
"""

from __future__ import annotations

import pytest

pytest.importorskip("PySide6")
from PySide6.QtCore import QEvent, QObject, QPointF, Qt  # noqa: E402
from PySide6.QtGui import QMouseEvent  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from game.core.commands import ReleaseRegionCommand, ResolveIndependenceCommand, SetTaxRateCommand  # noqa: E402
from game.core.persistence import save_simulation  # noqa: E402

from test_m5c_independence_command_safety import (  # noqa: E402,F401  (the R1 window, saves and helpers)
    LEO, LUNA, USA, _core, _items, _load, _open_crisis, _order_release, _owner, _release_button, _wait, _week, win)

ANSWERS = ("GRANT_AUTONOMY", "FEDERAL_COMPACT", "PEACEFUL_INDEPENDENCE", "CRACKDOWN")
TYPES = ("DOMINION", "PUPPET", "CHARTER_CORP", "INDEPENDENT")
COUNTRIES = 6


@pytest.fixture(scope="module")
def two(tmp_path_factory):
    """Games A and B: the same regions, ids, uids and open crises, one week and one treasury apart."""
    d = tmp_path_factory.mktemp("same_uid")
    a = _core(crisis=LUNA)
    _open_crisis(a.state, LEO)
    save_simulation(a, d / "a.sgs")
    b = _core(crisis=LUNA)
    b.step_week()
    _open_crisis(b.state, LEO)
    assert int(a.state.region_uid[LUNA]) == int(b.state.region_uid[LUNA])
    save_simulation(b, d / "b.sgs")
    (d / "bad.sgs").write_bytes(b"not a save")
    return d


def _show(w) -> None:
    p = w.politics_panel
    p._tabs.setCurrentIndex(1)
    p.setParent(None)  # (its own window: every control is on screen for real clicks)
    p.resize(900, 900)
    p.show()
    QApplication.processEvents()


def _click(widget, pos, posted: bool) -> None:
    if not posted:
        QTest.mouseClick(widget, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, pos)
        return
    for kind, held in ((QEvent.Type.MouseButtonPress, Qt.MouseButton.LeftButton),
                       (QEvent.Type.MouseButtonRelease, Qt.MouseButton.NoButton)):
        QApplication.postEvent(widget, QMouseEvent(kind, QPointF(pos), QPointF(widget.mapToGlobal(pos)),
                                                   Qt.MouseButton.LeftButton, held, Qt.KeyboardModifier.NoModifier))


class Player:
    """What a player does on the independence tab, with real or queued mouse events."""

    def __init__(self, w, posted: bool = False) -> None:
        self.w, self.p, self.posted = w, w.politics_panel, posted
        t = self.p._colony_table
        row = next(i for i in range(t.rowCount()) if t.item(i, 0).data(256) == LUNA)
        self.where = t.visualItemRect(t.item(row, 0)).center()  # where Shackleton's row is seen now

    def answer(self, choice: str) -> None:
        b = self.p._crisis_buttons[ANSWERS.index(choice)]
        _click(self.p._colony_table.viewport(), self.where, self.posted)
        _click(b, b.rect().center(), self.posted)
        if self.posted:
            QApplication.sendPostedEvents()
        self.p._on_resolve_crisis(choice)  # an old binding calls the handler itself

    def release(self, rtype: str) -> None:
        c, b = self.p._rel_region_combo, _release_button(self.w)
        self.p._rel_type_combo.setCurrentIndex(TYPES.index(rtype))
        c.setCurrentIndex(c.findData(LUNA))
        _click(b, b.rect().center(), self.posted)
        if self.posted:
            QApplication.sendPostedEvents()
        self.p._on_release_subject()


ACTS = [("answer", c) for c in ANSWERS] + [("release", t) for t in TYPES]


def _queued(w) -> list:
    return [c for c in list(w.worker._cmd_queue.queue) if isinstance(c, (ReleaseRegionCommand, ResolveIndependenceCommand))]


def _loaded_control(w, path) -> str:
    """The hash of the loaded game's first week when nobody touches anything."""
    assert _load(w, path)
    _week(w)
    return w.worker._core.state.compute_state_hash()


@pytest.mark.parametrize("posted", [False, True], ids=["clicks", "queued events"])
@pytest.mark.parametrize("act,arg", ACTS, ids=[a for _, a in ACTS])
def test_the_old_screen_orders_nothing_in_the_loaded_game(win, two, act, arg, posted):
    w = win
    control = _loaded_control(w, two / "b.sgs")
    assert _load(w, two / "a.sgs")
    _show(w)
    player = Player(w, posted)
    w.politics_panel._colony_table.selectRow(1)
    did = []

    def in_the_gap(_generation):
        assert w.current_diff.tick.week == 0  # still game A's screen everywhere else
        getattr(player, act)(arg)
        did.append(1)

    w.worker.timeline_changed.connect(in_the_gap)
    assert _load(w, two / "b.sgs")
    assert did == [1] and w.current_diff.tick.week == 1
    assert _queued(w) == []
    _week(w)
    st = w.worker._core.state
    assert _owner(w, LUNA) == USA and int(st.country_id.shape[0]) == COUNTRIES
    assert st.compute_state_hash() == control


@pytest.mark.parametrize("act,arg", ACTS, ids=[a for _, a in ACTS])
def test_the_loaded_games_own_screen_orders_as_before(win, two, act, arg):
    w = win
    assert _load(w, two / "a.sgs")
    assert _load(w, two / "b.sgs")
    _show(w)
    player = Player(w)
    getattr(player, act)(arg)  # one click and one direct call
    sent = _queued(w)
    assert len(sent) == 2 and {c.timeline for c in sent} == {w.worker.timeline}
    if act == "release":
        assert {(c.region_ids, c.release_type) for c in sent} == {((LUNA,), arg)}
    else:
        assert {(c.region_id, c.choice) for c in sent} == {(LUNA, arg)}
    _week(w)
    st = w.worker._core.state
    assert (_owner(w, LUNA) != USA) == (act == "release" or arg == "PEACEFUL_INDEPENDENCE")
    assert LUNA not in [int(c["region_id"]) for c in st.independence_crises] and _owner(w, LEO) == USA


@pytest.mark.parametrize("act,arg", ACTS, ids=[a for _, a in ACTS])
def test_input_queued_on_the_old_screen_and_delivered_after_the_new_rows_orders_nothing(win, two, act, arg):
    """The window was busy with the load: the clicks waited in the queue and arrive when game B's rows are already there,
    but not yet drawn. Once drawn, the same clicks work."""
    w = win
    assert _load(w, two / "a.sgs")
    _show(w)
    p, t = w.politics_panel, w.politics_panel._colony_table
    player = Player(w)
    b = p._crisis_buttons[ANSWERS.index(arg)] if act == "answer" else _release_button(w)

    def clicks(_generation=None):
        _click(t.viewport(), player.where, True)
        _click(b, b.rect().center(), True)

    w.worker.timeline_changed.connect(clicks)
    assert _load(w, two / "b.sgs")
    w.worker.timeline_changed.disconnect(clicks)
    assert t.rowCount() == 2
    if act == "release":
        p._rel_region_combo.setCurrentIndex(p._rel_region_combo.findData(LUNA))  # (the click on the button is what waited)
    QApplication.sendPostedEvents()
    assert _queued(w) == [] and p._crisis_key is None
    QApplication.processEvents()  # game B's tab is drawn
    clicks()
    QApplication.processEvents()
    assert len(_queued(w)) == 1 and _queued(w)[0].timeline == w.worker.timeline


class Gap(QObject):
    """A slot of the window's own thread, called between the generation and the first screen (real worker thread)."""

    def __init__(self, act) -> None:
        super().__init__()
        self.act, self.weeks = act, []

    def go(self, _generation: int) -> None:
        self.weeks.append(self.act())


@pytest.mark.parametrize("posted", [False, True], ids=["clicks", "queued events"])
@pytest.mark.parametrize("act,arg", [("answer", "PEACEFUL_INDEPENDENCE"), ("release", "INDEPENDENT")])
def test_the_same_with_the_worker_thread(win, two, act, arg, posted):
    w = win
    assert _load(w, two / "a.sgs")
    _show(w)
    player = Player(w, posted)

    def do():
        week = int(w.current_diff.tick.week)
        getattr(player, act)(arg)
        return week

    gap = Gap(do)
    w.worker.timeline_changed.connect(gap.go, Qt.ConnectionType.QueuedConnection)
    done = []
    w.worker.load_finished.connect(done.append)
    w.worker.start()
    _wait(lambda: w.worker.isRunning())
    w.worker.request_load(str(two / "b.sgs"))
    _wait(lambda: done and w.current_diff.tick.week == 1)
    assert gap.weeks == [0], "the clicks were made while game A's screen was still shown"
    w.worker.request_step_once()
    _wait(lambda: w.current_diff.tick.week == 2)
    assert w.worker.stop()
    assert _owner(w, LUNA) == USA and int(w.worker._core.state.country_id.shape[0]) == COUNTRIES


def test_a_screen_of_the_replaced_game_arriving_late_is_refused(win, two):
    w = win
    assert _load(w, two / "a.sgs")
    old = w.current_diff
    p = w.politics_panel
    late = []

    def in_the_gap(_generation):
        p.update_state(old)
        late.append((p._colony_table.rowCount(), _items(w)))

    w.worker.timeline_changed.connect(in_the_gap)
    assert _load(w, two / "b.sgs")
    assert late == [(0, [])]
    shown = p._diff
    assert shown.tick.week == 1 and p._colony_table.rowCount() == 2 and len(_items(w)) == 2
    p.update_state(old)  # also after the loaded game's own screen (same ids, uids and counts)
    assert p._diff is shown


def test_an_order_carries_the_generation_of_the_screen_it_was_made_on(win, two):
    """Second barrier: were an old screen ever to send, its order names the old game and the worker drops it."""
    w = win
    assert _load(w, two / "a.sgs")
    p, sent = w.politics_panel, []
    p.command_emitted.connect(sent.append)
    c = p._rel_region_combo
    c.setCurrentIndex(c.findData(LUNA))
    p._on_release_subject()
    p._colony_table.selectRow(1)
    p._on_resolve_crisis("CRACKDOWN")
    assert [x.timeline for x in sent] == [w.worker.timeline] * 2


@pytest.mark.parametrize("how", ["failed", "never asked"])
@pytest.mark.parametrize("act,arg", ACTS, ids=[a for _, a in ACTS])
def test_a_failed_load_and_ordinary_weeks_keep_the_screen_and_the_choices(win, two, act, arg, how):
    w = win
    assert _load(w, two / "a.sgs")
    _show(w)
    t, c = w.politics_panel._colony_table, w.politics_panel._rel_region_combo
    player = Player(w)
    t.selectRow(1)
    c.setCurrentIndex(c.findData(LUNA))
    if how == "failed":
        assert not _load(w, two / "bad.sgs")
    _week(w)
    assert [i.row() for i in t.selectionModel().selectedRows()] == [1] and c.currentData() == LUNA
    assert all(b.isEnabled() for b in w.politics_panel._crisis_buttons) and _release_button(w).isEnabled()
    getattr(player, act)(arg)
    assert len(_queued(w)) == 2
    _week(w)
    assert LUNA not in [int(x["region_id"]) for x in w.worker._core.state.independence_crises]


def test_other_politics_orders_are_not_disabled_in_the_gap(win, two):
    """Only the independence view waits; tax keeps its existing (test-pinned) contract."""
    w = win
    assert _load(w, two / "a.sgs")
    w.politics_panel._tax_spin.setValue(4)
    w.worker.timeline_changed.connect(lambda _g: w.politics_panel._on_apply_tax())
    assert _load(w, two / "b.sgs")
    assert [type(c) for c in w.worker._cmd_queue.queue] == [SetTaxRateCommand]


def test_two_loads_in_a_row_need_the_last_games_screen(win, two):
    w = win
    assert _load(w, two / "a.sgs")
    assert _load(w, two / "b.sgs")
    b_screen = w.current_diff
    p = w.politics_panel
    assert _load(w, two / "a.sgs")
    p.update_state(b_screen)
    assert p._diff.tick.week == 0
    _order_release(w, LUNA)
    _week(w)
    assert _owner(w, LUNA) != USA
