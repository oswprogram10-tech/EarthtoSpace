"""Per-snapshot derived-value cache for the AI (B2-PERF-02 / B2-PERF-03, design 11.8.7 B2-U06, B2-U09).

Contract (B2-PERF-03: owned snapshots only)
- Scope: ONE StateSnapshot object. The cache holds a strong reference to the snapshot it belongs to and is replaced
  as soon as the AI is called with any other snapshot object (identity, never equality or id() alone), so a value
  computed from week N's snapshot can never be returned for week N+1, after a load, or in a new game: each of those
  creates a new snapshot (SimulationCore.create_snapshot -> StateSnapshot.from_state).
- Eligibility (B2-U09). A value is cached only when ALL of these hold; otherwise it is computed fresh (the original
  uncached code path) and counted as a bypass with its reason:
  1. the snapshot was issued by StateSnapshot.from_state in this process (game.core.snapshot.issued_arrays: a
     registry keyed by the snapshot object itself, so a hand-built, dataclasses.replace()d, unpickled or
     other-process snapshot is never eligible, whatever its flags say);
  2. every input array is one of the arrays that snapshot was issued with (identity; an array swapped in later,
     e.g. through object.__setattr__, is not);
  3. every input array's memory is an immutable bytes object (game.core.snapshot.has_immutable_memory). Its
     WRITEABLE flag cannot be switched back on and it shares no memory with the live SimState, so the values a
     cached result was computed from cannot change while the snapshot exists. writeable=False or OWNDATA alone is
     not taken as proof (B2-AUDIT-06 B2-A06-P01: a read-only view of a writable base gave a stale value).
  The check runs once per (snapshot, array) and is remembered in the slot, so its cost does not grow with calls.
- Values: immutable (tuples, ints, floats, frozensets) or returned as fresh copies, so no caller can change what
  another country sees.
- Country: a key that depends on the country must contain it; the cached values here do not depend on the country.
- One slot per thread (threading.local): the GUI worker thread and test threads do not share entries.
- Off switch: set_enabled(False) bypasses every cache (used by the equivalence tests and paired benchmarks).

Nothing here changes the simulation state or the order of AI decisions.
"""

from __future__ import annotations

import threading
from typing import Any, Callable

from game.core.snapshot import has_immutable_memory, issued_arrays

_local = threading.local()
_enabled = True
STATS: dict[str, list[int]] = {}  # key family -> [hits, misses, bypasses]
BYPASS_REASONS: dict[str, int] = {}  # "disabled" / "untrusted_snapshot" / "foreign_array" / "mutable_memory"


def set_enabled(on: bool) -> None:
    global _enabled
    _enabled = bool(on)
    _local.__dict__.pop("slot", None)


def is_enabled() -> bool:
    return _enabled


def reset_stats() -> None:
    STATS.clear()
    BYPASS_REASONS.clear()


class _Slot:
    __slots__ = ("snapshot", "issued", "verified", "store")

    def __init__(self, snapshot: Any, issued: dict):
        self.snapshot = snapshot  # strong reference: the snapshot (and its id) stays alive while the slot exists
        self.issued = issued  # {id(array): array} the snapshot was issued with (pins those arrays and their ids)
        self.verified: set[int] = set()  # id() of input arrays already checked
        self.store: dict = {}


def _slot_for(snapshot: Any) -> _Slot | None:
    """The thread's slot for this snapshot; None (and the current slot kept) if the snapshot is not an issued one."""
    slot = getattr(_local, "slot", None)
    if slot is not None and slot.snapshot is snapshot:
        return slot
    issued = issued_arrays(snapshot)
    if issued is None:
        return None
    slot = _Slot(snapshot, issued)
    _local.slot = slot
    return slot


def _ineligible(slot: _Slot, arrays: tuple) -> str | None:
    """None if every input may be cached for this snapshot, else the reason."""
    for a in arrays:
        k = id(a)
        if k in slot.verified:
            continue
        if slot.issued.get(k) is not a:
            return "foreign_array"
        if not has_immutable_memory(a):
            return "mutable_memory"
        slot.verified.add(k)
    return None


def _bypass(st: list[int], reason: str) -> None:
    st[2] += 1
    BYPASS_REASONS[reason] = BYPASS_REASONS.get(reason, 0) + 1


def cached(snapshot: Any, family: str, key: Any, arrays: tuple, build: Callable[[], Any]) -> Any:
    """Value of build() for (snapshot, family, key); cached only for an eligible owned snapshot (see the contract)."""
    st = STATS.setdefault(family, [0, 0, 0])
    if not _enabled:
        _bypass(st, "disabled")
        return build()
    slot = _slot_for(snapshot)
    why = "untrusted_snapshot" if slot is None else _ineligible(slot, arrays)
    if why is not None:
        _bypass(st, why)
        return build()
    k = (family, key)
    store = slot.store
    if k in store:
        st[0] += 1
        return store[k]
    st[1] += 1
    v = build()
    store[k] = v
    return v


def current_entries() -> int:
    slot = getattr(_local, "slot", None)
    return 0 if slot is None else len(slot.store)


def current_store() -> dict:
    """The current thread's entries (diagnostics: memory estimate in the benchmark)."""
    slot = getattr(_local, "slot", None)
    return {} if slot is None else slot.store
