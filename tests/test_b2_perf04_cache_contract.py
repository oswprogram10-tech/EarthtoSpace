"""B2-PERF-04 cache contract (B2-U14 field identity and issue-time metadata, B2-U15 read-only diagnostics and
process boundary). Counterexamples are those of B2-AUDIT-07 (B2-A07-P01..P03) plus boundary cases.

Every counterexample compares the product cache path (cache ON) with the uncached path on the same inputs
(cache OFF); a stale cached value is a failure. Cases that need object.__setattr__ or NumPy metadata setters are
outside the normal product API but inside the approved immutability contract, so they are tested, not skipped.
"""

from __future__ import annotations

import dataclasses
import multiprocessing as mp
import os
import pickle
from pathlib import Path

import numpy as np
import pytest

import game.core
from game.ai import evaluate_all_ai_countries, snapshot_cache as SC
from game.ai.layers import _REACHABLE_INPUTS, _reachable_markets, _snap_list
from game.core import snapshot as SNAP
from game.core.engine import SimulationCore
from game.core.snapshot import IssuedField, issued_arrays, issued_fields

ROOT = Path(__file__).resolve().parents[1]
S2035 = str(ROOT / "data" / "scenario_2035.json")
F = "region_owner_country_id"


def test_imports_this_tree():
    assert Path(game.core.__file__).resolve().parents[2] == ROOT


@pytest.fixture(autouse=True)
def _cache_on():
    SC.set_enabled(True)
    SC.reset_stats()
    yield
    SC.set_enabled(True)


def _core():
    return SimulationCore.load_scenario(S2035, seed=42)


def _off(fn):
    SC.set_enabled(False)
    try:
        return fn()
    finally:
        SC.set_enabled(True)


def _assert_fresh(fn):
    """cache ON value == cache OFF value on the current inputs."""
    on = fn()
    assert on == _off(fn)
    return on


# --- issue-time record -------------------------------------------------------------------------------------------

def test_every_array_field_has_an_immutable_issue_record():
    snap = _core().create_snapshot()
    recs = issued_fields(snap)
    names = [f.name for f in dataclasses.fields(snap) if isinstance(getattr(snap, f.name), np.ndarray)]
    assert names and sorted(recs) == sorted(names)
    for n in names:
        r = recs[n]
        a = getattr(snap, n)
        assert isinstance(r, IssuedField) and r.name == n and r.array is a and r.immutable
        assert (r.dtype, r.shape, r.strides) == (a.dtype, a.shape, a.strides) and r.base is a.base
    with pytest.raises(TypeError):
        recs["x"] = recs[F]  # read-only proxy
    with pytest.raises(AttributeError):
        recs[F].dtype = np.dtype(np.uint8)  # immutable record


def test_normal_snapshot_hits_after_the_first_call():
    snap = _core().create_snapshot()
    _snap_list(snap, F)
    _snap_list(snap, F)
    _reachable_markets(snap, 0)
    _reachable_markets(snap, 0)
    assert SC.STATS["tolist"] == [1, 1, 0] and SC.STATS["reachable"] == [1, 1, 0]
    assert SC.STATS["market_adj"] == [0, 1, 0] and SC.BYPASS_REASONS == {}


# --- P01: metadata -----------------------------------------------------------------------------------------------

@pytest.mark.parametrize("field,change", [
    (F, lambda a: setattr(a, "dtype", np.uint8)),
    (F, lambda a: setattr(a, "dtype", np.float32)),          # same bytes, other interpretation
    (F, lambda a: setattr(a, "shape", (1, a.size))),
    (F, lambda a: setattr(a, "shape", (a.size, 1))),
    ("region_stockpile", lambda a: setattr(a, "strides", (0, a.strides[1]))),
    ("region_stockpile", lambda a: setattr(a, "shape", (a.shape[0] * a.shape[1],))),
    ("region_stockpile", lambda a: setattr(a, "dtype", np.int64)),
])
def test_metadata_change_after_caching_bypasses(field, change):
    snap = _core().create_snapshot()
    before = _snap_list(snap, field)
    change(getattr(snap, field))
    after = _assert_fresh(lambda: _snap_list(snap, field))
    assert after != before
    assert SC.BYPASS_REASONS.get("metadata_changed", 0) >= 1


def test_metadata_put_back_hits_again_with_the_original_value():
    snap = _core().create_snapshot()
    before = _snap_list(snap, F)
    a = getattr(snap, F)
    a.dtype = np.uint8
    changed = _snap_list(snap, F)  # bypass, slot and entry kept (no set_enabled call in between)
    assert changed != before and SC.BYPASS_REASONS.get("metadata_changed", 0) == 1
    a.dtype = np.int32
    SC.reset_stats()
    assert _snap_list(snap, F) == before
    assert SC.STATS["tolist"] == [1, 0, 0]  # the entry stored before the change is valid again
    assert before == _off(lambda: _snap_list(snap, F))
    a.dtype = np.uint8
    assert changed == _off(lambda: _snap_list(snap, F))


def test_metadata_change_before_the_first_call_is_never_cached():
    snap = _core().create_snapshot()
    getattr(snap, F).dtype = np.uint8
    _assert_fresh(lambda: _snap_list(snap, F))
    assert SC.STATS["tolist"][:2] == [0, 0]


@pytest.mark.parametrize("name", _REACHABLE_INPUTS)
def test_graph_input_metadata_change_bypasses(name):
    snap = _core().create_snapshot()
    _reachable_markets(snap, 0)
    a = getattr(snap, name)
    a.shape = (1, a.size) if a.ndim == 1 else (a.size,)
    on_err = off_err = None
    try:
        on = _reachable_markets(snap, 0)
    except Exception as e:  # the uncached code's own error, if it has one, must be the same
        on, on_err = None, type(e)
    try:
        off = _off(lambda: _reachable_markets(snap, 0))
    except Exception as e:
        off, off_err = None, type(e)
    assert (on, on_err) == (off, off_err)
    assert SC.BYPASS_REASONS.get("metadata_changed", 0) >= 1


# --- P02: field identity -----------------------------------------------------------------------------------------

@pytest.mark.parametrize("target,source", [
    (F, "region_has_atmosphere"),        # other issued field, other dtype
    ("region_market_id", "region_ids"),  # other issued field, same dtype and shape
    ("edge_from_region", "edge_to_region"),
])
def test_issued_array_of_another_field_bypasses(target, source):
    snap = _core().create_snapshot()
    before = _snap_list(snap, target)
    object.__setattr__(snap, target, getattr(snap, source))
    after = _assert_fresh(lambda: _snap_list(snap, target))
    assert after == _off(lambda: _snap_list(snap, source))
    assert after != before
    assert SC.BYPASS_REASONS.get("foreign_array", 0) >= 1


def test_same_field_from_an_older_snapshot_bypasses():
    core = _core()
    old = core.create_snapshot()
    core.state.region_owner_country_id[0] += 1
    snap = core.create_snapshot()
    _snap_list(snap, F)
    object.__setattr__(snap, F, old.region_owner_country_id)
    assert _assert_fresh(lambda: _snap_list(snap, F))[0] == int(old.region_owner_country_id[0])
    assert SC.BYPASS_REASONS.get("foreign_array", 0) >= 1


@pytest.mark.parametrize("target,source", [
    ("edge_from_region", "edge_to_region"),
    ("edge_to_region", "edge_from_region"),
    ("region_market_id", "region_ids"),
    ("market_owner_country_id", "country_ids"),
])
def test_graph_input_swapped_for_another_issued_array(target, source):
    snap = _core().create_snapshot()
    _reachable_markets(snap, 0)
    object.__setattr__(snap, target, getattr(snap, source))
    on = _reachable_markets(snap, 0)
    assert on == _off(lambda: _reachable_markets(snap, 0))
    assert SC.BYPASS_REASONS.get("foreign_array", 0) >= 1


def test_graph_capacity_foreign_array_and_blockade():
    snap = _core().create_snapshot()
    before = _reachable_markets(snap, 0)
    zeros = np.frombuffer(np.zeros_like(snap.edge_capacity_max).tobytes(), dtype=snap.edge_capacity_max.dtype)
    object.__setattr__(snap, "edge_capacity_max", zeros)
    assert _assert_fresh(lambda: _reachable_markets(snap, 0)) == [] != before


def test_graph_input_order_exchange_is_checked_per_field():
    snap = _core().create_snapshot()
    _reachable_markets(snap, 0)
    f, t = snap.edge_from_region, snap.edge_to_region
    object.__setattr__(snap, "edge_from_region", t)
    object.__setattr__(snap, "edge_to_region", f)
    _assert_fresh(lambda: _reachable_markets(snap, 0))
    assert SC.BYPASS_REASONS.get("foreign_array", 0) >= 1  # each field must hold its own issued array


def test_field_names_are_part_of_the_key():
    snap = _core().create_snapshot()
    v1 = SC.cached(snap, "fam", None, (F,), lambda arrays, sub: ("a", arrays[0].shape))
    v2 = SC.cached(snap, "fam", None, ("region_has_atmosphere",), lambda arrays, sub: ("b", arrays[0].shape))
    assert v1[0] == "a" and v2[0] == "b"


def test_unknown_field_name_bypasses():
    snap = _core().create_snapshot()
    v = SC.cached(snap, "fam", None, ("world_seed",), lambda arrays, sub: arrays[0])
    assert v == snap.world_seed and SC.BYPASS_REASONS == {"unknown_field": 1}


@pytest.mark.parametrize("make", ["bytes", "ro_view", "nested_view", "bytearray"])
def test_foreign_arrays_bypass(make):
    core = _core()
    snap = core.create_snapshot()
    before = _snap_list(snap, F)
    src = np.array(core.state.region_owner_country_id, copy=True)
    if make == "bytes":
        a = np.frombuffer((src + 3).tobytes(), dtype=src.dtype)
        mutate = None
    elif make == "ro_view":
        a = src.view()
        a.setflags(write=False)
        mutate = lambda: src.__setitem__(0, 70)  # noqa: E731
    elif make == "nested_view":
        a = src[:].view()[:]
        a.setflags(write=False)
        mutate = lambda: src.__setitem__(1, 71)  # noqa: E731
    else:
        buf = bytearray(src.tobytes())
        a = np.frombuffer(buf, dtype=src.dtype)
        mutate = lambda: buf.__setitem__(0, 72)  # noqa: E731
    object.__setattr__(snap, F, a)
    _assert_fresh(lambda: _snap_list(snap, F))
    if mutate:
        mutate()
        _assert_fresh(lambda: _snap_list(snap, F))
    assert SC.STATS["tolist"][0] == 0 and before is not None


def test_replaced_copy_is_untrusted():
    core = _core()
    snap = core.create_snapshot()
    rep = dataclasses.replace(snap)
    assert issued_fields(rep) is None
    _assert_fresh(lambda: _snap_list(rep, F))
    assert SC.BYPASS_REASONS.get("untrusted_snapshot", 0) >= 1


# --- diagnostics -------------------------------------------------------------------------------------------------

def test_current_store_is_a_read_only_copy():
    snap = _core().create_snapshot()
    v = _snap_list(snap, F)
    st = SC.current_store()
    with pytest.raises(TypeError):
        st[("tolist", (F,), F)] = (987654,)
    with pytest.raises(AttributeError):
        st.clear()
    assert st is not SC.current_store()
    for val in st.values():
        assert isinstance(val, (tuple, frozenset, int, float, str))
    assert _snap_list(snap, F) == v == _off(lambda: _snap_list(snap, F))


def test_issued_arrays_is_a_read_only_copy():
    snap = _core().create_snapshot()
    v = _snap_list(snap, F)
    reg = issued_arrays(snap)
    raw = np.frombuffer(np.array([9, 8], dtype=np.int32).tobytes(), dtype=np.int32)
    with pytest.raises(TypeError):
        reg[F] = raw
    with pytest.raises(AttributeError):
        reg.clear()
    object.__setattr__(snap, F, raw)
    assert _assert_fresh(lambda: _snap_list(snap, F)) == (9, 8) != v


def test_issued_record_replace_is_a_copy():
    snap = _core().create_snapshot()
    _snap_list(snap, F)
    rec = issued_fields(snap)[F]
    rec2 = rec._replace(dtype=np.dtype(np.uint8))
    assert issued_fields(snap)[F] is rec and rec2 is not rec
    getattr(snap, F).dtype = np.uint8
    _assert_fresh(lambda: _snap_list(snap, F))


# --- P03: processes ----------------------------------------------------------------------------------------------

def test_simulated_pid_boundary(monkeypatch):
    """os.fork is not available on Windows: the pid boundary is exercised by changing os.getpid in-process."""
    core = _core()
    snap = core.create_snapshot()
    _snap_list(snap, F)
    real = os.getpid
    monkeypatch.setattr(os, "getpid", lambda: real() + 1_000_000)
    assert issued_fields(snap) is None and issued_arrays(snap) is None
    assert SC.current_entries() == 0 and len(SC.current_store()) == 0
    SC.reset_stats()
    _assert_fresh(lambda: _snap_list(snap, F))
    assert SC.BYPASS_REASONS.get("untrusted_snapshot", 0) >= 1 and SC.STATS["tolist"][0] == 0
    fresh = core.create_snapshot()  # issued in the "child": normal caching
    SC.reset_stats()
    _snap_list(fresh, F)
    _snap_list(fresh, F)
    assert SC.STATS["tolist"] == [1, 1, 0]


def test_at_fork_hooks_forget_parent_state():
    snap = _core().create_snapshot()
    _snap_list(snap, F)
    saved = dict(SNAP._ISSUED)
    try:
        SNAP._forget_issued_after_fork()
        SC._drop_slot_after_fork()
        assert issued_fields(snap) is None and SC.current_entries() == 0
    finally:
        SNAP._ISSUED.update(saved)


def _fork_child(snap, q):
    from game.ai import snapshot_cache as C
    from game.ai.layers import _snap_list as sl
    C.set_enabled(True)
    C.reset_stats()
    sl(snap, F)
    sl(snap, F)
    parent = list(C.STATS["tolist"])
    core = SimulationCore.load_scenario(S2035, seed=42)
    s2 = core.create_snapshot()
    C.reset_stats()
    sl(s2, F)
    sl(s2, F)
    q.put((issued_fields(snap) is None, parent, list(C.STATS["tolist"])))


@pytest.mark.skipif("fork" not in mp.get_all_start_methods(), reason="os.fork not available on this platform")
def test_real_fork_child():
    snap = _core().create_snapshot()
    _snap_list(snap, F)
    ctx = mp.get_context("fork")
    q = ctx.Queue()
    p = ctx.Process(target=_fork_child, args=(snap, q))
    p.start()
    untrusted, parent, child = q.get(timeout=120)
    p.join(60)
    assert untrusted and parent == [0, 0, 2] and child == [1, 1, 0]


def test_unpickled_snapshot_is_untrusted():
    snap = _core().create_snapshot()
    other = pickle.loads(pickle.dumps(snap))
    assert issued_fields(other) is None
    _assert_fresh(lambda: _snap_list(other, F))


def test_process_pool_path_gives_the_sequential_commands():
    core = _core()
    snap = core.create_snapshot()
    ids = list(range(min(4, len(snap.country_codes))))
    seq = evaluate_all_ai_countries(snap, ids, max_workers=1)
    par = evaluate_all_ai_countries(snap, ids, max_workers=2)
    assert repr(seq) == repr(par)
