"""B2-FIX-03 B202-02: the id of every cargo in transit is unique; a save with a duplicated active id is refused
as a whole (no renumbering, no dropped row, no amount fixed up), and the running game is left untouched.

Codex counterexample (B2-AUDIT-02): 41 cargo rows in transit carrying 40 distinct ids loaded.
"""

from __future__ import annotations

import os

import numpy as np
import pytest

import game.core  # noqa: F401
from game.ai import evaluate_all_ai_countries
from game.core.constants import ESCROW_DELIVERED, ESCROW_EMPTY, ESCROW_IN_TRANSIT
from game.core.engine import SimulationCore
from game.core.persistence import SaveLoadError, escrow_errors, load_simulation, save_simulation


def _errors(st):
    return escrow_errors(st, int(st.region_id.shape[0]), int(st.edge_id.shape[0]))


@pytest.fixture(scope="module")
def core41():
    """2035 seed 42 with AI, run until at least 41 cargo rows are in transit."""
    core = SimulationCore.load_scenario("data/scenario_2035.json", seed=42)
    st = core.state
    for _ in range(200):
        core.enqueue_commands(evaluate_all_ai_countries(core.create_snapshot(), list(range(len(st.country_id)))))
        core.step_week()
        if int((st.escrow_status == ESCROW_IN_TRANSIT).sum()) >= 41:
            break
    live = np.flatnonzero(st.escrow_status == ESCROW_IN_TRANSIT)
    assert live.size >= 41, live.size
    assert _errors(st) == []
    return core


def _live(st):
    return np.flatnonzero(st.escrow_status == ESCROW_IN_TRANSIT)


def _with_duplicate(core, path, n_live=41):
    """Save with exactly `n_live` cargo rows in transit (extra ones set aside as EMPTY) where two share an id,
    then restore the running state."""
    st = core.state
    saved = {k: getattr(st, k).copy() for k in vars(st) if k.startswith("escrow_") and hasattr(getattr(st, k), "copy")}
    try:
        live = _live(st)
        st.escrow_status[live[n_live:]] = ESCROW_EMPTY
        live = _live(st)
        st.escrow_cargo_id[live[-1]] = st.escrow_cargo_id[live[0]]
        assert live.size == n_live and np.unique(st.escrow_cargo_id[live]).size == n_live - 1
        return save_simulation(core, path)
    finally:
        for k, v in saved.items():
            setattr(st, k, v)


def test_codex_41_active_40_ids_is_refused(core41, tmp_path):
    p = _with_duplicate(core41, tmp_path / "dup.sav")
    with pytest.raises(SaveLoadError, match="화물 번호"):
        load_simulation(p)


def test_duplicate_is_reported_by_the_check_itself(core41):
    st = core41.state
    live = _live(st)
    keep = st.escrow_cargo_id.copy()
    try:
        st.escrow_cargo_id[live[3]] = st.escrow_cargo_id[live[7]]
        errs = _errors(st)
        assert any("겹칩니다" in e for e in errs), errs
        # three rows with one id: one message naming all three rows
        st.escrow_cargo_id[live[9]] = st.escrow_cargo_id[live[7]]
        errs = [e for e in _errors(st) if "겹칩니다" in e]
        assert len(errs) == 1 and "3칸" in errs[0]
    finally:
        st.escrow_cargo_id[:] = keep
    assert _errors(st) == []


def test_unique_ids_and_empty_or_settled_rows_load(core41, tmp_path):
    st = core41.state
    live = _live(st)
    assert np.unique(st.escrow_cargo_id[live]).size == live.size
    # empty rows (cargo id 0) and settled history are not shipments in transit: shared ids there are fine
    idle = np.flatnonzero(st.escrow_status != ESCROW_IN_TRANSIT)
    assert idle.size >= 2
    saved = (st.escrow_cargo_id.copy(), st.escrow_status.copy())
    try:
        st.escrow_status[idle[:2]] = [ESCROW_EMPTY, ESCROW_DELIVERED]
        st.escrow_cargo_id[idle[:2]] = st.escrow_cargo_id[live[0]]
        assert _errors(st) == []
        back = load_simulation(save_simulation(core41, tmp_path / "ok.sav"))
        assert back.state.compute_state_hash() == st.compute_state_hash()
    finally:
        st.escrow_cargo_id[:], st.escrow_status[:] = saved


def test_saved_cargo_still_travels_and_settles(core41, tmp_path):
    import copy

    twin = SimulationCore(copy.deepcopy(core41.state))
    back = load_simulation(save_simulation(twin, tmp_path / "go.sav"))
    ids = set(back.state.escrow_cargo_id[_live(back.state)].tolist())
    for _ in range(12):
        twin.step_week()
        back.step_week()
        assert back.state.compute_state_hash() == twin.state.compute_state_hash()
        assert _errors(back.state) == []
    still = set(back.state.escrow_cargo_id[_live(back.state)].tolist())
    assert ids - still, "some of the saved cargo arrived within 12 weeks"


def test_refused_duplicate_save_leaves_the_running_game_alone(core41, tmp_path):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    pytest.importorskip("PySide6")
    from PySide6.QtWidgets import QApplication

    from game.ui.worker import SimWorker

    _app = QApplication.instance() or QApplication([])
    bad = _with_duplicate(core41, tmp_path / "bad.sav")
    worker = SimWorker("data/scenario_2035.json", player_country_id=1)
    worker.set_speed(3)
    for _ in range(5):
        worker._core.step_week()
    before = (worker._core, worker._core.state.compute_state_hash(), worker._core.state.current_week,
              worker._paused, worker._speed, worker._player_country_id)
    failures: list[str] = []
    worker.load_failed.connect(failures.append)
    assert worker._try_load(str(bad), 1, 3) is None
    after = (worker._core, worker._core.state.compute_state_hash(), worker._core.state.current_week,
             worker._paused, worker._speed, worker._player_country_id)
    assert after == before
    assert len(failures) == 1 and "화물 번호" in failures[0]
