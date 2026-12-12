"""B2-PERF-07 P07-01: the tolist cache threshold (CONTRACT_ADJUSTED counterparts of the B2-PERF-02..06 contract tests).

The product converts an array with fewer than SNAP_LIST_CACHE_MIN_SIZE elements with a fresh ``tolist()`` (the
original pre-cache path) and uses the per-snapshot cache, unchanged, for larger ones. These tests run at the product
threshold and check:
- small arrays: the value equals ``tolist()`` of what the caller sees now, every call returns a new list that
  nobody else holds, and the cache is not touched (no entry, no counter);
- large arrays: every eligibility check of the B2-PERF-04 contract still applies (hit/miss, metadata change and put
  back, foreign array, another field's array, an older snapshot's array, writable memory, untrusted snapshots,
  another pid, another process), counted with the same reasons;
- crossing the threshold through a metadata change never returns a stale value;
- AI commands and state hashes equal those of the PERF-06 path (threshold 0) and of cache OFF.
The B2-PERF-02..06 modules themselves run unchanged with threshold 0 (tests/conftest.py, ORIGINAL run).
"""

from __future__ import annotations

import dataclasses
import os
import pickle
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import pytest

import game.core
import game.ai.layers as L
from game.ai import evaluate_all_ai_countries, snapshot_cache as SC
from game.ai.layers import _snap_list, _snap_list_prefix
from game.core.engine import SimulationCore
from game.core.snapshot import StateSnapshot, _ro_copy, issued_fields

ROOT = Path(__file__).resolve().parents[1]
S1836 = str(ROOT / "data" / "scenario_1836.json")
S2035 = str(ROOT / "data" / "scenario_2035.json")
T = L.SNAP_LIST_CACHE_MIN_SIZE
BIG = "bldg_region_id"          # 1836: 853 elements
BIG2D = "region_stockpile"      # 1836: 178 x 12
SMALL = "region_owner_country_id"  # 1836: 178 elements


def test_imports_this_tree():
    assert Path(game.core.__file__).resolve().parents[2] == ROOT


def test_threshold_is_the_product_value():
    assert T == 256 and isinstance(T, int)


@pytest.fixture(autouse=True)
def _cache_on_product_threshold():
    assert L.SNAP_LIST_CACHE_MIN_SIZE == T  # this module never runs with the ORIGINAL pin
    SC.set_enabled(True)
    SC.reset_stats()
    yield
    SC.set_enabled(True)


@pytest.fixture(scope="module")
def core1836():
    return SimulationCore.load_scenario(S1836, seed=42)


@pytest.fixture(scope="module")
def core2035():
    return SimulationCore.load_scenario(S2035, seed=42)


def _off(fn):
    SC.set_enabled(False)
    try:
        return fn()
    finally:
        SC.set_enabled(True)


def test_scenario_sizes_cover_both_paths(core1836):
    s = core1836.create_snapshot()
    assert getattr(s, BIG).size >= T and getattr(s, BIG2D).size >= T and getattr(s, SMALL).size < T


# --- small arrays: the original uncached path -------------------------------------------------------------------

def test_small_arrays_are_fresh_lists_and_never_touch_the_cache(core2035):
    snap = core2035.create_snapshot()
    small = [n for n in ("region_owner_country_id", "region_has_atmosphere", "region_market_id", "region_pop",
                         "region_stockpile", "region_stockpile_max", "bldg_region_id", "bldg_level",
                         "bldg_in_good_ids", "bldg_out_good_ids", "route_active")
             if getattr(snap, n).size < T]
    assert len(small) >= 8
    for n in small:
        a = _snap_list(snap, n)
        b = _snap_list(snap, n)
        assert type(a) is list and a == getattr(snap, n).tolist() and a == b and a is not b
        if a:
            a[0] = "changed by a caller"
            assert _snap_list(snap, n) == getattr(snap, n).tolist()  # nobody else sees a caller's change
    assert SC.current_entries() == 0 and "tolist" not in SC.STATS and SC.BYPASS_REASONS == {}


def test_prefix_of_a_small_array_equals_the_original_slice(core2035):
    snap = core2035.create_snapshot()
    a = getattr(snap, "region_owner_country_id")
    for n in (0, 1, a.shape[0] - 1, a.shape[0]):
        assert _snap_list_prefix(snap, "region_owner_country_id", n) == a[:n].tolist()


# --- boundary --------------------------------------------------------------------------------------------------

@dataclass(frozen=True, slots=True)
class EdgeSnapshot(StateSnapshot):
    """Added fields exactly at the boundary, plus a writable large field."""

    below: np.ndarray = field(default_factory=lambda: _ro_copy(np.arange(T - 1, dtype=np.int64)))
    at: np.ndarray = field(default_factory=lambda: _ro_copy(np.arange(T, dtype=np.int64)))
    big_writable: np.ndarray = field(default_factory=lambda: np.arange(T + 44, dtype=np.int64))
    big_f8: np.ndarray = field(default_factory=lambda: _ro_copy(np.arange(T + 44, dtype=np.int64)))


@pytest.fixture()
def edge(core2035):
    return EdgeSnapshot.from_state(core2035.state)


def test_boundary_sizes(edge):
    assert issued_fields(edge) is not None
    _snap_list(edge, "below")
    _snap_list(edge, "below")
    assert "tolist" not in SC.STATS
    v1 = _snap_list(edge, "at")
    v2 = _snap_list(edge, "at")
    assert v1 is v2 and type(v1) is tuple and list(v1) == edge.at.tolist()
    assert SC.STATS["tolist"] == [1, 1, 0]


def test_large_writable_field_is_never_cached(edge):
    for _ in range(2):
        assert list(_snap_list(edge, "big_writable")) == edge.big_writable.tolist()
    assert SC.STATS["tolist"] == [0, 0, 2] and SC.BYPASS_REASONS == {"mutable_memory": 2}


def test_metadata_change_across_the_threshold_never_returns_a_stale_value(edge):
    a = edge.big_f8                       # 300 int64 elements: cached
    before = _snap_list(edge, "big_f8")
    assert SC.STATS["tolist"] == [0, 1, 0]
    a.dtype = np.complex128               # 150 elements now: below the threshold, fresh path on what is seen
    now = _snap_list(edge, "big_f8")
    assert type(now) is list and now == a.tolist() and now != list(before)
    a.dtype = np.int8                     # 2400 elements: cached path, refused as changed metadata
    now = _snap_list(edge, "big_f8")
    assert list(now) == a.tolist() and SC.BYPASS_REASONS == {"metadata_changed": 1}
    a.dtype = np.int64                    # put back: the stored value is valid again
    assert _snap_list(edge, "big_f8") is before


# --- large arrays: every B2-PERF-04 check still applies ---------------------------------------------------------

def test_large_field_hit_and_miss(core1836):
    snap = core1836.create_snapshot()
    got = {}
    for n in (BIG, BIG2D):
        v = _snap_list(snap, n)
        assert _snap_list(snap, n) is v
        got[n] = v
    assert SC.STATS["tolist"] == [2, 2, 0] and SC.BYPASS_REASONS == {}
    for n, v in got.items():
        assert v == _off(lambda: _snap_list(snap, n))


def test_large_field_cached_values_are_immutable(core1836):
    """The B2-PERF-02/03 immutability checks (test_cached_values_are_immutable_and_copies,
    test_cached_results_cannot_be_changed) on fields above the threshold: the shared value cannot be changed."""
    snap = core1836.create_snapshot()
    t = _snap_list(snap, BIG2D)
    with pytest.raises(TypeError):
        t[0] = 0  # type: ignore[index]
    with pytest.raises(TypeError):
        t[0][0] = 0.0  # type: ignore[index]
    u = _snap_list(snap, BIG)
    with pytest.raises(TypeError):
        u[0] = -1  # type: ignore[index]
    assert _snap_list(snap, BIG2D) is t and t[0] == tuple(snap.region_stockpile[0].tolist())
    assert u == tuple(snap.bldg_region_id.tolist())


@pytest.mark.parametrize("field,change", [
    (BIG, lambda a: setattr(a, "dtype", np.uint8)),
    (BIG, lambda a: setattr(a, "dtype", np.float32)),
    (BIG, lambda a: setattr(a, "shape", (1, a.size))),
    (BIG2D, lambda a: setattr(a, "strides", (0, a.strides[1]))),
    (BIG2D, lambda a: setattr(a, "shape", (a.shape[0] * a.shape[1],))),
    (BIG2D, lambda a: setattr(a, "dtype", np.int64)),
])
def test_large_field_metadata_change_after_caching_bypasses(core1836, field, change):
    snap = core1836.create_snapshot()
    before = _snap_list(snap, field)
    change(getattr(snap, field))
    after = _snap_list(snap, field)
    assert after == _off(lambda: _snap_list(snap, field)) and after != before
    assert SC.BYPASS_REASONS.get("metadata_changed", 0) == 1


def test_large_field_metadata_change_before_the_first_call_is_never_cached(core1836):
    snap = core1836.create_snapshot()
    getattr(snap, BIG).dtype = np.uint8
    for _ in range(2):
        assert list(_snap_list(snap, BIG)) == getattr(snap, BIG).tolist()
    assert SC.STATS["tolist"] == [0, 0, 2] and SC.BYPASS_REASONS == {"metadata_changed": 2}


@pytest.mark.parametrize("make", [
    lambda s: _ro_copy(getattr(s, BIG)),                                     # same values, not the issued array
    lambda s: getattr(s, BIG)[:],                                            # read-only view of the issued array
    lambda s: np.frombuffer(bytearray(getattr(s, BIG).tobytes()), dtype=getattr(s, BIG).dtype),  # mutable memory
    lambda s: getattr(s, "bldg_level"),                                     # another field's issued array
])
def test_large_field_foreign_arrays_bypass(core1836, make):
    snap = core1836.create_snapshot()
    _snap_list(snap, BIG)
    swapped = make(snap)
    object.__setattr__(snap, BIG, swapped)
    got = _snap_list(snap, BIG)
    assert list(got) == swapped.tolist()
    assert SC.BYPASS_REASONS == {"foreign_array": 1}


def test_large_field_of_an_older_snapshot_bypasses(core1836):
    old = core1836.create_snapshot()
    new = core1836.create_snapshot()
    _snap_list(new, BIG)
    object.__setattr__(new, BIG, getattr(old, BIG))
    assert list(_snap_list(new, BIG)) == getattr(old, BIG).tolist()
    assert SC.BYPASS_REASONS == {"foreign_array": 1}


def test_small_field_swapped_returns_what_is_seen(core1836):
    snap = core1836.create_snapshot()
    _snap_list(snap, SMALL)
    swapped = np.arange(getattr(snap, SMALL).size, dtype=np.int32)
    object.__setattr__(snap, SMALL, swapped)
    assert _snap_list(snap, SMALL) == swapped.tolist()
    assert "tolist" not in SC.STATS


@pytest.mark.parametrize("make", [
    lambda s: dataclasses.replace(s),
    lambda s: pickle.loads(pickle.dumps(s)),
])
def test_large_field_untrusted_snapshots(core1836, make):
    other = make(core1836.create_snapshot())
    assert issued_fields(other) is None
    for _ in range(2):
        assert list(_snap_list(other, BIG)) == getattr(other, BIG).tolist()
    assert SC.STATS["tolist"] == [0, 0, 2] and SC.BYPASS_REASONS == {"untrusted_snapshot": 2}
    assert SC.current_entries() == 0


def test_large_field_other_pid(core1836, monkeypatch):
    snap = core1836.create_snapshot()
    v = _snap_list(snap, BIG)
    real = os.getpid()
    monkeypatch.setattr(os, "getpid", lambda: real + 1)
    got = _snap_list(snap, BIG)
    assert got == v and got is not v
    assert SC.BYPASS_REASONS == {"untrusted_snapshot": 1}


def test_large_field_separate_process_does_not_share_the_cache(core1836, tmp_path):
    snap = core1836.create_snapshot()
    _snap_list(snap, BIG)
    p = tmp_path / "snap.pkl"
    p.write_bytes(pickle.dumps(snap))
    code = (
        "import pickle,sys; sys.path.insert(0, sys.argv[2]); import game.core;"
        "from game.ai import snapshot_cache as SC; from game.ai.layers import _snap_list, SNAP_LIST_CACHE_MIN_SIZE;"
        "from game.core.snapshot import issued_arrays;"
        "s=pickle.loads(open(sys.argv[1],'rb').read());"
        f"v=_snap_list(s,{BIG!r});"
        "print(SNAP_LIST_CACHE_MIN_SIZE, issued_arrays(s) is None, SC.current_entries(),"
        " SC.BYPASS_REASONS.get('untrusted_snapshot',0), v[0])"
    )
    out = subprocess.run([sys.executable, "-c", code, str(p), str(ROOT)], capture_output=True, text=True, timeout=300)
    assert out.returncode == 0, out.stderr
    assert out.stdout.split() == [str(T), "True", "0", "1", str(int(getattr(snap, BIG)[0]))]


# --- AI capability: same commands and states at the product threshold, threshold 0 and cache OFF ------------------

def _run(path, weeks, mode, five=False):
    saved = L.SNAP_LIST_CACHE_MIN_SIZE
    if mode == "threshold0":
        L.SNAP_LIST_CACHE_MIN_SIZE = 0
    SC.set_enabled(mode != "off")
    try:
        if five:
            sys.path.insert(0, str(ROOT / "tests"))
            from test_ai_m2 import _build_m2_five_power_core
            core = _build_m2_five_power_core(seed=0x5EED_2035)
        else:
            core = SimulationCore.load_scenario(path, seed=7)
        cids = list(range(int(core.create_snapshot().country_ids.shape[0])))
        trace = []
        for _ in range(weeks):
            cmds = evaluate_all_ai_countries(core.create_snapshot(), cids)
            trace.append((repr(cmds), core.state.compute_state_hash()))
            core.enqueue_commands(cmds)
            core.step_week()
        trace.append(("final", core.state.compute_state_hash()))
        return trace
    finally:
        L.SNAP_LIST_CACHE_MIN_SIZE = saved
        SC.set_enabled(True)


@pytest.mark.parametrize("scenario,weeks,five", [
    ("five_country", 12, True),
    (S2035, 8, False),
    (S1836, 3, False),
])
def test_ai_commands_and_states_equal_across_paths(scenario, weeks, five):
    product = _run(scenario, weeks, "product", five)
    assert product == _run(scenario, weeks, "threshold0", five)
    assert product == _run(scenario, weeks, "off", five)


def test_five_country_counters_only_large_arrays():
    sys.path.insert(0, str(ROOT / "tests"))
    from test_ai_m2 import _build_m2_five_power_core
    core = _build_m2_five_power_core(seed=0x5EED_2035)
    for _ in range(6):
        snap = core.create_snapshot()
        SC.reset_stats()
        cmds = evaluate_all_ai_countries(snap, list(range(5)))
        names = {k[1][0] for k in SC.current_store() if k[0] == "tolist"}
        assert all(getattr(snap, n).size >= T for n in names)
        assert SC.BYPASS_REASONS == {}
        core.enqueue_commands(cmds)
        core.step_week()
