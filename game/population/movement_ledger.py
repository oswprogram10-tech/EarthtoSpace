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

Row contract (B2-FIX-03 B202-01, B202-04). The ledger spans the whole tick (``begin`` at the start of the tick).
A row index means different cohorts at different moments of that tick: stage 8 appends cohorts, re-uses an
empty row for a new cohort (a new UID in the same row) and the tick ends by moving rows into UID order. So
every entry also stores the permanent UID of its source and destination AS RECORDED (``src_uid`` / ``dst_uid``,
-1 for none), and the start sizes are kept with the UIDs they belong to (``start_uid``). ``check`` works on
UIDs only: a UID whose row was re-used for a new cohort keeps its own start, deaths and moves (and must end at
0 people), a new UID starts at 0. ``sync(state)`` (game.core.layout, whenever rows move) records the current
layout; ``arrays()["src"]`` / ``["dst"]`` and ``start_size`` are then a view in the current rows (-1 where the
UID has no row now).

M4-2.1B bucket keys (design 8.3.31). Only when the experimental political runtime is on (``state.pol21`` not empty)
every entry also stores the (permanent region_uid, profession) bucket of its source and destination AS RECORDED
(``src_key`` / ``dst_key`` = region_uid * 16 + profession, -1 for none), and ``begin`` keeps the bucket of every
start row (``start_key``). The political runtime replays the ledger from these keys, in recording order. OFF, the
key columns are -1 and ``start_key`` is None: nothing else changes.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

BIRTH, DEATH, HIRE, MIGRATION, REGION_SPLIT, REGION_MOVE, HOLD = 1, 2, 3, 4, 5, 6, 7
# ETS-M5B settlement test (game.space.settlement, ON only): people leave a cohort to travel (DEPART, src row -> -1, cash
# travels with them) and join a cohort when they land weeks later (ARRIVE, -1 -> dst row).
DEPART, ARRIVE = 8, 9
# ETS-M5B subsistence trial (game.economy.subsistence_trial, ON only): people move between the job / lost job / outside rows of
# one trade of one region (src row -> dst row, cash moves along). 10 is used by another open candidate.
HOUSEHOLD = 11
KIND_NAMES = {BIRTH: "BIRTH", DEATH: "DEATH", HIRE: "HIRE", MIGRATION: "MIGRATION",
              REGION_SPLIT: "REGION_SPLIT", REGION_MOVE: "REGION_MOVE", HOLD: "HOLD", DEPART: "DEPART",
              ARRIVE: "ARRIVE", HOUSEHOLD: "HOUSEHOLD"}
_CHANGES_SIZE = (BIRTH, DEATH, HIRE, MIGRATION, REGION_SPLIT, DEPART, ARRIVE, HOUSEHOLD)


_COLS = ("kind", "src", "dst", "n", "cash", "merged_incompatible", "src_uid", "dst_uid", "src_key", "dst_key")
_DTYPES = {"kind": np.int8, "src": np.int64, "dst": np.int64, "n": np.int64, "cash": np.float64,
           "merged_incompatible": bool, "src_uid": np.int64, "dst_uid": np.int64, "src_key": np.int64,
           "dst_key": np.int64}
KEY_MULT = 16  # bucket key = region_uid * KEY_MULT + profession (13 professions fit)


@dataclass
class PopMovementLedger:
    """Rows in insertion order. Single rows go to a small list buffer; bulk rows (a whole week's deaths,
    births or hires) are kept as NumPy chunks so recording never loops over cohorts in Python."""

    week: int = 0
    start_uid: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.int64))
    frame_start_size: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.int64))
    start_key: np.ndarray | None = None  # M4-2.1B: bucket of every start row (None when the runtime is off)
    _buf: list[tuple] = field(default_factory=list)
    _chunks: list[dict[str, np.ndarray]] = field(default_factory=list)
    _now_uid: np.ndarray | None = None

    def add(self, kind: int, src: int, dst: int, n: int, cash: float = 0.0, incompatible: bool = False,
            src_uid: int = -1, dst_uid: int = -1, src_key: int = -1, dst_key: int = -1) -> None:
        if n <= 0 and kind != REGION_MOVE:
            return
        self._buf.append((int(kind), int(src), int(dst), int(n), float(cash), bool(incompatible),
                          int(src_uid), int(dst_uid), int(src_key), int(dst_key)))

    def _flush(self) -> None:
        if self._buf:
            cols = list(zip(*self._buf))
            self._chunks.append({c: np.asarray(v, dtype=_DTYPES[c]) for c, v in zip(_COLS, cols)})
            self._buf = []

    def add_many(self, kind: int, src: np.ndarray, dst: np.ndarray, n: np.ndarray,
                 cash: np.ndarray | None = None, incompatible: np.ndarray | None = None,
                 src_uid: np.ndarray | None = None, dst_uid: np.ndarray | None = None,
                 src_key: np.ndarray | None = None, dst_key: np.ndarray | None = None) -> None:
        n = np.asarray(n)
        keep = n > 0
        m = int(keep.sum())
        if m == 0:
            return
        self._flush()

        def uid(u):
            return np.full(m, -1, dtype=np.int64) if u is None else np.asarray(u, dtype=np.int64)[keep]

        self._chunks.append({
            "kind": np.full(m, kind, dtype=np.int8),
            "src": np.asarray(src)[keep].astype(np.int64),
            "dst": np.asarray(dst)[keep].astype(np.int64),
            "n": n[keep].astype(np.int64),
            "cash": np.zeros(m) if cash is None else np.asarray(cash, dtype=np.float64)[keep],
            "merged_incompatible": np.zeros(m, dtype=bool) if incompatible is None
            else np.asarray(incompatible, dtype=bool)[keep],
            "src_uid": uid(src_uid),
            "dst_uid": uid(dst_uid),
            "src_key": uid(src_key),
            "dst_key": uid(dst_key),
        })

    def recorded(self) -> dict[str, np.ndarray]:
        """The rows exactly as recorded (src / dst are the rows at the moment of recording)."""
        self._flush()
        if not self._chunks:
            return {c: np.zeros(0, dtype=_DTYPES[c]) for c in _COLS}
        if len(self._chunks) > 1:
            self._chunks = [{c: np.concatenate([ch[c] for ch in self._chunks]) for c in _COLS}]
        return dict(self._chunks[0])

    def sync(self, state) -> None:
        """Record the current pop layout; src / dst / start_size are then shown in its rows."""
        self._now_uid = np.asarray(state.pop_uid, dtype=np.int64).copy()

    def arrays(self) -> dict[str, np.ndarray]:
        a = self.recorded()
        if self._now_uid is not None:
            from game.population.income_ledger import rows_of_uids

            for col in ("src", "dst"):
                u = a[col + "_uid"]
                has = u >= 0
                if has.any():
                    v = a[col].copy()
                    v[has] = rows_of_uids(self._now_uid, u[has])
                    a[col] = v
        return a

    @property
    def start_size(self) -> np.ndarray:
        """Head counts at the start of the tick; after ``sync`` in the current rows (0 for a new UID)."""
        if self._now_uid is None:
            return self.frame_start_size
        from game.population.income_ledger import rows_of_uids

        out = np.zeros(self._now_uid.shape[0], dtype=np.int64)
        pos = rows_of_uids(self._now_uid, self.start_uid)
        ok = pos >= 0
        out[pos[ok]] = self.frame_start_size[ok]
        return out

    def totals(self) -> dict[str, int]:
        a = self.recorded()
        out: dict[str, int] = {}
        for k in np.unique(a["kind"]).tolist():
            out[KIND_NAMES[k]] = int(a["n"][a["kind"] == k].sum())
        return out


def keys_on(state) -> bool:
    """Bucket keys are recorded only while the M4-2.1B political runtime is on."""
    return bool(getattr(state, "pol21", None))


def bucket_keys(state, rows: np.ndarray, region_rows: np.ndarray | None = None) -> np.ndarray:
    """(region_uid * 16 + profession) of pop rows as they are now; -1 for rows that do not exist. ``region_rows``
    replaces the rows' current region (a cohort recorded after it already moved)."""
    rows = np.asarray(rows, dtype=np.int64)
    n_rows = int(state.pop_id.shape[0])
    ok = (rows >= 0) & (rows < n_rows)
    out = np.full(rows.shape[0], -1, dtype=np.int64)
    if not ok.any():
        return out
    r = state.pop_region_id[rows[ok]].astype(np.int64) if region_rows is None else np.asarray(region_rows, dtype=np.int64)[ok]
    out[ok] = state.region_uid[r].astype(np.int64) * KEY_MULT + state.pop_profession[rows[ok]].astype(np.int64)
    return out


def begin(state, week: int) -> PopMovementLedger:
    """Start this week's ledger on the state (a plain attribute, not a SimState field: never saved/hashed)."""
    led = PopMovementLedger(week=int(week), start_uid=np.asarray(state.pop_uid, dtype=np.int64).copy(),
                            frame_start_size=state.pop_size.astype(np.int64))
    if keys_on(state):
        led.start_key = bucket_keys(state, np.arange(int(state.pop_id.shape[0]), dtype=np.int64))
    object.__setattr__(state, "_pop_moves", led)
    return led


def current(state) -> PopMovementLedger | None:
    return getattr(state, "_pop_moves", None)


def _uid_of(state, row: int) -> int:
    return int(state.pop_uid[row]) if 0 <= row < state.pop_uid.shape[0] else -1


def record(state, kind: int, src: int, dst: int, n: int, cash: float = 0.0, incompatible: bool = False,
           src_region: int | None = None) -> None:
    """``src_region``: the region the source cohort was in (a whole cohort that already changed region)."""
    led = current(state)
    if led is not None:
        sk = dk = -1
        if keys_on(state):
            sk = int(bucket_keys(state, np.asarray([src]), None if src_region is None else np.asarray([src_region]))[0])
            dk = int(bucket_keys(state, np.asarray([dst]))[0])
        led.add(kind, src, dst, n, cash, incompatible, _uid_of(state, src), _uid_of(state, dst), sk, dk)


def record_many(state, kind: int, src: np.ndarray, dst: np.ndarray, n: np.ndarray,
                cash: np.ndarray | None = None, incompatible: np.ndarray | None = None) -> None:
    """Bulk record; the UIDs are read from the rows as they are now (the moment of recording)."""
    led = current(state)
    if led is None:
        return
    uid = np.asarray(state.pop_uid, dtype=np.int64)
    n_rows = uid.shape[0]

    def uids(rows):
        rows = np.asarray(rows, dtype=np.int64)
        ok = (rows >= 0) & (rows < n_rows)
        return np.where(ok, uid[np.clip(rows, 0, max(n_rows - 1, 0))] if n_rows else -1, -1)

    if keys_on(state):
        led.add_many(kind, src, dst, n, cash, incompatible, uids(src), uids(dst),
                     bucket_keys(state, src), bucket_keys(state, dst))
    else:
        led.add_many(kind, src, dst, n, cash, incompatible, uids(src), uids(dst))


def check(state, ledger: PopMovementLedger | None = None, prev_sizes: np.ndarray | None = None) -> list[str]:
    """Cohorts (by UID) whose head count is not the tick's start plus what the ledger moved in, minus what it
    moved out. A UID with no row now (re-used for a new cohort) must have ended at 0 people.

    ``prev_sizes`` (optional) replaces the recorded start sizes; it must be in the start layout."""
    led = ledger if ledger is not None else current(state)
    if led is None:
        return ["이번 주 인구 이동 원장이 없습니다"]
    start = led.frame_start_size if prev_sizes is None else np.asarray(prev_sizes, dtype=np.int64)
    start_uid = led.start_uid
    errors: list[str] = []
    if start.shape[0] != start_uid.shape[0]:
        return [f"시작 인구 {start.shape[0]}행과 시작 UID {start_uid.shape[0]}개가 맞지 않습니다"]
    a = led.recorded()
    sized = np.isin(a["kind"], _CHANGES_SIZE)
    src, dst, n = a["src"][sized], a["dst"][sized], a["n"][sized]
    su, du = a["src_uid"][sized], a["dst_uid"][sized]
    no_uid = ((src >= 0) & (su < 0)) | ((dst >= 0) & (du < 0))
    errors += [f"원장 항목 {int(i)}에 행의 UID가 기록되지 않았습니다" for i in np.nonzero(no_uid)[0][:5]]
    now_uid = np.asarray(state.pop_uid, dtype=np.int64)
    size = state.pop_size.astype(np.int64)
    universe = np.unique(np.concatenate([start_uid, now_uid, su[su >= 0], du[du >= 0]]))
    expect = np.zeros(universe.shape[0], dtype=np.int64)
    np.add.at(expect, np.searchsorted(universe, start_uid), start)
    ok_s, ok_d = (su >= 0) & ~no_uid, (du >= 0) & ~no_uid
    np.subtract.at(expect, np.searchsorted(universe, su[ok_s]), n[ok_s])
    np.add.at(expect, np.searchsorted(universe, du[ok_d]), n[ok_d])
    actual = np.zeros(universe.shape[0], dtype=np.int64)
    actual[np.searchsorted(universe, now_uid)] = size
    row = np.full(universe.shape[0], -1, dtype=np.int64)
    row[np.searchsorted(universe, now_uid)] = np.arange(now_uid.shape[0])
    for k in np.nonzero(expect != actual)[0][:10].tolist():
        where = f"행 {int(row[k])}" if row[k] >= 0 else "행 없음(재사용됨)"
        errors.append(f"인구 UID {int(universe[k])} ({where}): 원장으로 계산 {int(expect[k])}, 실제 {int(actual[k])}")
    return errors
