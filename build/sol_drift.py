"""Standard-of-living drift between two moments, matched by permanent pop UID (B2-FIX-04 B203-ID02).

Used by the M1 verification tool (build/m1_app.py) and tests/test_m1_suite.py. Before B2-FIX-04 both keyed the
initial SoL by the external scenario id (``pop_id``), which is metadata, not an identity: two pops sharing an id
were compared with the same (wrong) initial value, a re-used row compared a new cohort with the old one, and a
permutation of rows made no difference only by luck.

Rules:
1. the initial SoL is recorded per permanent ``pop_uid``;
2. a pop's drift is |final - initial| / initial for the SAME UID (formula, denominator and the callers' 15 %
   limit unchanged);
3. a UID that did not exist at the start (a new cohort) is never compared with another pop's initial SoL;
4. a UID that existed at the start and has no row at the end (retired: its row re-used, or removed) is not
   skipped silently: it is listed, and ``complete`` is False;
5. new and retired UIDs are reported for the lifecycle / survival / population checks, which this module does
   not do.
"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class SolDrift:
    max_drift: float  # over UIDs present at both moments (0.0 when there is none)
    worst_uid: int  # UID of max_drift (-1 when there is none)
    compared: int  # UIDs present at both moments
    new_uids: tuple[int, ...] = field(default_factory=tuple)  # present only at the end
    retired_uids: tuple[int, ...] = field(default_factory=tuple)  # present only at the start
    by_uid: dict[int, float] = field(default_factory=dict)  # drift per compared UID

    @property
    def complete(self) -> bool:
        """Every pop of the start was compared (no retired UID)."""
        return not self.retired_uids


def capture_sol(state) -> dict[int, float]:
    """Initial SoL per permanent pop UID. UIDs must be unique (they are the identity)."""
    uids = [int(u) for u in state.pop_uid]
    if len(set(uids)) != len(uids):
        raise ValueError("pop_uid is not unique; SoL cannot be matched per pop")
    return {u: float(s) for u, s in zip(uids, state.pop_sol)}


def sol_drift(initial: dict[int, float], state) -> SolDrift:
    now = capture_sol(state)
    by_uid = {u: abs(now[u] - initial[u]) / initial[u] for u in sorted(initial) if u in now}
    worst = max(by_uid, key=lambda u: (by_uid[u], -u)) if by_uid else -1
    return SolDrift(
        max_drift=by_uid[worst] if by_uid else 0.0,
        worst_uid=worst,
        compared=len(by_uid),
        new_uids=tuple(sorted(u for u in now if u not in initial)),
        retired_uids=tuple(sorted(u for u in initial if u not in now)),
        by_uid=by_uid,
    )

