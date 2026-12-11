"""Per-snapshot derived-value cache for the AI (B2-PERF-02, design 11.8.7 B2-U06).

Contract
- Scope: ONE StateSnapshot object. The cache holds a strong reference to the snapshot it belongs to and is replaced
  as soon as the AI is called with any other snapshot object (identity, never equality or id() alone), so a value
  computed from week N's snapshot can never be returned for week N+1, after a load, or in a new game: each of those
  creates a new snapshot (SimulationCore.create_snapshot -> StateSnapshot.from_state).
- Inputs: only arrays of that snapshot. A value is cached only when every array it is computed from is read-only
  (StateSnapshot.from_state makes read-only copies); a snapshot built by hand with writable arrays is never cached,
  so in-place edits between two calls cannot be hidden.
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

import numpy as np

_local = threading.local()
_enabled = True
STATS: dict[str, list[int]] = {}  # key family -> [hits, misses, bypasses]


def set_enabled(on: bool) -> None:
    global _enabled
    _enabled = bool(on)
    _local.__dict__.pop("slot", None)


def is_enabled() -> bool:
    return _enabled


def reset_stats() -> None:
    STATS.clear()


def _slot_for(snapshot: Any) -> dict:
    slot = getattr(_local, "slot", None)
    if slot is None or slot[0] is not snapshot:
        slot = (snapshot, {})
        _local.slot = slot
    return slot[1]


def _read_only(arrays: tuple) -> bool:
    return all(isinstance(a, np.ndarray) and not a.flags.writeable for a in arrays)


def cached(snapshot: Any, family: str, key: Any, arrays: tuple, build: Callable[[], Any]) -> Any:
    """Value of build() for (snapshot, family, key); cached only when caching is on and arrays are read-only."""
    st = STATS.setdefault(family, [0, 0, 0])
    if not _enabled or not _read_only(arrays):
        st[2] += 1
        return build()
    store = _slot_for(snapshot)
    k = (family, key)
    if k in store:
        st[0] += 1
        return store[k]
    st[1] += 1
    v = build()
    store[k] = v
    return v


def current_entries() -> int:
    slot = getattr(_local, "slot", None)
    return 0 if slot is None else len(slot[1])


def current_store() -> dict:
    """The current thread's entries (diagnostics: memory estimate in the benchmark)."""
    slot = getattr(_local, "slot", None)
    return {} if slot is None else slot[1]
