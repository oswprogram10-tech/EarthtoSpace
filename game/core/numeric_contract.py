"""Numeric contract of a simulation (B2-DET-02, design 11.8.7 B2-U02 / B2-U03).

The numeric contract says how the tick computes the few values whose bits depend on the math library. It is a
separate notion from the save file format (persistence.SAVE_FORMAT_VERSION), from a future simulation rules
version (design 8.3.47-48 APP-15 / UD-09, not decided here), from feature readiness and from in-world unlocks.

  LEGACY_A0            (0) the product as it was: orbital phase penalty with the platform cos (C runtime or
                           NumPy). Its last bits may differ between operating systems / math libraries
                           (B203-HASH01); a save that opens fine is NOT promised the same future elsewhere.
  DETERMINISTIC_B_COS  (1) the same formula with game.core.detmath.det_cos (fixed IEEE operations, no library
                           call). PRODUCT CANDIDATE ONLY: not the default of a new game, not approved as official.

Only the orbital phase penalty 0.5 * (1 - cos(2*pi*(week - offset) / synodic)) changes between the two; sin,
exp, log, pow, sqrt and every other computation are the same code in both contracts.

A state without the field (every save written before this candidate, every scenario load) is LEGACY_A0. An
unknown contract is refused, never mapped to A0 or B_cos. Changing the contract of an existing game is an
explicit conversion (game.core.numeric_contract_migration), never automatic.
"""

from __future__ import annotations

import math

import numpy as np
from numba import njit

from game.core.detmath import MEDIUM_LIMIT, det_cos, det_cos_py

NUMERIC_CONTRACT_LEGACY_A0 = 0
NUMERIC_CONTRACT_DET_B_COS = 1
NUMERIC_CONTRACT_NAMES: dict[int, str] = {
    NUMERIC_CONTRACT_LEGACY_A0: "LEGACY_A0",
    NUMERIC_CONTRACT_DET_B_COS: "DETERMINISTIC_B_COS",
}
NUMERIC_CONTRACT_BY_NAME: dict[str, int] = {v: k for k, v in NUMERIC_CONTRACT_NAMES.items()}

# Largest |week - window_offset| for which every synodic >= 2 stays inside the det_cos domain:
# 2*pi*d/synodic <= pi*d < MEDIUM_LIMIT for d <= 524287 (pi * 524287 = 1647096.18 < 1647099.33).
# With int16 offsets (>= -32768) every week 0 .. 491519 (about 9,400 years) is inside for every edge.
B_COS_SAFE_WEEK_DISTANCE = 524287
_INT64_MIN, _INT64_MAX = -(2 ** 63), 2 ** 63 - 1


class NumericContractError(ValueError):
    """Unknown, malformed or unsupported numeric contract (str(exc) is a Korean reason)."""


class NumericDomainError(ValueError):
    """A DETERMINISTIC_B_COS input outside the supported det_cos domain (str(exc) is a Korean reason)."""


def contract_name(value: int) -> str:
    return NUMERIC_CONTRACT_NAMES[parse_numeric_contract(value)]


def parse_numeric_contract(value: object) -> int:
    """Known contract id or name -> id; anything else raises NumericContractError (no silent fallback)."""
    if isinstance(value, bool):
        raise NumericContractError(f"수치 규약 값을 알 수 없습니다 ({value!r})")
    if isinstance(value, (int, np.integer)) and int(value) in NUMERIC_CONTRACT_NAMES:
        return int(value)
    if isinstance(value, str) and value in NUMERIC_CONTRACT_BY_NAME:
        return NUMERIC_CONTRACT_BY_NAME[value]
    raise NumericContractError(f"수치 규약 값을 알 수 없습니다 ({value!r})")


# --- phase penalty under a contract --------------------------------------------------------------------------
@njit(fastmath=False, nogil=True, cache=True)
def phase_penalty_b_cos(current_week: int, window_offset: int, synodic_weeks: int) -> float:
    """0.5 * (1 - det_cos(2*pi*(week - offset) / synodic)); the angle is the A0 angle, bit for bit."""
    if synodic_weeks <= 1:
        return 0.0
    c = det_cos(2.0 * np.pi * float(current_week - window_offset) / float(synodic_weeks))
    if c != c:  # backstop only: the tick checks the domain before any state is touched (phase_domain_errors)
        raise ValueError("DETERMINISTIC_B_COS phase input outside the det_cos domain")
    return 0.5 * (1.0 - c)


def phase_penalty_b_cos_py(current_week: int, window_offset: int, synodic_weeks: int) -> float:
    """Plain-Python phase_penalty_b_cos (UI and query helpers); raises NumericDomainError outside the domain."""
    if synodic_weeks <= 1:
        return 0.0
    x = 2.0 * math.pi * float(current_week - window_offset) / float(synodic_weeks)
    c = det_cos_py(x)
    if c != c:
        raise NumericDomainError(
            f"결정론 cos 정의역 밖 입력입니다 (주차 {current_week}, 위상 {window_offset}, 주기 {synodic_weeks})"
        )
    return 0.5 * (1.0 - c)


def phase_domain_errors(current_week: int, edge_window_offset: np.ndarray, edge_synodic_weeks: np.ndarray,
                        numeric_contract: int, limit: int = 5) -> list[str]:
    """Edges whose phase angle at current_week is outside the det_cos domain (B_cos only; A0 -> [])."""
    if int(numeric_contract) != NUMERIC_CONTRACT_DET_B_COS:
        return []
    # B2-DET-03 (B2-A06-D02): check types and ranges BEFORE any int64 conversion, so a damaged save is refused with
    # a reason instead of an OverflowError / silent wrap-around. Valid inputs take exactly the computation below.
    if isinstance(current_week, bool) or not isinstance(current_week, (int, np.integer)):
        return [f"주차 {current_week!r}이(가) 정수가 아닙니다"]
    week = int(current_week)
    off = np.asarray(edge_window_offset)
    syn = np.asarray(edge_synodic_weeks)
    for what, arr in (("위상", off), ("주기", syn)):
        if arr.dtype.kind not in "iu":
            return [f"연결 {what} 배열의 자료형 {arr.dtype}이(가) 정수가 아닙니다"]
        if arr.size and (int(arr.max()) > _INT64_MAX or int(arr.min()) < _INT64_MIN):
            return [f"연결 {what} 값이 64비트 정수 범위를 넘습니다"]
    if not (_INT64_MIN <= week <= _INT64_MAX):  # negative weeks are refused by the loader, not here (pure angle check)
        return [f"주차 {week}이(가) 64비트 정수 범위 밖입니다"]
    live = syn.astype(np.int64) > 1
    if not live.any():
        return []
    lo_off, hi_off = int(off[live].min()), int(off[live].max())
    if week - lo_off > _INT64_MAX or week - hi_off < _INT64_MIN:
        return [f"주차 {week}과(와) 연결 위상의 차이가 64비트 정수 범위를 넘습니다"]
    d = (np.int64(current_week) - off.astype(np.int64)).astype(np.float64)
    x = np.zeros(d.shape[0], dtype=np.float64)
    x[live] = 2.0 * np.pi * d[live] / syn[live].astype(np.float64)  # the kernel's expression, left to right
    bad = live & ~(np.abs(x) < MEDIUM_LIMIT)
    out = []
    for e in np.nonzero(bad)[0][:limit].tolist():
        out.append(f"연결 {e}: 주차 {int(current_week)}, 위상 {int(off[e])}, 주기 {int(syn[e])}의 각도 {float(x[e])!r}이(가) "
                   f"결정론 cos 정의역(|x| < {MEDIUM_LIMIT!r}) 밖입니다")
    n_bad = int(bad.sum())
    if n_bad > limit:
        out.append(f"외 {n_bad - limit}개 연결")
    return out


def check_phase_domain(state) -> None:
    """Raise NumericDomainError if this week's tick would feed det_cos an unsupported angle (B_cos only)."""
    errs = phase_domain_errors(int(state.current_week), state.edge_window_offset, state.edge_synodic_weeks,
                               int(state.numeric_contract))
    if errs:
        raise NumericDomainError("이번 주 진행을 시작하지 않았습니다(상태 변경 없음): " + "; ".join(errs))
