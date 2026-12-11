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

Input contract (B2-VALIDATION-01, Codex B2-AUDIT-04 B204-01). The drift is only defined for a positive, finite
SoL on both sides, one SoL per UID. Anything else raises ``SolInputError`` (a ``ValueError``) instead of giving
a number, so a bad input can never come out as a passing drift:
- ``pop_uid`` and ``pop_sol`` of different lengths (``zip`` would silently drop the tail);
- a ``pop_uid`` given twice;
- an SoL that is NaN, +-Inf, zero or negative, at the start (a zero denominator) or at the end (NaN compares
  false with everything, so ``max`` would skip it);
- an ``initial`` mapping (also when built by hand) whose values break the same rule.
The game itself keeps SoL in [1, 99] (lifecycle clamp since the first commit); this module checks only what the
formula needs (finite and > 0) and does not correct any value.
"""

from __future__ import annotations

import math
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


class SolInputError(ValueError):
    """The SoL / UID input breaks the drift's input contract (see the module description)."""


def _bad_sol(sol: dict[int, float]) -> list[int]:
    return [u for u, v in sol.items() if not (math.isfinite(v) and v > 0.0)]


def _check_sol(sol: dict[int, float], what: str) -> None:
    bad = _bad_sol(sol)
    if bad:
        shown = ", ".join(f"UID {u}: {sol[u]!r}" for u in bad[:5])
        more = f" and {len(bad) - 5} more" if len(bad) > 5 else ""
        raise SolInputError(f"{what} SoL must be finite and > 0 ({len(bad)} pops: {shown}{more})")


def capture_sol(state) -> dict[int, float]:
    """SoL per permanent pop UID. UIDs must be unique (they are the identity), one SoL per UID, every SoL finite
    and > 0; otherwise ``SolInputError``."""
    uids = [int(u) for u in state.pop_uid]
    sols = [float(s) for s in state.pop_sol]
    if len(uids) != len(sols):
        raise SolInputError(f"pop_uid has {len(uids)} entries but pop_sol has {len(sols)}; SoL cannot be matched per pop")
    if len(set(uids)) != len(uids):
        raise SolInputError("pop_uid is not unique; SoL cannot be matched per pop")
    out = dict(zip(uids, sols))
    _check_sol(out, "pop")
    return out


def sol_drift(initial: dict[int, float], state) -> SolDrift:
    init = {int(u): float(v) for u, v in initial.items()}
    _check_sol(init, "initial")
    now = capture_sol(state)
    by_uid = {u: abs(now[u] - init[u]) / init[u] for u in sorted(init) if u in now}
    worst = max(by_uid, key=lambda u: (by_uid[u], -u)) if by_uid else -1
    return SolDrift(
        max_drift=by_uid[worst] if by_uid else 0.0,
        worst_uid=worst,
        compared=len(by_uid),
        new_uids=tuple(sorted(u for u in now if u not in init)),
        retired_uids=tuple(sorted(u for u in init if u not in now)),
        by_uid=by_uid,
    )

