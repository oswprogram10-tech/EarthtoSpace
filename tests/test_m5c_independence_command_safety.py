"""ETS-M5C-INDEPENDENCE-COMMAND-SAFETY-R1: three contract defects of releasing regions and answering independence crises.

1. A release or crisis answer ordered while paused, then another save loaded: the order ran on the loaded game.
2. "Peaceful independence" of a country's last region is refused, but the crisis and its weeks were already erased.
3. After a load with as many releasable regions as before, the release list kept the old game's names and region ids.

Real 2035 games through the real window (MainWindow, its panels and its worker). The two saves differ in what the USA
still holds: A = Shackleton released (the USA can release LEO only), B = LEO released (Shackleton only).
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

from game.core.commands import ReleaseRegionCommand, ResolveIndependenceCommand, SetTaxRateCommand  # noqa: E402
from game.core.constants import OWNER_COUNTRY, decode_owner_entity_id  # noqa: E402
from game.core.engine import SimulationCore  # noqa: E402
from game.core.persistence import load_simulation, save_simulation  # noqa: E402
from game.politics.independence import release_region_as_subject, resolve_independence_crisis  # noqa: E402
from game.ui.main_window import MainWindow  # noqa: E402

SCENARIO = Path(__file__).resolve().parents[1] / "data" / "scenario_2035.json"
USA, LEO, LUNA = 0, 6, 8


def _open_crisis(st, r: int) -> None:
    st.region_crisis_weeks[r] = 27
    st.region_crisis_stage[r] = 1
    st.independence_crises.append({
        "region_id": r, "region_name": st.region_display_names[r], "country_id": int(st.region_owner_country_id[r]),
        "country_tag": "USA", "will_w": 80.0, "capability_k": 70.0, "opened_week": int(st.current_week), "stage": 1})


def _core(released: int | None = None, crisis: int | None = None) -> SimulationCore:
    core = SimulationCore.load_scenario(SCENARIO, seed=42)
    core.set_player_country(USA)
    if released is not None:
        assert release_region_as_subject(core.state, ReleaseRegionCommand(USA, (released,), "DOMINION")) is not None
    if crisis is not None:
        _open_crisis(core.state, crisis)
    return core


def _whole(st) -> dict:
    """Every field of the state (the state hash leaves some out, e.g. the crisis list)."""
    out = {}
    for f in fields(st):
        v = getattr(st, f.name)
        out[f.name] = (v.dtype.str, v.shape, v.tobytes()) if isinstance(v, np.ndarray) else copy.deepcopy(v)
    return out


def _changed(a: dict, b: dict) -> list[str]:
    return [k for k in a if a[k] != b[k]]


@pytest.fixture(scope="module")
def saves(tmp_path_factory):
    d = tmp_path_factory.mktemp("two_games")
    save_simulation(_core(released=LUNA, crisis=LEO), d / "a.sgs")
    save_simulation(_core(released=LEO, crisis=LUNA), d / "b.sgs")
    save_simulation(_core(crisis=LUNA), d / "both.sgs")  # the USA still holds LEO and Shackleton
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


def _load(w, path) -> bool:
    return w.worker._try_load(str(path), w.worker.player_country_id, 1) is not None


def _week(w) -> None:
    w._on_state_diff(w.worker._execute_one_week(True, 1, w.worker.player_country_id))


def _owner(w, r: int) -> int:
    return int(w.worker._core.state.region_owner_country_id[r])


def _items(w) -> list[tuple[int, str]]:
    c = w.politics_panel._rel_region_combo
    return [(c.itemData(i), c.itemText(i)) for i in range(c.count())]


def _release_button(w) -> QPushButton:
    return next(b for b in w.politics_panel.findChildren(QPushButton) if b.text() == "해방 실행")


def _order_release(w, r: int) -> None:
    c = w.politics_panel._rel_region_combo
    c.setCurrentIndex(c.findData(r))
    n = w.worker._cmd_queue.qsize()
    _release_button(w).click()
    assert w.worker._cmd_queue.qsize() == n + 1


def _order_answer(w, r: int, choice: str = "PEACEFUL_INDEPENDENCE") -> None:
    t = w.politics_panel._colony_table
    t.selectRow(next(i for i in range(t.rowCount()) if t.item(i, 0).data(256) == r))
    n = w.worker._cmd_queue.qsize()
    w.politics_panel._on_resolve_crisis(choice)
    assert w.worker._cmd_queue.qsize() == n + 1


ORDERS = {"release": _order_release, "answer": _order_answer}


# ------------------------------------------------------------------ 1. an order belongs to the game it was given in
@pytest.mark.parametrize("kind", ORDERS)
def test_an_order_given_before_a_successful_load_never_reaches_the_loaded_game(win, saves, kind):
    w = win
    assert _load(w, saves / "both.sgs")
    _week(w)
    expected = w.worker._core.state.compute_state_hash()  # the loaded game's first week without any order
    assert _load(w, saves / "both.sgs")
    ORDERS[kind](w, LUNA)
    assert _load(w, saves / "both.sgs")  # Shackleton is the USA's and in crisis here too: the order would be valid
    _week(w)
    assert _owner(w, LUNA) == USA
    assert w.worker._core.state.compute_state_hash() == expected
    assert any("불러오기 전 게임에서 낸" in m and "해방" in m for m in w.said), w.said
    ORDERS[kind](w, LUNA)  # given in the loaded game: carried out as before
    _week(w)
    assert _owner(w, LUNA) not in (USA, -1)


@pytest.mark.parametrize("kind", ORDERS)
@pytest.mark.parametrize("how", ["failed", "file dialog cancelled"])
def test_a_failed_or_cancelled_load_keeps_the_game_and_its_order(win, saves, monkeypatch, kind, how):
    w = win
    assert _load(w, saves / "both.sgs")
    ORDERS[kind](w, LUNA)
    before, generation = _whole(w.worker._core.state), w.worker.timeline
    if how == "failed":
        assert not _load(w, saves / "bad.sgs")
    else:
        monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *a, **k: ("", ""))
        w._on_load_clicked()
        assert w.worker._pending_load_path is None
    assert _changed(before, _whole(w.worker._core.state)) == [] and w.worker.timeline == generation
    assert w.politics_panel._rel_region_combo.findData(LUNA) >= 0
    _week(w)
    assert _owner(w, LUNA) not in (USA, -1)


def test_success_then_failure_keeps_only_the_new_games_order(win, saves):
    w = win
    assert _load(w, saves / "both.sgs")
    _order_release(w, LEO)  # old game
    assert _load(w, saves / "both.sgs")
    _order_release(w, LUNA)  # new game
    assert not _load(w, saves / "bad.sgs")
    _week(w)
    assert _owner(w, LEO) == USA and _owner(w, LUNA) not in (USA, -1)


def test_other_queued_orders_and_orders_not_from_the_window_are_kept(win, saves):
    """Orders not from the window are kept. E02-SESSION-TAX-R1 (approved 2026-12-26): a tax order of the window is bound to
    its game too (it used to be kept): the window's 5 is dropped, a tool's 4 is applied (5 would win: it sorts last)."""
    w = win
    assert _load(w, saves / "both.sgs")
    w._enqueue_ui_command(SetTaxRateCommand(country_id=USA, new_tax_level=5))
    w.worker.enqueue_command(SetTaxRateCommand(country_id=USA, new_tax_level=4))
    w.worker.enqueue_command(ReleaseRegionCommand(USA, (LUNA,), "DOMINION"))  # a tool or test: no window, no stamp
    assert _load(w, saves / "both.sgs")
    _week(w)
    applied = [c for c in w.worker._core.executed_commands_history[-1][1] if isinstance(c, SetTaxRateCommand)]
    assert [(c.country_id, c.new_tax_level) for c in applied if c.country_id == USA] == [(USA, 4)]
    assert int(w.worker._core.state.country_tax_level[USA]) == 4 and _owner(w, LUNA) != USA


def _wait(cond, seconds: float = 90.0) -> None:
    end = time.monotonic() + seconds
    while not cond():
        assert time.monotonic() < end, "timed out"
        QApplication.processEvents()
        time.sleep(0.005)


@pytest.mark.parametrize("resume", ["unpause", "one step"])
@pytest.mark.parametrize("outcome", ["success", "failure"])
def test_running_thread_paused_order_load_then_resume(win, saves, outcome, resume):
    w, done, failed = win, [], []
    assert _load(w, saves / "both.sgs")
    w.worker.load_finished.connect(done.append)
    w.worker.load_failed.connect(failed.append)
    w.worker.start()
    w.worker.set_paused(True)
    _order_release(w, LUNA)
    week = int(w.worker._core.state.current_week)
    w.worker.request_load(str(saves / ("both.sgs" if outcome == "success" else "bad.sgs")))
    _wait(lambda: done or failed)
    assert bool(done) == (outcome == "success")
    assert w.worker._paused and int(w.worker._core.state.current_week) == week  # no week ran by itself
    if resume == "unpause":
        w.worker.set_paused(False)
    else:
        w.worker.request_step_once()
    _wait(lambda: int(w.current_diff.tick.week) > week)
    assert w.worker.stop()
    assert (_owner(w, LUNA) == USA) == (outcome == "success")


def test_a_load_dropped_by_a_refused_close_keeps_the_order(win, saves):
    """The stop cancels the pending load; the window then stays open (its final save failed) and the game goes on."""
    w = win
    assert _load(w, saves / "both.sgs")
    _order_release(w, LUNA)
    w.worker.request_load(str(saves / "a.sgs"))
    w.worker.request_stop()
    w.worker.start()
    assert w.worker.wait(30_000)
    w.worker.resume_after_refused_close()
    week = int(w.worker._core.state.current_week)
    w.worker.request_step_once()
    _wait(lambda: int(w.worker._core.state.current_week) > week)
    assert w.worker.stop()
    assert _owner(w, LUNA) not in (USA, -1) and _owner(w, LEO) == USA


# ------------------------------------------------------------------ 2. a refused answer changes nothing
def _last_region_core() -> tuple[SimulationCore, int]:
    """Shackleton is a country of its own (released), holds nothing else, and has an open crisis."""
    core = _core(released=LUNA)
    _open_crisis(core.state, LUNA)
    own = int(core.state.region_owner_country_id[LUNA])
    assert np.flatnonzero(core.state.region_owner_country_id == own).tolist() == [LUNA]
    return core, own


def test_peaceful_independence_of_the_last_region_is_refused_without_a_trace():
    core, own = _last_region_core()
    st = core.state
    h, before = st.compute_state_hash(), _whole(st)
    cmd = ResolveIndependenceCommand(own, LUNA, "PEACEFUL_INDEPENDENCE")
    assert resolve_independence_crisis(st, cmd) is None
    assert _changed(before, _whole(st)) == []
    core.enqueue_commands([cmd])
    assert core.apply_pending_commands() == []
    assert [r for _, r in core.last_command_rejections] == ["INVALID_INDEPENDENCE_RESOLUTION"]
    assert st.compute_state_hash() == h and _changed(before, _whole(st)) == []
    # the crisis is still open: another answer to it still works
    assert resolve_independence_crisis(st, ResolveIndependenceCommand(own, LUNA, "GRANT_AUTONOMY")) is not None
    assert st.independence_crises == [] and int(st.region_crisis_weeks[LUNA]) == 0


@pytest.mark.parametrize("cmd", [
    ResolveIndependenceCommand(USA, 999, "PEACEFUL_INDEPENDENCE"), ResolveIndependenceCommand(USA, -1, "CRACKDOWN"),
    ResolveIndependenceCommand(1, LUNA, "PEACEFUL_INDEPENDENCE"), ResolveIndependenceCommand(USA, LUNA, "NOTHING"),
    ResolveIndependenceCommand(USA, LUNA, "GRANT_AUTONOMY", scope="WORLD"),
    ResolveIndependenceCommand(USA, LEO, "PEACEFUL_INDEPENDENCE"),
], ids=["no region", "negative region", "not the owner", "unknown answer", "unknown scope", "no crisis there"])
def test_every_other_refusal_changes_nothing(cmd):
    st = _core(crisis=LUNA).state
    before = _whole(st)
    assert resolve_independence_crisis(st, cmd) is None
    assert _changed(before, _whole(st)) == []


def test_an_accepted_peaceful_independence_has_its_usual_effects(tmp_path):
    core = _core(crisis=LUNA)
    for _ in range(3):
        core.step_week()  # some cargo is on its way
    st = core.state
    money, cargo = st.total_system_money(), (st.escrow_status == 0).copy()
    rows = {n: getattr(st, n)[cargo].copy() for n in ("escrow_cargo_id", "escrow_qty", "escrow_amount_money",
                                                     "escrow_seller_entity_id", "escrow_buyer_entity_id")}
    treasury, bureaucracy = float(st.country_treasury[USA]), float(st.country_bureaucracy[USA])
    state_owned = [b for b in range(st.bldg_id.shape[0]) if int(st.bldg_region_id[b]) == LUNA
                   and decode_owner_entity_id(int(st.bldg_owner_entity_id[b])) == (OWNER_COUNTRY, USA)]
    assert cargo.any() and state_owned
    evt = resolve_independence_crisis(st, ResolveIndependenceCommand(USA, LUNA, "PEACEFUL_INDEPENDENCE"))
    new = int(evt["new_country_id"])
    assert (evt["type"], evt["release_type"], evt["region_ids"]) == ("SUBJECT_RELEASED", "INDEPENDENT", (LUNA,))
    assert int(st.region_owner_country_id[LUNA]) == new and int(st.region_owner_country_id[LEO]) == USA
    assert int(st.market_owner_country_id[int(st.region_market_id[LUNA])]) == new
    assert all(decode_owner_entity_id(int(st.bldg_owner_entity_id[b])) == (OWNER_COUNTRY, new) for b in state_owned)
    assert st.independence_crises == [] and int(st.region_crisis_weeks[LUNA]) == int(st.region_crisis_stage[LUNA]) == 0
    seed = min(25000.0, treasury * 0.10)
    assert float(st.country_treasury[new]) == pytest.approx(seed)
    assert float(st.country_treasury[USA]) == pytest.approx(treasury - seed)
    assert float(st.country_bureaucracy[USA]) == pytest.approx(bureaucracy + 25.0)
    assert st.total_system_money() == pytest.approx(money, abs=1e-6)
    assert all(np.array_equal(getattr(st, n)[cargo], v) for n, v in rows.items())
    back = load_simulation(save_simulation(core, tmp_path / "free.sgs"))
    for _ in range(4):
        core.step_week()
        back.step_week()
    assert core.state.compute_state_hash() == back.state.compute_state_hash()


# ------------------------------------------------------------------ 3. the release list is the shown game's
def test_same_number_of_regions_but_other_ones_replaces_the_list(win, saves):
    w = win
    assert _load(w, saves / "a.sgs")
    names = w.worker._core.state.region_display_names
    assert _items(w) == [(LEO, names[LEO])]
    w.politics_panel._rel_region_combo.setCurrentIndex(0)
    assert _load(w, saves / "b.sgs")
    assert _items(w) == [(LUNA, names[LUNA])]
    assert w.politics_panel._rel_region_combo.currentData() != LEO


def test_after_a_load_nothing_is_chosen_until_the_player_chooses(win, saves):
    w = win
    c = w.politics_panel._rel_region_combo
    assert c.currentData() == LEO and _release_button(w).isEnabled()  # a new game starts on its first region, as before
    c.setCurrentIndex(c.findData(LUNA))
    assert _load(w, saves / "both.sgs")
    assert c.currentIndex() == -1 and not _release_button(w).isEnabled()
    w.politics_panel._on_release_subject()  # (as an old binding would)
    assert w.worker._cmd_queue.empty()
    _order_release(w, LUNA)
    _week(w)
    assert _owner(w, LUNA) not in (USA, -1) and _owner(w, LEO) == USA
    assert [r for r, _ in _items(w)] == [LEO] and c.currentIndex() == -1  # the chosen region is gone: no neighbour instead


def test_a_weekly_refresh_and_a_new_name_keep_the_choice(win):
    w = win
    c = w.politics_panel._rel_region_combo
    c.setCurrentIndex(c.findData(LUNA))
    _week(w)
    assert c.currentData() == LUNA
    w.worker._core.state.region_display_names[LUNA] = "새 이름"
    _week(w)
    assert c.currentData() == LUNA and c.currentText() == "새 이름"


@pytest.mark.parametrize("which", ["release", "answer"])
def test_a_button_held_down_across_a_load_sends_nothing(win, saves, which):
    w = win
    assert _load(w, saves / "both.sgs")
    p = w.politics_panel
    c, t = p._rel_region_combo, p._colony_table
    c.setCurrentIndex(c.findData(LUNA))
    t.selectRow(next(i for i in range(t.rowCount()) if t.item(i, 0).data(256) == LUNA))
    b = _release_button(w) if which == "release" else p._crisis_buttons[2]
    assert b.isEnabled()
    QTest.mousePress(b, Qt.MouseButton.LeftButton)
    assert _load(w, saves / "both.sgs")
    QTest.mouseRelease(b, Qt.MouseButton.LeftButton)
    assert w.worker._cmd_queue.empty()


def test_between_the_new_generation_and_its_first_screen_nothing_can_be_sent(win, saves):
    """The window learns of the load first and gets the loaded game's screen a moment later."""
    w = win
    assert _load(w, saves / "both.sgs")
    p = w.politics_panel
    p._rel_region_combo.setCurrentIndex(p._rel_region_combo.findData(LUNA))
    p._colony_table.selectRow(1)
    w._on_timeline_changed(w.worker.timeline + 1)
    p._on_release_subject()
    p._on_resolve_crisis("CRACKDOWN")
    assert w.worker._cmd_queue.empty()
