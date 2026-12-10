"""B2 permanent identifiers for countries, pops and buildings (design 8.3.38, 11.8.6 FX-N01).

Dense array indices are positions, not identities: they change when rows are appended, reordered or a
scenario lists things in another order. Every country, pop cohort and building also carries a permanent
positive int64 UID that is unique within the game, increases monotonically for new entities and is never
reused (a pop row that is re-keyed for a new cohort gets a new UID). Regions already have region_uid.

  country_uid  the scenario's explicit "uid", else data/country_uids.json by code, else 1000000+ in code
               order for codes no table knows; new countries: next_country_uid
  pop_uid      the scenario's pop "id" when every pop has a unique positive one, else row + 1;
               new cohorts: next_pop_uid
  bldg_uid     the same rule with building ids; next_bldg_uid

The UIDs are hashed only for pop model 2 states (legacy reference hashes unchanged).
"""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path

import numpy as np

REGISTRY_PATH = Path(__file__).resolve().parents[2] / "data" / "country_uids.json"
UNMAPPED_COUNTRY_UID_BASE = 1_000_000


@lru_cache(maxsize=1)
def country_uid_registry() -> dict[str, int]:
    raw = json.loads(REGISTRY_PATH.read_text(encoding="utf-8"))
    uids = {str(k): int(v) for k, v in raw["uids"].items()}
    if len(set(uids.values())) != len(uids) or min(uids.values()) <= 0:
        raise ValueError("data/country_uids.json: UIDs must be positive and unique")
    return uids


def country_uids(codes: list[str], given: list[int | None] | None = None) -> tuple[np.ndarray, list[str]]:
    """(uids, warnings) for the countries in array order; the result does not depend on that order."""
    reg = country_uid_registry()
    given = given or [None] * len(codes)
    out = np.zeros(len(codes), dtype=np.int64)
    unmapped: list[str] = []
    for i, (code, g) in enumerate(zip(codes, given)):
        if g is not None:
            out[i] = int(g)
        elif code in reg:
            out[i] = reg[code]
        else:
            unmapped.append(code)
    warnings = []
    if unmapped:
        base = max(UNMAPPED_COUNTRY_UID_BASE, int(out.max()) + 1 if out.size else 1)
        for k, code in enumerate(sorted(unmapped)):
            out[codes.index(code)] = base + k
        warnings.append("국가 UID 표에 없는 국가: " + ", ".join(sorted(unmapped)))
    if out.size and (len(set(out.tolist())) != out.size or out.min() <= 0):
        raise ValueError(f"country UIDs must be positive and unique: {dict(zip(codes, out.tolist()))}")
    return out, warnings


def uids_from_ids(ids: list[int | None]) -> np.ndarray:
    """Pop/building UIDs from scenario ids: the ids themselves when all are given, positive and unique."""
    n = len(ids)
    if n and all(i is not None and int(i) > 0 for i in ids) and len(set(int(i) for i in ids)) == n:
        return np.asarray([int(i) for i in ids], dtype=np.int64)
    return np.arange(1, n + 1, dtype=np.int64)


def next_after(uids: np.ndarray, current: int = 0) -> int:
    return max(int(current), int(uids.max()) + 1 if uids.size else 1)


def issue_pop_uid(state) -> int:
    u = next_after(state.pop_uid, int(state.next_pop_uid))
    state.next_pop_uid = u + 1
    return u


def issue_country_uid(state) -> int:
    u = next_after(state.country_uid, int(state.next_country_uid))
    state.next_country_uid = u + 1
    return u


def uid_errors(state) -> list[str]:
    """Save/load check: every UID positive and unique, every next_* beyond the largest UID."""
    errors: list[str] = []
    for name, arr, nxt in (("국가", state.country_uid, state.next_country_uid), ("POP", state.pop_uid, state.next_pop_uid),
                           ("시설", state.bldg_uid, state.next_bldg_uid)):
        if arr.size == 0:
            continue
        if (arr <= 0).any():
            errors.append(f"{name} UID에 0 이하 값이 있습니다")
        u, c = np.unique(arr, return_counts=True)
        if (c > 1).any():
            errors.append(f"{name} UID가 중복됩니다: {u[c > 1][:5].tolist()}")
        if int(nxt) <= int(arr.max()):
            errors.append(f"{name} 다음 UID({int(nxt)})가 이미 쓰인 UID({int(arr.max())}) 이하입니다")
    if int(state.pop_model_version) == 2 and state.region_uid.size > 1 and (np.diff(state.region_uid) <= 0).any():
        # FX-N01: a pop model 2 state keeps its regions in permanent-uid order (the loader lays them out so,
        # splits append the next uid); any other layout is a remapped or damaged save.
        errors.append("인구 v2 저장의 지역 배열이 영구 UID 순서가 아닙니다")
    return errors
