"""B2-PERF-02: the per-snapshot AI caches (P01 tolist, P02 reachable markets, P03 hash prefix / deposit) give the
same commands as the uncached code and never serve a value computed from another snapshot.

Every comparison runs the same snapshot through the AI twice: once with game.ai.snapshot_cache disabled (the
original computations, fresh every call) and once enabled.
"""

from __future__ import annotations

import dataclasses
import random
import threading
from pathlib import Path

import numpy as np
import pytest

import game.core  # noqa: F401
from game.ai import evaluate_all_ai_countries, snapshot_cache as SC
from game.ai.determinism import hash_uint64, hash_uint64_prefix, hash_uint64_with_prefix
from game.ai.layers import _bfs_markets, _cached_deposit, _market_adjacency, _reachable_markets


def _reachable_markets_uncached_for_tests(snap, m):
    return _bfs_markets(_market_adjacency(snap), m)
from game.core.buildings import BUILDING_CONSTRUCTION_SPECS, estimate_construction_deposit
from game.core.engine import SimulationCore
from game.core.persistence import load_simulation, save_simulation

ROOT = Path(__file__).resolve().parents[1]
S2035 = str(ROOT / "data" / "scenario_2035.json")
S1957 = str(ROOT / "data" / "scenario_1957.json")


@pytest.fixture(autouse=True)
def _cache_on():
    SC.set_enabled(True)
    SC.reset_stats()
    yield
    SC.set_enabled(True)


def _canon(cmds):
    return [repr(c) for c in cmds]


def _both(snap, ids):
    """(uncached, cached) commands for the same snapshot object."""
    SC.set_enabled(False)
    off = _canon(evaluate_all_ai_countries(snap, ids))
    SC.set_enabled(True)
    on = _canon(evaluate_all_ai_countries(snap, ids))
    return off, on


def _ids(core):
    return list(range(int(core.state.country_id.shape[0])))


@pytest.mark.parametrize("scenario", [S2035, S1957])
def test_cached_ai_equals_uncached_over_weeks(scenario):
    core = SimulationCore.load_scenario(scenario, seed=42)
    ids = _ids(core)
    n_cmds = 0
    for _ in range(16):  # covers every L2 stagger week (period 4) and several L1 / L4 weeks
        snap = core.create_snapshot()
        off, on = _both(snap, ids)
        assert off == on
        n_cmds += len(on)
        SC.set_enabled(True)
        core.enqueue_commands(evaluate_all_ai_countries(snap, ids))
        core.step_week()
    assert n_cmds > 0
    assert SC.STATS["tolist"][0] > 0 and SC.STATS["tolist"][1] > 0  # hits and misses happened


def test_new_week_new_snapshot_replaces_the_slot():
    core = SimulationCore.load_scenario(S2035, seed=42)
    s1 = core.create_snapshot()
    evaluate_all_ai_countries(s1, _ids(core))
    store1 = SC.current_store()
    assert store1 and SC.current_entries() > 0
    core.step_week()
    s2 = core.create_snapshot()
    evaluate_all_ai_countries(s2, _ids(core))
    assert SC.current_store() is not store1  # never reused across snapshot objects
    # an equal-looking but different object is a different scope as well
    s3 = core.create_snapshot()
    _reachable_markets(s3, 0)
    assert SC.current_store() is not store1


def _mutate_and_compare(core, mutate):
    ids = _ids(core)
    before = core.create_snapshot()
    evaluate_all_ai_countries(before, ids)  # fill the cache from the old snapshot
    mutate(core.state)
    after = core.create_snapshot()
    off, on = _both(after, ids)
    assert off == on
    return before, after


def test_region_ownership_change():
    core = SimulationCore.load_scenario(S2035, seed=42)
    st = core.state
    r = int(np.flatnonzero(st.region_owner_country_id >= 0)[0])
    new_owner = (int(st.region_owner_country_id[r]) + 1) % int(st.country_id.shape[0])
    b, a = _mutate_and_compare(core, lambda s: s.region_owner_country_id.__setitem__(r, new_owner))
    assert int(a.region_owner_country_id[r]) == new_owner != int(b.region_owner_country_id[r])


def test_edge_blockade_changes_reachable_markets():
    core = SimulationCore.load_scenario(S2035, seed=42)
    st = core.state
    snap = core.create_snapshot()
    reach0 = {m: _reachable_markets(snap, m) for m in range(int(st.market_id.shape[0]))}
    live = np.flatnonzero(st.edge_capacity_max > 0)
    assert live.size > 0
    st.edge_capacity_max[live] = 0.0  # every edge blockaded
    snap2 = core.create_snapshot()
    for m in reach0:
        assert _reachable_markets(snap2, m) == _reachable_markets_uncached_for_tests(snap2, m) == []
    assert any(reach0.values())  # the old snapshot did have connections: a stale cache would have shown them


def test_tech_and_law_changes():
    core = SimulationCore.load_scenario(S2035, seed=42)
    from game.core.constants import LAW_SLOT_TRADE

    def mutate(s):
        s.country_tech_owned[:, :] = 1
        s.country_laws[:, LAW_SLOT_TRADE] = 0
        s.country_treasury[:] = s.country_treasury * 3.0

    _mutate_and_compare(core, mutate)


def test_facility_change():
    core = SimulationCore.load_scenario(S2035, seed=42)

    def mutate(s):
        s.bldg_level[:] = s.bldg_level + 1
        s.bldg_is_bankrupt[: s.bldg_is_bankrupt.shape[0] // 3] = 1

    _mutate_and_compare(core, mutate)


def test_save_load_and_new_game(tmp_path):
    core = SimulationCore.load_scenario(S2035, seed=42)
    for _ in range(3):
        core.enqueue_commands(evaluate_all_ai_countries(core.create_snapshot(), _ids(core)))
        core.step_week()
    evaluate_all_ai_countries(core.create_snapshot(), _ids(core))
    loaded = load_simulation(save_simulation(core, tmp_path / "x.sav"))
    off, on = _both(loaded.create_snapshot(), _ids(loaded))
    assert off == on
    fresh = SimulationCore.load_scenario(S1957, seed=777)  # new game, other scenario
    off, on = _both(fresh.create_snapshot(), _ids(fresh))
    assert off == on


def test_country_order_does_not_matter():
    core = SimulationCore.load_scenario(S2035, seed=42)
    for _ in range(4):
        core.step_week()
    snap = core.create_snapshot()
    ids = _ids(core)
    fwd = _canon(evaluate_all_ai_countries(snap, ids))
    SC.set_enabled(True)
    snap2 = core.create_snapshot()
    rev = _canon(evaluate_all_ai_countries(snap2, list(reversed(ids))))
    assert sorted(fwd) == sorted(rev) and fwd == rev  # final order is the global command sort


def test_writable_snapshot_is_never_cached():
    core = SimulationCore.load_scenario(S2035, seed=42)
    snap = core.create_snapshot()
    wr = dataclasses.replace(snap, edge_capacity_max=np.array(snap.edge_capacity_max, copy=True))
    assert wr.edge_capacity_max.flags.writeable
    SC.reset_stats()
    r1 = _reachable_markets(wr, 0)
    wr.edge_capacity_max[:] = 0.0  # in-place edit between two calls
    r2 = _reachable_markets(wr, 0)
    assert r2 == [] and (r1 != r2 or r1 == [])
    assert SC.STATS["reachable"][2] >= 2 and SC.STATS["reachable"][0] == 0


def test_cached_values_are_immutable_and_copies():
    core = SimulationCore.load_scenario(S2035, seed=42)
    snap = core.create_snapshot()
    a = _reachable_markets(snap, 0)
    a.append(-99)
    assert -99 not in _reachable_markets(snap, 0)
    from game.ai.layers import _snap_list
    t = _snap_list(snap, "region_stockpile")
    with pytest.raises(TypeError):
        t[0] = 0  # type: ignore[index]
    with pytest.raises(TypeError):
        t[0][0] = 0.0  # type: ignore[index]
    assert t[0] == tuple(snap.region_stockpile[0].tolist())


def test_hash_prefix_is_bit_identical():
    rng = random.Random(7)
    for _ in range(5000):
        s, c, w, l = (rng.getrandbits(64), rng.getrandbits(64), rng.randrange(-10, 10 ** 6), rng.randrange(0, 8))
        assert hash_uint64_with_prefix(hash_uint64_prefix(s, c), w, l) == hash_uint64(s, c, w, l)


def test_cached_deposit_matches_original():
    core = SimulationCore.load_scenario(S2035, seed=42)
    snap = core.create_snapshot()
    n_m = int(snap.market_current_price.shape[0])
    for key, spec in sorted(BUILDING_CONSTRUCTION_SPECS.items()):
        for m in list(range(n_m)) + [-1, n_m]:
            want = estimate_construction_deposit(spec, snap.market_current_price[m] if 0 <= m < n_m else None)
            assert _cached_deposit(snap, key, spec, m, n_m) == want
            assert _cached_deposit(snap, key, spec, m, n_m) == want  # hit


def test_threads_do_not_share_a_slot():
    a = SimulationCore.load_scenario(S2035, seed=42)
    b = SimulationCore.load_scenario(S2035, seed=42)
    for _ in range(2):
        b.step_week()
    sa, sb = a.create_snapshot(), b.create_snapshot()
    want_a = {m: _reachable_markets_uncached_for_tests(sa, m) for m in range(int(sa.market_owner_country_id.shape[0]))}
    want_b = {m: _reachable_markets_uncached_for_tests(sb, m) for m in range(int(sb.market_owner_country_id.shape[0]))}
    errors = []

    def work(snap, want):
        for _ in range(50):
            for m, w in want.items():
                if _reachable_markets(snap, m) != w:
                    errors.append(m)

    ts = [threading.Thread(target=work, args=(sa, want_a)), threading.Thread(target=work, args=(sb, want_b))]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    assert errors == []
