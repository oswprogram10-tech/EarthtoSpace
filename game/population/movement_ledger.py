"""B2 population movement ledger (design 8.3.31, 8.3.38): every real change of a cohort's head count.

One ledger per week, rebuilt from scratch each tick (it is an audit/consumer record, not saved state: a
loaded game starts the next week with an empty one). It records the amounts that were actually applied,
never the planned ones, with the real source and destination rows:

    BIRTH       src -1     -> dst row   (newborns; space births go to the child-generation cohort)
    DEATH       src row    -> dst -1
    HIRE        src row    -> dst row   (an unemployed person taking a job: profession change)
    MIGRATION   src row    -> dst row   (another region; cash moves with the people)
    GEN_SPLIT   (not used: space births are BIRTH rows into the child cohort)
    REGION_SPLIT src row   -> dst row   (split_region's area-share fallback; anchored pops change region
                                          without changing rows and are recorded as REGION_MOVE)
    REGION_MOVE src row    -> src row   (the whole cohort changed region; head count unchanged, n = size)
    HOLD        src row    -> -1        (a movement that could not be placed safely and did not happen;
                                          n is what was asked, nothing moved. Pop model 2 only: births
                                          whose child cohort cannot be made stay in the parent, recorded
                                          as BIRTH into the parent plus this HOLD row)

``merged_incompatible`` marks a legacy 48-cap merge into a cohort of another profession / culture /
religion (pop model 1 only; pop model 2 never does it, design 8.3.38).

A change of building owner is not a movement and is never recorded here.

``check(prev_sizes, state)`` rebuilds every cohort's head count from last week's sizes and the ledger and
returns the rows that do not match: each person counted once, no double subtraction.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

BIRTH, DEATH, HIRE, MIGRATION, REGION_SPLIT, REGION_MOVE, HOLD = 1, 2, 3, 4, 5, 6, 7
KIND_NAMES = {BIRTH: "BIRTH", DEATH: "DEATH", HIRE: "HIRE", MIGRATION: "MIGRATION",
              REGION_SPLIT: "REGION_SPLIT", REGION_MOVE: "REGION_MOVE", HOLD: "HOLD"}
_CHANGES_SIZE = (BIRTH, DEATH, HIRE, MIGRATION, REGION_SPLIT)


@dataclass
class PopMovementLedger:
    week: int = 0
    start_size: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.int64))
    kind: list[int] = field(default_factory=list)
    src: list[int] = field(default_factory=list)
    dst: list[int] = field(default_factory=list)
    n: list[int] = field(default_factory=list)
    cash: list[float] = field(default_factory=list)
    merged_incompatible: list[bool] = field(default_factory=list)

    def add(self, kind: int, src: int, dst: int, n: int, cash: float = 0.0, incompatible: bool = False) -> None:
        if n <= 0 and kind != REGION_MOVE:
            return
        self.kind.append(int(kind))
        self.src.append(int(src))
        self.dst.append(int(dst))
        self.n.append(int(n))
        self.cash.append(float(cash))
        self.merged_incompatible.append(bool(incompatible))

    def add_many(self, kind: int, src: np.ndarray, dst: np.ndarray, n: np.ndarray) -> None:
        keep = np.asarray(n) > 0
        for s, d, k in zip(np.asarray(src)[keep].tolist(), np.asarray(dst)[keep].tolist(), np.asarray(n)[keep].tolist()):
            self.add(kind, s, d, k)

    def arrays(self) -> dict[str, np.ndarray]:
        return {"kind": np.asarray(self.kind, dtype=np.int8), "src": np.asarray(self.src, dtype=np.int64),
                "dst": np.asarray(self.dst, dtype=np.int64), "n": np.asarray(self.n, dtype=np.int64),
                "cash": np.asarray(self.cash, dtype=np.float64),
                "merged_incompatible": np.asarray(self.merged_incompatible, dtype=bool)}

    def totals(self) -> dict[str, int]:
        out: dict[str, int] = {}
        for k, v in zip(self.kind, self.n):
            out[KIND_NAMES[k]] = out.get(KIND_NAMES[k], 0) + v
        return out


def begin(state, week: int) -> PopMovementLedger:
    """Start this week's ledger on the state (a plain attribute, not a SimState field: never saved/hashed)."""
    led = PopMovementLedger(week=int(week), start_size=state.pop_size.astype(np.int64))
    object.__setattr__(state, "_pop_moves", led)
    return led


def current(state) -> PopMovementLedger | None:
    return getattr(state, "_pop_moves", None)


def record(state, kind: int, src: int, dst: int, n: int, cash: float = 0.0, incompatible: bool = False) -> None:
    led = current(state)
    if led is not None:
        led.add(kind, src, dst, n, cash, incompatible)


def check(state, ledger: PopMovementLedger | None = None, prev_sizes: np.ndarray | None = None) -> list[str]:
    """Rows whose head count is not the week's start plus what the ledger moved in, minus what it moved out."""
    led = ledger if ledger is not None else current(state)
    if led is None:
        return ["이번 주 인구 이동 원장이 없습니다"]
    if prev_sizes is None:
        prev_sizes = led.start_size
    size = state.pop_size.astype(np.int64)
    n_now = size.shape[0]
    expect = np.zeros(n_now, dtype=np.int64)
    expect[: prev_sizes.shape[0]] = prev_sizes.astype(np.int64)
    a = led.arrays()
    sized = np.isin(a["kind"], _CHANGES_SIZE)
    src, dst, n = a["src"][sized], a["dst"][sized], a["n"][sized]
    bad_ref = ((src >= n_now) | (dst >= n_now)).nonzero()[0]
    errors = [f"원장 항목 {int(i)}이 없는 행을 가리킵니다" for i in bad_ref[:5]]
    ok = (src < n_now) & (dst < n_now)
    np.subtract.at(expect, src[ok & (src >= 0)], n[ok & (src >= 0)])
    np.add.at(expect, dst[ok & (dst >= 0)], n[ok & (dst >= 0)])
    for r in np.nonzero(expect != size)[0][:10].tolist():
        errors.append(f"인구 행 {r}: 원장으로 계산 {int(expect[r])}, 실제 {int(size[r])}")
    return errors
