"""ETS-M5C-PASSENGER-STALE-VIEW-R1: a passenger order pressed on game A's settlement tab sends nobody in game B.

Independent Windows review of construction R1 (c8acd1c), the same on independence R3: with the opt-in settlement test,
1. module built, A = week 8, B = week 9: an old click on "정착민 보내기" handled after B was shown sent 200 people of B;
2. five residents, A = week 14, B = week 15: an old click on "귀환시키기" sent one of B's residents home;
3. pressed on A and released on B ordered in B as well.
The order carried B's load generation, so the worker let it through.

Everything here is played: the saves come from a real window on the test start, nothing in them is written by hand.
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

from game.core.commands import BuildModuleCommand, SettlementCommand  # noqa: E402
from game.space import settlement as S  # noqa: E402

SCEN = "data/scenario_2035.json"
LABORER = 2  # the profession both forms show after a load
SENT = 200  # and the number of people "정착민 보내기" shows
ACTS = ("send", "back")
KIND = {"send": ("dispatch", "SETTLE", SENT), "back": ("withdraw", "RETURN", 1)}


def settle(seconds: float = 0.0) -> None:
    app, end = QApplication.instance(), time.monotonic() + seconds
    for _ in range(4):
        app.processEvents()
    while time.monotonic() < end:
        app.processEvents()
        time.sleep(0.002)


def wait(cond, secs: float = 120.0) -> None:
    t = time.monotonic()
    while not cond():
        QApplication.instance().processEvents()
        assert time.monotonic() - t < secs, "timed out"
        time.sleep(0.005)


def new_window():
    from game.ui.main_window import MainWindow

    w = MainWindow(scenario_path=SCEN, player_country_id=0, start_worker=False, start_variant=S.START_VARIANT)
    w.worker._core.set_player_country(0)
    return w


def week(w) -> None:
    w._on_state_diff(w.worker._execute_one_week(True, 1, 0))


def play_saves(w, folder) -> dict:
    """Four saves of one played game: module built (A, then B a week later), five residents (A, then B a week later)."""
    from game.core.persistence import save_simulation

    core, st = w.worker._core, w.worker._core.state
    site = S.site_region(st)

    def save(name):
        save_simulation(w.worker._core, folder / f"{name}.sgs")
        weeks[name] = int(w.worker._core.current_week)

    weeks: dict = {}
    core.enqueue_commands([BuildModuleCommand(country_id=0, site_id=site, module_type_id=S.HAB_KEY)])
    hab = next(b for b in range(st.bldg_id.shape[0]) if st.bldg_idx_to_key[b] == S.HAB_KEY and st.bldg_region_id[b] == site)
    for _ in range(60):
        week(w)
        if int(st.bldg_level[hab]) == 1:
            break
    save("send_a")
    week(w)
    save("send_b")
    core.enqueue_commands([SettlementCommand(country_id=0, action="dispatch", region_id=0, profession=LABORER, count=5,
                                             request_id="first")])
    for _ in range(60):
        week(w)
        if S.residents(st, site) == 5:
            break
    assert S.residents(st, site) == 5
    save("back_a")
    week(w)
    save("back_b")
    return weeks


def show_button(w, act):
    """The settlement tab of the real window with the button of ``act`` in sight."""
    if not w.isVisible():
        w.show()
    w.switch_panel(1)
    pnl = w.space_agency_panel
    pnl._tabs.setCurrentIndex(pnl._settlement_tab_index)
    settle()
    tab = pnl.settlement_tab
    b = {"send": tab.send_btn, "back": tab.back_btn}[act]
    p = b.parentWidget()
    while p is not None:  # every scroll area around it, the inner one first
        if isinstance(p, QScrollArea):
            p.ensureWidgetVisible(b, 10, 30)
            settle()
        p = p.parentWidget()
    return b


def orders(w) -> list:
    return [c for c in list(w.worker._cmd_queue.queue) if isinstance(c, SettlementCommand)]


def voyages(w) -> list:
    return [(v["kind"], int(v["n"])) for v in w.worker._core.state.m5b_settlement["voyages"]]


@pytest.fixture(scope="module")
def games(tmp_path_factory):
    app = QApplication.instance() or QApplication([])
    d = tmp_path_factory.mktemp("people")
    w = new_window()
    weeks = play_saves(w, d)
    assert weeks["send_b"] == weeks["send_a"] + 1 and weeks["back_b"] == weeks["back_a"] + 1
    (d / "bad.sgs").write_bytes(b"not a save")
    control = {}
    for act in ACTS:  # B's next week with nobody touching anything
        assert w.worker._try_load(str(d / f"{act}_b.sgs"), 0, 1) is not None
        week(w)
        control[act] = w.worker._core.state.compute_state_hash()
    w.close()
    app.processEvents()
    return SimpleNamespace(dir=d, control=control)


@pytest.fixture
def win(games, monkeypatch):
    monkeypatch.setattr(QMessageBox, "warning", lambda *_a, **_k: None)
    w = new_window()
    yield w
    w.worker.stop()
    w.close()
    QApplication.instance().processEvents()


def load(w, path) -> bool:
    return w.worker._try_load(str(path), 0, 1) is not None


def post(widget, kind: str) -> None:
    """A click or the Space key that waits in Qt's queue."""
    if kind == "space key":
        for t in (QEvent.Type.KeyPress, QEvent.Type.KeyRelease):
            QApplication.postEvent(widget, QKeyEvent(t, Qt.Key.Key_Space, Qt.KeyboardModifier.NoModifier))
        return
    c = widget.rect().center()
    for t, held in ((QEvent.Type.MouseButtonPress, Qt.MouseButton.LeftButton),
                    (QEvent.Type.MouseButtonRelease, Qt.MouseButton.NoButton)):
        QApplication.postEvent(widget, QMouseEvent(t, QPointF(c), QPointF(widget.mapToGlobal(c)), Qt.MouseButton.LeftButton,
                                                   held, Qt.KeyboardModifier.NoModifier))


def nothing_happened_then_one_order_works(w, games, act) -> None:
    assert orders(w) == []
    before = voyages(w)
    week(w)
    assert voyages(w) == before
    assert w.worker._core.state.compute_state_hash() == games.control[act]
    settle()
    b = show_button(w, act)
    assert b.isEnabled()
    QTest.mouseClick(b, Qt.MouseButton.LeftButton)
    QTest.mouseClick(b, Qt.MouseButton.LeftButton)  # (waiting for the next week: no second order)
    action, kind, n = KIND[act]
    assert [(c.action, c.count, c.timeline) for c in orders(w)] == [(action, n, w.worker.timeline)]
    week(w)
    assert voyages(w) == [*before, (kind, n)]


@pytest.mark.parametrize("drawings", [0, 1, 2])
@pytest.mark.parametrize("made", ["on the old screen", "in the gap", "as the new screen came", "all three"])
@pytest.mark.parametrize("kind", ["clicks", "space key"])
@pytest.mark.parametrize("act", ACTS)
def test_input_that_waited_during_the_load_sends_nobody(win, games, act, kind, made, drawings):
    w = win
    assert load(w, games.dir / f"{act}_a.sgs")
    b = show_button(w, act)
    assert b.isEnabled() and not b.visibleRegion().isEmpty()

    def old(*_):
        post(b, kind)

    everything = made == "all three"
    if everything or made == "in the gap":
        w.worker.timeline_changed.connect(old)
    if everything or made == "as the new screen came":
        w.worker.state_diff_ready.connect(old)
    if everything or made == "on the old screen":
        old()
    assert load(w, games.dir / f"{act}_b.sgs")
    if everything or made == "in the gap":
        w.worker.timeline_changed.disconnect(old)
    if everything or made == "as the new screen came":
        w.worker.state_diff_ready.disconnect(old)
    for _ in range(drawings):
        b.repaint()
        time.sleep(0.05)
    settle()
    nothing_happened_then_one_order_works(w, games, act)


@pytest.mark.parametrize("held", ["still", "moved a little", "out and back", "space key"])
@pytest.mark.parametrize("pressed", ["before the load", "in the gap"])
@pytest.mark.parametrize("act", ACTS)
def test_pressed_on_the_old_game_and_released_on_the_loaded_one_sends_nobody(win, games, act, pressed, held):
    w = win
    assert load(w, games.dir / f"{act}_a.sgs")
    b = show_button(w, act)
    handle, left, none = b.window().windowHandle(), Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier

    def at(dx=0, dy=0):
        return b.mapTo(b.window(), b.rect().center()) + QPoint(dx, dy)

    down = []

    def press(*_):
        if held == "space key":
            b.setFocus()
            QTest.keyPress(b, Qt.Key.Key_Space)
        else:
            QTest.mousePress(handle, left, none, at())
        down.append(b.isDown())

    if pressed == "in the gap":
        w.worker.timeline_changed.connect(press)
    else:
        press()
    assert load(w, games.dir / f"{act}_b.sgs")
    if pressed == "in the gap":
        w.worker.timeline_changed.disconnect(press)
    settle()
    down.append(b.isDown())
    if held == "moved a little":
        QTest.mouseMove(handle, at(2, 0))
        settle()
        QTest.mouseMove(handle, at())
    elif held == "out and back":
        QTest.mouseMove(handle, b.mapTo(b.window(), QPoint(b.width() // 2, -6)))
        settle()
        QTest.mouseMove(handle, at())
    settle()
    down.append(b.isDown())
    if held == "space key":
        QTest.keyRelease(b, Qt.Key.Key_Space)
    else:
        QTest.mouseRelease(handle, left, none, at())
    settle()
    nothing_happened_then_one_order_works(w, games, act)
    assert down == [True, False, False]  # let go by the load, and never down again before the release


@pytest.mark.parametrize("how", ["clicks that waited", "held press"])
@pytest.mark.parametrize("act", ACTS)
def test_the_same_with_the_worker_thread(win, games, act, how):
    w = win
    assert load(w, games.dir / f"{act}_a.sgs")
    b = show_button(w, act)
    done = []
    w.worker.load_finished.connect(done.append)
    w.worker.start()
    wait(w.worker.isRunning)
    if how == "held press":
        QTest.mousePress(b, Qt.MouseButton.LeftButton)
        assert b.isDown()
    w.worker.request_load(str(games.dir / f"{act}_b.sgs"))
    t0 = time.monotonic()
    while not w.worker.timeline == 2 and time.monotonic() - t0 < 60:
        time.sleep(0.005)  # the window is busy: nothing is handled while the worker loads
    time.sleep(0.1)
    if how != "held press":
        post(b, "clicks")
    wait(lambda: bool(done))
    settle()
    if how == "held press":
        QTest.mouseRelease(b, Qt.MouseButton.LeftButton)
    settle()
    now = int(w.current_diff.tick.week)
    before = voyages(w)
    w.worker.request_step_once()
    wait(lambda: int(w.current_diff.tick.week) == now + 1)
    assert voyages(w) == before
    settle()
    QTest.mouseClick(show_button(w, act), Qt.MouseButton.LeftButton)
    w.worker.request_step_once()
    wait(lambda: int(w.current_diff.tick.week) == now + 2)
    assert voyages(w) == [*before, KIND[act][1:]]


@pytest.mark.parametrize("how", ["failed", "file window cancelled", "never asked"])
@pytest.mark.parametrize("act", ACTS)
def test_a_press_goes_on_through_a_failed_or_cancelled_load(win, games, act, how, monkeypatch):
    w = win
    assert load(w, games.dir / f"{act}_b.sgs")
    b = show_button(w, act)
    before, tab = voyages(w), w.space_agency_panel.settlement_tab
    (tab.count_spin if act == "send" else tab.back_spin).setValue(3)  # what the player typed stays as well
    QTest.mousePress(b, Qt.MouseButton.LeftButton)
    if how == "failed":
        assert not load(w, games.dir / "bad.sgs")
    elif how == "file window cancelled":
        monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *_a, **_k: ("", ""))
        w._on_load_clicked()
    settle()
    assert b.isDown()
    QTest.mouseRelease(b, Qt.MouseButton.LeftButton)
    settle()
    assert [(c.action, c.count) for c in orders(w)] == [(KIND[act][0], 3)]
    week(w)
    assert voyages(w) == [*before, (KIND[act][1], 3)]


@pytest.mark.parametrize("act", ACTS)
def test_a_weekly_screen_of_the_same_game_during_a_press_orders_once(win, games, act):
    w = win
    assert load(w, games.dir / f"{act}_a.sgs")
    b = show_button(w, act)
    before = voyages(w)
    QTest.mousePress(b, Qt.MouseButton.LeftButton)
    week(w)
    QTest.mouseRelease(b, Qt.MouseButton.LeftButton)
    assert len(orders(w)) == 1
    week(w)
    assert voyages(w) == [*before, KIND[act][1:]]


@pytest.mark.parametrize("act", ACTS)
def test_a_direct_press_action_orders_once_after_a_load(win, games, act):
    """click() is what a screen reader's "Press" does: no mouse event, judged on the screen shown now."""
    w = win
    assert load(w, games.dir / f"{act}_a.sgs")
    show_button(w, act)
    assert load(w, games.dir / f"{act}_b.sgs")
    settle()
    show_button(w, act).click()
    assert [c.timeline for c in orders(w)] == [w.worker.timeline]


@pytest.mark.parametrize("act", ACTS)
def test_opening_the_same_save_again_drops_old_clicks_and_takes_new_ones(win, games, act):
    """The loaded screen says the same as the old one, so the protection cannot lean on anything that differs."""
    w = win
    tab = w.space_agency_panel.settlement_tab
    for _ in range(2):
        assert load(w, games.dir / f"{act}_b.sgs")
        b = show_button(w, act)
    settle()
    post(b, "clicks")
    assert load(w, games.dir / f"{act}_b.sgs")
    settle()
    assert orders(w) == [] and not tab._passenger_gate.closed
    nothing_happened_then_one_order_works(w, games, act)


@pytest.mark.parametrize("act", ACTS)
def test_a_press_let_go_beside_the_button_before_a_load_does_not_block_the_next_order(win, games, act):
    w = win
    assert load(w, games.dir / f"{act}_a.sgs")
    b = show_button(w, act)
    QTest.mousePress(b, Qt.MouseButton.LeftButton)
    QTest.mouseMove(b, QPoint(b.width() // 2, -20))
    QTest.mouseRelease(b, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, QPoint(b.width() // 2, -20))
    assert orders(w) == []
    assert load(w, games.dir / f"{act}_b.sgs")
    settle()
    show_button(w, act).click()
    assert [(c.action, c.timeline) for c in orders(w)] == [(KIND[act][0], w.worker.timeline)]


@pytest.mark.parametrize("act", ACTS)
def test_old_clicks_with_the_tab_out_of_sight_and_shown_again(win, games, act):
    w = win
    assert load(w, games.dir / f"{act}_a.sgs")
    b = show_button(w, act)
    w.switch_panel(0)
    settle()
    post(b, "clicks")
    assert load(w, games.dir / f"{act}_b.sgs")
    post(b, "clicks")
    settle()
    show_button(w, act)
    nothing_happened_then_one_order_works(w, games, act)
