"""Per-snapshot derived-value cache for the AI (B2-PERF-02/03/04, design 11.8.7 B2-U06, B2-U09, B2-U14, B2-U15).

Contract (B2-PERF-04: owned snapshots, exact fields, issue-time metadata, this process)
- Scope: ONE StateSnapshot object. The cache holds a strong reference to the snapshot it belongs to and is replaced
  as soon as the AI is called with any other snapshot object (identity, never equality or id() alone), so a value
  computed from week N's snapshot can never be returned for week N+1, after a load, or in a new game: each of those
  creates a new snapshot (SimulationCore.create_snapshot -> StateSnapshot.from_state).
- Inputs are named, not passed: a caller gives the snapshot FIELD NAMES its value is computed from, in the order the
  computation uses them, and the computation receives exactly the arrays that were checked (build(arrays, sub)).
  The field names are part of the entry key.
- Eligibility. A value is cached only when ALL of these hold; otherwise it is computed fresh from the snapshot's
  current fields (the original uncached path, same validation and errors) and counted as a bypass with its reason:
  1. the snapshot was issued by StateSnapshot.from_state in this process: game.core.snapshot.issued_fields is not
     None. That registry is keyed by the snapshot object itself (weak reference compared by identity) and records
     the issuing pid, so a hand-built, dataclasses.replace()d, unpickled, other-process or pre-fork snapshot is
     never eligible, whatever its flags say ("untrusted_snapshot");
  2. for every named field, the snapshot's current value is the very array issued for THAT field: an issued array
     of another field, an array of another (older) snapshot, a view, or any foreign array is refused
     ("foreign_array"); a name with no issued array is refused ("unknown_field");
  3. that array's memory was an immutable bytes object at issue time (game.core.snapshot.has_immutable_memory;
     object arrays are never eligible: "mutable_memory");
  4. its dtype, shape, strides and base are still the ones recorded at issue time ("metadata_changed"). The
     memory cannot change (bytes), but NumPy lets anyone reinterpret it by setting dtype/shape/strides
     (B2-AUDIT-07 B2-A07-P01). These four comparisons run on EVERY call, hit or miss; they never copy or hash the
     data. If the metadata is put back, the stored value is valid again (same memory, same interpretation).
  Nothing is coerced back to the issued dtype or shape: a bypass computes from what the caller actually sees.
- Processes (B2-U15, B2-A07-P03): the slot records the pid it was made in and is dropped on any other pid; an
  os.register_at_fork hook also clears the forking thread's slot in the child. A child that issues its own
  snapshot caches normally. Snapshots sent through pickle (spawn, ProcessPoolExecutor) are never eligible.
- Values: immutable (tuples, ints, floats, frozensets) or returned as fresh copies, so no caller can change what
  another country sees.
- Country: a key that depends on the country must contain it; the cached values here do not depend on the country.
- One slot per thread (threading.local): the GUI worker thread and test threads do not share entries.
- Diagnostics never hand out internal containers (B2-A07-P02): current_store() is a read-only copy.
- Off switch: set_enabled(False) bypasses every cache (used by the equivalence tests and paired benchmarks).

Nothing here changes the simulation state, which candidates the AI evaluates, or the order of AI decisions.
"""

from __future__ import annotations

import os
import threading
from types import MappingProxyType
from typing import Any, Callable

from game.core.snapshot import issued_fields

_local = threading.local()
_enabled = True
# Counters only (benchmarks and tests read them). Changing them cannot change any cached value.
STATS: dict[str, list[int]] = {}  # key family -> [hits, misses, bypasses]
BYPASS_REASONS: dict[str, int] = {}  # disabled / untrusted_snapshot / unknown_field / foreign_array / mutable_memory / metadata_changed


def set_enabled(on: bool) -> None:
    global _enabled
    _enabled = bool(on)
    _local.__dict__.pop("slot", None)


def is_enabled() -> bool:
    return _enabled


def reset_stats() -> None:
    STATS.clear()
    BYPASS_REASONS.clear()


_MISSING = object()  # "no entry" marker for store lookups


def _drop_slot_after_fork() -> None:
    _local.__dict__.pop("slot", None)


if hasattr(os, "register_at_fork"):  # POSIX only
    os.register_at_fork(after_in_child=_drop_slot_after_fork)


class _Slot:
    __slots__ = ("snapshot", "fields", "pid", "store")

    def __init__(self, snapshot: Any, fields: MappingProxyType, pid: int):
        self.snapshot = snapshot  # strong reference: the snapshot (and its id) stays alive while the slot exists
        self.fields = fields  # read-only {name: IssuedField} recorded at issue time
        self.pid = pid
        self.store: dict = {}


def _slot_for(snapshot: Any) -> _Slot | None:
    """The thread's slot for this snapshot in this process; None (current slot kept) if the snapshot is untrusted."""
    pid = os.getpid()
    slot = getattr(_local, "slot", None)
    if slot is not None and slot.snapshot is snapshot and slot.pid == pid:
        return slot
    recs = issued_fields(snapshot)
    if recs is None:
        return None
    slot = _Slot(snapshot, recs, pid)
    _local.slot = slot
    return slot


def _checked_inputs(slot: _Slot, snapshot: Any, names: tuple) -> tuple[tuple | None, str | None]:
    """(arrays, None) if every named field still holds its issued array with its issued metadata, else (None, why)."""
    recs = slot.fields
    out = []
    for n in names:
        rec = recs.get(n)
        if rec is None:
            return None, "unknown_field"
        a = getattr(snapshot, n, None)
        if a is not rec.array:
            return None, "foreign_array"
        if not rec.immutable:
            return None, "mutable_memory"
        if a.dtype != rec.dtype or a.shape != rec.shape or a.strides != rec.strides or a.base is not rec.base:
            return None, "metadata_changed"
        out.append(a)
    return tuple(out), None


def _bypass(st: list[int], reason: str) -> None:
    st[2] += 1
    BYPASS_REASONS[reason] = BYPASS_REASONS.get(reason, 0) + 1


def _no_memo(_name: str, fn: Callable[[], Any]) -> Any:
    return fn()


def _stats(family: str) -> list[int]:
    """STATS[family], created on first use (B2-PERF-07 FIX01: no new [0, 0, 0] list per call as setdefault made)."""
    st = STATS.get(family)
    if st is None:
        st = STATS.setdefault(family, [0, 0, 0])
    return st


def _miss(slot: _Slot, st: list[int], k: tuple, names: tuple, arrays: tuple, build: Callable) -> Any:
    """A miss after every check passed: count it, build from the checked arrays, store under k (one place for
    cached() and the one-field paths, so all three count and store a miss identically)."""
    store = slot.store
    st[1] += 1

    def sub(name: str, fn: Callable[[], Any]) -> Any:
        sk = ("<sub>", name, names)  # never equal to a (family, names, key) entry key
        sst = _stats(name)
        if sk in store:
            sst[0] += 1
            return store[sk]
        sst[1] += 1
        v = fn()
        store[sk] = v
        return v

    v = build(arrays, sub)
    store[k] = v
    return v


def cached(snapshot: Any, family: str, key: Any, names: tuple, build: Callable[[tuple, Callable], Any]) -> Any:
    """Value of build(arrays, sub) for (snapshot, family, names, key); cached only when eligible (see the contract).

    ``arrays`` are the snapshot's fields ``names`` in that order (the checked ones when eligible, the current ones
    when bypassing). ``sub(name, fn)`` memoises an intermediate value derived from the same checked arrays in the
    same slot (it just calls fn() on a bypass), so a value and its intermediates always come from one check."""
    st = _stats(family)
    if not _enabled:
        _bypass(st, "disabled")
        return build(tuple(getattr(snapshot, n) for n in names), _no_memo)
    slot = _slot_for(snapshot)
    if slot is None:
        _bypass(st, "untrusted_snapshot")
        return build(tuple(getattr(snapshot, n) for n in names), _no_memo)
    arrays, why = _checked_inputs(slot, snapshot, names)
    if why is not None:
        _bypass(st, why)
        return build(tuple(getattr(snapshot, n) for n in names), _no_memo)
    k = (family, names, key)
    v = slot.store.get(k, _MISSING)  # stored values are never _MISSING
    if v is not _MISSING:
        st[0] += 1
        return v
    return _miss(slot, st, k, names, arrays, build)


def cached_field(snapshot: Any, family: str, name: str, build: Callable[[tuple, Callable], Any]) -> Any:
    """``cached(snapshot, family, name, (name,), build)`` for a value computed from ONE field (B2-PERF-05 P05-02).

    A hit, and since B2-PERF-07 FIX01 also a miss, is answered here after exactly the eligibility checks of cached()
    for that field (same slot, same pid, issued array, immutable memory, issue-time dtype / shape / strides / base)
    with the same entry key (family, (name,), name) and the same counters; a miss is built and stored by the same
    _miss() as cached(). Everything else (disabled, untrusted snapshot, any failed check) is handed to cached()
    unchanged, which redoes the checks and records the bypass reason. So the returned value and the counters are
    those cached() would give. A dtype is compared by identity first, then by equality (same result: a dtype
    equals itself)."""
    if _enabled:
        slot = getattr(_local, "slot", None)
        if slot is not None and slot.snapshot is snapshot and slot.pid == os.getpid():
            rec = slot.fields.get(name)
            if rec is not None and rec.immutable:
                a = getattr(snapshot, name, None)
                if a is rec.array:
                    d = a.dtype
                    if ((d is rec.dtype or d == rec.dtype) and a.shape == rec.shape and a.strides == rec.strides
                            and a.base is rec.base):
                        k = (family, (name,), name)
                        v = slot.store.get(k, _MISSING)
                        st = STATS.get(family) or _stats(family)  # _stats(): first use after reset_stats()
                        if v is not _MISSING:
                            st[0] += 1
                            return v
                        return _miss(slot, st, k, (name,), (a,), build)
    return cached(snapshot, family, name, (name,), build)


def field_getter(family: str, build: Callable[[tuple, Callable], Any]) -> Callable[[Any, str], Any]:
    """B2-PERF-07 FIX01: ``get(snapshot, name)`` equal to ``cached_field(snapshot, family, name, build)`` in value,
    counters, bypass reasons and entry key, as ONE call (the AI's _snap_list ran two nested calls per lookup).
    The entry key of each name is made once and reused: it is a constant (family, (name,), name), never a value.
    Every check runs on every call, hit or miss, exactly as in cached_field."""
    keys: dict[str, tuple] = {}

    def get(snapshot: Any, name: str) -> Any:
        if _enabled:
            slot = getattr(_local, "slot", None)
            if slot is not None and slot.snapshot is snapshot and slot.pid == os.getpid():
                rec = slot.fields.get(name)
                if rec is not None and rec.immutable:
                    a = getattr(snapshot, name, None)
                    if a is rec.array:
                        d = a.dtype
                        if ((d is rec.dtype or d == rec.dtype) and a.shape == rec.shape and a.strides == rec.strides
                                and a.base is rec.base):
                            k = keys.get(name)
                            if k is None:
                                k = keys[name] = (family, (name,), name)
                            v = slot.store.get(k, _MISSING)
                            st = STATS.get(family) or _stats(family)  # _stats(): first use after reset_stats()
                            if v is not _MISSING:
                                st[0] += 1
                                return v
                            return _miss(slot, st, k, (name,), (a,), build)
        return cached(snapshot, family, name, (name,), build)

    return get


def current_entries() -> int:
    slot = getattr(_local, "slot", None)
    return 0 if slot is None or slot.pid != os.getpid() else len(slot.store)


def current_store() -> MappingProxyType:
    """Diagnostics (memory estimate in the benchmark): a read-only COPY of the current thread's entries. Changing
    it is refused, and it is not the cache's own dict, so nothing done to it can alter a cached value. The values
    themselves are immutable (tuples, frozensets, numbers)."""
    slot = getattr(_local, "slot", None)
    if slot is None or slot.pid != os.getpid():
        return MappingProxyType({})
    return MappingProxyType(dict(slot.store))
