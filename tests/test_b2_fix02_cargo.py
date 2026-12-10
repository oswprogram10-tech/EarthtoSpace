"""B2-FIX-02 Phase 3 (N02): in-transit cargo paths are checked as walks over the route graph.

Codex counterexample: a save whose cargo path held an edge id inside the valid range but not connected to
the cargo's origin loaded. Now the path must start at the origin, every edge must touch the region the walk
has reached (edges are undirected, as in the path finder), it must end at the destination, and the current
edge must be the current hop's edge. Normal multi-hop cargo still loads, and a refused file leaves the
running game, its pause state and speed untouched.
"""

from __future__ import annotations

import os

import numpy as np
import pytest

import game.core  # noqa: F401
from game.ai import evaluate_all_ai_countries
from game.core.constants import ESCROW_IN_TRANSIT
from game.core.engine import SimulationCore
from game.core.persistence import SaveLoadError, escrow_errors, load_simulation, save_simulation


def _run(name, seed, weeks, every=10):
    core = SimulationCore.load_scenario(f"data/{name}", seed=seed)
    st = core.state
    seen = 0
    for w in range(weeks):
        core.enqueue_commands(evaluate_all_ai_countries(core.create_snapshot(), list(range(len(st.country_id)))))
        core.step_week()
        if (w + 1) % every == 0:
            assert escrow_errors(st, int(st.region_id.shape[0]), int(st.edge_id.shape[0])) == [], (name, w + 1)
            seen += int((st.escrow_status == ESCROW_IN_TRANSIT).sum())
    return core, seen


@pytest.fixture(scope="module")
def core_multi():
    core, seen = _run("scenario_2035.json", 42, 60)
    assert seen > 0
    st = core.state
    live = np.flatnonzero((st.escrow_status == ESCROW_IN_TRANSIT) & (st.escrow_path_len >= 2))
    assert live.size, "a multi-hop cargo to damage"
    return core, int(live[0])


@pytest.mark.parametrize("name,seed", [("scenario_1957.json", 1000), ("scenario_1836.json", 42)])
def test_real_cargo_passes_the_path_check(name, seed):
    _core, seen = _run(name, seed, 60)
    assert seen > 0


def test_normal_multi_hop_cargo_loads(core_multi, tmp_path):
    core, i = core_multi
    back = load_simulation(save_simulation(core, tmp_path / "ok.sav"))
    assert int(back.state.escrow_path_len[i]) >= 2
    assert back.state.compute_state_hash() == core.state.compute_state_hash()


def _edge_not_touching(st, region, avoid=()):
    for e in range(int(st.edge_id.shape[0])):
        if region not in (int(st.edge_from_region[e]), int(st.edge_to_region[e])) and e not in avoid:
            return e
    raise AssertionError("no such edge")


def _other_region_than(st, r):
    return 0 if r != 0 else 1


def _first_edge_disconnected(st, i):
    st.escrow_path_edges[i, 0] = _edge_not_touching(st, int(st.escrow_origin_region[i]))
    st.escrow_edge_id[i] = st.escrow_path_edges[i, int(st.escrow_current_hop[i])]


def _middle_edge_disconnected(st, i):
    path = st.escrow_path_edges[i, : int(st.escrow_path_len[i])]
    a, b = int(st.edge_from_region[path[0]]), int(st.edge_to_region[path[0]])
    reached = b if a == int(st.escrow_origin_region[i]) else a
    st.escrow_path_edges[i, 1] = _edge_not_touching(st, reached, avoid=set(path.tolist()))
    st.escrow_edge_id[i] = st.escrow_path_edges[i, int(st.escrow_current_hop[i])]


def _reversed_path(st, i):
    n = int(st.escrow_path_len[i])
    st.escrow_path_edges[i, :n] = st.escrow_path_edges[i, :n][::-1].copy()
    st.escrow_edge_id[i] = st.escrow_path_edges[i, int(st.escrow_current_hop[i])]


def _wrong_destination(st, i):
    st.escrow_dest_region[i] = int(st.escrow_origin_region[i])


def _current_edge_not_the_hop(st, i):
    h = int(st.escrow_current_hop[i])
    st.escrow_edge_id[i] = st.escrow_path_edges[i, 1 - h if h in (0, 1) else 0]


def _hop_moved(st, i):
    st.escrow_current_hop[i] = 1 if int(st.escrow_current_hop[i]) == 0 else 0  # the edge stays the old hop's


def _repeated_edge(st, i):
    st.escrow_path_edges[i, 1] = st.escrow_path_edges[i, 0]


def _waiting_flag(st, i):
    st.escrow_waiting_window[i] = 5


def _cargo_id(st, i):
    st.escrow_cargo_id[i] = int(st.escrow_next_cargo_id) + 3


DAMAGE = {
    "first_edge_disconnected": _first_edge_disconnected,
    "middle_edge_disconnected": _middle_edge_disconnected,
    "reversed_path": _reversed_path,
    "wrong_destination": _wrong_destination,
    "current_edge_not_the_hop": _current_edge_not_the_hop,
    "hop_moved": _hop_moved,
    "repeated_edge": _repeated_edge,
    "waiting_flag": _waiting_flag,
    "cargo_id": _cargo_id,
}


def _damaged_save(core, i, what, path):
    st = core.state
    saved = {k: getattr(st, k).copy() for k in vars(st) if k.startswith("escrow_") and hasattr(getattr(st, k), "copy")}
    try:
        DAMAGE[what](st, i)
        n_e = int(st.edge_id.shape[0])
        assert ((st.escrow_path_edges[i, : int(st.escrow_path_len[i])] >= 0)
                & (st.escrow_path_edges[i, : int(st.escrow_path_len[i])] < n_e)).all(), "edge ids stay in range"
        return save_simulation(core, path)
    finally:
        for k, v in saved.items():
            setattr(st, k, v)


@pytest.mark.parametrize("what", sorted(DAMAGE))
def test_in_range_but_wrong_cargo_paths_are_refused(core_multi, tmp_path, what):
    core, i = core_multi
    p = _damaged_save(core, i, what, tmp_path / f"bad_{what}.sav")
    with pytest.raises(SaveLoadError, match="화물"):
        load_simulation(p)


def test_refused_cargo_save_leaves_the_running_game_alone(core_multi, tmp_path):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    pytest.importorskip("PySide6")
    from PySide6.QtWidgets import QApplication

    from game.ui.worker import SimWorker

    _app = QApplication.instance() or QApplication([])
    core, i = core_multi
    bad = _damaged_save(core, i, "first_edge_disconnected", tmp_path / "bad.sav")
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
    assert len(failures) == 1 and "화물" in failures[0]
