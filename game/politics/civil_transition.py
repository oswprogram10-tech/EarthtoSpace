"""ETS-M44-CIVIL-TRANSITION: non-violent political movements and the legal constitutional transition path
(isolated, OFF by default; design v4.4 8.3.18 / 8.3.29 / 8.3.30 / 8.3.39; rules in
data/politics/civil_transition_m44.json).

The play path, every step on the canonical state and the same rule for the player, the AI and the UI:

    organised demand          a PoliticalMovement of real people: the supporters of an ideology that is actually
                              present in a country (M4-2.1B buckets), with a constitutional demand package taken
                              from the approved preference canon (R1-R4 of A01-A10, pinned like 2.1C bills); its
                              organisation grows with the real organised share, so movements organise at different
                              weeks (never one common date)
    -> accumulated deadlock   DEADLOCK only when ALL of: organised, >= 3 consecutive failed negotiations, and the
                              8.3.29 tension T (T' = .9T + .1 Friction every 4 weeks) at or above .75. No date, no
                              single number and no single failed bill starts it.
    -> legal negotiation      every round the government answers with one of
                              MAINTAIN   keep the current constitution (a failed negotiation, no cost)
                              AGREEMENT  temporary cooperation / crisis government: the demanded slots are frozen
                                         for other amendments, tension pauses, reviewed at expiry; refused when the
                                         demand denies the regime's existence (HARD, 8.3.29)
                              AMENDMENT  a legal constitutional amendment of chosen demanded clauses
                              no answer within the window counts as a failed negotiation
    -> authority / budget /   checked when the answer is accepted: a rule of the current constitution must exist,
       quorum                 the resulting constitution must be governable and valid, the treasury pays the
                              administrative cost to real administrative staff; after the 4-week deliberation the
                              binding legislature votes (2.1C interest-group proxy), INQUORATE is never bypassed;
                              without a binding legislature only a decree executive may enact
    -> implemented or refused apply_constitutional_change: validate -> stage -> post-validate -> one atomic commit
       with the reason        of every clause, or nothing at all. The reason of every refusal / failure is kept.
    -> record, save / resume  one ledger, permanent ids, stage machine: a resumed save never implements twice.

What is real and what is synthetic (shown in the view, never filled in):
- The 1836 historical ideology distribution is unknown (M4-2.1B: every bucket neutral, no ideology available).
  Without an isolated test profile no movement can form: the country's measure is "unmeasured", not "0 movements".
- With a SYNTHETIC test profile (available ideologies and initial shares), the real 1836 population, regions, laws,
  treasury and interest-group power drive the rest of the path.
- Constitutional (A-group) laws have no economy effect handler (unchanged): an implemented transition changes the
  canonical law table, the next approval procedure, the organisation factor (A10) and the movement; nothing else.

State: ``SimState.pol21["civil"]`` (absent = OFF, so 2.1B/C, 1957, 2035 and every normal save are unchanged). Saved
only inside the experimental envelope version 2 (``experiment_save``), which earlier candidates refuse.
"""

from __future__ import annotations

import copy
import json
import os
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import numpy as np

from game.core.constants import LAW_SLOT_ASSEMBLY, LAW_SLOT_EXECUTIVE, LAW_SLOT_LEGISLATURE, PROF_BUREAUCRAT
from game.politics import bills as _bills
from game.politics import pol21 as _p21
from game.politics.political_preferences import ACTIVE_SUPPORT, reform_stance
from game.politics.registry import allowed_law_values, registry

RULES_PATH = Path(__file__).resolve().parents[2] / "data" / "politics" / "civil_transition_m44.json"
ENV_FLAG = "ETS_M44_CIVIL_TRANSITION"
BLOCK_VERSION = 2  # 2: agreements are records of their own (ETS-M44-CIVIL-FIX); 1 is migrated on load
CONTEXT_KIND = "pol21_civil"
# ETS-M44 local integration: inactive warning candidate, a separate option (OFF unless =1). It only reads; see
# late_expiry_records. Not a decision on how such saves are treated.
ENV_EXPIRY_AUDIT = "ETS_M44_CIVIL_EXPIRY_AUDIT"

# movement status
FORMING, ORGANIZED, AGREEMENT, DEADLOCK = "FORMING", "ORGANIZED", "AGREEMENT", "DEADLOCK"
RESOLVED, DECLINED = "RESOLVED", "DECLINED"
ACTIVE = (FORMING, ORGANIZED, AGREEMENT, DEADLOCK)
MOVEMENT_STATUSES = ACTIVE + (RESOLVED, DECLINED)
STATUS_KO = {FORMING: "조직 중", ORGANIZED: "조직된 요구(정부 응답 대상)", AGREEMENT: "한시 합의(위기 정부) 중",
             DEADLOCK: "정치적 교착", RESOLVED: "요구 해소", DECLINED: "쇠퇴"}

# amendment stage
DELIBERATION, APPROVED, IMPLEMENTED = "DELIBERATION", "APPROVED", "IMPLEMENTED"
INQUORATE, REJECTED, FAILED = "INQUORATE", "REJECTED", "FAILED"
AMENDMENT_ACTIVE = (DELIBERATION, APPROVED)
AMENDMENT_STAGES = AMENDMENT_ACTIVE + (IMPLEMENTED, INQUORATE, REJECTED, FAILED)
STAGE_KO = {DELIBERATION: "심의(4주)", APPROVED: "의결·재가 완료(다음 주 시행)", IMPLEMENTED: "시행",
            INQUORATE: "의결 불성립(정족수 미달)", REJECTED: "부결", FAILED: "시행 실패(무변경)"}

# agreement record status (an agreement outlives its movement: it ends only at its own expiry week)
AGREEMENT_ACTIVE, AGREEMENT_EXPIRED = "ACTIVE", "EXPIRED"
AGREEMENT_STATUSES = (AGREEMENT_ACTIVE, AGREEMENT_EXPIRED)

# responses
MAINTAIN, AGREE, AMEND = "MAINTAIN", "AGREEMENT", "AMENDMENT"
RESPONSES = (MAINTAIN, AGREE, AMEND)
RESPONSE_KO = {MAINTAIN: "현행 유지", AGREE: "한시 합의(위기 정부)", AMEND: "합법 개헌안 제출"}

OK = "OK"
REASON_KO = {
    "CIVIL_OFF": "정치운동·헌정 전환 시험 설정이 꺼져 있습니다",
    "BAD_COUNTRY": "없는 국가입니다",
    "NO_SUCH_MOVEMENT": "그런 정치운동이 없습니다",
    "NOT_OWN": "다른 나라의 정치운동에는 응답할 수 없습니다(자국 정부만 응답)",
    "NOT_AWAITING": "지금은 이 운동에 응답할 차례가 아닙니다(조직 전·이미 응답함·합의 중·해소/쇠퇴)",
    "BAD_RESPONSE": "알 수 없는 대응입니다",
    "BAD_CLAUSES": "개헌 조항은 이 운동의 미해결 요구 중에서 하나 이상 골라야 합니다",
    "AMENDMENT_ACTIVE": "이 나라에 심의 중인 개헌안이 이미 있습니다(한 번에 하나)",
    "FROZEN": "다른 운동과의 한시 합의로 동결된 헌정 조항입니다(합의 만료 주 전 변경 불가, 운동이 쇠퇴해도 유지)",
    "AMENDMENT_CONFLICT": "심의 중이거나 의결된 개헌안이 이 합의가 동결할 조항을 다루고 있어 합의를 맺을 수 없습니다"
                          "(개헌안이 끝난 뒤 다시 응답)",
    "RESUBMIT_COOLDOWN": "부결·의결 불성립·시행 실패 뒤 26주 동안 같은 조항 묶음을 다시 제출할 수 없습니다",
    "AUTHORITY_CHANGED": "의결 뒤 승인 규칙(행정부·입법기관)이 바뀌어 그 의결로는 시행할 수 없습니다",
    "AUTHORITY_UNDEFINED": "현행 헌정(행정부·입법기관 조합)에 실행 가능한 개헌 승인 규칙이 없습니다",
    "RESULT_UNGOVERNABLE": "개헌 뒤 헌정 조합에 승인 규칙이 없습니다(예: 입법기관 없는 의회·대통령 행정부)",
    "RESULT_INVALID": "개헌 뒤 법률 표가 등록부 검증을 통과하지 못합니다",
    "PREF_SOURCE_MISSING": "운동 형성 때 고정한 선호 원천이 없어 의결을 판정할 수 없습니다",
    "BUDGET": "국고가 행정 비용보다 적습니다",
    "NO_ADMIN_STAFF": "행정 비용을 받을 실제 행정 인력(관료 인구)이 없습니다",
    "HARD_EXISTENCE": "요구가 현 체제의 존립(정부 형태)을 부정해 한시 합의를 맺을 수 없습니다(8.3.29 HARD)",
}
UNMEASURED_NO_IDEOLOGY = ("미측정: 실제 1836 이념 분포 자료가 없어(전부 중립·발현 미구현) 운동 형성을 판정할 수 "
                          "없습니다")


class CivilError(ValueError):
    """A rules file or saved block that cannot be used; str() is a Korean reason."""


# ------------------------------------------------------------------------------------------------ rules
@lru_cache(maxsize=1)
def rules() -> dict:
    doc = json.loads(RULES_PATH.read_text(encoding="utf-8"))
    reg = registry()
    for k in ("scope_categories", "core_categories", "soft_categories", "hard_existence_categories"):
        for cat in doc[k]:
            reg.category(cat)  # KeyError on an unknown category
    if set(doc["core_categories"]) | set(doc["soft_categories"]) != set(doc["scope_categories"]) or \
            set(doc["core_categories"]) & set(doc["soft_categories"]):
        raise CivilError("핵심·부차 범주가 개헌 범위와 맞지 않습니다")
    a03 = {o.id for o in reg.category(LAW_SLOT_LEGISLATURE).options}
    a02 = {o.id for o in reg.category(LAW_SLOT_EXECUTIVE).options}
    a10 = {o.id for o in reg.category(LAW_SLOT_ASSEMBLY).options}
    ap = doc["approval"]
    if set(ap["legislatures"]) != a03 or not set(ap["decree_executives"]) <= a02:
        raise CivilError("승인 규칙 표가 등록부 A02/A03 선택지와 다릅니다")
    mv = doc["movement"]
    if not (float(mv["full_organization_share"]) > 0.0 and int(mv["organize_weeks"]) > 0):
        raise CivilError("조직화 기준 점유율과 주 수는 0보다 커야 합니다")
    if set(k for k in doc["assembly_organization"] if k != "note") != a10:
        raise CivilError("조직화 계수 표가 등록부 A10 선택지와 다릅니다")
    return doc


def _scope() -> list:
    reg = registry()
    return [reg.category(c) for c in rules()["scope_categories"]]


def _is_core(cat_id: str) -> bool:
    return cat_id in rules()["core_categories"]


def is_on(state) -> bool:
    d = getattr(state, "pol21", None)
    return bool(d) and "civil" in d


def env_requested() -> bool:
    return os.environ.get(ENV_FLAG, "") == "1"


def enable(state) -> None:
    """Switch on for an opted-in 2.1B/C 1836 run (the block lives inside pol21; OFF = absent)."""
    if not getattr(state, "pol21", None) or "bills" not in state.pol21:
        raise CivilError("정치운동·헌정 전환은 2.1B/C 정치 실험(1836)이 켜진 상태에서만 쓸 수 있습니다")
    rules()
    state.pol21["civil"] = {"version": BLOCK_VERSION, "next_movement_id": 1, "next_amendment_id": 1,
                            "next_agreement_id": 1, "movements": [], "amendments": [], "agreements": [],
                            "ledger": [], "cooldown": [], "processed_week": -1}


def _block(state) -> dict:
    return state.pol21["civil"]


def _log(block: dict, week: int, kind: str, mid: int, aid: int, event: str, detail: dict | None = None) -> None:
    block["ledger"].append({"seq": len(block["ledger"]) + 1, "week": int(week), "movement_id": int(mid),
                            "amendment_id": int(aid), "event": event, "detail": _plain(detail or {})})


def _plain(x):
    return json.loads(json.dumps(x, sort_keys=True))


# ------------------------------------------------------------------------------------------------ constitution
def _opt_id(state, c: int, slot: int) -> str:
    o = registry().option_at(slot, int(state.country_laws[c, slot]))
    return o.id if o is not None else ""


def approval_rule_for(a02: str, a03: str) -> dict | None:
    """The executable test rule of a constitution (A02 executive x A03 legislature), or None (no rule)."""
    ap = rules()["approval"]
    leg = ap["legislatures"].get(a03)
    if leg is None:
        return None
    if leg["binding"]:
        return {"kind": "vote", "bodies": int(leg["bodies"]), "quorum": float(ap["quorum"]),
                "majority": float(ap["constitutional_majority"]), "a02": a02, "a03": a03}
    if a02 in ap["decree_executives"]:
        return {"kind": "decree", "bodies": 0, "advisory": bool(leg["advisory"]), "quorum": float(ap["quorum"]),
                "majority": float(ap["constitutional_majority"]), "a02": a02, "a03": a03}
    return None


def approval_rule(state, c: int, laws: np.ndarray | None = None) -> dict | None:
    lw = state.country_laws if laws is None else laws
    reg = registry()

    def oid(slot):
        o = reg.option_at(slot, int(lw[c, slot]))
        return o.id if o is not None else ""

    return approval_rule_for(oid(LAW_SLOT_EXECUTIVE), oid(LAW_SLOT_LEGISLATURE))


def rule_text(rule: dict | None) -> str:
    if rule is None:
        return "실행 가능한 승인 규칙 없음"
    if rule["kind"] == "vote":
        n = "양원 각각" if rule["bodies"] == 2 else "입법기관"
        return (f"{n} 의결(이해집단 대리 의결, 입장 표명 세력 ≥ {rule['quorum']:.0%} 정족수, 찬성 ≥ "
                f"{rule['majority']:.1%}){' — 원별 구성 미구현으로 두 원이 같은 대리 의결' if rule['bodies'] == 2 else ''}")
    return "행정부 칙령(입법기관 구속 의결 없음" + (", 자문기관 대리 의결은 기록만" if rule.get("advisory") else "") + ")"


def _final_laws(state, c: int, clauses: list) -> np.ndarray:
    staged = state.country_laws.copy()
    for cl in clauses:
        staged[c, int(cl["slot"])] = np.int16(int(cl["value"]))
    return staged


# extra post-validation hooks (failure injection in tests): fn(trial_state, country, clauses) -> str | None
_post_checks: list = []


def apply_constitutional_change(state, c: int, clauses: list) -> tuple[bool, str]:
    """8.3.39 common path: validate input -> stage every clause -> post-validate the final state -> one atomic
    commit. On any failure the canonical law table is not touched at all."""
    if not (0 <= c < int(state.country_id.shape[0])):
        return False, "개헌 국가를 찾을 수 없습니다"
    slots = [int(cl["slot"]) for cl in clauses]
    if not clauses or len(set(slots)) != len(slots):
        return False, "개헌 조항이 비었거나 같은 칸이 두 번 있습니다"
    for cl in clauses:
        if int(state.country_laws[c, int(cl["slot"])]) != int(cl["from_value"]):
            return False, f"제출 뒤 현행 {cl['category']}가 바뀌었습니다(새 개헌안으로 다시 제출)"
        if int(cl["value"]) not in allowed_law_values(int(cl["slot"])):
            return False, f"{cl['category']}: 둘 수 없는 값"
    staged = _final_laws(state, c, clauses)
    trial = copy.copy(state)  # shallow: only the law table differs
    trial.country_laws = staged
    from game.politics.registry import politics_errors

    errs = politics_errors(trial)
    if errs:
        return False, "등록부 검증 실패: " + "; ".join(errs[:2])
    if approval_rule(trial, c) is None:
        return False, REASON_KO["RESULT_UNGOVERNABLE"]
    for fn in list(_post_checks):
        why = fn(trial, c, clauses)
        if why:
            return False, str(why)
    idx = np.asarray(slots, dtype=np.int64)
    state.country_laws[c, idx] = staged[c, idx]  # commit: every clause in one assignment, after every check
    return True, ""


# ------------------------------------------------------------------------------------------------ measurement
def _buckets(state) -> dict:
    """Bucket populations, owners and pol21 shares of this week (read-only views)."""
    d = state.pol21
    table = d["region_uid"]
    R = int(table.shape[0])
    n_actual = _p21.actual_bucket_population(state, table).reshape(R, _p21.N_PROF).astype(np.float64)
    pos_of = np.searchsorted(table, np.asarray(state.region_uid, dtype=np.int64))
    owner = np.full(R, -1, dtype=np.int64)
    owner[pos_of] = state.region_owner_country_id.astype(np.int64)
    n_b = R * _p21.N_PROF
    b = _p21.pop_buckets(state, table)
    size = state.pop_size.astype(np.float64)
    ok = (b >= 0) & (size > 0)
    rad = np.bincount(b[ok], weights=size[ok] * state.pop_radical_ratio.astype(np.float64)[ok], minlength=n_b)
    nflat = n_actual.reshape(-1)
    rad = np.divide(rad, nflat, out=np.zeros(n_b), where=nflat > 0).reshape(R, _p21.N_PROF)
    return {"table": table, "N": n_actual, "owner": owner, "share": d["share"], "pi": d["pi"], "rad": rad}


def _org_factor(state, c: int) -> float:
    return float(rules()["assembly_organization"].get(_opt_id(state, c, LAW_SLOT_ASSEMBLY), 0.0))


def _measure(state, bk: dict, c: int, i: int) -> dict:
    rows = bk["owner"] == c
    N = bk["N"][rows]
    s = bk["share"][rows][:, :, i]
    pop = float(N.sum())
    sup_b = N * s
    sup = float(sup_b.sum())
    org = float((sup_b * bk["pi"][rows]).sum()) * _org_factor(state, c)
    rad = float((sup_b * bk["rad"][rows]).sum() / sup) if sup > 0 else 0.0
    per_region = sup_b.sum(axis=1)
    uids = bk["table"][rows]
    order = sorted(range(per_region.shape[0]), key=lambda k: (-float(per_region[k]), int(uids[k])))
    top = [[int(uids[k]), int(round(float(per_region[k])))] for k in order[:5] if per_region[k] > 0]
    return {"population": int(round(pop)), "supporters": int(round(sup)), "organized": int(round(org)),
            "supporter_share": sup / pop if pop > 0 else 0.0, "organized_share": org / pop if pop > 0 else 0.0,
            "radicalism": rad, "regions_with_supporters": int((per_region > 0).sum()), "top_regions": top}


def _demand_package(state, c: int, i: int, src) -> list:
    """For each constitutional category in scope: the ideology's first choice (R1-R3: valid, highest score, ties by
    canonical order) when it differs from the current law and the change is active support (R4)."""
    out = []
    for cat in _scope():
        cur = registry().option_at(int(cat.slot), int(state.country_laws[c, cat.slot]))
        best, best_s = None, None
        for o in cat.options:
            j = src.law_col.get(o.id)
            if j is None or not bool(src.valid[i, j]):
                continue
            sc = float(src.score[i, j])
            if best is None or sc > best_s:
                best, best_s = o, sc
        if best is None or cur is None or best.id == cur.id:
            continue
        jc = src.law_col.get(cur.id)
        cs, cv = (float(src.score[i, jc]), bool(src.valid[i, jc])) if jc is not None else (0.0, False)
        _ds, kind = reform_stance(best_s, True, cs, cv)
        if kind != ACTIVE_SUPPORT:
            continue
        out.append({"category": cat.id, "slot": int(cat.slot), "value": int(best.value), "law_id": best.id,
                    "core": _is_core(cat.id)})
    return out


def _unresolved(state, m: dict) -> list:
    c = int(m["country"])
    return [cl for cl in m["package"] if int(state.country_laws[c, int(cl["slot"])]) != int(cl["value"])]


def package_vote(state, c: int, clauses: list, src) -> dict:
    """The 2.1C interest-group proxy vote on a package of clauses (sum of each IG's R4 stances over the clauses,
    power-weighted). Not seats; no number invented beyond the test rule's quorum and majority."""
    n_ig = _p21.N_IG
    stance = [None] * n_ig
    weight = [0.0] * n_ig
    names = [""] * n_ig
    for cl in clauses:
        cur = registry().option_at(int(cl["slot"]), int(state.country_laws[c, int(cl["slot"])]))
        for g, p in enumerate(_bills.ig_positions(state, c, cl["law_id"], cur.id if cur else "", src)):
            weight[g], names[g] = p["weight"], p["ig"]
            if p["stance"] is not None:
                stance[g] = (stance[g] or 0.0) + float(p["stance"])
    yes = float(sum(w for w, s in zip(weight, stance) if s is not None and s > 0))
    no = float(sum(w for w, s in zip(weight, stance) if s is not None and s < 0))
    return {"yes": yes, "no": no, "positioned": yes + no,
            "rows": [{"ig": names[g], "w": weight[g], "s": stance[g]} for g in range(n_ig) if weight[g] > 0]}


def vote_text(vote: dict, rule: dict | None = None) -> str:
    """One wording for the UI, the ledger and results. 'No position' (nobody took a stance: inquorate) is never
    shown like '100% against' (everybody positioned took a stance against)."""
    pos = float(vote["positioned"])
    if pos <= 0.0:
        out = "입장 표명 없음(찬성 0 · 반대 0, 어느 이해집단도 입장을 내지 않음)"
    else:
        out = (f"입장 표명 세력 {pos:.1%} 중 찬성 {vote['yes'] / pos:.1%} · 반대 {vote['no'] / pos:.1%}"
               f" (전체 세력 대비 찬성 {vote['yes']:.1%} · 반대 {vote['no']:.1%})")
    if rule is not None:
        out += f" — 기준: 정족수 {rule['quorum']:.0%}, 찬성 {rule['majority']:.1%}"
    return out


def _judge(vote: dict, rule: dict) -> str:
    if vote["positioned"] < rule["quorum"]:
        return INQUORATE
    return APPROVED if vote["yes"] / vote["positioned"] >= rule["majority"] - 1e-12 else REJECTED


def _friction(state, m: dict, src) -> dict:
    """8.3.29 Friction of the unresolved demand, with its inputs (d, its source, D_core, D_soft)."""
    tn = rules()["tension"]["friction"]
    pkg = m["package"]
    unres = {int(cl["slot"]) for cl in _unresolved(state, m)}
    core = [cl for cl in pkg if cl["core"]]
    soft = [cl for cl in pkg if not cl["core"]]
    Dc = (sum(1 for cl in core if int(cl["slot"]) in unres) / len(core)) if core else 0.0
    Ds = (sum(1 for cl in soft if int(cl["slot"]) in unres) / len(soft)) if soft else 0.0
    c = int(m["country"])
    ireg = _p21._static()["reg"]
    i = _p21.ideology_ids().index(m["ideology"])
    vi, vv = ireg.vectors[i].astype(np.float64), ireg.vector_valid[i]
    d_val, d_src = None, "fallback_unresolved_share"
    clauses = _unresolved(state, m)
    if clauses and src is not None:
        vote = package_vote(state, c, clauses, src)
        opp = [r for r in vote["rows"] if r["s"] is not None and r["s"] < 0]
        if opp:
            igs = _p21._static()["ig_ids"]
            num = np.zeros(vi.shape[0])
            den = np.zeros(vi.shape[0])
            for r in opp:
                g = igs.index(r["ig"])
                p = state.pol21["ig_ideo"][c, g, :_p21.N_IDEO]
                w = r["w"] * p[:, None] * ireg.vector_valid
                num += (w * ireg.vectors.astype(np.float64)).sum(axis=0)
                den += w.sum(axis=0)
            common = vv & (den > 0)
            if common.any():
                m_vec = num[common] / den[common]
                d_val = float(np.abs(vi[common] - m_vec).sum() / (4.0 * common.sum()))
                d_src = "ideology_distance"
    if d_val is None:
        d_val = (len(unres) / len(pkg)) if pkg else 0.0
    f = float(np.clip(tn["base"] + tn["d"] * d_val + tn["core"] * Dc + tn["soft"] * Ds, 0.0, 1.0))
    return {"friction": f, "d": d_val, "d_source": d_src, "D_core": Dc, "D_soft": Ds}


# ------------------------------------------------------------------------------------------------ cost
def _admin_staff(state, c: int) -> np.ndarray:
    n_p = int(state.pop_id.shape[0])
    if n_p == 0:
        return np.zeros(0, dtype=np.int64)
    own = state.region_owner_country_id[state.pop_region_id.astype(np.int64)]
    return np.nonzero((own == c) & (state.pop_profession == PROF_BUREAUCRAT) & (state.pop_size > 0))[0]


def _pay(state, c: int, amount: float) -> None:
    """Treasury -> the country's real administrative staff (by size). Money moves; the sum is unchanged."""
    if amount <= 0:
        return
    rows = _admin_staff(state, c)
    w = state.pop_size[rows].astype(np.float64)
    part = amount * w / w.sum()
    part[-1] = amount - float(part[:-1].sum())  # the last row takes the rounding remainder: exact total
    state.country_treasury[c] -= amount
    np.add.at(state.pop_cash, rows, part)


# ------------------------------------------------------------------------------------------------ checks
def _movement(block: dict, mid: int) -> dict | None:
    for m in block["movements"]:
        if int(m["id"]) == int(mid):
            return m
    return None


def _active_amendment(block: dict, c: int) -> dict | None:
    for a in block["amendments"]:
        if int(a["country"]) == c and a["stage"] in AMENDMENT_ACTIVE:
            return a
    return None


def freezing_agreement(block: dict, c: int, slots, week: int, except_mid: int) -> dict | None:
    """THE freeze rule, used at submission, before the vote and before the implementation: the first agreement of
    country ``c`` (id order) in force at ``week`` (agreed week <= week < expiry week, whatever happened to its
    movement since) that freezes one of ``slots`` and was made with another movement than ``except_mid``."""
    want = {int(x) for x in slots}
    for g in sorted(block["agreements"], key=lambda x: int(x["id"])):
        if int(g["country"]) != c or int(g["movement_id"]) == int(except_mid):
            continue
        if int(g["week"]) <= week < int(g["until"]) and want & {int(x) for x in g["slots"]}:
            return g
    return None


def _conflicting_amendment(block: dict, c: int, slots) -> dict | None:
    """A pending (deliberation / approved) amendment of country ``c`` touching one of ``slots``."""
    want = {int(x) for x in slots}
    a = _active_amendment(block, c)
    if a is not None and want & {int(cl["slot"]) for cl in a["clauses"]}:
        return a
    return None


def _cooldown_until(block: dict, c: int, slots: list) -> int:
    best = -1
    key = sorted(int(s) for s in slots)
    for cc, ks, until in block["cooldown"]:
        if int(cc) == c and sorted(ks) == key:
            best = max(best, int(until))
    return best


def _cost(resp: str) -> float:
    return float(rules()["cost"][{MAINTAIN: "maintain", AGREE: "agreement", AMEND: "amendment"}[resp]])


def response_block(state, c: int, mid: int, resp: str, cat_ids=None) -> tuple[str, list]:
    """(code, clauses) for the government of country ``c`` answering movement ``mid``. OK = accepted. The engine
    applies commands with exactly this; the view gives the same codes to the UI and the AI."""
    if not is_on(state):
        return "CIVIL_OFF", []
    if not (0 <= c < int(state.country_id.shape[0])):
        return "BAD_COUNTRY", []
    if resp not in RESPONSES:
        return "BAD_RESPONSE", []
    block = _block(state)
    m = _movement(block, mid)
    if m is None:
        return "NO_SUCH_MOVEMENT", []
    if int(m["country"]) != c or int(state.country_uid[c]) != int(m["country_uid"]):
        return "NOT_OWN", []
    if m["status"] not in (ORGANIZED, DEADLOCK) or not m["awaiting"]:
        return "NOT_AWAITING", []
    unres = _unresolved(state, m)
    clauses: list = []
    if resp == AMEND:
        want = [cl["category"] for cl in unres] if cat_ids is None else list(cat_ids)
        by = {cl["category"]: cl for cl in unres}
        if not want or len(set(want)) != len(want) or any(k not in by for k in want):
            return "BAD_CLAUSES", []
        clauses = [dict(by[k], from_value=int(state.country_laws[c, int(by[k]["slot"])])) for k in sorted(
            want, key=lambda k: int(by[k]["slot"]))]
        if _active_amendment(block, c) is not None:
            return "AMENDMENT_ACTIVE", clauses
        if freezing_agreement(block, c, [cl["slot"] for cl in clauses], int(state.current_week), mid) is not None:
            return "FROZEN", clauses
        if _cooldown_until(block, c, [cl["slot"] for cl in clauses]) > int(state.current_week):
            return "RESUBMIT_COOLDOWN", clauses
        if approval_rule(state, c) is None:
            return "AUTHORITY_UNDEFINED", clauses
        staged = _final_laws(state, c, clauses)
        trial = copy.copy(state)
        trial.country_laws = staged
        from game.politics.registry import politics_errors

        if politics_errors(trial):
            return "RESULT_INVALID", clauses
        if approval_rule(trial, c) is None:
            return "RESULT_UNGOVERNABLE", clauses
        if _bills.source_for_pin(m["pref"])[0] is None:
            return "PREF_SOURCE_MISSING", clauses
    if resp == AGREE:
        hard = set(rules()["hard_existence_categories"])
        if any(cl["category"] in hard for cl in unres):
            return "HARD_EXISTENCE", []
        if _conflicting_amendment(block, c, [cl["slot"] for cl in m["package"]]) is not None:
            return "AMENDMENT_CONFLICT", []
    cost = _cost(resp)
    if cost > 0:
        if float(state.country_treasury[c]) < cost:
            return "BUDGET", clauses
        if _admin_staff(state, c).size == 0:
            return "NO_ADMIN_STAFF", clauses
    return OK, clauses


# ------------------------------------------------------------------------------------------------ commands
def respond(state, c: int, mid: int, resp: str, cat_ids=None) -> tuple[str, list[dict]]:
    """Apply a government answer (player or AI, the same path). A refusal changes nothing."""
    code, clauses = response_block(state, c, mid, resp, cat_ids)
    if code != OK:
        return code, []
    block = _block(state)
    m = _movement(block, mid)
    week = int(state.current_week)
    win = int(rules()["response"]["window_weeks"])
    cost = _cost(resp)
    _pay(state, c, cost)
    m["awaiting"] = False
    m["last_response"] = {"week": week, "response": resp, "cost": cost}
    ev: list[dict] = [{"type": "CIVIL_RESPONSE", "country_id": c, "movement_id": int(mid), "response": resp,
                       "cost": cost}]
    if resp == MAINTAIN:
        m["failures"] = int(m["failures"]) + 1
        m["failures_total"] = int(m["failures_total"]) + 1
        m["next_round_week"] = week + win
        _log(block, week, "m", mid, 0, "RESPONSE_MAINTAIN", {"failures": m["failures"], "cost": cost})
    elif resp == AGREE:
        until = week + int(rules()["response"]["agreement_weeks"])
        m["status"], m["agreement_until"], m["failures"] = AGREEMENT, until, 0
        m["next_round_week"] = -1
        gid = int(block["next_agreement_id"])
        block["next_agreement_id"] = gid + 1
        block["agreements"].append({"id": gid, "movement_id": int(mid), "country": int(c),
                                    "country_uid": int(state.country_uid[c]), "week": week, "until": until,
                                    "slots": sorted(int(cl["slot"]) for cl in m["package"]),
                                    "categories": [cl["category"] for cl in m["package"]],
                                    "status": AGREEMENT_ACTIVE})
        m["agreement_id"] = gid
        _log(block, week, "m", mid, 0, "RESPONSE_AGREEMENT",
             {"agreement_id": gid, "until": until, "frozen": [cl["category"] for cl in m["package"]], "cost": cost})
        ev.append({"type": "CIVIL_AGREEMENT", "country_id": c, "movement_id": int(mid), "until": until,
                   "agreement_id": gid})
    else:
        aid = int(block["next_amendment_id"])
        block["next_amendment_id"] = aid + 1
        rule = approval_rule(state, c)
        a = {"id": aid, "movement_id": int(mid), "country": int(c), "country_uid": int(state.country_uid[c]),
             "clauses": clauses, "stage": DELIBERATION, "submitted_week": week, "stage_week": week, "progress": 0,
             "rule": rule, "pref": dict(m["pref"]), "vote": None, "cost": cost, "result": "", "paused": ""}
        block["amendments"].append(a)
        m["next_round_week"] = -1
        _log(block, week, "a", mid, aid, "AMENDMENT_SUBMITTED",
             {"clauses": [cl["law_id"] for cl in clauses], "rule": rule_text(rule), "cost": cost})
        ev.append({"type": "CIVIL_AMENDMENT_SUBMITTED", "country_id": c, "movement_id": int(mid),
                   "amendment_id": aid})
    return OK, ev


# ------------------------------------------------------------------------------------------------ weekly
def _new_round(m: dict, week: int) -> None:
    m["awaiting"] = True
    m["round"] = int(m["round"]) + 1
    m["deadline_week"] = week + int(rules()["response"]["window_weeks"])
    m["next_round_week"] = -1


def _advance_amendments(state, block: dict, week: int, events: list) -> None:
    delib = int(rules()["response"]["deliberation_weeks"])
    cool = int(rules()["response"]["resubmit_cooldown_weeks"])
    win = int(rules()["response"]["window_weeks"])
    for a in sorted(block["amendments"], key=lambda x: int(x["id"])):
        aid, mid, c = int(a["id"]), int(a["movement_id"]), int(a["country"])
        m = _movement(block, mid)
        if a["stage"] == DELIBERATION and int(a["stage_week"]) < week:
            a["progress"] = min(int(a["progress"]) + 1, delib)
            if a["progress"] < delib:
                continue
            src, why, _found = _bills.pin_status(a["pref"])
            if src is None:
                if a["paused"] != why:
                    a["paused"] = why
                    _log(block, week, "a", mid, aid, "VOTE_PAUSED", {"reason": why})
                continue  # nothing decided, nothing counted
            if a["paused"]:
                _log(block, week, "a", mid, aid, "VOTE_RESUMED", {"after": a["paused"]})
                a["paused"] = ""
            if _refuse_frozen(block, a, week, events, win, cool, "VOTE"):
                continue  # the single freeze rule, again on the day of the vote: no vote, no cost, no law
            rule = approval_rule(state, c)  # the constitution in force on the day of the vote
            if rule is None:
                _fail(block, m, a, week, win, cool, events, "AUTHORITY_UNDEFINED", REASON_KO["AUTHORITY_UNDEFINED"])
                continue
            vote = package_vote(state, c, a["clauses"], src)
            if rule["kind"] == "vote":
                outcome = _judge(vote, rule)
            else:
                outcome = APPROVED  # decree of the executive that submitted it; an advisory vote is only recorded
            a["rule"] = rule
            a["vote"] = {"kind": rule["kind"], "yes": vote["yes"], "no": vote["no"], "positioned": vote["positioned"],
                         "quorum": rule["quorum"], "majority": rule["majority"], "bodies": rule["bodies"],
                         "outcome": outcome, "binding": rule["kind"] == "vote"}
            _log(block, week, "a", mid, aid, "VOTE", dict(a["vote"]))
            events.append({"type": "CIVIL_AMENDMENT_VOTE", "country_id": c, "amendment_id": aid, "outcome": outcome})
            a["stage_week"] = week
            if outcome == APPROVED:
                a["stage"] = APPROVED
            else:
                a["stage"] = outcome
                a["result"] = (("정족수 미달: " if outcome == INQUORATE else "부결: ") + vote_text(vote, rule))
                _after_failure(block, m, a, week, win, cool, events, outcome)
            continue
        if a["stage"] == APPROVED and int(a["stage_week"]) < week:
            if _refuse_frozen(block, a, week, events, win, cool, "IMPLEMENTATION"):
                continue  # the single freeze rule, again before the commit: nothing changes
            now = approval_rule(state, c) if 0 <= c < int(state.country_id.shape[0]) else None
            if not _same_authority(now, a.get("rule")):
                _fail(block, m, a, week, win, cool, events, "AUTHORITY_CHANGED", REASON_KO["AUTHORITY_CHANGED"],
                      {"approved_by": rule_text(a.get("rule")), "now": rule_text(now),
                       "approved_under": [(a.get("rule") or {}).get(k, "") for k in ("a02", "a03")],
                       "now_under": [_opt_id(state, c, s) for s in (LAW_SLOT_EXECUTIVE, LAW_SLOT_LEGISLATURE)]
                       if now is not None else []})
                continue
            ok, why = (False, "개헌 국가의 영구 UID가 다릅니다") if (
                not (0 <= c < int(state.country_id.shape[0])) or int(state.country_uid[c]) != int(a["country_uid"])
            ) else apply_constitutional_change(state, c, a["clauses"])
            a["stage_week"] = week
            if ok:
                a["stage"], a["result"] = IMPLEMENTED, "시행"
                _log(block, week, "a", mid, aid, "IMPLEMENTED",
                     {"clauses": [[cl["category"], cl["law_id"]] for cl in a["clauses"]],
                      "new_rule": rule_text(approval_rule(state, c))})
                events.append({"type": "CIVIL_AMENDMENT_IMPLEMENTED", "country_id": c, "amendment_id": aid})
                if m is not None and m["status"] in ACTIVE:
                    m["failures"] = 0
                    if m["status"] != AGREEMENT:
                        m["next_round_week"] = week + win
            else:
                _fail(block, m, a, week, win, cool, events, "IMPLEMENTATION_FAILED", why)


def _same_authority(now: dict | None, then: dict | None) -> bool:
    """The approval rule in force is still the one the amendment was approved under."""
    keys = ("kind", "a02", "a03", "bodies", "quorum", "majority")
    return now is not None and then is not None and all(now.get(k) == then.get(k) for k in keys)


def _refuse_frozen(block, a, week, events, win, cool, when: str) -> bool:
    c, mid = int(a["country"]), int(a["movement_id"])
    g = freezing_agreement(block, c, [cl["slot"] for cl in a["clauses"]], week, mid)
    if g is None:
        return False
    m = _movement(block, mid)
    _fail(block, m, a, week, win, cool, events, "FROZEN", f"{REASON_KO['FROZEN']} — 합의 #{g['id']}, 만료 {g['until']}주",
          {"when": when, "agreement_id": int(g["id"]), "until": int(g["until"]),
           "frozen": [cl["category"] for cl in a["clauses"] if int(cl["slot"]) in {int(x) for x in g["slots"]}]})
    return True


def _fail(block, m, a, week, win, cool, events, code: str, why: str, extra: dict | None = None) -> None:
    """An amendment that cannot be voted or implemented: FAILED with its reason, nothing else changes (no cost, no
    law). Like a rejection it counts as a failed negotiation and starts the 26-week resubmission limit."""
    a["stage"], a["stage_week"], a["result"] = FAILED, week, why
    _log(block, week, "a", int(a["movement_id"]), int(a["id"]), "AMENDMENT_FAILED",
         dict({"reason": code, "text": why}, **(extra or {})))
    _after_failure(block, m, a, week, win, cool, events, code)


def _after_failure(block, m, a, week, win, cool, events, code) -> None:
    """Every failed amendment (rejected, inquorate, failed before the vote or before the commit): the same
    26-week resubmission limit on the same clause set, and one failed negotiation for an active movement."""
    events.append({"type": "CIVIL_AMENDMENT_FAILED", "country_id": int(a["country"]), "amendment_id": int(a["id"]),
                   "reason": code})
    block["cooldown"].append([int(a["country"]), sorted(int(cl["slot"]) for cl in a["clauses"]), week + cool])
    block["cooldown"].sort()
    if m is None or m["status"] not in ACTIVE:
        return
    m["failures"] = int(m["failures"]) + 1
    m["failures_total"] = int(m["failures_total"]) + 1
    if m["status"] != AGREEMENT:
        m["next_round_week"] = week + win


def _scan_movements(state, block: dict, week: int, events: list) -> None:
    mv = rules()["movement"]
    bk = _buckets(state)
    avail = state.pol21["available"]
    n_c = int(state.country_id.shape[0])
    src = _bills.pref_source()
    by_key = {(int(m["country"]), m["ideology"]): m for m in block["movements"] if m["status"] in ACTIVE}
    ids = _p21.ideology_ids()
    for c in range(n_c):
        for i in np.nonzero(avail[c])[0].tolist():
            key = (c, ids[i])
            if key in by_key:
                continue
            meas = _measure(state, bk, c, i)
            if meas["supporter_share"] < float(mv["min_supporter_share"]) or \
                    meas["organized_share"] < float(mv["min_organized_share"]):
                continue
            pkg = _demand_package(state, c, i, src)
            if not pkg:
                continue
            mid = int(block["next_movement_id"])
            block["next_movement_id"] = mid + 1
            m = {"id": mid, "country": c, "country_uid": int(state.country_uid[c]), "ideology": ids[i],
                 "package": pkg, "pref": src.pin, "status": FORMING, "formed_week": week, "organized_week": -1,
                 "organization": 0.0, "weeks_unmet": 0, "measure": meas, "participating_igs": [], "ig_support": 0.0,
                 "momentum": 0.0, "resources": 0.0, "tension": 0.0, "friction": None, "failures": 0,
                 "failures_total": 0, "awaiting": False, "round": 0, "deadline_week": -1, "next_round_week": -1,
                 "agreement_until": -1, "last_response": None, "deadlock_week": -1, "conditions": {}}
            block["movements"].append(m)
            by_key[key] = m
            _log(block, week, "m", mid, 0, "MOVEMENT_FORMING",
                 {"ideology": ids[i], "demand": [cl["law_id"] for cl in pkg], "supporters": meas["supporters"],
                  "share": meas["supporter_share"]})
            events.append({"type": "CIVIL_MOVEMENT_FORMING", "country_id": c, "movement_id": mid})
    return None


def organization_gain(organized_share: float) -> float:
    """One met week's organisation growth: 1/organize_weeks at full_organization_share or more, less below it."""
    mv = rules()["movement"]
    return min(1.0, float(organized_share) / float(mv["full_organization_share"])) / float(mv["organize_weeks"])


def _update_movement(state, block: dict, m: dict, bk: dict, week: int, events: list) -> None:
    mv, tn = rules()["movement"], rules()["tension"]
    c, mid = int(m["country"]), int(m["id"])
    if int(state.country_uid[c]) != int(m["country_uid"]):
        return
    i = _p21.ideology_ids().index(m["ideology"])
    prev = m["measure"]["organized_share"]
    meas = _measure(state, bk, c, i)
    m["measure"] = meas
    m["momentum"] = meas["organized_share"] - prev
    available = bool(state.pol21["available"][c, i])
    met = (available and meas["supporter_share"] >= float(mv["min_supporter_share"])
           and meas["organized_share"] >= float(mv["min_organized_share"]))
    src, _why = _bills.source_for_pin(m["pref"])
    unres = _unresolved(state, m)
    if src is not None and unres:
        v = package_vote(state, c, unres, src)
        m["participating_igs"] = [[r["ig"], r["w"]] for r in v["rows"] if r["s"] is not None and r["s"] > 0]
        m["ig_support"] = v["yes"]
    if not unres:
        m["status"], m["awaiting"] = RESOLVED, False
        _log(block, week, "m", mid, 0, "MOVEMENT_RESOLVED", {"package": [cl["law_id"] for cl in m["package"]]})
        events.append({"type": "CIVIL_MOVEMENT_RESOLVED", "country_id": c, "movement_id": mid})
        return
    if met:
        m["weeks_unmet"] = 0
        if m["status"] == FORMING:  # organisation grows with the real organised share (no fixed common date)
            m["organization"] = min(1.0, float(m["organization"]) + organization_gain(meas["organized_share"]))
    else:
        m["weeks_unmet"] = int(m["weeks_unmet"]) + 1
    if int(m["weeks_unmet"]) >= int(mv["decline_weeks"]):
        m["status"], m["awaiting"] = DECLINED, False
        _log(block, week, "m", mid, 0, "MOVEMENT_DECLINED", {"supporter_share": meas["supporter_share"],
                                                             "organized_share": meas["organized_share"]})
        events.append({"type": "CIVIL_MOVEMENT_DECLINED", "country_id": c, "movement_id": mid})
        return
    if m["status"] == FORMING:
        if float(m["organization"]) >= 1.0 - 1e-12:
            m["status"], m["organized_week"] = ORGANIZED, week
            _new_round(m, week)
            _log(block, week, "m", mid, 0, "MOVEMENT_ORGANIZED",
                 {"supporters": meas["supporters"], "organized": meas["organized"], "deadline": m["deadline_week"]})
            events.append({"type": "CIVIL_MOVEMENT_ORGANIZED", "country_id": c, "movement_id": mid})
        return
    if m["status"] == AGREEMENT:
        if week >= int(m["agreement_until"]):
            m["status"], m["agreement_until"] = ORGANIZED, -1
            _new_round(m, week)
            _log(block, week, "m", mid, 0, "AGREEMENT_EXPIRED_REVIEW",
                 {"unresolved": [cl["law_id"] for cl in unres], "deadline": m["deadline_week"]})
            events.append({"type": "CIVIL_AGREEMENT_REVIEW", "country_id": c, "movement_id": mid})
        return  # tension pauses during the temporary agreement
    # ORGANIZED / DEADLOCK: rounds, tension, deadlock
    if m["awaiting"] and week >= int(m["deadline_week"]):
        m["failures"] = int(m["failures"]) + 1
        m["failures_total"] = int(m["failures_total"]) + 1
        _log(block, week, "m", mid, 0, "NO_RESPONSE", {"round": m["round"], "failures": m["failures"]})
        events.append({"type": "CIVIL_NO_RESPONSE", "country_id": c, "movement_id": mid})
        m["deadline_week"] = week + int(rules()["response"]["window_weeks"])
        m["round"] = int(m["round"]) + 1
    elif not m["awaiting"] and int(m["next_round_week"]) >= 0 and week >= int(m["next_round_week"]):
        _new_round(m, week)
    if (week - int(m["organized_week"])) % int(tn["update_weeks"]) == 0 and week > int(m["organized_week"]):
        fr = _friction(state, m, src)
        m["friction"] = fr
        m["tension"] = float(tn["decay"]) * float(m["tension"]) + float(tn["gain"]) * fr["friction"]
    cond = {"organized": True, "failures": int(m["failures"]), "failures_needed": int(tn["max_failures"]),
            "tension": float(m["tension"]), "threshold": float(tn["threshold"])}
    m["conditions"] = cond
    hit = cond["failures"] >= cond["failures_needed"] and cond["tension"] >= cond["threshold"] - 1e-12
    if m["status"] == ORGANIZED and hit:
        m["status"], m["deadlock_week"] = DEADLOCK, week
        _log(block, week, "m", mid, 0, "DEADLOCK", cond)
        events.append({"type": "CIVIL_DEADLOCK", "country_id": c, "movement_id": mid})
    elif m["status"] == DEADLOCK and cond["tension"] < cond["threshold"] - 1e-12:
        m["status"] = ORGANIZED
        _log(block, week, "m", mid, 0, "DEADLOCK_END", cond)
        events.append({"type": "CIVIL_DEADLOCK_END", "country_id": c, "movement_id": mid})


def _expire_agreements(block: dict, week: int, events: list) -> None:
    """An agreement ends at its own expiry week only (not when its movement declines or resolves)."""
    for g in sorted(block["agreements"], key=lambda x: int(x["id"])):
        if g["status"] == AGREEMENT_ACTIVE and week >= int(g["until"]):
            g["status"] = AGREEMENT_EXPIRED
            _log(block, week, "m", int(g["movement_id"]), 0, "AGREEMENT_EXPIRED",
                 {"agreement_id": int(g["id"]), "unfrozen": list(g["categories"])})
            events.append({"type": "CIVIL_AGREEMENT_EXPIRED", "country_id": int(g["country"]),
                           "agreement_id": int(g["id"])})


def advance_week(state) -> list[dict]:
    """Engine, after the 2.1B update and 2.1C bills: amendments, then movements (id order, never country order)."""
    if not is_on(state):
        return []
    block = _block(state)
    week = int(state.current_week)
    if week <= int(block["processed_week"]):
        return []  # a week is processed once: a repeated call never advances deliberation, rounds or tension
    block["processed_week"] = week
    events: list[dict] = []
    _expire_agreements(block, week, events)
    _advance_amendments(state, block, week, events)
    bk = _buckets(state)
    for m in sorted(block["movements"], key=lambda x: int(x["id"])):
        if m["status"] in ACTIVE and int(m["formed_week"]) < week:
            _update_movement(state, block, m, bk, week, events)
    _scan_movements(state, block, week, events)
    return events


def bill_block(state, c: int) -> str:
    """'CIVIL_DEADLOCK' while a movement of the country is in political deadlock (2.1C bills pause), else ''."""
    if not is_on(state):
        return ""
    for m in _block(state)["movements"]:
        if int(m["country"]) == c and m["status"] == DEADLOCK:
            return "CIVIL_DEADLOCK"
    return ""


def country_measure(state, c: int) -> str:
    """Measured vs unmeasured per country (never '0 movements' when nothing could be measured)."""
    if not is_on(state):
        return ""
    if not bool(state.pol21["available"][c].any()):
        return UNMEASURED_NO_IDEOLOGY
    n = sum(1 for m in _block(state)["movements"] if int(m["country"]) == c)
    return f"측정함: 발현 이념 {int(state.pol21['available'][c].sum())}개, 기록된 운동 {n}개"


# ------------------------------------------------------------------------------------------------ save / hash
def encode(block: dict) -> dict:
    return _plain(block)


def decode(raw, current_week: int) -> dict:
    """``current_week`` is the saved game's week (state.current_week: the next week the engine processes)."""
    if not isinstance(raw, dict) or int(raw.get("version", 0)) not in (1, BLOCK_VERSION):
        raise CivilError("정치운동·헌정 저장 블록 형식이 아닙니다")
    for k in ("next_movement_id", "next_amendment_id", "movements", "amendments", "ledger", "cooldown"):
        if k not in raw:
            raise CivilError(f"정치운동·헌정 저장 블록에 '{k}'가 없습니다")
    if int(raw["version"]) == 1:
        return _migrate_v1(_plain(raw), int(current_week))
    for k in ("next_agreement_id", "agreements", "processed_week"):
        if k not in raw:
            raise CivilError(f"정치운동·헌정 저장 블록에 '{k}'가 없습니다")
    return _restore_unprocessed(_plain(raw), int(current_week))


def _restore_unprocessed(b: dict, current_week: int) -> dict:
    """ETS-M44-INTEGRATION-REVIEW-FIX (C), narrowed by ETS-M44-ROUNDTRIP-FIX: what the ebf4da7 conversion left.

    The block-1 conversion of ebf4da7 rebuilt every agreement ACTIVE with ``processed_week = -1`` whatever the
    saved week; a session saved again before any step keeps that, although the saved session (6c761b2) had already
    passed some expiry weeks. The block is changed on load only when it holds such an agreement: ``processed_week ==
    -1`` and at least one ACTIVE agreement whose expiry week is before ``current_week``. Then, exactly as block 1 is
    read (``_migrate_v1``): each such agreement already ended at its expiry week in the saved history, so it is
    restored EXPIRED with ``restored_expiry`` (its expiry week and its movement's AGREEMENT_EXPIRED_REVIEW in that
    week, or -1), no ledger entry is written, and the block records the processed weeks (``processed_week =
    current_week - 1``, as block 1 gets). An agreement expiring in ``current_week`` or later stays ACTIVE and expires
    normally once.

    Every other block is read exactly as saved, ``processed_week = -1`` included: the saved week and the processed
    week alone never change a block (a run whose civil block was switched on mid-game and saved before a step has
    -1 and no agreement, and must load as the same state). Ledger rows already in a file (also a wrong
    AGREEMENT_EXPIRED row a stepped ebf4da7 session wrote) are never changed.

    Limit (no guess beyond it): the file does not say which program wrote it. This code never writes ``-1`` together
    with an agreement (agreements need a processed week), so the signature is only known from the ebf4da7
    conversion; a file edited by hand into the same shape cannot be told apart and is treated the same way."""
    last = int(current_week) - 1
    if int(b["processed_week"]) != -1 or last < 0:
        return b
    ended = [g for g in b["agreements"] if g.get("status") == AGREEMENT_ACTIVE and int(g["until"]) <= last]
    if not ended:
        return b
    for g in sorted(ended, key=lambda x: int(x["id"])):
        until = int(g["until"])
        g["status"] = AGREEMENT_EXPIRED
        g["restored_expiry"] = {"week": until,
                                "record_seq": _v1_expiry_record(b["ledger"], int(g["movement_id"]), until)}
    b["processed_week"] = last
    return b


def _migrate_v1(b: dict, current_week: int) -> dict:
    """Block 1 (6c761b2) -> 2. Block 1 had no agreement records: the freeze lived only while the movement was in
    AGREEMENT. Every agreement it made is rebuilt from its own ledger entry (week, expiry week, frozen categories),
    so an agreement whose movement has since declined still freezes until its expiry week.

    ETS-M44-CIVIL-EXPIRY: the saved session already processed every week before ``current_week`` (the engine runs
    this module each week, then advances the week). An agreement whose expiry week is among them already ended at
    that week: it is restored EXPIRED, with its expiry week and the ledger entry that recorded the end in block 1
    (the movement's AGREEMENT_EXPIRED_REVIEW in that week) or -1 when block 1 has none (e.g. the movement declined
    first). No ledger entry is written: the first week after the load never reports it as a new expiry. An
    agreement expiring in ``current_week`` or later stays ACTIVE and expires normally in its week. The block records
    the processed weeks (``processed_week = current_week - 1``). Nothing else changes."""
    scope = {cat.id: int(cat.slot) for cat in _scope()}
    movs = {int(m["id"]): m for m in b["movements"]}
    last = int(current_week) - 1
    if last < -1:
        raise CivilError("정치운동·헌정 저장 블록 1의 저장 주가 잘못되었습니다")
    agreements = []
    for e in b["ledger"]:
        if e.get("event") != "RESPONSE_AGREEMENT":
            continue
        m = movs.get(int(e.get("movement_id", -1)))
        d = e.get("detail") or {}
        if m is None or "until" not in d or not isinstance(d.get("frozen"), list):
            raise CivilError("정치운동·헌정 저장 블록 1의 합의 기록을 복원할 수 없습니다")
        try:
            slots = sorted(scope[str(k)] for k in d["frozen"])
        except KeyError as exc:
            raise CivilError("정치운동·헌정 저장 블록 1의 합의 동결 조항이 범위 밖입니다") from exc
        gid, until = len(agreements) + 1, int(d["until"])
        g = {"id": gid, "movement_id": int(m["id"]), "country": int(m["country"]),
             "country_uid": int(m["country_uid"]), "week": int(e["week"]), "until": until,
             "slots": slots, "categories": [str(k) for k in d["frozen"]], "status": AGREEMENT_ACTIVE}
        if until <= last:
            g["status"] = AGREEMENT_EXPIRED
            g["restored_expiry"] = {"week": until, "record_seq": _v1_expiry_record(b["ledger"], int(m["id"]), until)}
        agreements.append(g)
        if m.get("status") == AGREEMENT and int(m.get("agreement_until", -1)) == until:
            m["agreement_id"] = gid
    b.update(version=BLOCK_VERSION, agreements=agreements, next_agreement_id=len(agreements) + 1,
             processed_week=last)
    return b


def _v1_expiry_record(ledger: list, movement_id: int, until: int) -> int:
    """The block-1 ledger entry that recorded an agreement's end: its movement's AGREEMENT_EXPIRED_REVIEW in the
    expiry week (block 1 wrote it exactly then while the movement was still in the agreement). -1 = none."""
    for e in ledger:
        if e.get("event") == "AGREEMENT_EXPIRED_REVIEW" and int(e.get("movement_id", -1)) == movement_id \
                and int(e.get("week", -2)) == until:
            return int(e["seq"])
    return -1


def hash_update(h, state) -> None:
    h.update(b"civil")
    h.update(json.dumps(_block(state), sort_keys=True, separators=(",", ":")).encode("utf-8"))
    # the constitutional slots are not in the base hash (legacy slots only): hash the whole table while ON
    h.update(np.ascontiguousarray(state.country_laws).tobytes())


def _finite(x) -> bool:
    try:
        return bool(np.isfinite(float(x)))
    except (TypeError, ValueError):
        return False


def errors(state) -> list[str]:
    if not is_on(state):
        return []
    block = _block(state)
    out: list[str] = []
    n_c = int(state.country_id.shape[0])
    reg = registry()
    scope = {cat.id: int(cat.slot) for cat in _scope()}
    mids = [int(m.get("id", -1)) for m in block["movements"]]
    if len(set(mids)) != len(mids) or (mids and (min(mids) < 1 or max(mids) >= int(block["next_movement_id"]))):
        out.append("정치운동 ID가 중복되었거나 다음 ID보다 큽니다")
    ids = set(_p21.ideology_ids())
    for m in block["movements"]:
        tag = f"정치운동 {m.get('id')}"
        if m.get("status") not in MOVEMENT_STATUSES:
            out.append(f"{tag}: 없는 상태 {m.get('status')!r}")
            continue
        c = int(m.get("country", -1))
        if not (0 <= c < n_c) or int(state.country_uid[c]) != int(m.get("country_uid", -2)):
            out.append(f"{tag}: 국가 행과 영구 UID가 맞지 않습니다")
            continue
        if m.get("ideology") not in ids:
            out.append(f"{tag}: 없는 이념 {m.get('ideology')!r}")
        for cl in m.get("package") or []:
            try:
                o = reg.option(cl["law_id"])
            except KeyError:
                out.append(f"{tag}: 없는 법률 {cl.get('law_id')!r}")
                continue
            if scope.get(cl.get("category")) != int(cl.get("slot", -1)) or int(o.slot) != int(cl["slot"]) \
                    or int(o.value) != int(cl.get("value", -1)):
                out.append(f"{tag}: 요구 조항 {cl.get('category')}의 칸·값이 등록부와 다릅니다")
        if not m.get("package"):
            out.append(f"{tag}: 요구 조항이 없습니다")
        if not (_finite(m.get("organization")) and 0.0 <= float(m["organization"]) <= 1.0):
            out.append(f"{tag}: 조직화 값이 0~1 밖이거나 숫자가 아닙니다")
        if not (_finite(m.get("tension")) and 0.0 <= float(m["tension"]) <= 1.0 + 1e-12):
            out.append(f"{tag}: 긴장도가 0~1 밖이거나 숫자가 아닙니다")
        if int(m.get("failures", -1)) < 0 or int(m.get("failures_total", -1)) < int(m.get("failures", 0)):
            out.append(f"{tag}: 협상 실패 횟수가 잘못되었습니다")
        if m["status"] == AGREEMENT and int(m.get("agreement_until", -1)) < 0:
            out.append(f"{tag}: 합의 만료 주가 없습니다")
        pin = m.get("pref")
        if not isinstance(pin, dict) or pin.get("name") not in ("2E", "A_r6") or len(str(pin.get("sha256", ""))) != 64:
            out.append(f"{tag}: 고정된 선호 원천 기록이 없습니다")
    aids = [int(a.get("id", -1)) for a in block["amendments"]]
    if len(set(aids)) != len(aids) or (aids and (min(aids) < 1 or max(aids) >= int(block["next_amendment_id"]))):
        out.append("개헌안 ID가 중복되었거나 다음 ID보다 큽니다")
    active: dict[int, int] = {}
    for a in block["amendments"]:
        tag = f"개헌안 {a.get('id')}"
        if a.get("stage") not in AMENDMENT_STAGES:
            out.append(f"{tag}: 없는 단계 {a.get('stage')!r}")
            continue
        c = int(a.get("country", -1))
        if not (0 <= c < n_c) or int(state.country_uid[c]) != int(a.get("country_uid", -2)):
            out.append(f"{tag}: 국가 행과 영구 UID가 맞지 않습니다")
            continue
        if int(a.get("movement_id", -1)) not in mids:
            out.append(f"{tag}: 없는 정치운동 {a.get('movement_id')}")
        cls = a.get("clauses") or []
        if not cls or len({int(cl.get("slot", -1)) for cl in cls}) != len(cls):
            out.append(f"{tag}: 조항이 없거나 같은 칸이 중복됩니다")
        for cl in cls:
            if scope.get(cl.get("category")) != int(cl.get("slot", -1)) or \
                    int(cl.get("value", -1)) not in allowed_law_values(int(cl.get("slot", 0))) or \
                    int(cl.get("from_value", -1)) not in allowed_law_values(int(cl.get("slot", 0))):
                out.append(f"{tag}: 조항 {cl.get('category')}의 칸·값이 잘못되었습니다")
        if not _finite(a.get("cost")) or float(a["cost"]) < 0:
            out.append(f"{tag}: 비용이 잘못되었습니다")
        if a["stage"] in AMENDMENT_ACTIVE:
            active[c] = active.get(c, 0) + 1
    if any(v > 1 for v in active.values()):
        out.append("한 국가에 진행 중 개헌안이 둘 이상입니다")
    gids = [int(g.get("id", -1)) for g in block.get("agreements", [])]
    if len(set(gids)) != len(gids) or (gids and (min(gids) < 1 or max(gids) >= int(block["next_agreement_id"]))):
        out.append("한시 합의 ID가 중복되었거나 다음 ID보다 큽니다")
    slot_ok = set(scope.values())
    for g in block.get("agreements", []):
        tag = f"한시 합의 {g.get('id')}"
        c = int(g.get("country", -1))
        if g.get("status") not in AGREEMENT_STATUSES:
            out.append(f"{tag}: 없는 상태 {g.get('status')!r}")
        if not (0 <= c < n_c) or int(state.country_uid[c]) != int(g.get("country_uid", -2)):
            out.append(f"{tag}: 국가 행과 영구 UID가 맞지 않습니다")
        if int(g.get("movement_id", -1)) not in mids:
            out.append(f"{tag}: 없는 정치운동 {g.get('movement_id')}")
        sl = [int(x) for x in g.get("slots") or []]
        if not sl or len(set(sl)) != len(sl) or not set(sl) <= slot_ok or \
                sorted(scope.get(k, -1) for k in g.get("categories") or []) != sorted(sl):
            out.append(f"{tag}: 동결 조항이 없거나 범위 밖입니다")
        if int(g.get("until", -1)) <= int(g.get("week", 0)):
            out.append(f"{tag}: 만료 주가 합의 주보다 빠릅니다")
        if g.get("status") == AGREEMENT_EXPIRED and int(block["processed_week"]) < int(g.get("until", 0)):
            out.append(f"{tag}: 만료 주 전에 만료로 표시되었습니다")
        if g.get("status") == AGREEMENT_ACTIVE and int(g.get("until", 0)) <= int(block["processed_week"]):
            out.append(f"{tag}: 만료 주를 이미 처리했는데 유효로 남아 있습니다")
        if "restored_expiry" in g:
            out.extend(_restored_expiry_errors(block, g, tag))
    if not isinstance(block.get("processed_week"), int) or int(block["processed_week"]) < -1:
        out.append("처리한 마지막 주 기록이 잘못되었습니다")
    seqs = [int(e.get("seq", -1)) for e in block["ledger"]]
    if seqs != list(range(1, len(seqs) + 1)):
        out.append("정치운동·헌정 원장 순번이 끊겼거나 바뀌었습니다")
    return out


def _restored_expiry_errors(block: dict, g: dict, tag: str) -> list[str]:
    """An agreement restored EXPIRED on load (block 1, or the unprocessed weeks of an ebf4da7 block 2): its end is
    the expiry week, its record is the AGREEMENT_EXPIRED_REVIEW entry it names (or none), and no expiry entry was
    written for it afterwards."""
    re_ = g["restored_expiry"]
    if not isinstance(re_, dict) or set(re_) != {"week", "record_seq"} or g.get("status") != AGREEMENT_EXPIRED \
            or int(re_["week"]) != int(g.get("until", -1)):
        return [f"{tag}: 복원된 만료 기록이 상태·만료 주와 맞지 않습니다"]
    out = []
    seq = int(re_["record_seq"])
    if seq != -1:
        e = next((x for x in block["ledger"] if int(x.get("seq", -1)) == seq), None)
        if e is None or e.get("event") != "AGREEMENT_EXPIRED_REVIEW" \
                or int(e.get("movement_id", -1)) != int(g.get("movement_id", -2)) \
                or int(e.get("week", -1)) != int(re_["week"]):
            out.append(f"{tag}: 복원된 만료 기록이 가리키는 원장 항목이 없거나 다릅니다")
    gid = int(g["id"])
    if any(x.get("event") == "AGREEMENT_EXPIRED" and int((x.get("detail") or {}).get("agreement_id", -1)) == gid
           for x in block["ledger"]):
        out.append(f"{tag}: 구형 저장에서 만료로 복원된 합의에 새 만료 기록이 있습니다")
    return out


def on_country_added(state) -> None:
    """A new country starts with no movement (movements and amendments name their country by row and UID)."""
    return None


# ------------------------------------------------------------------------------------------------ view
@dataclass(frozen=True)
class CivilView:
    """What the UI shows and the AI reads: the same rows and the engine's own codes."""

    movements: tuple[dict, ...]
    amendments: tuple[dict, ...]
    ledger_tail: tuple[dict, ...]
    measure: tuple[str, ...]  # per country: measured / unmeasured
    rule: tuple[str, ...]  # per country: the approval rule in force (text)
    codes: dict  # (movement_id, response) -> code, with all unresolved clauses for AMENDMENT
    subset_codes: dict  # (movement_id, tuple of category ids in slot order) -> AMENDMENT code, awaiting movements
    projected: dict  # movement_id -> projected proxy vote on the unresolved clauses (yes, no, positioned, outcome,
    #                  text, rows: every IG with its stance or None = no position)
    costs: dict
    country_codes: tuple[str, ...]
    agreements: tuple[dict, ...] = ()  # agreement records with "in_force" at the current week
    # ETS-M44 local integration, inactive candidate (ETS_M44_CIVIL_EXPIRY_AUDIT=1 only): late_expiry_records
    late_expiry: tuple[dict, ...] = ()


def expiry_audit_requested() -> bool:
    return os.environ.get(ENV_EXPIRY_AUDIT, "") == "1"


def late_expiry_records(block: dict) -> tuple[dict, ...]:
    """Read only (inactive warning candidate). An AGREEMENT_EXPIRED ledger row that the block's own records show
    was written after the agreement's expiry week.

    This module writes AGREEMENT_EXPIRED exactly in the agreement's expiry week (every week is processed once, in
    order, and an agreement that a block-1 save had already ended is restored without a row). The one known path
    that wrote it later is the block-1 migration of candidate ebf4da7 (every agreement ACTIVE, no processed week):
    the first week after the load wrote the row in that week. A save that ebf4da7 then wrote again keeps the row.

    Reported only when all of these hold, from the file's own records alone: the agreement is EXPIRED, has no
    restored expiry, exactly one AGREEMENT_EXPIRED row names it, that row is of the agreement's movement, and the
    row's week is later than the agreement's expiry week. Anything else (no row, several rows, an earlier week,
    another movement) is not reported: there is no exact basis, and nothing is guessed. Nothing is changed: no
    record is moved, removed or added. ``review_seq`` is the movement's AGREEMENT_EXPIRED_REVIEW in the expiry week
    (the block-1 record of the real end) or -1."""
    out = []
    ledger = block.get("ledger") or []
    for g in sorted(block.get("agreements") or [], key=lambda x: int(x["id"])):
        if g.get("status") != AGREEMENT_EXPIRED or "restored_expiry" in g:
            continue
        gid, until, mid = int(g["id"]), int(g["until"]), int(g["movement_id"])
        rows = [e for e in ledger if e.get("event") == "AGREEMENT_EXPIRED"
                and int((e.get("detail") or {}).get("agreement_id", -1)) == gid]
        if len(rows) != 1 or int(rows[0].get("movement_id", -1)) != mid or int(rows[0]["week"]) <= until:
            continue
        review = [int(e["seq"]) for e in ledger if e.get("event") == "AGREEMENT_EXPIRED_REVIEW"
                  and int(e.get("movement_id", -1)) == mid and int(e.get("week", -2)) == until]
        out.append({"agreement_id": gid, "movement_id": mid, "country": int(g["country"]), "until": until,
                    "ledger_week": int(rows[0]["week"]), "ledger_seq": int(rows[0]["seq"]),
                    "review_seq": review[0] if len(review) == 1 else -1})
    return tuple(out)


def view(state) -> CivilView | None:
    if not is_on(state):
        return None
    block = _block(state)
    week = int(state.current_week)
    n_c = int(state.country_id.shape[0])
    codes: dict = {}
    subset: dict = {}
    projected: dict = {}
    for m in block["movements"]:
        mid, c = int(m["id"]), int(m["country"])
        for r in RESPONSES:
            codes[(mid, r)] = response_block(state, c, mid, r)[0]
        unres = _unresolved(state, m)
        if m["status"] in (ORGANIZED, DEADLOCK) and m["awaiting"]:
            cats = [cl["category"] for cl in unres]
            for bits in range(1, 1 << len(cats)):
                pick = tuple(cats[k] for k in range(len(cats)) if bits >> k & 1)
                subset[(mid, pick)] = response_block(state, c, mid, AMEND, list(pick))[0]
        src, _ = _bills.source_for_pin(m["pref"])
        rule = approval_rule(state, c)
        if m["status"] in ACTIVE and unres and src is not None and rule is not None:
            v = package_vote(state, c, unres, src)
            out = _judge(v, rule) if rule["kind"] == "vote" else APPROVED
            projected[mid] = {"yes": v["yes"], "no": v["no"], "positioned": v["positioned"], "outcome": out,
                              "rule": rule["kind"], "text": vote_text(v, rule), "rows": copy.deepcopy(v["rows"])}
    return CivilView(
        movements=tuple(dict(copy.deepcopy(m), unresolved=[cl["category"] for cl in _unresolved(state, m)])
                        for m in block["movements"]),
        amendments=tuple(copy.deepcopy(a) for a in block["amendments"]),
        ledger_tail=tuple(copy.deepcopy(e) for e in block["ledger"][-30:]),
        measure=tuple(country_measure(state, c) for c in range(n_c)),
        rule=tuple(rule_text(approval_rule(state, c)) for c in range(n_c)),
        codes=codes,
        subset_codes=subset,
        projected=projected,
        costs={r: _cost(r) for r in RESPONSES},
        country_codes=tuple(state.country_idx_to_code),
        agreements=tuple(dict(copy.deepcopy(g), in_force=int(g["week"]) <= week < int(g["until"]))
                         for g in block["agreements"]),
        late_expiry=late_expiry_records(block) if expiry_audit_requested() else (),
    )
