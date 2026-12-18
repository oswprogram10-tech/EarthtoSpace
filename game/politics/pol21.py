"""M4-2.1B political runtime (design v4.4 8.3.23-8.3.31, 8.3.38): ideology state on region x profession
buckets, fed by the single real population movement ledger. Experimental and OFF by default.

What it is
----------
One bucket per (permanent region_uid, profession) holds a float64 distribution over the 36 ideologies plus
neutral (index 36). The distribution changes in only two ways:

1. Real people move (the movement ledger of the tick, in the order the moves happened): a move of n people
   mixes the source share into the destination, s_dst' = (N_dst s_dst + n s_src) / (N_dst + n) (8.3.31).
   Births join their bucket's share, deaths leave proportionally, an empty bucket holds the neutral sentinel.
2. Spread: s' = s + lambda (T - s) for the buckets whose region_uid % 4 == week % 4 (8.3.27), with the nested
   logit target T over the ideologies that may actually spread in the owner country (8.3.25).

Then the 18 interest groups of every country are aggregated from their member buckets (8.3.26).

What it is NOT (and is reported as such, never filled in)
---------------------------------------------------------
- Emergence: the design's emergence conditions are prose (data/politics/ideologies.json "not machine rules").
  No ideology is available in any country unless an explicit isolated test profile says so (UNIMPLEMENTED,
  never automatically true). With nothing available the target is neutral and nothing spreads.
- Initial historical distribution and IG leaders: no data. Every bucket starts neutral ("unknown"), every
  leader is -1 (none), and that is shown as unknown, not as a political fact.
- Utility inputs other than B (profession affinity) and the cost-of-living part of E are not implemented
  and contribute 0; the crisis input uses region turmoil only (see INPUT_STATUS).

Switch
------
ON only by an explicit choice: ``load_scenario_into_state(..., pol21=True)``, ``tools/run_headless.py --pol21``
or the environment variable ETS_POL21_EXPERIMENT=1 for an isolated run of the real game entry point. Only pop
model 2 (1836) is supported. OFF (the default) leaves ``SimState.pol21`` an empty dict: nothing is computed,
saved or hashed, so 1836/1957/2035 play, saves and hashes are unchanged.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import numpy as np
from numba import njit

from game.core.constants import PROFESSION_COUNT, PROF_NAME_BY_ID
from game.population import movement_ledger as _moves

log = logging.getLogger(__name__)

ENV_FLAG = "ETS_POL21_EXPERIMENT"
ENV_PROFILE = "ETS_POL21_PROFILE"
POL21_VERSION = 2  # 2: scenario_id and the explicit synthetic institution fixture are part of the block
# The only scenario the runtime may be switched on for (pop model 2). Experimental saves carry and check it.
SCENARIO_1836 = "scenario_1836"
# Final-approval rules an explicit SYNTHETIC institution fixture may name (tests / isolated demos only; the
# canon has no executable approval-authority rule yet, see game.politics.bills).
FIXTURE_RULES = ("approve_if_supported",)
N_IDEO = 36
NEUTRAL = 36
N_SLOT = 37
N_PROF = PROFESSION_COUNT
N_IG = 18
KEY_MULT = 16  # bucket key = region_uid * 16 + profession (movement_ledger.bucket_key)
SHARE_SUM_TOL = 1e-9
BALANCE_PATH = Path(__file__).resolve().parents[2] / "data" / "politics" / "politics_balance.json"

# (term, status, note): shown in the snapshot / UI exactly as here. status: implemented / estimated / unimplemented
# / unknown / locked.
INPUT_STATUS: tuple[tuple[str, str, str], ...] = (
    ("B 직업 친화도", "implemented", "승인된 13×36 직업 친화도(J)를 −2~2로 자름"),
    ("E 생활비·소득 부족↔재분배", "estimated",
     "x = 1 − 장바구니 충족률(인구 가중, 실제 임금·구매 결과), S = 재분배 축/2×0.5. 정규화는 실험값"),
    ("E 기타 5개 문제(공급망·통제·소유·자동화·환경)", "unimplemented", "입력 연결 없음 → 0"),
    ("E 정부 책임 G", "unimplemented", "정부 구성(집권 강령) 없음 → 0"),
    ("P 정책 일치·요구·권리(M/D/R)", "unimplemented", "법률 효과축 연결 전 → 0"),
    ("O 조직 활동", "unimplemented", "조직 자료 없음(M4-6) → 0"),
    ("F 사상 노출", "unimplemented", "통신·교역·외교 노출 입력 없음 → 0"),
    ("위기 c", "estimated", "지역 불안(region_turmoil)만 사용. 정통성·52주 생활수준 하락·전쟁 피로·생명유지 부족은 "
     "필드 없음, 실업률은 1836 실업 자료 미상으로 잠금(pop_v2.json)"),
    ("참여도 o(정치조직 기반)", "unimplemented", "조직 자료 없음 → 0"),
    ("이념 발현", "unimplemented", "발현 조건이 서술형이라 기계 규칙 없음. 자동 true 금지 → 시험 프로필 없으면 전부 미발현"),
    ("초기 역사 이념 분포", "unknown", "자료 없음 → 전부 중립(미상)"),
    ("IG 지도자 이념", "unknown", "자료 없음 → 없음(−1), 구성원 분포만 사용"),
    ("IG 가입 m", "estimated", "직업의 주 IG에 1.0. 보조 IG 가입 비율은 설계에 수치가 없어 0"),
    ("IG 활동도 a", "unknown", "설계에 수치 없음 → 1"),
)


class Pol21Error(ValueError):
    """A profile or saved block that cannot be used; str() is a Korean reason."""


@lru_cache(maxsize=1)
def balance() -> dict:
    return json.loads(BALANCE_PATH.read_text(encoding="utf-8"))


def is_on(state) -> bool:
    return bool(getattr(state, "pol21", None))


def env_requested() -> bool:
    return os.environ.get(ENV_FLAG, "") == "1"


def env_profile() -> str | None:
    p = os.environ.get(ENV_PROFILE, "")
    return p or None


# --------------------------------------------------------------------------------------------- registry inputs
@lru_cache(maxsize=1)
def _static() -> dict:
    """Read-only inputs compiled from the approved registry (never modified here)."""
    from game.politics.ideology_registry import ideology_registry

    reg = ideology_registry()
    ig_index = {g: i for i, g in enumerate(reg.ig_ids)}
    prim = np.asarray([ig_index[g] for g in reg.prof_primary_ig], dtype=np.int64)
    J = np.clip(reg.prof_affinity.astype(np.float64), -balance()["spread"]["base_clip"], balance()["spread"]["base_clip"])
    redis_ax = reg.axes.index("redistribution")
    S = np.where(reg.vector_valid[:, redis_ax], reg.vectors[:, redis_ax].astype(np.float64), 0.0)
    S = S / 2.0 * float(balance()["spread"]["economic_axis_factor"])
    return {
        "reg": reg,
        "ideo_ids": tuple(i.id for i in reg.ideologies),
        "family_of": reg.family_of.astype(np.int64),
        "n_family": len(reg.families),
        "prof_primary": prim,
        "J": J,
        "S_redis": S,
        "a_job": reg.a_job.astype(np.float64),
        "ig_ids": reg.ig_ids,
    }


def ideology_ids() -> tuple[str, ...]:
    return _static()["ideo_ids"]


# --------------------------------------------------------------------------------------------- buckets / keys
def region_table(state) -> np.ndarray:
    return np.unique(np.asarray(state.region_uid, dtype=np.int64))


def bucket_index(table: np.ndarray, keys: np.ndarray) -> np.ndarray:
    """Dense bucket index (region position x 13 + profession) of ledger keys; -1 for -1 / unknown regions."""
    keys = np.asarray(keys, dtype=np.int64)
    out = np.full(keys.shape[0], -1, dtype=np.int64)
    ok = keys >= 0
    if not ok.any() or table.shape[0] == 0:
        return out
    ru = keys[ok] // KEY_MULT
    prof = keys[ok] % KEY_MULT
    pos = np.searchsorted(table, ru)
    pos_c = np.clip(pos, 0, table.shape[0] - 1)
    found = (table[pos_c] == ru) & (prof < N_PROF)
    v = np.where(found, pos_c * N_PROF + prof, -1)
    out[ok] = v
    return out


def pop_buckets(state, table: np.ndarray) -> np.ndarray:
    n_p = int(state.pop_id.shape[0])
    if n_p == 0:
        return np.zeros(0, dtype=np.int64)
    keys = _moves.bucket_keys(state, np.arange(n_p, dtype=np.int64))
    return bucket_index(table, keys)


def actual_bucket_population(state, table: np.ndarray) -> np.ndarray:
    b = pop_buckets(state, table)
    n_b = table.shape[0] * N_PROF
    size = state.pop_size.astype(np.int64)
    ok = (b >= 0) & (size > 0)
    return np.bincount(b[ok], weights=size[ok], minlength=n_b).astype(np.int64)


def _neutral(share2d: np.ndarray, rows: np.ndarray) -> None:
    share2d[rows, :] = 0.0
    share2d[rows, NEUTRAL] = 1.0


def _extend_table(d: dict, state) -> None:
    """Add regions created since the last update (split_region) as empty, neutral buckets; keep uid order."""
    want = region_table(state)
    have = d["region_uid"]
    if want.shape[0] == have.shape[0] and np.array_equal(want, have):
        return
    new = np.setdiff1d(want, have)
    if new.size == 0:
        return
    merged = np.union1d(have, new)
    old_pos = np.searchsorted(merged, have)
    share = np.zeros((merged.shape[0], N_PROF, N_SLOT), dtype=np.float64)
    share[:, :, NEUTRAL] = 1.0
    share[old_pos] = d["share"]
    pi = np.zeros((merged.shape[0], N_PROF), dtype=np.float64)
    pi[old_pos] = d["pi"]
    d["region_uid"], d["share"], d["pi"] = merged, share, pi


# --------------------------------------------------------------------------------------------- enable / profile
def enable(state, profile_path: str | Path | None = None, scenario_id: str = "") -> None:
    """Switch the runtime on for a freshly loaded scenario state (pop model 2 only). ``scenario_id`` is the
    scenario file's id; experimental saves record it and refuse to open anywhere else."""
    if int(state.pop_model_version) != 2:
        raise Pol21Error("M4-2.1B 정치 런타임은 인구 모델 2(1836 시나리오)에서만 지원합니다")
    n_c = int(state.country_id.shape[0])
    table = region_table(state)
    share = np.zeros((table.shape[0], N_PROF, N_SLOT), dtype=np.float64)
    share[:, :, NEUTRAL] = 1.0
    d = {
        "version": POL21_VERSION,
        "last_week": int(state.current_week) - 1,
        "initial_source": "unknown",
        "scenario_id": str(scenario_id),
        "institution_fixture": {"source": "", "countries": {}},
        "region_uid": table,
        "share": share,
        "available": np.zeros((n_c, N_IDEO), dtype=bool),
        "leader": np.full((n_c, N_IG), -1, dtype=np.int16),
        "ig_power": np.zeros((n_c, N_IG), dtype=np.float64),
        "ig_ideo": np.zeros((n_c, N_IG, N_SLOT), dtype=np.float64),
        "pi": np.zeros((table.shape[0], N_PROF), dtype=np.float64),
    }
    if profile_path:
        _apply_profile(d, state, Path(profile_path))
    state.pol21 = d
    n_actual = actual_bucket_population(state, table)
    _neutral(share.reshape(-1, N_SLOT), np.nonzero(n_actual == 0)[0])
    _refresh_derived(state, n_actual)
    from game.politics import bills as _bills  # M4-2.1C: same switch, its own block in this dict

    _bills.init_block(state)


def _apply_profile(d: dict, state, path: Path) -> None:
    """Isolated test profile (never real data): available ideologies, initial shares, IG leaders."""
    try:
        raw_bytes = path.read_bytes()
        prof = json.loads(raw_bytes.decode("utf-8"))
    except (OSError, ValueError) as exc:
        raise Pol21Error(f"정치 시험 프로필을 읽을 수 없습니다: {exc}") from exc
    if not isinstance(prof, dict) or prof.get("pol21_profile") != 1:
        raise Pol21Error("정치 시험 프로필 형식이 아닙니다(pol21_profile: 1 필요)")
    ids = ideology_ids()
    idx = {k: i for i, k in enumerate(ids)}
    igs = {g: i for i, g in enumerate(_static()["ig_ids"])}
    codes = state.country_code_to_idx
    for tag, lst in sorted((prof.get("available") or {}).items()):
        if tag not in codes:
            raise Pol21Error(f"프로필의 국가 '{tag}'가 시나리오에 없습니다")
        for k in lst:
            if k not in idx:
                raise Pol21Error(f"프로필의 이념 '{k}'가 등록부에 없습니다")
            d["available"][codes[tag], idx[k]] = True
    table = d["region_uid"]
    owner = state.region_owner_country_id
    pos_of = np.searchsorted(table, np.asarray(state.region_uid, dtype=np.int64))
    for row in prof.get("initial_share") or []:
        tag, pname, shares = row.get("country"), row.get("profession"), row.get("shares") or {}
        if tag not in codes or pname not in PROF_NAME_BY_ID:
            raise Pol21Error(f"프로필 초기 분포의 국가/직업 '{tag}/{pname}'를 찾을 수 없습니다")
        vec = np.zeros(N_SLOT, dtype=np.float64)
        for k, v in sorted(shares.items()):
            if k not in idx or not (0.0 <= float(v) <= 1.0):
                raise Pol21Error(f"프로필 초기 분포 값이 잘못되었습니다: {k}={v}")
            vec[idx[k]] = float(v)
        rest = 1.0 - float(vec[:N_IDEO].sum())
        if rest < -1e-12:
            raise Pol21Error(f"프로필 초기 분포의 합이 1을 넘습니다({tag}/{pname})")
        vec[NEUTRAL] = max(0.0, rest)
        p = PROF_NAME_BY_ID.index(pname)
        for r in np.nonzero(owner == codes[tag])[0].tolist():
            d["share"][pos_of[r], p, :] = vec
    for tag, mp in sorted((prof.get("leader") or {}).items()):
        if tag not in codes:
            raise Pol21Error(f"프로필 지도자 국가 '{tag}'가 시나리오에 없습니다")
        for g, k in sorted(mp.items()):
            if g not in igs or k not in idx:
                raise Pol21Error(f"프로필 지도자 '{g}={k}'를 찾을 수 없습니다")
            d["leader"][codes[tag], igs[g]] = idx[k]
    d["initial_source"] = "test_profile:" + hashlib.sha256(raw_bytes).hexdigest()[:16]
    fx = prof.get("institution_fixture")
    if fx is not None:
        d["institution_fixture"] = _parse_fixture(fx, state, hashlib.sha256(raw_bytes).hexdigest()[:16])


def _parse_fixture(fx, state, sha16: str) -> dict:
    """An explicit SYNTHETIC final-approval authority per country (tests and isolated demos only). It is never
    derived from real data: the canon has no executable approval rule yet, so without a fixture every bill
    stops at 'final approval pending'. Countries are stored by permanent UID, never by row index."""
    if not isinstance(fx, dict) or fx.get("synthetic") is not True:
        raise Pol21Error("기관 fixture는 합성 시험용으로 명시해야 합니다(synthetic: true)")
    codes = state.country_code_to_idx
    out: dict[str, dict] = {}
    for tag, row in sorted((fx.get("countries") or {}).items()):
        if tag not in codes:
            raise Pol21Error(f"기관 fixture의 국가 '{tag}'가 시나리오에 없습니다")
        if not isinstance(row, dict) or row.get("rule") not in FIXTURE_RULES or not str(row.get("authority", "")):
            raise Pol21Error(f"기관 fixture '{tag}'의 승인 규칙이 잘못되었습니다(허용: {', '.join(FIXTURE_RULES)})")
        out[str(int(state.country_uid[codes[tag]]))] = {"authority": "synthetic:" + str(row["authority"]),
                                                       "rule": str(row["rule"]), "code": str(tag)}
    if not out:
        raise Pol21Error("기관 fixture에 국가가 없습니다")
    return {"source": "test_fixture:" + sha16, "countries": out}


def on_country_added(state) -> None:
    """independence.py appended a country row: no ideology available, no leader, empty IG aggregates."""
    d = state.pol21
    if not d:
        return
    n_c = int(state.country_id.shape[0])
    k = n_c - d["available"].shape[0]
    if k <= 0:
        return
    d["available"] = np.concatenate([d["available"], np.zeros((k, N_IDEO), dtype=bool)])
    d["leader"] = np.concatenate([d["leader"], np.full((k, N_IG), -1, dtype=np.int16)])
    d["ig_power"] = np.concatenate([d["ig_power"], np.zeros((k, N_IG), dtype=np.float64)])
    d["ig_ideo"] = np.concatenate([d["ig_ideo"], np.zeros((k, N_IG, N_SLOT), dtype=np.float64)])
    if "bills" in d:
        from game.politics import bills as _bills

        _bills.on_country_added(state)
    if "civil" in d:
        from game.politics import civil_transition as _civil

        _civil.on_country_added(state)


# --------------------------------------------------------------------------------------------- kernels
@njit(cache=True, nogil=True)
def _replay(kind, sb, db, n, share, N, birth, death, hold, split, move, hire, mig):  # pragma: no cover - numba
    """Apply the ledger rows in order to bucket populations and shares; returns the number of rows that would
    take more people out of a bucket than it holds (each such row is an error, never hidden)."""
    bad = 0
    n_slot = share.shape[1]
    for e in range(kind.shape[0]):
        k = kind[e]
        m = n[e]
        if k == hold or m <= 0:
            continue
        if k == birth:
            d = db[e]
            if d < 0:
                continue
            if N[d] == 0:
                # a new bucket: the region's population-weighted share, or neutral when the region is empty
                base = (d // 13) * 13
                tot = 0
                for q in range(base, base + 13):
                    if q != d and N[q] > 0:
                        tot += N[q]
                for j in range(n_slot):
                    share[d, j] = 0.0
                if tot > 0:
                    for q in range(base, base + 13):
                        if q != d and N[q] > 0:
                            w = N[q] / tot
                            for j in range(n_slot):
                                share[d, j] += w * share[q, j]
                else:
                    share[d, n_slot - 1] = 1.0
            N[d] += m
        elif k == death:
            s = sb[e]
            if s < 0:
                continue
            if N[s] < m:
                bad += 1
                N[s] = 0
            else:
                N[s] -= m
            if N[s] == 0:
                for j in range(n_slot):
                    share[s, j] = 0.0
                share[s, n_slot - 1] = 1.0
        elif k == split or k == move or k == hire or k == mig:
            s = sb[e]
            d = db[e]
            if s < 0 or d < 0:
                bad += 1
                continue
            if s == d:
                continue
            if N[s] < m:
                bad += 1
            nd = N[d] + m
            for j in range(n_slot):
                share[d, j] = (N[d] * share[d, j] + m * share[s, j]) / nd
            N[d] = nd
            N[s] = N[s] - m if N[s] >= m else 0
            if N[s] == 0:
                for j in range(n_slot):
                    share[s, j] = 0.0
                share[s, n_slot - 1] = 1.0
    return bad


@njit(cache=True, nogil=True)
def _spread(share, N, upd, pi, lam, U, cand, fam, n_fam, tau, eta, changed):  # pragma: no cover - numba
    """s' = s + lam (T - s) on the buckets marked upd; T from the nested logit over the candidates."""
    n_b = share.shape[0]
    n_i = U.shape[1]
    neutral = share.shape[1] - 1
    logz = np.empty(n_fam)
    T = np.empty(share.shape[1])
    for b in range(n_b):
        if not upd[b] or N[b] <= 0:
            continue
        for j in range(share.shape[1]):
            T[j] = 0.0
        any_c = False
        for f in range(n_fam):
            mx = -1e300
            for i in range(n_i):
                if cand[b, i] and fam[i] == f and U[b, i] > mx:
                    mx = U[b, i]
            if mx == -1e300:
                logz[f] = -np.inf
                continue
            any_c = True
            acc = 0.0
            for i in range(n_i):
                if cand[b, i] and fam[i] == f:
                    acc += np.exp((U[b, i] - mx) / tau)
            logz[f] = mx / tau + np.log(acc)
        if not any_c:
            T[neutral] = 1.0
        else:
            mf = -1e300
            for f in range(n_fam):
                if logz[f] != -np.inf and eta * logz[f] > mf:
                    mf = eta * logz[f]
            den = 0.0
            for f in range(n_fam):
                if logz[f] != -np.inf:
                    den += np.exp(eta * logz[f] - mf)
            for i in range(n_i):
                if cand[b, i]:
                    f = fam[i]
                    pf = np.exp(eta * logz[f] - mf) / den
                    T[i] = pi[b] * pf * np.exp(U[b, i] / tau - logz[f])
            T[neutral] = 1.0 - pi[b]
        ch = 0.0
        for j in range(share.shape[1]):
            delta = lam[b] * (T[j] - share[b, j])
            ch += abs(T[j] - share[b, j])
            share[b, j] = share[b, j] + delta
        changed[b] = lam[b] / 2.0 * ch


# --------------------------------------------------------------------------------------------- weekly update
def _bucket_inputs(state, table: np.ndarray, n_actual: np.ndarray) -> dict:
    """Frozen inputs of this week, from the state after stage 8 (population-weighted per bucket)."""
    n_b = table.shape[0] * N_PROF
    b = pop_buckets(state, table)
    size = state.pop_size.astype(np.float64)
    ok = (b >= 0) & (size > 0)
    bb, w = b[ok], size[ok]

    def wmean(values) -> np.ndarray:
        s = np.bincount(bb, weights=w * np.asarray(values, dtype=np.float64)[ok], minlength=n_b)
        return np.divide(s, n_actual, out=np.zeros(n_b), where=n_actual > 0)

    lit = wmean(state.pop_literacy)
    rad = wmean(state.pop_radical_ratio)
    unmet = wmean(np.clip(1.0 - state.pop_basket_fulfillment, 0.0, 1.0))
    # crisis: region turmoil of the bucket's region (positions in uid order)
    pos_of = np.searchsorted(table, np.asarray(state.region_uid, dtype=np.int64))
    turm = np.zeros(table.shape[0], dtype=np.float64)
    turm[pos_of] = np.clip(state.region_turmoil.astype(np.float64), 0.0, 1.0)
    crisis = np.repeat(turm, N_PROF)
    owner = np.full(table.shape[0], -1, dtype=np.int64)
    owner[pos_of] = state.region_owner_country_id.astype(np.int64)
    return {"literacy": lit, "radical": rad, "unmet": np.clip(unmet, 0.0, 1.0), "crisis": crisis,
            "owner": np.repeat(owner, N_PROF), "prof": np.tile(np.arange(N_PROF, dtype=np.int64), table.shape[0])}


def _participation(inp: dict) -> np.ndarray:
    p = balance()["participation"]
    a_job = _static()["a_job"][inp["prof"]]
    raw = p["base"] + p["literacy"] * inp["literacy"] + p["crisis"] * inp["crisis"] + p["organization"] * 0.0 + a_job
    return np.clip(raw, p["min"], p["max"])


def _lambda(inp: dict) -> np.ndarray:
    s = balance()["spread"]
    c = inp["crisis"]
    lam = s["lambda_base"] * (1.0 + 2.0 * inp["radical"]) + s["lambda_crisis"] * np.maximum(
        0.0, (c - s["crisis_threshold"]) / (1.0 - s["crisis_threshold"]))
    return np.minimum(s["lambda_max"], lam)


def _utility(inp: dict) -> np.ndarray:
    s = balance()["spread"]
    st = _static()
    B = st["J"][inp["prof"]]  # already clipped to +-2
    E = np.clip(np.outer(inp["unmet"], st["S_redis"]), -s["economic_clip"], s["economic_clip"])
    return np.clip(B + E, -s["utility_clip"], s["utility_clip"])


def _refresh_derived(state, n_actual: np.ndarray, inp: dict | None = None) -> None:
    d = state.pol21
    table = d["region_uid"]
    if inp is None:
        inp = _bucket_inputs(state, table, n_actual)
    d["pi"] = _participation(inp).reshape(table.shape[0], N_PROF)
    _aggregate_igs(state, n_actual, inp)


def _aggregate_igs(state, n_actual: np.ndarray, inp: dict) -> None:
    """Power_g = sum_b N_b m_bg a_bg (m: primary IG of the profession = 1, a = 1); member ideology distribution
    = sum_b N_b m_bg s_b normalised (8.3.26)."""
    d = state.pol21
    n_c = int(state.country_id.shape[0])
    share = d["share"].reshape(-1, N_SLOT)
    owner, prof = inp["owner"], inp["prof"]
    g = _static()["prof_primary"][prof]
    ok = (n_actual > 0) & (owner >= 0) & (owner < n_c)
    cell = owner[ok] * N_IG + g[ok]
    w = n_actual[ok].astype(np.float64)
    power = np.bincount(cell, weights=w, minlength=n_c * N_IG)
    ideo = np.zeros((n_c * N_IG, N_SLOT), dtype=np.float64)
    np.add.at(ideo, cell, share[ok] * w[:, None])
    ideo = np.divide(ideo, power[:, None], out=np.zeros_like(ideo), where=power[:, None] > 0)
    d["ig_power"] = power.reshape(n_c, N_IG)
    d["ig_ideo"] = ideo.reshape(n_c, N_IG, N_SLOT)


def step_week(state) -> list[dict]:
    """The weekly update (engine, after stage 8). Applies this tick's ledger exactly once per week."""
    d = state.pol21
    if not d:
        return []
    week = int(state.current_week)
    if int(d["last_week"]) >= week:
        return []  # already applied this week: never process the same ledger twice
    led = _moves.current(state)
    if led is None or int(led.week) != week or led.start_key is None:
        raise Pol21Error("이번 주 인구 이동 원장(버킷 키 포함)이 없어 정치 런타임을 갱신할 수 없습니다")
    _extend_table(d, state)
    table = d["region_uid"]
    n_b = table.shape[0] * N_PROF
    share = d["share"].reshape(-1, N_SLOT)

    # 1) bucket populations at the start of the tick, from the ledger's own start frame
    sb0 = bucket_index(table, led.start_key)
    size0 = led.frame_start_size.astype(np.int64)
    ok0 = (sb0 >= 0) & (size0 > 0)
    N = np.bincount(sb0[ok0], weights=size0[ok0], minlength=n_b).astype(np.int64)
    # 2) the real moves, in the order they happened
    a = led.recorded()
    bad = _replay(a["kind"].astype(np.int64), bucket_index(table, a["src_key"]), bucket_index(table, a["dst_key"]),
                  a["n"].astype(np.int64), share, N, _moves.BIRTH, _moves.DEATH, _moves.HOLD, _moves.REGION_SPLIT,
                  _moves.REGION_MOVE, _moves.HIRE, _moves.MIGRATION)
    # 3) the result must be the actual population of every bucket: checked, never normalised away
    n_actual = actual_bucket_population(state, table)
    errors: list[str] = []
    if bad:
        errors.append(f"원장 항목 {int(bad)}개가 버킷 인구보다 많은 인원을 옮겼습니다")
    diff = np.nonzero(N != n_actual)[0]
    for q in diff[:5].tolist():
        errors.append(f"버킷 {int(table[q // N_PROF])}/{PROF_NAME_BY_ID[q % N_PROF]}: 원장 {int(N[q])}명, 실제 {int(n_actual[q])}명")
    if diff.size > 5:
        errors.append(f"그 밖에 {int(diff.size - 5)}개 버킷 불일치")
    _neutral(share, np.nonzero(n_actual == 0)[0])

    # 4) frozen inputs, 5) spread on this week's quarter of the regions
    inp = _bucket_inputs(state, table, n_actual)
    pi = _participation(inp)
    lam = _lambda(inp)
    U = _utility(inp)
    owner = inp["owner"]
    avail = d["available"]
    cand = np.zeros((n_b, N_IDEO), dtype=bool)
    has_owner = (owner >= 0) & (owner < avail.shape[0])
    cand[has_owner] = avail[owner[has_owner]]
    cand &= U >= float(balance()["spread"]["utility_floor"])
    stagger = int(balance()["spread"]["stagger_weeks"])
    upd = np.repeat((table % stagger) == (week % stagger), N_PROF) & (n_actual > 0)
    changed = np.zeros(n_b, dtype=np.float64)
    s = balance()["spread"]
    _spread(share, n_actual, upd, pi, lam, U, cand, _static()["family_of"], int(_static()["n_family"]),
            float(s["tau"]), float(s["eta"]), changed)
    # 6) interest groups
    d["pi"] = pi.reshape(table.shape[0], N_PROF)
    _aggregate_igs(state, n_actual, inp)
    d["last_week"] = week
    object.__setattr__(state, "_pol21_diag", {"week": week, "errors": errors, "updated_buckets": int(upd.sum()),
                                              "changed_share": float(changed.sum()),
                                              "ledger_rows": int(a["kind"].shape[0])})
    if errors:
        return [{"type": "POL21_LEDGER_MISMATCH", "errors": errors}]
    return []


def diagnostics(state) -> dict:
    return dict(getattr(state, "_pol21_diag", {}) or {})


# --------------------------------------------------------------------------------------------- save / hash / check
_ND_KEYS = ("region_uid", "available", "leader", "ig_power", "ig_ideo", "pi")


def _nd(a: np.ndarray) -> dict:
    a = np.ascontiguousarray(a)
    return {"__ndarray__": True, "dtype": str(a.dtype), "shape": list(a.shape), "data": a.tobytes()}


def _from_nd(raw) -> np.ndarray:
    if not (isinstance(raw, dict) and raw.get("__ndarray__")):
        raise Pol21Error("배열 형식이 아닙니다")
    return np.frombuffer(raw["data"], dtype=np.dtype(raw["dtype"])).reshape(tuple(raw["shape"])).copy()


def encode(state) -> dict:
    """Lossless sparse save: the nonzero float64 entries of every non-empty bucket (empty buckets are the neutral
    sentinel and are not written)."""
    d = state.pol21
    share = d["share"].reshape(-1, N_SLOT)
    n_actual = actual_bucket_population(state, d["region_uid"])
    keep = np.zeros(share.shape, dtype=bool)
    keep[n_actual > 0] = share[n_actual > 0] != 0.0
    flat = np.nonzero(keep.reshape(-1))[0].astype(np.int64)
    out = {"version": int(d["version"]), "last_week": int(d["last_week"]), "initial_source": str(d["initial_source"]),
           "scenario_id": str(d["scenario_id"]),
           "institution_fixture": json.loads(json.dumps(d["institution_fixture"], sort_keys=True)),
           "share_shape": [int(x) for x in d["share"].shape], "share_idx": _nd(flat),
           "share_val": _nd(share.reshape(-1)[flat].astype(np.float64))}
    for k in _ND_KEYS:
        out[k] = _nd(d[k])
    if "bills" in d:
        from game.politics import bills as _bills

        out["bills"] = _bills.encode(d["bills"])
    if "civil" in d:
        from game.politics import civil_transition as _civil  # ETS-M44-CIVIL-TRANSITION (absent = OFF)

        out["civil"] = _civil.encode(d["civil"])
    return out


def decode(raw, state) -> dict:
    if not isinstance(raw, dict):
        raise Pol21Error("정치 런타임 저장 블록 형식이 아닙니다")
    if int(raw.get("version", 0)) != POL21_VERSION:
        raise Pol21Error(f"지원하지 않는 정치 런타임 저장 형식입니다({raw.get('version')!r})")
    d = {"version": POL21_VERSION, "last_week": int(raw["last_week"]), "initial_source": str(raw["initial_source"]),
         "scenario_id": str(raw["scenario_id"]),
         "institution_fixture": json.loads(json.dumps(raw["institution_fixture"], sort_keys=True))}
    for k in _ND_KEYS:
        d[k] = _from_nd(raw[k])
    shape = tuple(int(x) for x in raw["share_shape"])
    if len(shape) != 3 or shape[1:] != (N_PROF, N_SLOT):
        raise Pol21Error(f"이념 분포 크기 {shape}가 맞지 않습니다")
    share = np.zeros(shape, dtype=np.float64)
    flat_share = share.reshape(-1, N_SLOT)
    flat_share[:, NEUTRAL] = 1.0
    idx = _from_nd(raw["share_idx"]).astype(np.int64)
    val = _from_nd(raw["share_val"]).astype(np.float64)
    if idx.shape != val.shape or (idx.size and (idx.min() < 0 or idx.max() >= share.size)):
        raise Pol21Error("이념 분포 희소 항목이 손상되었습니다")
    touched = np.unique(idx // N_SLOT)
    flat_share[touched] = 0.0
    share.reshape(-1)[idx] = val
    d["share"] = share
    if "bills" in raw:
        from game.politics import bills as _bills

        d["bills"] = _bills.decode(raw["bills"])
    if "civil" in raw:
        from game.politics import civil_transition as _civil

        if "bills" not in d:
            raise Pol21Error("정치운동·헌정 블록은 2.1C 법안 블록 없이 쓸 수 없습니다")
        try:
            d["civil"] = _civil.decode(raw["civil"], int(state.current_week))
        except _civil.CivilError as exc:
            raise Pol21Error(str(exc)) from exc
    return d


def hash_update(h, state) -> None:
    d = state.pol21
    h.update(b"pol21")
    h.update(np.asarray([d["version"], d["last_week"]], dtype="<i8").tobytes())
    h.update(str(d["initial_source"]).encode("utf-8"))
    h.update(str(d["scenario_id"]).encode("utf-8"))
    h.update(json.dumps(d["institution_fixture"], sort_keys=True, separators=(",", ":")).encode("utf-8"))
    for k in ("region_uid", "share", "available", "leader", "ig_power", "ig_ideo", "pi"):
        h.update(np.ascontiguousarray(d[k]).tobytes())
    if "bills" in d:
        from game.politics import bills as _bills

        _bills.hash_update(h, d["bills"])
    if "civil" in d:
        from game.politics import civil_transition as _civil

        _civil.hash_update(h, state)


def errors(state) -> list[str]:
    """Save/load validation of the block (empty list = fine or OFF)."""
    d = getattr(state, "pol21", None)
    if not d:
        return []
    out: list[str] = []
    if int(state.pop_model_version) != 2:
        out.append("정치 런타임(2.1B)은 인구 모델 2에서만 쓸 수 있습니다")
    n_c = int(state.country_id.shape[0])
    try:
        table = d["region_uid"]
        if not np.array_equal(table, region_table(state)):
            out.append("정치 런타임의 지역 목록이 상태의 영구 지역 UID와 다릅니다")
        k = table.shape[0]
        expect = {"share": ((k, N_PROF, N_SLOT), np.float64), "pi": ((k, N_PROF), np.float64),
                  "available": ((n_c, N_IDEO), np.bool_), "leader": ((n_c, N_IG), np.int16),
                  "ig_power": ((n_c, N_IG), np.float64), "ig_ideo": ((n_c, N_IG, N_SLOT), np.float64)}
        for name, (shape, dt) in expect.items():
            a = d[name]
            if tuple(a.shape) != shape or a.dtype != dt:
                out.append(f"정치 런타임 {name}: 크기 {tuple(a.shape)}/{a.dtype} (기대 {shape}/{np.dtype(dt)})")
        if out:
            return out
        sh = d["share"]
        if not np.all(np.isfinite(sh)) or (sh < 0).any():
            out.append("이념 분포에 음수나 숫자가 아닌 값이 있습니다")
        elif (np.abs(sh.sum(axis=2) - 1.0) > SHARE_SUM_TOL).any():
            out.append("이념 분포의 합이 1이 아닌 버킷이 있습니다")
        if ((d["leader"] < -1) | (d["leader"] >= N_IDEO)).any():
            out.append("IG 지도자 이념 번호가 범위를 벗어났습니다")
        if str(d["scenario_id"]) != SCENARIO_1836:
            out.append(f"정치 런타임 시나리오 '{d['scenario_id']}'는 1836 격리 실행이 아닙니다")
        fx = d["institution_fixture"]
        uids = {int(u) for u in np.asarray(state.country_uid).tolist()}
        if not isinstance(fx, dict) or set(fx) != {"source", "countries"}:
            out.append("기관 fixture 형식이 아닙니다")
        elif fx["countries"] and not str(fx["source"]).startswith("test_fixture:"):
            out.append("기관 fixture의 출처가 합성 시험 프로필이 아닙니다")
        else:
            for u, row in fx["countries"].items():
                if int(u) not in uids or row.get("rule") not in FIXTURE_RULES:
                    out.append(f"기관 fixture 국가 UID {u}가 없거나 규칙이 잘못되었습니다")
    except (KeyError, AttributeError, TypeError) as exc:
        out.append(f"정치 런타임 저장 블록 항목이 없습니다({exc})")
    if "bills" in d and not out:
        from game.politics import bills as _bills

        out.extend(_bills.errors(state))
    if "civil" in d and not out:
        from game.politics import civil_transition as _civil

        try:
            out.extend(_civil.errors(state))
        except (KeyError, TypeError, ValueError, AttributeError) as exc:
            out.append(f"정치운동·헌정 블록 항목이 손상되었습니다({exc!r})")
    return out


# --------------------------------------------------------------------------------------------- read-only view
@dataclass(frozen=True, slots=True)
class Pol21View:
    """Read-only political runtime view for the UI and the AI (StateSnapshot.pol21)."""

    region_uid: np.ndarray
    share: np.ndarray  # [K, 13, 37]
    participation: np.ndarray  # [K, 13]
    available: np.ndarray  # [C, 36]
    leader: np.ndarray  # [C, 18]
    ig_power: np.ndarray  # [C, 18]
    ig_share: np.ndarray  # [C, 18] power / country total (0 when the total is 0)
    ig_ideo: np.ndarray  # [C, 18, 37]
    country_share: np.ndarray  # [C, 37] population-weighted
    ideology_ids: tuple[str, ...]
    ig_ids: tuple[str, ...]
    initial_source: str
    last_week: int
    input_status: tuple[tuple[str, str, str], ...]
    diagnostics: tuple[str, ...]


def _ro(a: np.ndarray) -> np.ndarray:
    c = np.array(a, copy=True)
    c.setflags(write=False)
    return c


def view(state) -> Pol21View | None:
    d = getattr(state, "pol21", None)
    if not d:
        return None
    power = d["ig_power"]
    tot = power.sum(axis=1, keepdims=True)
    ig_share = np.divide(power, tot, out=np.zeros_like(power), where=tot > 0)
    n_c = int(state.country_id.shape[0])
    table = d["region_uid"]
    n_actual = actual_bucket_population(state, table)
    pos_of = np.searchsorted(table, np.asarray(state.region_uid, dtype=np.int64))
    owner = np.full(table.shape[0], -1, dtype=np.int64)
    owner[pos_of] = state.region_owner_country_id.astype(np.int64)
    own_b = np.repeat(owner, N_PROF)
    ok = (n_actual > 0) & (own_b >= 0) & (own_b < n_c)
    cs = np.zeros((n_c, N_SLOT), dtype=np.float64)
    np.add.at(cs, own_b[ok], d["share"].reshape(-1, N_SLOT)[ok] * n_actual[ok, None].astype(np.float64))
    ctot = cs.sum(axis=1, keepdims=True)
    cs = np.divide(cs, ctot, out=np.zeros_like(cs), where=ctot > 0)
    return Pol21View(
        region_uid=_ro(table), share=_ro(d["share"]), participation=_ro(d["pi"]), available=_ro(d["available"]),
        leader=_ro(d["leader"]), ig_power=_ro(power), ig_share=_ro(ig_share), ig_ideo=_ro(d["ig_ideo"]),
        country_share=_ro(cs), ideology_ids=ideology_ids(), ig_ids=tuple(_static()["ig_ids"]),
        initial_source=str(d["initial_source"]), last_week=int(d["last_week"]), input_status=INPUT_STATUS,
        diagnostics=tuple(diagnostics(state).get("errors", ())),
    )


def scope_countries(state) -> tuple[str, ...]:
    """The countries the runtime covers: every country of the loaded state (1836: the registry's six)."""
    return tuple(state.country_idx_to_code)
