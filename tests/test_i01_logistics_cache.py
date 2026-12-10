"""I01 (Codex M4-0 audit): logistics path caches must key on the real graph, not only its size."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
import pytest

from game.core.engine import SimulationCore
from game.core.persistence import load_simulation, save_simulation
from game.economy import logistics as L

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
import bench_scale  # noqa: E402


def _cold(fn, state):
    """Result of fn computed with empty caches (restores nothing: caches are pure memo tables)."""
    L.clear_logistics_caches()
    return fn(state)


def _tables_equal(a, b) -> bool:
    if isinstance(a, np.ndarray):
        return np.array_equal(a, b)
    return all(np.array_equal(x, y) for x, y in zip(a, b, strict=True))


def _three_state_core(tmp_path: Path, name: str, chain: tuple[tuple[int, int], ...]) -> SimulationCore:
    sc = bench_scale.make_scenario(3, 3, True)  # 3 Earth states, one country/market each
    codes = [r["code"] for r in sc["regions"]]
    tmpl = sc["edges"][0]
    sc["edges"] = [dict(tmpl, id=i, **{"from": codes[a], "to": codes[b]}) for i, (a, b) in enumerate(chain)]
    p = tmp_path / f"{name}.json"
    p.write_text(json.dumps(sc), encoding="utf-8")
    return SimulationCore.load_scenario(p, seed=42)


def test_codex_repro_rewired_graph_with_same_counts(tmp_path):
    """0-1-2 cached, then the same counts/capacities rewired to 0-2-1: 0->1 must use edges [0, 1]."""
    L.clear_logistics_caches()
    core = _three_state_core(tmp_path, "g012", ((0, 1), (1, 2)))
    st = core.state
    hops, length = L.build_region_path_tables(st)
    assert int(length[0, 1]) == 1 and int(hops[0, 1, 0]) == 0
    m_old = L.build_market_path_tables(st)
    # Rewire in place: same region/edge/market counts, same capacities and delta-v.
    st.edge_from_region[:] = np.array([0, 2], dtype=st.edge_from_region.dtype)
    st.edge_to_region[:] = np.array([2, 1], dtype=st.edge_to_region.dtype)
    hops, length = L.build_region_path_tables(st)
    assert int(length[0, 1]) == 2
    assert hops[0, 1, :2].tolist() == [0, 1]
    m_new = L.build_market_path_tables(st)
    assert _tables_equal(m_new, _cold(L.build_market_path_tables, st))
    assert not _tables_equal(m_new, m_old)
    found = L.find_market_connecting_path(st, int(st.region_market_id[0]), int(st.region_market_id[1]))
    assert found is not None and found[2] == (0, 1)


def test_scenario_swap_with_same_counts_does_not_reuse_paths(tmp_path):
    L.clear_logistics_caches()
    a = _three_state_core(tmp_path, "a", ((0, 1), (1, 2)))
    L.build_region_path_tables(a.state)
    L.build_market_path_tables(a.state)
    b = _three_state_core(tmp_path, "b", ((0, 2), (2, 1)))
    hops, length = L.build_region_path_tables(b.state)
    assert int(length[0, 1]) == 2 and hops[0, 1, :2].tolist() == [0, 1]
    assert _tables_equal(L.build_market_path_tables(b.state), _cold(L.build_market_path_tables, b.state))


@pytest.mark.parametrize("change", ["rotate_endpoints", "swap_edge_ids", "market_move", "capacity_cut", "delta_v"])
def test_every_graph_input_invalidates_region_market_and_lead_tables(change):
    """Warm the caches on 2035, change one input the tables depend on, compare against a cold build."""
    core = SimulationCore.load_scenario(ROOT / "data" / "scenario_2035.json", seed=42)
    st = core.state
    L.clear_logistics_caches()
    L.build_region_path_tables(st)
    L.build_market_path_tables(st)
    L.build_region_supply_lead_weeks(st)
    if change == "rotate_endpoints":  # same multiset of endpoints, different wiring
        st.edge_to_region[:] = np.roll(st.edge_to_region, 1)
    elif change == "swap_edge_ids":  # adjacency order tie-break uses edge_id
        st.edge_id[:] = st.edge_id[::-1].copy()
    elif change == "market_move":  # e.g. a liberated or annexed region changes market
        r = int(np.flatnonzero(st.region_has_atmosphere == 0)[0])
        st.region_market_id[r] = (int(st.region_market_id[r]) + 1) % int(st.market_id.shape[0])
    elif change == "capacity_cut":  # e.g. a blockade or a closed canal
        st.edge_capacity_max[0] = 0.0
    elif change == "delta_v":  # below the old 4-decimal rounding of the key
        st.edge_delta_v[3] = np.float32(float(st.edge_delta_v[3]) + 3e-5)
    warm = (
        L.build_region_path_tables(st),
        L.build_market_path_tables(st),
        L.build_region_supply_lead_weeks(st),
    )
    cold_r = _cold(L.build_region_path_tables, st)
    cold_m = _cold(L.build_market_path_tables, st)
    cold_l = _cold(L.build_region_supply_lead_weeks, st)
    assert _tables_equal(warm[0], cold_r)
    assert _tables_equal(warm[1], cold_m)
    assert np.array_equal(warm[2], cold_l)


def test_save_restore_rebuilds_from_the_restored_graph(tmp_path):
    L.clear_logistics_caches()
    core = _three_state_core(tmp_path, "s012", ((0, 1), (1, 2)))
    for _ in range(3):
        core.step_week()
    path = tmp_path / "g.sav"
    save_simulation(core, path)
    # Only another graph with identical counts (0-2-1) is cached when the save is restored.
    L.clear_logistics_caches()
    other = _three_state_core(tmp_path, "s021", ((0, 2), (2, 1)))
    L.build_region_path_tables(other.state)
    L.build_market_path_tables(other.state)
    restored = load_simulation(path)
    hops, length = L.build_region_path_tables(restored.state)
    assert int(length[0, 1]) == 1 and int(hops[0, 1, 0]) == 0
    assert _tables_equal(L.build_market_path_tables(restored.state), _cold(L.build_market_path_tables, restored.state))
    restored.step_week()
    core.step_week()
    assert restored.state.compute_state_hash() == core.state.compute_state_hash()
