"""B2-PERF-03 (B2-U09): the AI cache is used only for snapshots issued by StateSnapshot.from_state whose input arrays
live in immutable memory; every other input takes the uncached path and must give the uncached result.

Each counterexample compares the cache path (cache on) with the reference path (cache off, the original code) on the
same input after the input has been changed. A stale value from the cache is a failure.
B2-AUDIT-06 B2-A06-P01 (read-only view of a writable base, cache returned 0 instead of 9) is
test_audit06_alias_counterexample.
"""

from __future__ import annotations

import dataclasses
import gc
import pickle
import subprocess
import sys
import threading
from pathlib import Path

import numpy as np
import pytest

import game.core  # noqa: F401
from game.ai import evaluate_all_ai_countries, snapshot_cache as SC
from game.ai.layers import _REACHABLE_INPUTS, _bfs_markets, _market_adjacency, _reachable_markets, _snap_list
from game.core.engine import SimulationCore
from game.core.persistence import load_simulation, save_simulation
from game.core.snapshot import StateSnapshot, has_immutable_memory, issued_arrays

ROOT = Path(__file__).resolve().parents[1]
S2035 = str(ROOT / "data" / "scenario_2035.json")
S1957 = str(ROOT / "data" / "scenario_1957.json")
FIELD = "region_owner_country_id"


@pytest.fixture(autouse=True)
def _cache_on():
    SC.set_enabled(True)
    SC.reset_stats()
    yield
    SC.set_enabled(True)


def _uncached_list(snap, name):
    SC.set_enabled(False)
    try:
        return _snap_list(snap, name)
    finally:
        SC.set_enabled(True)


def _uncached_reach(snap, m):
    return _bfs_markets(_market_adjacency(*(getattr(snap, n) for n in _REACHABLE_INPUTS)), m)  # B2-PERF-04: arrays, not the snapshot


def _core():
    return SimulationCore.load_scenario(S2035, seed=42)


def _ids(core):
    return list(range(int(core.state.country_id.shape[0])))


# --- the product path is eligible and hits -------------------------------------------------------------------------

def test_product_snapshot_hits_and_repeats():
    snap = _core().create_snapshot()
    assert issued_arrays(snap) is not None
    a = _snap_list(snap, FIELD)
    b = _snap_list(snap, FIELD)
    assert SC.STATS["tolist"] == [1, 1, 0]  # one miss, one hit, no bypass
    assert a is b and a == _uncached_list(snap, FIELD)
    SC.reset_stats()
    for m in range(int(snap.market_owner_country_id.shape[0])):
        assert _reachable_markets(snap, m) == _reachable_markets(snap, m) == _uncached_reach(snap, m)
    assert SC.STATS["reachable"][0] > 0 and SC.BYPASS_REASONS.get("untrusted_snapshot", 0) == 0
    assert SC.BYPASS_REASONS.get("foreign_array", 0) == SC.BYPASS_REASONS.get("mutable_memory", 0) == 0


def test_product_arrays_are_immutable_and_unshared():
    core = _core()
    snap = core.create_snapshot()
    arr = getattr(snap, FIELD)
    assert has_immutable_memory(arr)
    assert not np.shares_memory(arr, core.state.region_owner_country_id)
    with pytest.raises(ValueError):
        arr.setflags(write=True)  # the owned array cannot be made writable again
    with pytest.raises(ValueError):
        arr[0] = 5
    before = _snap_list(snap, FIELD)[0]
    core.state.region_owner_country_id[0] = before + 8  # live state changes after the snapshot
    assert _snap_list(snap, FIELD)[0] == _uncached_list(snap, FIELD)[0] == before


def test_every_issued_array_is_immutable():
    snap = _core().create_snapshot()
    issued = issued_arrays(snap)
    arrays = [getattr(snap, f.name) for f in dataclasses.fields(snap) if isinstance(getattr(snap, f.name), np.ndarray)]
    assert arrays and all(issued[f.name] is getattr(snap, f.name) for f in dataclasses.fields(snap)
                          if isinstance(getattr(snap, f.name), np.ndarray))  # B2-PERF-04: keyed by field name
    not_immutable = [f.name for f in dataclasses.fields(snap)
                     if isinstance(getattr(snap, f.name), np.ndarray) and not has_immutable_memory(getattr(snap, f.name))]
    assert not_immutable == []


# --- counterexamples: each must take the uncached path and give the reference value --------------------------------

def test_audit06_alias_counterexample():
    """B2-A06-P01: read-only view of a writable base inside a replaced snapshot; the base changes 0 -> +9."""
    snap = _core().create_snapshot()
    base = np.array(getattr(snap, FIELD), copy=True)
    view = base.view()
    view.flags.writeable = False
    custom = dataclasses.replace(snap, **{FIELD: view})
    first = _snap_list(custom, FIELD)[0]
    base[0] = first + 9
    assert _snap_list(custom, FIELD)[0] == _uncached_list(custom, FIELD)[0] == first + 9
    assert SC.STATS["tolist"][0] == 0 and SC.BYPASS_REASONS.get("untrusted_snapshot", 0) >= 2


def test_view_of_mutable_base_swapped_into_an_issued_snapshot():
    """Same alias, but put into the issued snapshot object itself (frozen dataclass bypassed)."""
    snap = _core().create_snapshot()
    _snap_list(snap, FIELD)  # an entry for the original array exists
    base = np.array(getattr(snap, FIELD), copy=True)
    view = base.view()
    view.flags.writeable = False
    object.__setattr__(snap, FIELD, view)
    first = _snap_list(snap, FIELD)[0]
    base[0] = first + 9
    assert _snap_list(snap, FIELD)[0] == _uncached_list(snap, FIELD)[0] == first + 9
    assert SC.BYPASS_REASONS.get("foreign_array", 0) >= 2


def test_nested_views():
    snap = _core().create_snapshot()
    base = np.array(getattr(snap, FIELD), copy=True)
    v = base[:].view()[::1]
    v.flags.writeable = False
    custom = dataclasses.replace(snap, **{FIELD: v})
    first = _snap_list(custom, FIELD)[0]
    base[0] = first + 3
    assert _snap_list(custom, FIELD)[0] == _uncached_list(custom, FIELD)[0] == first + 3


def test_writable_external_snapshot():
    snap = _core().create_snapshot()
    wr = dataclasses.replace(snap, edge_capacity_max=np.array(snap.edge_capacity_max, copy=True))
    r1 = _reachable_markets(wr, 0)
    wr.edge_capacity_max[:] = 0.0
    r2 = _reachable_markets(wr, 0)
    assert r2 == _uncached_reach(wr, 0) == [] and (r1 != r2 or r1 == [])
    assert SC.STATS["reachable"][0] == 0


def test_hand_built_snapshot_is_untrusted():
    snap = _core().create_snapshot()
    kwargs = {f.name: getattr(snap, f.name) for f in dataclasses.fields(snap)}
    hand = StateSnapshot(**kwargs)  # the same immutable arrays, but not issued by from_state
    assert issued_arrays(hand) is None
    assert _snap_list(hand, FIELD) == _uncached_list(snap, FIELD)
    assert SC.BYPASS_REASONS["untrusted_snapshot"] == 1 and SC.STATS["tolist"][:2] == [0, 0]


def test_read_only_flag_alone_is_not_enough():
    snap = _core().create_snapshot()
    own = np.array(getattr(snap, FIELD), copy=True)  # OWNDATA, then flagged read-only
    own.setflags(write=False)
    assert own.flags.owndata and not own.flags.writeable and not has_immutable_memory(own)
    object.__setattr__(snap, FIELD, own)
    first = _snap_list(snap, FIELD)[0]
    own.setflags(write=True)  # an owner array can be made writable again ...
    own[0] = first + 4  # ... and changed ...
    own.setflags(write=False)  # ... and flagged read-only again
    assert _snap_list(snap, FIELD)[0] == _uncached_list(snap, FIELD)[0] == first + 4


def test_change_through_an_external_reference():
    """An array whose memory someone else can still write (np.frombuffer over a bytearray) is not eligible."""
    snap = _core().create_snapshot()
    src = getattr(snap, FIELD)
    buf = bytearray(src.tobytes())
    arr = np.frombuffer(buf, dtype=src.dtype).reshape(src.shape)
    arr.flags.writeable = False
    object.__setattr__(snap, FIELD, arr)
    first = _snap_list(snap, FIELD)[0]
    np.frombuffer(buf, dtype=src.dtype)[0] = first + 6  # written through the other reference
    assert _snap_list(snap, FIELD)[0] == _uncached_list(snap, FIELD)[0] == first + 6


def test_cached_results_cannot_be_changed():
    snap = _core().create_snapshot()
    t = _snap_list(snap, "region_stockpile")
    with pytest.raises(TypeError):
        t[0] = 0  # type: ignore[index]
    with pytest.raises(TypeError):
        t[0][0] = 0.0  # type: ignore[index]
    r = _reachable_markets(snap, 0)
    r.append(-1)
    assert -1 not in _reachable_markets(snap, 0)


# --- invalidation: new snapshots, state changes, save/load, new game ------------------------------------------------

def _changed(core, mutate):
    s0 = core.create_snapshot()
    off0 = repr(_uncached_cmds(s0, core))
    on0 = repr(evaluate_all_ai_countries(s0, _ids(core)))
    mutate(core.state)
    s1 = core.create_snapshot()
    assert repr(evaluate_all_ai_countries(s1, _ids(core))) == repr(_uncached_cmds(s1, core))
    assert on0 == off0


def _uncached_cmds(snap, core):
    SC.set_enabled(False)
    try:
        return evaluate_all_ai_countries(snap, _ids(core))
    finally:
        SC.set_enabled(True)


def test_new_week_new_snapshot():
    core = _core()
    s1 = core.create_snapshot()
    evaluate_all_ai_countries(s1, _ids(core))
    core.step_week()
    s2 = core.create_snapshot()
    evaluate_all_ai_countries(s2, _ids(core))
    assert SC.current_store() is not None and _snap_list(s2, FIELD) == _uncached_list(s2, FIELD)


def test_territory_change():
    core = _core()
    r = int(np.flatnonzero(core.state.region_owner_country_id >= 0)[0])
    n_c = int(core.state.country_id.shape[0])
    _changed(core, lambda s: s.region_owner_country_id.__setitem__(r, (int(s.region_owner_country_id[r]) + 1) % n_c))


def test_blockade_and_market_links():
    core = _core()
    snap = core.create_snapshot()
    before = {m: _reachable_markets(snap, m) for m in range(int(snap.market_owner_country_id.shape[0]))}
    core.state.edge_capacity_max[:] = 0.0
    snap2 = core.create_snapshot()
    assert any(before.values())
    for m in before:
        assert _reachable_markets(snap2, m) == _uncached_reach(snap2, m) == []


def test_law_tech_facility_change():
    from game.core.constants import LAW_SLOT_TRADE

    core = _core()

    def mutate(s):
        s.country_tech_owned[:, :] = 1
        s.country_laws[:, LAW_SLOT_TRADE] = 0
        s.bldg_level[:] = s.bldg_level + 1

    _changed(core, mutate)


def test_country_order():
    core = _core()
    for _ in range(3):
        core.step_week()
    ids = _ids(core)
    fwd = repr(evaluate_all_ai_countries(core.create_snapshot(), ids))
    rev = repr(evaluate_all_ai_countries(core.create_snapshot(), list(reversed(ids))))
    assert fwd == rev


def test_save_load_and_new_game(tmp_path):
    core = _core()
    for _ in range(2):
        core.enqueue_commands(evaluate_all_ai_countries(core.create_snapshot(), _ids(core)))
        core.step_week()
    loaded = load_simulation(save_simulation(core, tmp_path / "x.sav"))
    s = loaded.create_snapshot()
    assert issued_arrays(s) is not None
    assert repr(evaluate_all_ai_countries(s, _ids(loaded))) == repr(_uncached_cmds(s, loaded))
    fresh = SimulationCore.load_scenario(S1957, seed=777)
    s2 = fresh.create_snapshot()
    assert repr(evaluate_all_ai_countries(s2, _ids(fresh))) == repr(_uncached_cmds(s2, fresh))


def test_cache_on_off_same_commands_over_weeks():
    core = _core()
    ids = _ids(core)
    for _ in range(8):
        snap = core.create_snapshot()
        off = repr(_uncached_cmds(snap, core))
        on = repr(evaluate_all_ai_countries(snap, ids))
        assert on == off
        core.enqueue_commands(evaluate_all_ai_countries(snap, ids))
        core.step_week()
    assert SC.STATS["tolist"][0] > 0 and SC.BYPASS_REASONS.get("untrusted_snapshot", 0) == 0


# --- process / thread isolation, object reuse, long runs -----------------------------------------------------------

def test_unpickled_snapshot_is_untrusted():
    snap = _core().create_snapshot()
    other = pickle.loads(pickle.dumps(snap))
    assert issued_arrays(other) is None
    got = _snap_list(other, FIELD)
    assert SC.BYPASS_REASONS["untrusted_snapshot"] == 1
    assert got == _uncached_list(snap, FIELD)


def test_separate_process_does_not_share_the_cache(tmp_path):
    snap = _core().create_snapshot()
    p = tmp_path / "snap.pkl"
    p.write_bytes(pickle.dumps(snap))
    # B2-PERF-07: the child gets the threshold this module runs with (tests/conftest.py cannot reach another
    # interpreter): 0 in the ORIGINAL run, the product value with --snap-list-threshold=product. Assertions unchanged.
    code = (
        "import os,pickle,sys; sys.path.insert(0, sys.argv[2]); import game.core;"
        "import game.ai.layers as L; L.SNAP_LIST_CACHE_MIN_SIZE = int(sys.argv[3]);"
        "from game.ai import snapshot_cache as SC; from game.ai.layers import _snap_list;"
        "from game.core.snapshot import issued_arrays;"
        "s=pickle.loads(open(sys.argv[1],'rb').read());"
        "v=_snap_list(s,'region_owner_country_id');"
        "print(issued_arrays(s) is None, SC.current_entries(), SC.BYPASS_REASONS.get('untrusted_snapshot',0), v[0])"
    )
    import game.ai.layers as layers
    out = subprocess.run([sys.executable, "-c", code, str(p), str(ROOT), str(layers.SNAP_LIST_CACHE_MIN_SIZE)],
                         capture_output=True, text=True, timeout=300)
    assert out.returncode == 0, out.stderr
    assert out.stdout.split() == ["True", "0", "1", str(int(getattr(snap, FIELD)[0]))]


def test_threads_keep_their_own_slot():
    a, b = _core(), _core()
    for _ in range(2):
        b.step_week()
    sa, sb = a.create_snapshot(), b.create_snapshot()
    want = {id(sa): [_uncached_reach(sa, m) for m in range(int(sa.market_owner_country_id.shape[0]))],
            id(sb): [_uncached_reach(sb, m) for m in range(int(sb.market_owner_country_id.shape[0]))]}
    errors = []

    def work(s):
        for _ in range(30):
            if [_reachable_markets(s, m) for m in range(int(s.market_owner_country_id.shape[0]))] != want[id(s)]:
                errors.append(id(s))

    ts = [threading.Thread(target=work, args=(s,)) for s in (sa, sb)]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    assert errors == []


def test_object_id_reuse_never_hits():
    """Snapshots are created and dropped; a new snapshot that gets a freed id must not see old entries."""
    core = _core()
    seen = {}
    for i in range(40):
        s = core.create_snapshot()
        core.state.region_owner_country_id[0] = i % int(core.state.country_id.shape[0])
        s2 = core.create_snapshot()
        got = _snap_list(s2, FIELD)[0]
        assert got == int(core.state.region_owner_country_id[0])
        seen.setdefault(id(s2), []).append(got)
        del s, s2
        gc.collect()
    assert any(len(v) > 1 for v in seen.values()) or len(seen) == 40  # ids were reused or not: both are covered


def test_registry_and_entries_do_not_grow():
    from game.core import snapshot as snapmod

    core = _core()
    gc.collect()
    n0 = len(snapmod._ISSUED)
    for _ in range(300):
        s = core.create_snapshot()
        _snap_list(s, "bldg_out_good_ids")
        _reachable_markets(s, 0)
    del s
    gc.collect()
    assert SC.current_entries() <= 3
    assert len(snapmod._ISSUED) <= n0 + 2  # only the snapshots still referenced (the slot keeps the last one)
