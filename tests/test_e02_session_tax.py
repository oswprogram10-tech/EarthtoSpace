"""E02-SESSION-TAX-R1: an order given in one game never acts on the game that a load puts in its place.

The Windows review's case (2035, the USA, Shackleton, week 0): save A (treasury 1,200,000, nothing under construction) and
save B (the same week, one habitat module ordered: treasury 1,196,978, 6,044 in escrow). Load A, set the tax to 3 while
paused, load B, play a week: the loaded game B must go on exactly as if it had been the only one loaded.

Every check compares with a control game: B loaded by itself and played with the same AI, without a window.
"""

from __future__ import annotations

import copy
import os
import time
from dataclasses import fields
from pathlib import Path

import numpy as np
import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6")
from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication, QFileDialog, QMessageBox, QPushButton  # noqa: E402

from game.ai import evaluate_all_ai_countries  # noqa: E402
from game.core.commands import BuildModuleCommand, SetTaxRateCommand  # noqa: E402
from game.core.engine import SimulationCore  # noqa: E402
from game.core.persistence import load_simulation, save_simulation  # noqa: E402
from game.ui.main_window import MainWindow  # noqa: E402

SCENARIO = Path(__file__).resolve().parents[1] / "data" / "scenario_2035.json"
USA, LUNA, MODULE = 0, 8, "building.space_hab_module"


@pytest.fixture(scope="module")
def saves(tmp_path_factory):
    d = tmp_path_factory.mktemp("same_week")
    core = SimulationCore.load_scenario(SCENARIO)
    core.set_player_country(USA)
    save_simulation(core, d / "a.sgs")
    st = core.state
    assert (int(st.current_week), float(st.country_treasury[USA]), int(st.country_tax_level[USA])) == (0, 1_200_000.0, 2)
    assert st.construction_queue == []
    core.enqueue_commands([BuildModuleCommand(USA, LUNA, MODULE)])
    core.apply_pending_commands()
    save_simulation(core, d / "b.sgs")
    q, = st.construction_queue
    assert (int(st.current_week), float(st.country_treasury[USA]), float(q["escrow_cash"])) == (0, 1_196_978.0, 6_044.0)
    assert (q["queue_id"], q["building_id"], q["points_done"], q["required_points"]) == (1, 56, 0.0, 220.0)
    (d / "bad.sgs").write_bytes(b"not a save")
    return d


@pytest.fixture
def win(monkeypatch):
    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(QMessageBox, "warning", lambda *_: None)
    w = MainWindow(str(SCENARIO), player_country_id=USA, start_worker=False)
    w.said = []
    w.worker.status_message.connect(w.said.append)
    try:
        yield w
    finally:
        w.worker.stop()
        w.close()
        app.processEvents()


def _whole(core) -> dict:
    """Every field of the state (the state hash leaves some out), so also the construction queue, the money and the RNG."""
    out = {}
    for f in fields(core.state):
        v = getattr(core.state, f.name)
        out[f.name] = (v.dtype.str, v.shape, v.tobytes()) if isinstance(v, np.ndarray) else copy.deepcopy(v)
    return out


def _control(path, weeks: int = 1, orders=()) -> SimulationCore:
    """The save alone: loaded, played by the same AI, ``orders`` of the player in the first week."""
    core = load_simulation(path)
    core.set_player_country(USA)
    ai = [c for c in range(int(core.state.country_id.shape[0])) if c != USA]
    for k in range(weeks):
        core.enqueue_commands(list(orders) if k == 0 else [])
        core.enqueue_commands(evaluate_all_ai_countries(core.create_snapshot(), ai))
        core.step_week()
    return core


def _same(core, control) -> None:
    a, b = _whole(core), _whole(control)
    assert [k for k in a if a[k] != b[k]] == []
    assert core.get_state_hash() == control.get_state_hash()
    assert core.state.total_system_money() == control.state.total_system_money()
    assert [(w, [c.to_log_key() for c in cs]) for w, cs in core.executed_commands_history] == \
        [(w, [c.to_log_key() for c in cs]) for w, cs in control.executed_commands_history]
    assert [(c.to_log_key(), r) for c, r in core.last_command_rejections] == \
        [(c.to_log_key(), r) for c, r in control.last_command_rejections]


def _load(w, path) -> bool:
    ok = w.worker._try_load(str(path), w.worker.player_country_id, 1) is not None
    QApplication.processEvents()
    return ok


def _week(w) -> None:
    w._on_state_diff(w.worker._execute_one_week(True, 1, w.worker.player_country_id))


def _apply_button(w) -> QPushButton:
    return next(b for b in w.politics_panel.findChildren(QPushButton) if b.text() == "적용")


def _set_tax(w, level: int, pause: bool | None = None) -> None:
    n = w.worker._cmd_queue.qsize()
    w.politics_panel._tax_spin.setValue(level)
    if pause is not None:
        w.politics_panel._pause_chk.setChecked(pause)
    _apply_button(w).click()
    assert w.worker._cmd_queue.qsize() == n + 1


def _build(w) -> None:
    w.region_inspector.command_emitted.emit(BuildModuleCommand(USA, LUNA, MODULE))


def _player_orders(w) -> list[str]:
    """The player's orders applied in the last week."""
    return [c.to_log_key() for c in w.worker._core.executed_commands_history[-1][1] if int(c.country_id) == USA]


# ------------------------------------------------------------------ 1. the reported case and its order variants
FIRST = {
    "tax": lambda w: _set_tax(w, 3),
    "tax and construction pause": lambda w: _set_tax(w, 3, pause=True),
    "two tax orders": lambda w: (_set_tax(w, 3), _set_tax(w, 5)),
    "tax, then a module": lambda w: (_set_tax(w, 3), _build(w)),
    "a module, then tax": lambda w: (_build(w), _set_tax(w, 3)),
}


@pytest.mark.parametrize("orders", FIRST)
def test_orders_of_game_a_never_act_on_game_b(win, saves, orders):
    w = win
    assert _load(w, saves / "a.sgs")
    FIRST[orders](w)
    n = w.worker._cmd_queue.qsize()
    assert _load(w, saves / "b.sgs")
    p = w.current_diff.player
    assert (float(p.treasury), int(p.tax_level)) == (1_196_978.0, 2)  # B's first screen
    assert w.politics_panel._tax_spin.value() == 2 and not w.politics_panel._pause_chk.isChecked()
    assert _whole(w.worker._core) == _whole(load_simulation(saves / "b.sgs"))
    _week(w)
    _same(w.worker._core, _control(saves / "b.sgs"))
    assert _player_orders(w) == []
    said = [m for m in w.said if "불러오기 전 게임에서 낸" in m]
    assert sum(int(m.split("건")[0].rsplit(" ", 1)[-1]) if "건설 주문" not in m else 1 for m in said) == n
    _week(w)
    _same(w.worker._core, _control(saves / "b.sgs", 2))  # nothing comes late either
    assert w.said.count(said[0]) == 1


def test_the_same_save_loaded_again_and_a_way_back_are_new_games_too(win, saves):
    w = win
    for path in ("a.sgs", "b.sgs", "a.sgs"):
        assert _load(w, saves / path)
        _set_tax(w, 4)
    assert _load(w, saves / "a.sgs")
    _week(w)
    _same(w.worker._core, _control(saves / "a.sgs"))


# ------------------------------------------------------------------ 2. the running game keeps its orders
def test_a_tax_order_of_the_running_game_is_applied_once(win, saves):
    w = win
    assert _load(w, saves / "a.sgs")
    _set_tax(w, 3)
    _week(w)
    assert _player_orders(w) == ["TAX:0:3:0"]
    _week(w)
    assert _player_orders(w) == []
    _same(w.worker._core, _control(saves / "a.sgs", 2, [SetTaxRateCommand(USA, 3, False)]))


def test_an_order_given_on_the_loaded_game_is_applied_and_its_saved_project_goes_on(win, saves):
    w = win
    assert _load(w, saves / "a.sgs")
    _set_tax(w, 5)
    assert _load(w, saves / "b.sgs")
    _set_tax(w, 3)
    _week(w)
    assert _player_orders(w) == ["TAX:0:3:0"]
    control = _control(saves / "b.sgs", 1, [SetTaxRateCommand(USA, 3, False)])
    _same(w.worker._core, control)
    q, = w.worker._core.state.construction_queue
    assert (q["queue_id"], q["building_id"]) == (1, 56)
    assert q["escrow_cash"] == _control(saves / "b.sgs").state.construction_queue[0]["escrow_cash"]


@pytest.mark.parametrize("how", ["failed", "file dialog cancelled"])
def test_a_failed_or_cancelled_load_keeps_the_game_and_its_orders_once(win, saves, monkeypatch, how):
    w = win
    assert _load(w, saves / "a.sgs")
    _set_tax(w, 3)
    _build(w)
    before, generation = _whole(w.worker._core), w.worker.timeline
    if how == "failed":
        assert not _load(w, saves / "bad.sgs")
    else:
        monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *a, **k: ("", ""))
        w._on_load_clicked()
        assert w.worker._pending_load_path is None
    assert _whole(w.worker._core) == before and w.worker.timeline == generation
    _week(w)
    assert _player_orders(w) == [f"BUILD:0:{LUNA}:{MODULE}:1", "TAX:0:3:0"]
    _week(w)
    _same(w.worker._core, _control(saves / "a.sgs", 2, [SetTaxRateCommand(USA, 3, False),
                                                       BuildModuleCommand(USA, LUNA, MODULE)]))


def test_success_then_failure_keeps_only_the_new_games_order(win, saves):
    w = win
    assert _load(w, saves / "a.sgs")
    _set_tax(w, 5)
    assert _load(w, saves / "b.sgs")
    _set_tax(w, 1)
    assert not _load(w, saves / "bad.sgs")
    _week(w)
    _same(w.worker._core, _control(saves / "b.sgs", 1, [SetTaxRateCommand(USA, 1, False)]))


@pytest.mark.parametrize("scenario", ["scenario_1836.json", "scenario_1957.json"])
def test_the_other_starts_have_the_same_boundary(monkeypatch, tmp_path, scenario):
    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(QMessageBox, "warning", lambda *_: None)
    w = MainWindow(str(SCENARIO.with_name(scenario)), player_country_id=USA, start_worker=False)
    try:
        core = w.worker._core
        core.set_player_country(USA)
        save_simulation(core, tmp_path / "a.sgs")
        core.enqueue_commands([SetTaxRateCommand(USA, 1, False)])
        core.apply_pending_commands()
        save_simulation(core, tmp_path / "b.sgs")
        (tmp_path / "bad.sgs").write_bytes(b"not a save")
        assert _load(w, tmp_path / "a.sgs")
        assert int(w.current_diff.player.tax_level) != 1
        _set_tax(w, 4, pause=True)
        assert _load(w, tmp_path / "b.sgs")
        _week(w)
        _same(w.worker._core, _control(tmp_path / "b.sgs"))
        _set_tax(w, 4)  # the running game's own, through a failed load
        assert not _load(w, tmp_path / "bad.sgs")
        _week(w)
        assert _player_orders(w) == ["TAX:0:4:0"] and int(w.worker._core.state.country_tax_level[USA]) == 4
    finally:
        w.worker.stop()
        w.close()
        app.processEvents()


def test_a_new_game_starts_without_the_orders_of_another_window(win, saves):
    """A new game is a new window with its own worker: nothing of the first game's queue is in it."""
    w = win
    _set_tax(w, 4)
    other = MainWindow(str(SCENARIO), player_country_id=USA, start_worker=False)
    try:
        assert other.worker._cmd_queue.empty()
        _week(other)
        _same(other.worker._core, _control(saves / "a.sgs"))
    finally:
        other.worker.stop()
        other.close()
    _week(w)
    assert _player_orders(w) == ["TAX:0:4:0"]


# ------------------------------------------------------------------ 3. around the moment of the load
def test_a_click_between_the_news_of_the_load_and_its_first_screen_belongs_to_the_old_game(win, saves):
    w = win
    assert _load(w, saves / "a.sgs")
    w.politics_panel._tax_spin.setValue(4)
    slot = lambda _g: _apply_button(w).click()  # noqa: E731 - still A on screen
    w.worker.timeline_changed.connect(slot)
    assert _load(w, saves / "b.sgs")
    w.worker.timeline_changed.disconnect(slot)
    assert [c.timeline for c in w.worker._cmd_queue.queue] == [w.worker.timeline - 1]
    _week(w)
    _same(w.worker._core, _control(saves / "b.sgs"))


def test_a_late_screen_of_the_old_game_gives_no_order_to_the_new_one(win, saves):
    w = win
    assert _load(w, saves / "a.sgs")
    old = w.current_diff
    assert _load(w, saves / "b.sgs")
    w._on_state_diff(old)
    _apply_button(w).click()
    assert [c.timeline for c in w.worker._cmd_queue.queue] == [old.timeline]
    _week(w)
    _same(w.worker._core, _control(saves / "b.sgs"))


def test_a_press_held_over_the_load_only_repeats_the_loaded_games_own_values(win, saves):
    w = win
    assert _load(w, saves / "a.sgs")
    w.politics_panel._tax_spin.setValue(3)
    w.politics_panel._pause_chk.setChecked(True)
    QTest.mousePress(_apply_button(w), Qt.MouseButton.LeftButton)
    assert _load(w, saves / "b.sgs")
    QTest.mouseRelease(_apply_button(w), Qt.MouseButton.LeftButton)
    _week(w)
    assert _whole(w.worker._core) == _whole(_control(saves / "b.sgs"))


def test_a_typed_value_not_applied_stays_with_its_game(win, saves):
    """The box keeps what the player is typing (it has the focus) through weeks and a failed load, not into another game."""
    w = win
    assert _load(w, saves / "a.sgs")
    p = w.politics_panel
    p._tabs.setCurrentIndex(0)
    p.setParent(None)  # (its own window, so the box can really take the keyboard focus)
    p.show()
    p.activateWindow()
    p._tax_spin.setFocus()
    _wait(p._tax_spin.hasFocus, 10.0)
    p._tax_spin.setValue(3)
    _week(w)
    assert not _load(w, saves / "bad.sgs")
    assert p._tax_spin.value() == 3
    assert _load(w, saves / "b.sgs")
    assert p._tax_spin.hasFocus() and p._tax_spin.value() == 2
    _apply_button(w).click()
    _week(w)
    assert _whole(w.worker._core) == _whole(_control(saves / "b.sgs"))


# ------------------------------------------------------------------ 4. the running worker thread
def _wait(cond, seconds: float = 90.0) -> None:
    end = time.monotonic() + seconds
    while not cond():
        assert time.monotonic() < end, "timed out"
        QApplication.processEvents()
        time.sleep(0.005)


@pytest.mark.parametrize("resume", ["unpause", "one step"])
@pytest.mark.parametrize("outcome", ["success", "failure"])
def test_running_thread_paused_tax_load_then_resume(win, saves, outcome, resume):
    w, done, failed = win, [], []
    assert _load(w, saves / "a.sgs")
    w.worker.load_finished.connect(done.append)
    w.worker.load_failed.connect(failed.append)
    w.worker.start()
    w.worker.set_paused(True)
    _set_tax(w, 3)
    w.worker.request_load(str(saves / ("b.sgs" if outcome == "success" else "bad.sgs")))
    _wait(lambda: done or failed)
    assert bool(done) == (outcome == "success")
    assert w.worker._paused and int(w.worker._core.state.current_week) == 0
    if outcome == "success":
        _wait(lambda: float(w.current_diff.player.treasury) == 1_196_978.0)
        assert int(w.current_diff.player.tax_level) == 2
    if resume == "unpause":
        w.worker.set_paused(False)
    else:
        w.worker.request_step_once()
    _wait(lambda: int(w.current_diff.tick.week) > 0)
    assert w.worker.stop()
    weeks = int(w.worker._core.state.current_week)
    if outcome == "success":
        _same(w.worker._core, _control(saves / "b.sgs", weeks))
    else:
        _same(w.worker._core, _control(saves / "a.sgs", weeks, [SetTaxRateCommand(USA, 3, False)]))


# ------------------------------------------------------------------ 5. the filter itself
def test_the_filter_keeps_order_and_orders_without_a_generation(win):
    wk = win.worker
    wk._timeline = 3
    keep = [SetTaxRateCommand(USA, 4), BuildModuleCommand(USA, LUNA, MODULE, timeline=3), SetTaxRateCommand(USA, 2, timeline=3)]
    old = [SetTaxRateCommand(USA, 5, timeline=2), SetTaxRateCommand(USA, 5, timeline=0)]
    assert wk._drop_stale_game_orders([keep[0], old[0], keep[1], old[1], keep[2]]) == keep
    assert wk._drop_stale_game_orders(keep) is keep  # nothing old: untouched and nothing said
    assert len(win.said) == 1 and "2건(세율·건설 중단 설정)" in win.said[0]
    a, b = SetTaxRateCommand(USA, 3, True, timeline=7), SetTaxRateCommand(USA, 3, True)
    assert a.to_log_key() == b.to_log_key() == "TAX:0:3:1"  # logs and saves of a game do not depend on it
    wk._timeline = 0
