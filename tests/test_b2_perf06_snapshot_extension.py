"""B2-PERF-06 FIX06-01: StateSnapshot subtypes that add array fields are issued with every field recorded, as in
B2-PERF-04 (B2-AUDIT-09: PERF-05's fixed name list left the added field out of the issue record).

For the standard type and for extended types (one and two levels, writable and immutable added fields, a
non-dataclass subclass) the issue record equals the B2-PERF-04 construction field by field; the cache treats an
added field exactly like a standard one (hit, miss, metadata change, foreign array, writable memory, other pid,
untrusted copy); AI commands and cached values equal the cache-OFF result.
"""

from __future__ import annotations

import dataclasses
import os
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import pytest

import game.core
from game.ai import evaluate_all_ai_countries, snapshot_cache as SC
from game.ai.layers import _frozen_tolist, _snap_list
from game.core import snapshot as SNAP
from game.core.engine import SimulationCore
from game.core.snapshot import IssuedField, StateSnapshot, _ro_copy, has_immutable_memory, issued_fields

ROOT = Path(__file__).resolve().parents[1]
S2035 = str(ROOT / "data" / "scenario_2035.json")
EXTRA = "extra_region_score"


def test_imports_this_tree():
    assert Path(game.core.__file__).resolve().parents[2] == ROOT


@dataclass(frozen=True, slots=True)
class ExtSnapshot(StateSnapshot):
    """Adds one read-only, bytes-backed array (the same kind of memory as every standard field)."""

    extra_region_score: np.ndarray = field(default_factory=lambda: _ro_copy(np.arange(16, dtype=np.int64)))
    extra_note: str = "ext"


@dataclass(frozen=True, slots=True)
class ExtExtSnapshot(ExtSnapshot):
    """Two levels: adds a 2-D read-only array and a writable array on top of ExtSnapshot."""

    extra_matrix: np.ndarray = field(default_factory=lambda: _ro_copy(np.arange(12.0).reshape(3, 4)))
    extra_writable: np.ndarray = field(default_factory=lambda: np.zeros(5, dtype=np.int32))


class PlainSubclass(StateSnapshot):
    """Not a dataclass: adds no field, so its fields are StateSnapshot's."""

    __slots__ = ()


@pytest.fixture(autouse=True)
def _cache_on():
    SC.set_enabled(True)
    SC.reset_stats()
    yield
    SC.set_enabled(True)


@pytest.fixture(scope="module")
def core():
    return SimulationCore.load_scenario(S2035, seed=42)


def _reference_records(snap):
    """The B2-PERF-04 _register_issued construction, verbatim."""
    recs = {}
    for f in dataclasses.fields(snap):
        v = getattr(snap, f.name)
        if isinstance(v, np.ndarray):
            recs[f.name] = IssuedField(f.name, v, v.dtype, v.shape, v.strides, v.base, has_immutable_memory(v))
    return recs


def _same_records(got, ref):
    assert list(got) == list(ref)
    for n, r in ref.items():
        g = got[n]
        assert type(g) is IssuedField and g.name == r.name and g.array is r.array and g.base is r.base, n
        assert (g.dtype, g.shape, g.strides, g.immutable) == (r.dtype, r.shape, r.strides, r.immutable), n


@pytest.mark.parametrize("cls", [StateSnapshot, ExtSnapshot, ExtExtSnapshot, PlainSubclass])
def test_issue_record_equals_perf04_construction(core, cls):
    snap = cls.from_state(core.state)
    assert type(snap) is cls
    recs = issued_fields(snap)
    assert recs is not None
    _same_records(recs, _reference_records(snap))
    std = [f.name for f in dataclasses.fields(StateSnapshot) if isinstance(getattr(snap, f.name), np.ndarray)]
    assert list(recs)[: len(std)] == std  # standard fields first, in the same order


def test_added_fields_recorded_with_their_memory_kind(core):
    snap = ExtExtSnapshot.from_state(core.state)
    recs = issued_fields(snap)
    assert recs[EXTRA].immutable and recs["extra_matrix"].immutable
    assert recs["extra_writable"].immutable is False
    assert "extra_note" not in recs
    assert len(recs) == len(issued_fields(StateSnapshot.from_state(core.state))) + 3


def test_standard_type_still_uses_the_prebuilt_name_tuple(core, monkeypatch):
    calls = []
    real = SNAP.fields

    def spy(x):
        calls.append(type(x))
        return real(x)

    monkeypatch.setattr(SNAP, "fields", spy)
    StateSnapshot.from_state(core.state)
    assert calls == []
    ExtSnapshot.from_state(core.state)
    assert calls == [ExtSnapshot]


# --- the cache on an added field behaves as on a standard field ------------------------------------------------

def test_added_field_hit_miss_and_values(core):
    snap = ExtSnapshot.from_state(core.state)
    a = _snap_list(snap, EXTRA)
    b = _snap_list(snap, EXTRA)
    assert a is b and list(a) == list(range(16))
    assert SC.STATS["tolist"] == [1, 1, 0] and SC.BYPASS_REASONS == {}
    SC.set_enabled(False)
    assert list(_snap_list(snap, EXTRA)) == list(a)


def test_added_field_metadata_change_and_revert(core):
    snap = ExtSnapshot.from_state(core.state)
    v = _snap_list(snap, EXTRA)
    arr = getattr(snap, EXTRA)
    arr.shape = (4, 4)
    assert _snap_list(snap, EXTRA) == tuple(tuple(r) for r in arr.tolist())
    assert SC.BYPASS_REASONS == {"metadata_changed": 1}
    arr.shape = (16,)
    assert _snap_list(snap, EXTRA) is v
    assert SC.STATS["tolist"] == [1, 1, 1]


def test_added_field_foreign_array(core):
    s1, s2 = ExtSnapshot.from_state(core.state), ExtSnapshot.from_state(core.state)
    _snap_list(s1, EXTRA)
    object.__setattr__(s1, EXTRA, getattr(s2, EXTRA))
    _snap_list(s1, EXTRA)
    assert SC.BYPASS_REASONS == {"foreign_array": 1}


def test_added_writable_field_is_never_cached(core):
    snap = ExtExtSnapshot.from_state(core.state)
    w = getattr(snap, "extra_writable")
    assert list(_snap_list(snap, "extra_writable")) == [0] * 5
    w[0] = 7  # the default array is writable: the next call must see the change
    assert list(_snap_list(snap, "extra_writable")) == [7, 0, 0, 0, 0]
    assert SC.BYPASS_REASONS == {"mutable_memory": 2} and SC.STATS["tolist"] == [0, 0, 2]


def test_added_field_other_pid_and_untrusted_copy(core, monkeypatch):
    snap = ExtSnapshot.from_state(core.state)
    _snap_list(snap, EXTRA)
    real = os.getpid
    monkeypatch.setattr(os, "getpid", lambda: real() + 1_000_000)
    assert issued_fields(snap) is None
    _snap_list(snap, EXTRA)
    monkeypatch.setattr(os, "getpid", real)
    rep = dataclasses.replace(snap)
    assert type(rep) is ExtSnapshot and issued_fields(rep) is None
    assert list(_snap_list(rep, EXTRA)) == list(range(16))
    assert SC.BYPASS_REASONS == {"untrusted_snapshot": 2}


def test_cached_field_equals_cached_on_added_field(core):
    def run(call):
        SC.reset_stats()
        s = ExtExtSnapshot.from_state(core.state)
        vals = [call(s, EXTRA), call(s, EXTRA), call(s, "extra_matrix"), call(s, "extra_writable"), call(s, EXTRA)]
        return vals, {k: list(v) for k, v in SC.STATS.items()}, dict(SC.BYPASS_REASONS)

    ref = run(lambda s, n: SC.cached(s, "tolist", n, (n,), _frozen_tolist))
    got = run(lambda s, n: SC.cached_field(s, "tolist", n, _frozen_tolist))
    assert got == ref


@pytest.mark.parametrize("cls", [ExtSnapshot, ExtExtSnapshot])
def test_ai_commands_on_extended_snapshot_equal_standard_and_cache_off(cls):
    def run(make, enabled, weeks=6):
        SC.set_enabled(enabled)
        c = SimulationCore.load_scenario(S2035, seed=42)
        out = []
        for _ in range(weeks):
            s = make(c.state)
            cmds = evaluate_all_ai_countries(s, list(range(len(s.country_codes))))
            out.append(repr(cmds))
            c.enqueue_commands(cmds)
            c.step_week()
        return out, c.state.compute_state_hash()

    std = run(StateSnapshot.from_state, True)
    assert run(cls.from_state, True) == std
    assert run(cls.from_state, False) == std
