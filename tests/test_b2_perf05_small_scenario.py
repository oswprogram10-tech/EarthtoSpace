"""B2-PERF-05 (M02-01): the cheaper snapshot issue, the one-field hit path and the shared route pairs keep the
PERF-04 cache contract exactly.

- P05-01a: _ro_copy gives the same array as before (dtype, shape, strides, values, read-only bytes-backed memory)
  for every rank, including empty and 0-d arrays and non-contiguous / Fortran-order sources.
- P05-01b: the issue records equal the PERF-04 construction (dataclasses.fields + IssuedField(...) +
  has_immutable_memory) field by field.
- P05-02: cached_field returns the value cached() returns and moves the same counters, for a hit, a miss and every
  bypass reason (disabled, untrusted snapshot, unknown field, foreign array, metadata change, other pid).
- P05-03: _active_route_pairs equals the original per-call construction, hands each caller its own set, and is
  computed from the current arrays on a bypass.
"""

from __future__ import annotations

import dataclasses
import os
from pathlib import Path

import numpy as np
import pytest

import game.core
from game.ai import evaluate_all_ai_countries, snapshot_cache as SC
from game.ai.layers import _ROUTE_PAIR_INPUTS, _active_route_pairs, _frozen_tolist, _snap_list
from game.core import snapshot as SNAP
from game.core.engine import SimulationCore
from game.core.snapshot import IssuedField, _ro_copy, has_immutable_memory, issued_fields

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


def _reference_ro_copy(arr):
    """The PERF-04 _ro_copy, verbatim."""
    a = np.asarray(arr)
    if a.dtype.hasobject:
        c = np.array(a, copy=True)
        c.setflags(write=False)
        return c
    return np.frombuffer(a.tobytes(), dtype=a.dtype).reshape(a.shape)


@pytest.mark.parametrize("src", [
    np.arange(7, dtype=np.int32), np.zeros(0), np.zeros(0, dtype=np.int64), np.array(3.5), np.zeros((0, 4), np.int32),
    np.arange(12.0).reshape(3, 4), np.arange(24, dtype=np.int8).reshape(2, 3, 4), np.arange(10)[::3],
    np.asfortranarray(np.arange(6.0).reshape(2, 3)), np.array([True, False, True]), np.arange(5, dtype=np.uint16)[::-1],
])
def test_ro_copy_same_array_as_perf04(src):
    new, ref = _ro_copy(src), _reference_ro_copy(src)
    assert new.dtype == ref.dtype and new.shape == ref.shape and new.strides == ref.strides
    assert np.array_equal(new, ref) and np.array_equal(new, src)
    assert not new.flags.writeable and has_immutable_memory(new) and new.flags.c_contiguous
    with pytest.raises(ValueError):
        new.setflags(write=True)
    assert not np.shares_memory(new, src)


def test_ro_copy_object_arrays_unchanged():
    src = np.array([{"a": 1}, None], dtype=object)
    new = _ro_copy(src)
    assert new.dtype == object and not new.flags.writeable and not has_immutable_memory(new)


def test_every_snapshot_array_matches_the_perf04_copy():
    core = _core()
    snap = core.create_snapshot()
    for f in dataclasses.fields(snap):
        v = getattr(snap, f.name)
        if isinstance(v, np.ndarray) and not v.dtype.hasobject:
            ref = _reference_ro_copy(v)
            assert v.dtype == ref.dtype and v.shape == ref.shape and v.strides == ref.strides and np.array_equal(v, ref), f.name
            assert has_immutable_memory(v), f.name


def test_issue_records_equal_the_perf04_construction():
    snap = _core().create_snapshot()
    recs = issued_fields(snap)
    ref = {}
    for f in dataclasses.fields(snap):
        v = getattr(snap, f.name)
        if isinstance(v, np.ndarray):
            ref[f.name] = IssuedField(f.name, v, v.dtype, v.shape, v.strides, v.base, has_immutable_memory(v))
    assert list(recs) == list(ref)
    for n, r in ref.items():
        got = recs[n]
        assert type(got) is IssuedField and got.name == r.name and got.array is r.array and got.base is r.base
        assert got.dtype == r.dtype and got.shape == r.shape and got.strides == r.strides and got.immutable == r.immutable
    assert SNAP._SNAPSHOT_FIELD_NAMES == tuple(f.name for f in dataclasses.fields(SNAP.StateSnapshot))


def test_issue_record_of_a_writable_field_is_not_immutable():
    snap = _core().create_snapshot()
    own = np.arange(len(getattr(snap, F)), dtype=getattr(snap, F).dtype)  # owns writable memory
    object.__setattr__(snap, F, own)
    SNAP._register_issued(snap)
    rec = issued_fields(snap)[F]
    assert rec.array is own and rec.immutable is False and rec.immutable == has_immutable_memory(own)


# --- P05-02: cached_field == cached ---------------------------------------------------------------------------------

def _run(path, scenario):
    """Run ``scenario(call)`` with call = one-field lookup through ``path``; return values and counters."""
    SC.set_enabled(True)
    SC.reset_stats()
    vals = scenario(path)
    return vals, {k: list(v) for k, v in SC.STATS.items()}, dict(SC.BYPASS_REASONS)


def _via_cached(snap, name):
    return SC.cached(snap, "tolist", name, (name,), _frozen_tolist)


def _via_field(snap, name):
    return SC.cached_field(snap, "tolist", name, _frozen_tolist)


def _sc_hit_miss(call):
    s = _core().create_snapshot()
    return [call(s, F), call(s, F), call(s, "region_stockpile"), call(s, F)]


def _sc_disabled(call):
    s = _core().create_snapshot()
    a = call(s, F)
    SC.set_enabled(False)
    b = call(s, F)
    SC.set_enabled(True)
    return [a, b, call(s, F)]


def _sc_untrusted(call):
    s = _core().create_snapshot()
    r = dataclasses.replace(s)
    return [call(s, F), call(r, F), call(s, F)]


def _sc_unknown(call):
    s = _core().create_snapshot()
    try:  # world_seed is an int: the bypass builds from it and the build's own error comes out of both paths
        mid = call(s, "world_seed")
    except AttributeError as e:
        mid = ("AttributeError", str(e))
    return [call(s, F), mid, call(s, F)]


def _sc_foreign(call):
    core = _core()
    s, t = core.create_snapshot(), core.create_snapshot()
    a = call(s, F)
    object.__setattr__(s, F, getattr(t, F))
    return [a, call(s, F), call(s, F)]


def _sc_metadata(call):
    s = _core().create_snapshot()
    a = call(s, F)
    arr = getattr(s, F)
    arr.dtype = np.uint8
    b = call(s, F)
    arr.dtype = np.int32
    return [a, b, call(s, F)]


def _sc_other_pid(call):
    import game.ai.snapshot_cache as mod
    s = _core().create_snapshot()
    a = call(s, F)
    real = os.getpid
    try:
        os.getpid = lambda: real() + 1_000_000
        b = call(s, F)
    finally:
        os.getpid = real
    return [a, b] + [mod is SC]


@pytest.mark.parametrize("scenario", [_sc_hit_miss, _sc_disabled, _sc_untrusted, _sc_unknown, _sc_foreign, _sc_metadata,
                                      _sc_other_pid])
def test_cached_field_equals_cached(scenario):
    ref = _run(_via_cached, scenario)
    got = _run(_via_field, scenario)
    assert got == ref


def test_snap_list_uses_the_one_field_path_with_the_same_key():
    s = _core().create_snapshot()
    v = _snap_list(s, F)
    assert SC.STATS["tolist"] == [0, 1, 0]
    assert _via_cached(s, F) is v  # the entry the hit path reads is the one cached() stores
    assert SC.STATS["tolist"] == [1, 1, 0]
    assert ("tolist", (F,), F) in SC.current_store()


# --- P05-03: shared route pairs --------------------------------------------------------------------------------------

def _reference_pairs(snap):
    pairs = set()
    act, em, im, gid = (getattr(snap, n).tolist() for n in _ROUTE_PAIR_INPUTS)
    for tr, a in enumerate(act):
        if a == 1:
            pairs.add((int(em[tr]), int(im[tr]), int(gid[tr])))
            pairs.add((int(im[tr]), int(em[tr]), int(gid[tr])))
    return pairs


def _week_snapshots(weeks=12):
    core = _core()
    out = []
    for _ in range(weeks):
        s = core.create_snapshot()
        out.append(s)
        core.enqueue_commands(evaluate_all_ai_countries(s, list(range(len(s.country_codes)))))
        core.step_week()
    return out


def test_route_pairs_equal_reference_and_fresh_per_caller():
    snaps = _week_snapshots()
    assert any(_reference_pairs(s) for s in snaps)  # some active routes appear in these weeks
    for s in snaps:
        SC.reset_stats()
        a = _active_route_pairs(s)
        b = _active_route_pairs(s)
        assert a == b == _reference_pairs(s)
        assert type(a) is set and a is not b
        a.add((-1, -1, -1))
        assert (-1, -1, -1) not in _active_route_pairs(s)
        assert SC.STATS["route_pairs"] == [2, 1, 0]


def test_route_pairs_bypass_uses_current_arrays():
    s = [x for x in _week_snapshots() if _reference_pairs(x)][-1]
    cached = _active_route_pairs(s)
    act = np.zeros_like(s.route_active)  # foreign array: all routes inactive
    object.__setattr__(s, "route_active", act)
    assert _active_route_pairs(s) == set() != cached
    assert SC.BYPASS_REASONS.get("foreign_array", 0) >= 1
    SC.set_enabled(False)
    assert _active_route_pairs(s) == set()


def test_route_pairs_untrusted_snapshot():
    s = [x for x in _week_snapshots() if _reference_pairs(x)][-1]
    r = dataclasses.replace(s)
    assert _active_route_pairs(r) == _reference_pairs(s)
    assert SC.BYPASS_REASONS.get("untrusted_snapshot", 0) == 1
