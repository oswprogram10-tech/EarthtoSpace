"""ETS-M5C-VOYAGE-CANCEL-STALE-VIEW-R1: a movement chosen and cancelled on game A's settlement tab stays as it is in game B.

A load clears the chosen row, so one old click on the cancel button does nothing. But an old click on the row AND one on the
button, both handled after B was shown, chose and cancelled a movement of B under B's load number.

Played, not written by hand: 200 settlers wait in orbit for their next leg in week 11 (A) and still in week 12 (B). "회항"
turns all of them round.
"""

from __future__ import annotations

import os
import time
from types import SimpleNamespace

import pytest

pytest.importorskip("PySide6")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import game.core.engine  # noqa: E402,F401  (engine before game.space)
from PySide6.QtCore import QEvent, QPoint, QPointF, Qt  # noqa: E402
from PySide6.QtGui import QKeyEvent, QMouseEvent  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication, QFileDialog, QMessageBox, QScrollArea  # noqa: E402

from test_m5c_passenger_stale_view import load, new_window, orders, play_saves, settle, show_button, wait, week  # noqa: E402

LEFT, NONE = Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier


def play_waiting_saves(w, folder) -> None:
    """turn_a and turn_b, a week apart: the 200 settlers sent from the window wait in orbit in both."""
    from game.core.persistence import save_simulation

    play_saves(w, folder)
    assert load(w, folder / "send_b.sgs")
    show_button(w, "send").click()
    for _ in range(10):
        week(w)
        if can_cancel(w):
            break
    for name in ("turn_a", "turn_b"):
        assert can_cancel(w) == [1], name
        save_simulation(w.worker._core, folder / f"{name}.sgs")
        week(w)


def tab_of(w):
    return w.space_agency_panel.settlement_tab


def can_cancel(w) -> list:
    v = tab_of(w)._view
    return [int(x.voyage_id) for x in v.voyages if x.cancellable] if v is not None else []


def records(w) -> list:
    """Every movement as the game keeps it."""
    return [dict(v) for v in w.worker._core.state.m5b_settlement["voyages"]]


def show_cancel(w):
    """The table's first row and the cancel button of the real window, both in sight."""
    show_button(w, "send")
    t = tab_of(w)
    p = t.cancel_btn.parentWidget()
    while p is not None:
        if isinstance(p, QScrollArea):
            p.ensureWidgetVisible(t.voy_table, 10, 10)
            p.ensureWidgetVisible(t.cancel_btn, 10, 10)
            settle()
        p = p.parentWidget()
    return t.voy_table.viewport(), t.cancel_btn


def row_spot(w) -> QPoint:
    table = tab_of(w).voy_table
    return table.visualItemRect(table.item(0, 0)).center()


def choose(w) -> None:
    show_cancel(w)
    QTest.mouseClick(tab_of(w).voy_table.viewport(), LEFT, NONE, row_spot(w))
    assert tab_of(w).cancel_btn.isEnabled()


def post_click(widget, c: QPoint) -> None:
    for t, held in ((QEvent.Type.MouseButtonPress, LEFT), (QEvent.Type.MouseButtonRelease, Qt.MouseButton.NoButton)):
        QApplication.postEvent(widget, QMouseEvent(t, QPointF(c), QPointF(widget.mapToGlobal(c)), LEFT, held, NONE))


def post_key(widget, key) -> None:
    for t in (QEvent.Type.KeyPress, QEvent.Type.KeyRelease):
        QApplication.postEvent(widget, QKeyEvent(t, key, NONE))


@pytest.fixture(scope="module")
def games(tmp_path_factory):
    app = QApplication.instance() or QApplication([])
    d = tmp_path_factory.mktemp("turn")
    w = new_window()
    play_waiting_saves(w, d)
    (d / "bad.sgs").write_bytes(b"not a save")
    assert load(w, d / "turn_b.sgs")  # B's next week with nobody touching anything
    week(w)
    control = w.worker._core.state.compute_state_hash()
    w.close()
    app.processEvents()
    return SimpleNamespace(a=d / "turn_a.sgs", b=d / "turn_b.sgs", bad=d / "bad.sgs", control=control)


@pytest.fixture
def win(games, monkeypatch):
    monkeypatch.setattr(QMessageBox, "warning", lambda *_a, **_k: None)
    w = new_window()
    yield w
    w.worker.stop()
    w.close()
    QApplication.instance().processEvents()


def nothing_happened_then_one_cancel_works(w, games) -> None:
    assert orders(w) == []
    week(w)
    assert w.worker._core.state.compute_state_hash() == games.control
    assert load(w, games.b)
    settle()
    choose(w)
    cancel = tab_of(w).cancel_btn
    QTest.mouseClick(cancel, LEFT)
    QTest.mouseClick(cancel, LEFT)  # (waiting for the next week: no second order)
    assert [(c.action, c.voyage_id, c.timeline) for c in orders(w)] == [("cancel", 1, w.worker.timeline)]
    before = records(w)
    week(w)
    assert len(records(w)) == len(before) + 1 and sum(v["kind"] == "RETURN" for v in records(w)) == 1  # turned round, once
    assert w.worker._core.state.compute_state_hash() != games.control


@pytest.mark.parametrize("drawings", [0, 1, 2])
@pytest.mark.parametrize("made", ["on the old screen", "in the gap", "as the new screen came", "all three"])
@pytest.mark.parametrize("kind", ["clicks", "keys"])
def test_a_row_and_a_cancel_that_waited_during_the_load_cancel_nothing(win, games, kind, made, drawings):
    w = win
    assert load(w, games.a)
    choose(w)
    viewport, cancel = show_cancel(w)
    spot = row_spot(w)

    def old(*_):
        if kind == "clicks":
            post_click(viewport, spot)
            post_click(cancel, cancel.rect().center())
        else:
            post_key(tab_of(w).voy_table, Qt.Key.Key_Down)
            post_key(cancel, Qt.Key.Key_Space)

    everything = made == "all three"
    signals = [s for s, name in ((w.worker.timeline_changed, "in the gap"), (w.worker.state_diff_ready, "as the new screen came"))
               if everything or made == name]
    for s in signals:
        s.connect(old)
    if everything or made == "on the old screen":
        old()
    assert load(w, games.b)
    for s in signals:
        s.disconnect(old)
    for _ in range(drawings):
        viewport.repaint()
        cancel.repaint()
        time.sleep(0.05)
    settle()
    assert orders(w) == []
    assert tab_of(w)._selected_uid() is None  # nothing of B was chosen either
    nothing_happened_then_one_cancel_works(w, games)


@pytest.mark.parametrize("held", ["still", "moved a little", "out and back", "space key"])
def test_a_cancel_pressed_on_the_old_game_is_gone_even_if_a_row_is_chosen_before_the_release(win, games, held):
    w = win
    assert load(w, games.a)
    choose(w)
    cancel = tab_of(w).cancel_btn
    if held == "space key":
        cancel.setFocus()
        QTest.keyPress(cancel, Qt.Key.Key_Space)
    else:
        QTest.mousePress(cancel, LEFT)
    assert cancel.isDown()
    assert load(w, games.b)
    settle()
    tab_of(w).voy_table.selectRow(0)  # (as the arrow keys do while the mouse is still held)
    assert cancel.isEnabled()
    c = cancel.rect().center()
    for p in {"moved a little": (c + QPoint(2, 0), c), "out and back": (QPoint(c.x(), -6), c)}.get(held, ()):
        QTest.mouseMove(cancel, p)
        settle()
    if held == "space key":
        QTest.keyRelease(cancel, Qt.Key.Key_Space)
    else:
        QTest.mouseRelease(cancel, LEFT)
    settle()
    nothing_happened_then_one_cancel_works(w, games)


def test_the_same_with_the_worker_thread(win, games):
    w = win
    assert load(w, games.a)
    choose(w)
    viewport, cancel = show_cancel(w)
    spot, done = row_spot(w), []
    w.worker.load_finished.connect(done.append)
    w.worker.start()
    wait(w.worker.isRunning)
    w.worker.request_load(str(games.b))
    t0 = time.monotonic()
    while w.worker.timeline != 2 and time.monotonic() - t0 < 60:
        time.sleep(0.005)  # the window is busy: nothing is handled while the worker loads
    time.sleep(0.1)
    post_click(viewport, spot)
    post_click(cancel, cancel.rect().center())
    wait(lambda: bool(done))
    settle()
    now = int(w.current_diff.tick.week)
    w.worker.request_step_once()
    wait(lambda: int(w.current_diff.tick.week) == now + 1)
    assert w.worker._core.state.compute_state_hash() == games.control


@pytest.mark.parametrize("how", ["failed", "file window cancelled"])
def test_the_chosen_row_and_the_press_go_on_through_a_failed_or_cancelled_load(win, games, how, monkeypatch):
    w = win
    assert load(w, games.b)
    choose(w)
    cancel = tab_of(w).cancel_btn
    QTest.mousePress(cancel, LEFT)
    if how == "failed":
        assert not load(w, games.bad)
    else:
        monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *_a, **_k: ("", ""))
        w._on_load_clicked()
    settle()
    assert cancel.isDown() and tab_of(w)._selected_uid() == 1
    QTest.mouseRelease(cancel, LEFT)
    assert [(c.action, c.voyage_id) for c in orders(w)] == [("cancel", 1)]


def test_the_chosen_row_and_the_press_go_on_through_a_week_of_the_same_game(win, games):
    w = win
    assert load(w, games.a)
    settle()
    choose(w)
    cancel = tab_of(w).cancel_btn
    QTest.mousePress(cancel, LEFT)
    week(w)
    assert tab_of(w)._selected_uid() == 1
    QTest.mouseRelease(cancel, LEFT)
    assert [(c.action, c.voyage_id) for c in orders(w)] == [("cancel", 1)]


@pytest.mark.parametrize("before", ["straight after the load", "after a press let go beside the button"])
def test_a_direct_press_action_needs_a_chosen_row_and_orders_once(win, games, before):
    """click() is what a screen reader's "Press" does."""
    w = win
    assert load(w, games.a)
    choose(w)
    cancel = tab_of(w).cancel_btn
    if before.startswith("after"):
        QTest.mousePress(cancel, LEFT)
        QTest.mouseMove(cancel, QPoint(5, -20))
        QTest.mouseRelease(cancel, LEFT, NONE, QPoint(5, -20))
    assert load(w, games.b)
    settle()
    cancel.click()
    assert orders(w) == []
    tab_of(w).voy_table.selectRow(0)
    cancel.click()
    assert [(c.action, c.timeline) for c in orders(w)] == [("cancel", w.worker.timeline)]


@pytest.mark.parametrize("where", ["another screen", "the same save again"])
def test_old_clicks_with_the_tab_out_of_sight_or_an_unchanged_screen(win, games, where):
    w = win
    assert load(w, games.a if where == "another screen" else games.b)
    choose(w)
    viewport, cancel = show_cancel(w)
    spot = row_spot(w)
    if where == "another screen":
        w.switch_panel(0)
    settle()
    post_click(viewport, spot)
    post_click(cancel, cancel.rect().center())
    assert load(w, games.b)
    settle()
    show_cancel(w)
    assert orders(w) == []
    assert tab_of(w)._selected_uid() is None
    nothing_happened_then_one_cancel_works(w, games)
