"""M4-0 (design v3.9 11.8.1): derived region/market indexes, hiring order, and scale regressions."""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path

import numpy as np
import pytest

from game.ai import evaluate_all_ai_countries
from game.core.engine import SimulationCore
from game.core.indexes import (
    SpatialIndex,
    build_csr,
    build_edge_incidence,
    build_market_good_csr,
    lookup_keys,
    validate_csr,
)
from game.core.persistence import load_simulation, save_simulation
from game.population.qualifications import wage_order_by_region

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
import bench_scale  # noqa: E402


def _brute_groups(keys: np.ndarray, n: int) -> list[list[int]]:
    return [[i for i in range(keys.shape[0]) if int(keys[i]) == g] for g in range(n)]


def _assert_index_matches_state(state) -> None:
    six = SpatialIndex(state)
    n_r = int(state.region_id.shape[0])
    n_m = int(state.market_id.shape[0])
    assert validate_csr(state.bldg_region_id, n_r, six.reg_bldg_ptr, six.reg_bldg_idx) == []
    assert validate_csr(state.pop_region_id, n_r, six.reg_pop_ptr, six.reg_pop_idx) == []
    assert validate_csr(state.region_market_id, n_m, six.mkt_reg_ptr, six.mkt_reg_idx) == []
    bm = lookup_keys(state.bldg_region_id, state.region_market_id)
    pm = lookup_keys(state.pop_region_id, state.region_market_id)
    assert validate_csr(bm, n_m, six.mkt_bldg_ptr, six.mkt_bldg_idx) == []
    assert validate_csr(pm, n_m, six.mkt_pop_ptr, six.mkt_pop_idx) == []


def test_build_csr_matches_brute_force_and_order():
    rng = np.random.default_rng(7)
    keys = rng.integers(-1, 9, size=500).astype(np.int32)
    ptr, idx = build_csr(keys, 9)
    groups = _brute_groups(keys, 9)
    for g in range(9):
        assert idx[ptr[g]:ptr[g + 1]].tolist() == groups[g]
    assert ptr[-1] == int(np.sum(keys >= 0))  # -1 (no group) is left out, like the old scans
    assert validate_csr(keys, 9, ptr, idx) == []


def test_validate_csr_detects_a_stale_index():
    keys = np.array([0, 1, 0, 2, 1], dtype=np.int32)
    ptr, idx = build_csr(keys, 3)
    moved = keys.copy()
    moved[2] = 2  # e.g. a pop migrated or a building changed region after the index was built
    assert validate_csr(moved, 3, ptr, idx) != []
    swapped = idx.copy()
    swapped[0], swapped[1] = swapped[1], swapped[0]
    assert validate_csr(keys, 3, ptr, swapped) != []


def test_edge_incidence_matches_old_scan_including_self_loop():
    ef = np.array([0, 1, 2, 3, 3, -1], dtype=np.int32)
    et = np.array([1, 2, 0, 3, 0, 2], dtype=np.int32)
    ptr, idx = build_edge_incidence(ef, et, 4)
    for r in range(4):
        old = [e for e in range(ef.shape[0]) if ef[e] == r or et[e] == r]
        assert idx[ptr[r]:ptr[r + 1]].tolist() == old


def test_market_good_lists_cover_every_matching_slot_once():
    bm = np.array([0, 0, 1, -1, 1, 0], dtype=np.int64)
    goods = np.array([[3, 3, -1, -1], [1, 3, 2, -1], [3, -1, -1, -1], [3, 1, -1, -1], [-1, -1, -1, -1], [2, 2, 2, 2]],
                     dtype=np.int16)
    ptr, idx = build_market_good_csr(bm, goods, 2, 5)
    for m in range(2):
        for g in range(5):
            old = [b for b in range(6) if bm[b] == m and any(int(goods[b, s]) == g for s in range(4))]
            assert idx[ptr[m * 5 + g]:ptr[m * 5 + g + 1]].tolist() == old


def test_hiring_order_is_descending_wage_with_ties_by_building_index():
    core = SimulationCore.load_scenario(ROOT / "data" / "scenario_2035.json", seed=42)
    st = core.state
    st.bldg_wage_rate[:] = 5.0  # all tied
    st.bldg_wage_rate[3] = 9.0
    ptr, idx = wage_order_by_region(st)
    for r in range(int(st.region_id.shape[0])):
        members = idx[ptr[r]:ptr[r + 1]].tolist()
        want = sorted((b for b in range(st.bldg_id.shape[0]) if int(st.bldg_region_id[b]) == r),
                      key=lambda b: (-float(st.bldg_wage_rate[b]), b))
        assert members == want


def test_indexes_stay_valid_as_pops_are_born_and_after_save_load(tmp_path):
    core = SimulationCore.load_scenario(ROOT / "data" / "scenario_2035.json", seed=42)
    n_pops0 = int(core.state.pop_id.shape[0])
    _assert_index_matches_state(core.state)
    n_c = int(core.state.country_id.shape[0])
    for _ in range(60):
        core.enqueue_commands(evaluate_all_ai_countries(core.create_snapshot(), list(range(n_c))))
        core.step_week()
    # Space births create new pop cohorts (appended rows); the rebuilt index must include them.
    assert int(core.state.pop_id.shape[0]) > n_pops0
    _assert_index_matches_state(core.state)
    path = tmp_path / "m40.sav"
    save_simulation(core, path)
    loaded = load_simulation(path)
    _assert_index_matches_state(loaded.state)
    a, b = SpatialIndex(core.state), SpatialIndex(loaded.state)
    for name in SpatialIndex.__slots__:
        assert np.array_equal(getattr(a, name), getattr(b, name)), name
    core.step_week()
    loaded.step_week()
    assert core.state.compute_state_hash() == loaded.state.compute_state_hash()


def _bench_core(tmp_path: Path, n: int, countries: int, edges: bool, seed: int = 42) -> SimulationCore:
    p = tmp_path / f"bench_{n}_{countries}.json"
    p.write_text(json.dumps(bench_scale.make_scenario(n, countries, edges)), encoding="utf-8")
    return SimulationCore.load_scenario(p, seed=seed)


def test_synthetic_scale_is_deterministic_and_closed(tmp_path):
    hashes = []
    for _ in range(2):
        core = _bench_core(tmp_path, 60, 6, True)
        money0 = core.state.total_system_money()
        minted = burned = 0.0
        for _ in range(12):
            core.enqueue_commands(evaluate_all_ai_countries(core.create_snapshot(), list(range(6))))
            core.step_week()
            minted += float(core.state.tick_money_minted)
            burned += float(core.state.tick_money_burned)
            _assert_index_matches_state(core.state)
        money1 = core.state.total_system_money()
        assert money1 == pytest.approx(money0 + minted - burned, rel=1e-9, abs=1e-3)
        hashes.append(core.state.compute_state_hash())
    assert hashes[0] == hashes[1]


@pytest.mark.slow
def test_tick_cost_grows_roughly_linearly_with_regions(tmp_path):
    """Before M4-0 the 1000-region tick cost ~39x the 100-region tick (319 vs 8.2 ms); now ~7.5x."""
    def mean_tick(n: int) -> float:
        core = _bench_core(tmp_path, n, 1, False)
        times = []
        for w in range(15):
            core.step_week()
            if w >= 5:
                times.append(core.last_tick_ms)
        return float(np.mean(times))

    mean_tick(20)  # JIT warm-up
    t_small = mean_tick(100)
    t0 = time.perf_counter()
    t_large = mean_tick(1000)
    assert time.perf_counter() - t0 < 600
    assert t_large / t_small < 20.0, (t_small, t_large)


def test_thread_count_setting_and_results_do_not_depend_on_it(monkeypatch):
    from game.core.engine import SIM_THREADS_DEFAULT, sim_thread_count

    monkeypatch.delenv("EARTHTOSPACE_SIM_THREADS", raising=False)
    import numba

    assert sim_thread_count() == min(SIM_THREADS_DEFAULT, int(numba.config.NUMBA_NUM_THREADS))
    hashes = []
    for threads in ("1", "3"):
        monkeypatch.setenv("EARTHTOSPACE_SIM_THREADS", threads)
        assert sim_thread_count() == min(int(threads), int(numba.config.NUMBA_NUM_THREADS))
        core = SimulationCore.load_scenario(ROOT / "data" / "scenario_2035.json", seed=777)
        for _ in range(30):
            core.step_week()
        assert numba.get_num_threads() == sim_thread_count()
        hashes.append(core.state.compute_state_hash())
    assert hashes[0] == hashes[1]
    monkeypatch.setenv("EARTHTOSPACE_SIM_THREADS", "not-a-number")
    assert sim_thread_count() == min(SIM_THREADS_DEFAULT, int(numba.config.NUMBA_NUM_THREADS))
