"""ETS-M44 peace agreement, civil implementation only (DIP-10/11, CON-02/13). Isolated test setting, OFF by default.

Canon (master v4.4): DIP-10 peace agreements cover territory/control, reparations, arms limits, armistice,
guarantees, prisoners/mobilisation, withdrawal and contract implementation; military occupation is separate from
legal ownership/sovereignty; conversions are atomic and rest on real ability to pay, funding and a debt basis;
non-performance is handled. DIP-11: jurisdiction, sovereignty, enforcing actor and cost; international law is no
automatic bonus. CON-02/13: military occupation / effective control, legal sovereignty and temporary civil
administration are three different things. DIP-03: rights, debts and assets are never extinguished automatically.
Treaty signature, entry into force and real implementation are distinct; budgets are never committed twice.

The engine has no war, no occupation and no damage model (grep: none), so only the civil, peaceful part is built,
and only what can be verified:

* one treaty clause, ``treaties.CLAUSE_PEACE_CIVIL``, on the existing bilateral treaty life cycle and permission rule
  (``treaties.action_block`` / ``apply`` / ``advance_week_start``): propose (with terms) -> sign -> ratify ->
  scheduled entry -> IN_FORCE -> EXPIRED. No unilateral termination of the contracts (refused with a reason).
* reparation installments: one contract per installment, paid from the payer's existing treasury to the payee's
  treasury in its due week while the agreement is in force. Not enough money: nothing moves, the installment is in
  arrears (DEFAULT recorded) and is paid later, oldest first, once the payer can pay while the agreement is still in
  force. At the end the unpaid installments stay recorded as debt of the payer's permanent UID (never extinguished,
  never collected automatically, never moved to another country).
* civil reconstruction grant: a fixed weekly amount per named region, from the funder's existing treasury to the
  residents' cash in that region (population-weighted), for a number of weeks. Paid only while the region's legal
  sovereign is still the one recorded at signing and, for a region of the other party, while the funder holds the
  agreement's temporary civil administration of it. A week that cannot be paid is recorded with its reason and is
  not carried over. There is no physical repair (no damage model).
* temporary civil administration: a record of which party administers which regions of the other party while the
  agreement is in force. It changes no owner, law, tax, building, population or market; it is only the authority
  the reconstruction grant needs. Legal sovereignty is ``region_owner_country_id``; de facto control has no engine
  of its own (no occupation model) and is shown as "the legal sovereign, not separately measured".
* no automatic succession: countries are recorded by permanent UID and regions with the sovereign at signing. When a
  region changes owner (e.g. released as a new country), the administration and the grants for it stop with that
  reason; the new owner is not bound and receives nothing; debts stay with the original payer's UID.
* each payment happens at most once: per-installment status, one weekly guard per agreement, and a save check that
  every payment, default and grant row agrees with the contracts (a reload never pays again).

The AI never proposes or answers a peace agreement (no adopted preference; limitation in the report). Nothing here
runs when the treaty pilot is OFF or before the first peace agreement is proposed (the block part is then absent).
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np

from game.diplomacy import treaties as T

KEY = T.PEACE_KEY
BLOCK_VERSION = 1

# TODO(balance): isolated test bounds, not adopted rules (the canon gives no numbers for peace terms).
REP_COUNT_MAX = 52
REP_INTERVAL_MAX = 26
MAX_REGIONS = 8
AMOUNT_MAX = 1.0e12

SCHEDULED, PAID, PAID_LATE, ARREARS, UNPAID_AT_END, VOID = (
    "SCHEDULED", "PAID", "PAID_LATE", "ARREARS", "UNPAID_AT_END", "VOID")
CONTRACT_KO = {SCHEDULED: "지급 예정", PAID: "기한 내 지급", PAID_LATE: "연체 후 지급", ARREARS: "연체(미지급)",
               UNPAID_AT_END: "만료 시 미지급(채무 기록 유지)", VOID: "발효되지 않아 무효"}
EVENTS = {"PAYMENT": "배상 분할금 지급", "LATE_PAYMENT": "연체 배상금 지급", "DEFAULT": "배상 분할금 불이행(연체)",
          "UNPAID_AT_END": "만료 시 미지급 채무로 기록", "VOID": "발효 전 종료로 계약 무효", "GRANT": "민간 복구 지원금 지급",
          "GRANT_SUSPENDED": "민간 복구 지원 중지", "GRANT_UNFUNDED": "민간 복구 지원 불이행(재원 부족)"}
REASON_KO = {
    "": "",
    "TREASURY_SHORT": "국고 부족(기존 예산으로 지급할 수 없음, 일부 지급·압류 없음)",
    "PAYER_GONE": "지급국을 찾을 수 없음(다른 나라가 승계하지 않음)",
    "PAYEE_GONE": "수령국을 찾을 수 없음(다른 나라에 지급하지 않음)",
    "REGION_GONE": "지역을 찾을 수 없음",
    "SOVEREIGN_CHANGED": "지역의 법적 주권국이 서명 당시와 달라 계약을 승계 없이 중지",
    "NO_ADMIN": "다른 당사국 지역에 대한 이 협정의 임시 민간 행정 권한이 없음",
    "NO_RESIDENTS": "지역에 주민이 없음",
}
TERM_REASON_KO = {
    "M44P_EMPTY": "배상·민간 복구·임시 민간 행정 중 하나 이상의 조건이 필요합니다",
    "M44P_BAD_REPARATION": (f"배상: 지급국은 당사국, 금액은 0보다 크고, 회차 1~{REP_COUNT_MAX}, 간격 1~"
                            f"{REP_INTERVAL_MAX}주, 마지막 회차가 협정 기간 안이어야 합니다"),
    "M44P_BAD_GRANT": (f"민간 복구: 지원국은 당사국, 주당 금액은 0보다 크고, 기간은 협정 기간 이하, 지역은 당사국 지역 "
                       f"1~{MAX_REGIONS}곳(중복 없음)이어야 합니다"),
    "M44P_NO_ADMIN_FOR_GRANT": "상대 당사국 지역의 민간 복구는 같은 협정에서 지원국이 그 지역의 임시 민간 행정을 맡아야 합니다",
    "M44P_BAD_ADMIN": f"임시 민간 행정: 행정국은 당사국, 지역은 상대 당사국 지역 1~{MAX_REGIONS}곳(중복 없음)이어야 합니다",
}
T.REASON_KO.update(TERM_REASON_KO)

_B_KEYS = frozenset({"version", "agreements", "ledger"})
_A_KEYS = frozenset({"treaty_id", "reparation", "reconstruction", "admin", "contracts", "last_week", "closed"})
_REP_KEYS = frozenset({"payer", "payee", "amount", "count", "first_offset", "interval"})
_GRANT_KEYS = frozenset({"funder", "regions", "sovereigns", "weekly", "weeks"})
_ADMIN_KEYS = frozenset({"administrator", "regions", "sovereigns"})
_C_KEYS = frozenset({"k", "amount", "status", "paid_week"})
_L_KEYS = frozenset({"week", "treaty_id", "event", "contract", "region_uid", "from_uid", "to_uid", "amount", "reason"})


# ------------------------------------------------------------------------------------------------- helpers
def _int(x) -> bool:
    return isinstance(x, int) and not isinstance(x, bool)


def _num(x) -> bool:
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(float(x))


def _region_row(state, ruid: int) -> int:
    rows = np.nonzero(np.asarray(state.region_uid, dtype=np.int64) == int(ruid))[0]
    return int(rows[0]) if rows.shape[0] == 1 else -1


def _owner_uid(state, r: int) -> int:
    o = int(state.region_owner_country_id[r])
    return int(state.country_uid[o]) if 0 <= o < int(state.country_uid.shape[0]) else -1


def block(state) -> dict | None:
    d = getattr(state, "m44_treaty", None)
    return d.get(KEY) if d else None


def _agreement(state, tid: int) -> dict | None:
    b = block(state)
    for a in (b["agreements"] if b else ()):
        if int(a["treaty_id"]) == int(tid):
            return a
    return None


def due_week(t: dict, rep: dict, k: int) -> int:
    """Due week of installment k (only once the treaty is ratified and its entry week is known)."""
    return int(t["entry_week"]) + int(rep["first_offset"]) + k * int(rep["interval"])


# --------------------------------------------------------------------------------------------- the terms
@dataclass(frozen=True, slots=True)
class Reparation:
    payer_row: int
    amount: float
    count: int
    first_offset: int = 0
    interval: int = 4


@dataclass(frozen=True, slots=True)
class Reconstruction:
    funder_row: int
    region_rows: tuple[int, ...]
    weekly: float
    weeks: int


@dataclass(frozen=True, slots=True)
class CivilAdmin:
    administrator_row: int
    region_rows: tuple[int, ...]


def terms_block(state, c: int, partner: int, duration: int, rep: Reparation | None, grant: Reconstruction | None,
                admin: CivilAdmin | None) -> str | None:
    """Why these peace terms cannot be proposed (a code), or None. Nothing is changed here."""
    if rep is None and grant is None and admin is None:
        return "M44P_EMPTY"
    n_c, n_r = int(state.country_id.shape[0]), int(state.region_id.shape[0])
    parties = (c, partner)
    if not (0 <= partner < n_c) or partner == c or not _int(duration):
        return None  # the treaty rule reports the country / term error
    if rep is not None:
        if not (rep.payer_row in parties and _num(rep.amount) and 0.0 < float(rep.amount) <= AMOUNT_MAX
                and _int(rep.count) and 1 <= rep.count <= REP_COUNT_MAX and _int(rep.interval)
                and 1 <= rep.interval <= REP_INTERVAL_MAX and _int(rep.first_offset) and rep.first_offset >= 0
                and rep.first_offset + (rep.count - 1) * rep.interval < duration):
            return "M44P_BAD_REPARATION"
    if admin is not None:
        rows = admin.region_rows
        if not (admin.administrator_row in parties and 1 <= len(rows) <= MAX_REGIONS and len(set(rows)) == len(rows)
                and all(_int(r) and 0 <= r < n_r for r in rows)):
            return "M44P_BAD_ADMIN"
        other = partner if admin.administrator_row == c else c
        if any(int(state.region_owner_country_id[r]) != other for r in rows):
            return "M44P_BAD_ADMIN"
    if grant is not None:
        rows = grant.region_rows
        if not (grant.funder_row in parties and _num(grant.weekly) and 0.0 < float(grant.weekly) <= AMOUNT_MAX
                and _int(grant.weeks) and 1 <= grant.weeks <= duration and 1 <= len(rows) <= MAX_REGIONS
                and len(set(rows)) == len(rows) and all(_int(r) and 0 <= r < n_r for r in rows)
                and all(int(state.region_owner_country_id[r]) in parties for r in rows)):
            return "M44P_BAD_GRANT"
        for r in rows:
            if int(state.region_owner_country_id[r]) != grant.funder_row and not (
                    admin is not None and admin.administrator_row == grant.funder_row and r in admin.region_rows):
                return "M44P_NO_ADMIN_FOR_GRANT"
    return None


def propose(state, c: int, partner: int, entry_delay: int, duration: int, rep: Reparation | None = None,
            grant: Reconstruction | None = None, admin: CivilAdmin | None = None) -> tuple[str, list[dict]]:
    """Atomic: the terms and the treaty rule are checked first; a refusal changes nothing."""
    if not T.is_on(state):
        return "M44A_OFF", []
    code = terms_block(state, c, partner, duration, rep, grant, admin)
    if code is not None:
        return code, []
    code, evs = T.apply(state, c, "propose", partner=partner, clause=T.CLAUSE_PEACE_CIVIL, entry_delay=entry_delay,
                        duration=duration, peace_terms_checked=True)
    if code != T.OK:
        return code, []
    tid = int(evs[0]["treaty_id"])
    uid = [int(x) for x in state.country_uid]
    rec = {"treaty_id": tid, "reparation": None, "reconstruction": None, "admin": None, "contracts": [],
           "last_week": -1, "closed": False}
    if rep is not None:
        payee = partner if rep.payer_row == c else c
        rec["reparation"] = {"payer": uid[rep.payer_row], "payee": uid[payee], "amount": float(rep.amount),
                             "count": int(rep.count), "first_offset": int(rep.first_offset),
                             "interval": int(rep.interval)}
        rec["contracts"] = [{"k": k, "amount": float(rep.amount), "status": SCHEDULED, "paid_week": -1}
                            for k in range(int(rep.count))]
    if grant is not None:
        rows = sorted(int(r) for r in grant.region_rows)
        rec["reconstruction"] = {"funder": uid[grant.funder_row], "regions": [int(state.region_uid[r]) for r in rows],
                                 "sovereigns": [_owner_uid(state, r) for r in rows], "weekly": float(grant.weekly),
                                 "weeks": int(grant.weeks)}
    if admin is not None:
        rows = sorted(int(r) for r in admin.region_rows)
        rec["admin"] = {"administrator": uid[admin.administrator_row],
                        "regions": [int(state.region_uid[r]) for r in rows],
                        "sovereigns": [_owner_uid(state, r) for r in rows]}
    d = state.m44_treaty
    if KEY not in d:
        d[KEY] = {"version": BLOCK_VERSION, "agreements": [], "ledger": []}
    d[KEY]["agreements"].append(rec)
    return T.OK, evs


# ------------------------------------------------------------------------------------- weekly implementation
def _log(state, week: int, tid: int, event: str, *, contract: int = -1, region_uid: int = -1, frm: int = -1,
         to: int = -1, amount: float = 0.0, reason: str = "") -> dict:
    row = {"week": int(week), "treaty_id": int(tid), "event": event, "contract": int(contract),
           "region_uid": int(region_uid), "from_uid": int(frm), "to_uid": int(to), "amount": float(amount),
           "reason": reason}
    block(state)["ledger"].append(row)
    return {"type": "PEACE_" + event, **row}


def admin_status(state, a: dict, t: dict, i: int) -> str:
    """'' when the agreement's civil administration of region i holds now, else a REASON_KO code."""
    adm = a["admin"]
    r = _region_row(state, adm["regions"][i])
    if r < 0:
        return "REGION_GONE"
    if _owner_uid(state, r) != int(adm["sovereigns"][i]):
        return "SOVEREIGN_CHANGED"
    if t["status"] == T.IN_FORCE:
        return ""
    return "ENDED" if t["status"] in T.CLOSED_STATUSES else "NOT_IN_FORCE"


def _grant_gate(state, a: dict, t: dict, i: int) -> tuple[str, int]:
    g = a["reconstruction"]
    r = _region_row(state, g["regions"][i])
    if r < 0:
        return "REGION_GONE", -1
    if _owner_uid(state, r) != int(g["sovereigns"][i]):
        return "SOVEREIGN_CHANGED", r
    if int(g["sovereigns"][i]) != int(g["funder"]):
        adm = a["admin"]
        ok = (adm is not None and int(adm["administrator"]) == int(g["funder"]) and g["regions"][i] in adm["regions"]
              and admin_status(state, a, t, adm["regions"].index(g["regions"][i])) == "")
        if not ok:
            return "NO_ADMIN", r
    return "", r


def _pay_installment(state, a: dict, t: dict, c: dict, week: int, out: list[dict]) -> bool:
    rep = a["reparation"]
    p, q = T._row(state, rep["payer"]), T._row(state, rep["payee"])
    amount = float(c["amount"])
    why = ("PAYER_GONE" if p < 0 else "PAYEE_GONE" if q < 0
           else "TREASURY_SHORT" if not float(state.country_treasury[p]) >= amount else "")
    late = c["status"] == ARREARS
    if why:
        if not late:  # due now: record the default once; arrears are retried silently while in force
            c["status"] = ARREARS
            out.append(_log(state, week, a["treaty_id"], "DEFAULT", contract=c["k"], frm=rep["payer"],
                            to=rep["payee"], amount=amount, reason=why))
        return False
    state.country_treasury[p] -= amount
    state.country_treasury[q] += amount
    c["status"], c["paid_week"] = (PAID_LATE if late else PAID), int(week)
    out.append(_log(state, week, a["treaty_id"], "LATE_PAYMENT" if late else "PAYMENT", contract=c["k"],
                    frm=rep["payer"], to=rep["payee"], amount=amount))
    return True


def _pay_grant(state, a: dict, t: dict, week: int, out: list[dict]) -> None:
    g = a["reconstruction"]
    f = T._row(state, g["funder"])
    weekly = float(g["weekly"])
    for i, ruid in enumerate(g["regions"]):
        why, r = ("PAYER_GONE", -1) if f < 0 else _grant_gate(state, a, t, i)
        pops = np.zeros(0, dtype=np.int64)
        if not why:
            pops = np.nonzero((np.asarray(state.pop_region_id) == r) & (np.asarray(state.pop_size) > 0))[0]
            if pops.shape[0] == 0:
                why = "NO_RESIDENTS"
        if why:
            out.append(_log(state, week, a["treaty_id"], "GRANT_SUSPENDED", region_uid=ruid, frm=g["funder"],
                            amount=weekly, reason=why))
            continue
        if not float(state.country_treasury[f]) >= weekly:
            out.append(_log(state, week, a["treaty_id"], "GRANT_UNFUNDED", region_uid=ruid, frm=g["funder"],
                            amount=weekly, reason="TREASURY_SHORT"))
            continue
        size = np.asarray(state.pop_size, dtype=np.float64)[pops]
        credit = weekly * size / float(size.sum())
        credit[-1] = weekly - float(credit[:-1].sum())  # exactly the debited amount (closed money)
        state.country_treasury[f] -= weekly
        np.add.at(state.pop_cash, pops, credit)
        out.append(_log(state, week, a["treaty_id"], "GRANT", region_uid=ruid, frm=g["funder"],
                        to=int(g["sovereigns"][i]), amount=weekly))


def advance_week(state) -> list[dict]:
    """After the treaty calendar (entry into force / end), before any market: this week's contracts, at most once."""
    b = block(state)
    if not b:
        return []
    week = int(state.current_week)
    out: list[dict] = []
    for a in sorted(b["agreements"], key=lambda x: int(x["treaty_id"])):
        if a["closed"]:
            continue
        t = T._find(state, a["treaty_id"])
        s = t["status"]
        if s == T.IN_FORCE:
            if int(a["last_week"]) >= week or int(t["last_applied_week"]) >= week:
                continue  # already implemented this week (a second call never pays again)
            if a["reparation"] is not None:
                rep = a["reparation"]
                for c in a["contracts"]:  # arrears (oldest first), then the installment due this week
                    if c["status"] == ARREARS or (c["status"] == SCHEDULED and due_week(t, rep, c["k"]) == week):
                        _pay_installment(state, a, t, c, week, out)
            g = a["reconstruction"]
            if g is not None and week < int(t["entry_week"]) + int(g["weeks"]):
                _pay_grant(state, a, t, week, out)
            a["last_week"] = week
            # the treaty's weekly implementation row (no duty: the amounts are in this agreement's own ledger)
            t["weeks_applied"] = int(t["weeks_applied"]) + 1
            t["last_applied_week"] = week
            T._log(state, week, t["id"], "IMPLEMENTED")
        elif s in (T.EXPIRED, T.TERMINATED, T.WITHDRAWN, T.REJECTED):
            end_status, event = (UNPAID_AT_END, "UNPAID_AT_END") if s in (T.EXPIRED, T.TERMINATED) else (VOID, "VOID")
            for c in a["contracts"]:
                if c["status"] in (SCHEDULED, ARREARS):
                    c["status"] = end_status
                    rep = a["reparation"]
                    out.append(_log(state, week, a["treaty_id"], event, contract=c["k"], frm=rep["payer"],
                                    to=rep["payee"], amount=float(c["amount"])))
            a["closed"] = True
    return out


# ------------------------------------------------------------------------------------------- save checks
def errors(state, b) -> list[str]:
    """The peace part of the treaty block is exactly what the rules above can produce (else the load is refused)."""
    bad = ["평화협정 민간 이행 기록이 손상되었습니다"]
    try:
        if not (isinstance(b, dict) and set(b) == _B_KEYS and b["version"] == BLOCK_VERSION
                and isinstance(b["agreements"], list) and isinstance(b["ledger"], list)):
            return bad
        now = int(state.current_week)
        treaties = {int(t["id"]): t for t in state.m44_treaty["treaties"]}
        peace_ids = sorted(i for i, t in treaties.items() if T.CLAUSE_PEACE_CIVIL in t["clauses"])
        ids = [a.get("treaty_id") if isinstance(a, dict) else None for a in b["agreements"]]
        if sorted(x for x in ids if _int(x)) != peace_ids or len(ids) != len(peace_ids):
            return ["평화협정과 이행 조건 기록이 하나씩 맞지 않습니다"]
        ledger = b["ledger"]
        for i, row in enumerate(ledger):
            if not (isinstance(row, dict) and set(row) == _L_KEYS and all(_int(row[k]) for k in (
                    "week", "treaty_id", "contract", "region_uid", "from_uid", "to_uid"))
                    and row["event"] in EVENTS and row["reason"] in REASON_KO and _num(row["amount"])
                    and row["amount"] > 0.0 and 0 <= row["week"] < now and row["treaty_id"] in peace_ids):
                return [f"평화협정 장부 {i}번 줄이 손상되었습니다"]
            if i and row["week"] < ledger[i - 1]["week"]:
                return ["평화협정 장부의 주 순서가 뒤바뀌었습니다"]
        for a in b["agreements"]:
            errs = _agreement_errors(state, a, treaties[a["treaty_id"]], now,
                                     [r for r in ledger if r["treaty_id"] == a["treaty_id"]])
            if errs:
                return errs
        return []
    except (KeyError, TypeError, ValueError, AttributeError, IndexError) as exc:
        return [f"평화협정 민간 이행 기록이 손상되었습니다 ({exc})"]


def _regions_ok(state, x: dict) -> bool:
    return (isinstance(x["regions"], list) and isinstance(x["sovereigns"], list) and 1 <= len(x["regions"])
            <= MAX_REGIONS and len(x["regions"]) == len(x["sovereigns"]) and len(set(x["regions"])) == len(x["regions"])
            and all(_int(u) for u in x["regions"] + x["sovereigns"]) and x["regions"] == sorted(x["regions"]))


def _agreement_errors(state, a, t: dict, now: int, rows: list[dict]) -> list[str]:
    tag = f"평화협정 {t['id']}"
    if not (isinstance(a, dict) and set(a) == _A_KEYS and _int(a["last_week"]) and isinstance(a["closed"], bool)
            and isinstance(a["contracts"], list)):
        return [f"{tag}: 기록 형식이 손상되었습니다"]
    parties = [int(u) for u in t["parties"]]
    rep, g, adm = a["reparation"], a["reconstruction"], a["admin"]
    if rep is None and g is None and adm is None:
        return [f"{tag}: 이행 조건이 없습니다"]
    if rep is not None and not (isinstance(rep, dict) and set(rep) == _REP_KEYS and rep["payer"] in parties
                                and rep["payee"] in parties and rep["payer"] != rep["payee"] and _num(rep["amount"])
                                and 0.0 < rep["amount"] <= AMOUNT_MAX and all(_int(rep[k]) for k in (
                                    "count", "first_offset", "interval"))
                                and 1 <= rep["count"] <= REP_COUNT_MAX and 1 <= rep["interval"] <= REP_INTERVAL_MAX
                                and rep["first_offset"] >= 0
                                and rep["first_offset"] + (rep["count"] - 1) * rep["interval"] < t["duration"]):
        return [f"{tag}: 배상 조건이 손상되었습니다"]
    if g is not None and not (isinstance(g, dict) and set(g) == _GRANT_KEYS and g["funder"] in parties
                              and _regions_ok(state, g) and all(s in parties for s in g["sovereigns"])
                              and _num(g["weekly"]) and 0.0 < g["weekly"] <= AMOUNT_MAX and _int(g["weeks"])
                              and 1 <= g["weeks"] <= t["duration"]):
        return [f"{tag}: 민간 복구 조건이 손상되었습니다"]
    if adm is not None and not (isinstance(adm, dict) and set(adm) == _ADMIN_KEYS and adm["administrator"] in parties
                                and _regions_ok(state, adm)
                                and all(s in parties and s != adm["administrator"] for s in adm["sovereigns"])):
        return [f"{tag}: 임시 민간 행정 조건이 손상되었습니다"]
    if g is not None:
        for ruid, sov in zip(g["regions"], g["sovereigns"]):
            if sov != g["funder"] and not (adm is not None and adm["administrator"] == g["funder"]
                                           and ruid in adm["regions"]):
                return [f"{tag}: 상대 지역 복구에 임시 민간 행정 근거가 없습니다"]
    s = t["status"]
    closed_status = s in T.CLOSED_STATUSES
    if a["closed"] != closed_status:
        return [f"{tag}: 종료 처리 기록이 조약 상태와 맞지 않습니다"]
    in_force_ever = s in (T.IN_FORCE, T.EXPIRED, T.TERMINATED)
    last_in_force = (now - 1) if s == T.IN_FORCE else (int(t["end_week"]) - 1 if in_force_ever else -1)
    if in_force_ever:
        if a["last_week"] != last_in_force:
            return [f"{tag}: 마지막 이행 주가 발효 기간과 맞지 않습니다"]
    elif a["last_week"] != -1:
        return [f"{tag}: 발효 전인데 이행 기록이 있습니다"]
    # contracts: one per installment, status consistent with the calendar and with the ledger
    want_n = rep["count"] if rep is not None else 0
    if len(a["contracts"]) != want_n:
        return [f"{tag}: 배상 계약 수가 회차와 다릅니다"]
    pay_rows = {}
    default_rows = {}
    end_rows = {}
    for r in rows:
        if r["event"] in ("PAYMENT", "LATE_PAYMENT"):
            pay_rows.setdefault(r["contract"], []).append(r)
        elif r["event"] == "DEFAULT":
            default_rows.setdefault(r["contract"], []).append(r)
        elif r["event"] in ("UNPAID_AT_END", "VOID"):
            end_rows.setdefault(r["contract"], []).append(r)
    for k, c in enumerate(a["contracts"]):
        if not (isinstance(c, dict) and set(c) == _C_KEYS and c["k"] == k and c["amount"] == rep["amount"]
                and c["status"] in CONTRACT_KO and _int(c["paid_week"])):
            return [f"{tag}: 배상 계약 {k}번이 손상되었습니다"]
        st = c["status"]
        due = due_week(t, rep, k) if in_force_ever else -1
        pays, defs, ends = pay_rows.get(k, []), default_rows.get(k, []), end_rows.get(k, [])
        if st == SCHEDULED:
            ok = (not closed_status and c["paid_week"] == -1 and (not in_force_ever or due >= now)
                  and not pays and not defs and not ends)
        elif st == PAID:
            ok = (in_force_ever and c["paid_week"] == due <= last_in_force and len(pays) == 1
                  and pays[0]["event"] == "PAYMENT" and pays[0]["week"] == due and not defs and not ends)
        elif st == PAID_LATE:
            ok = (in_force_ever and due < c["paid_week"] <= last_in_force and len(pays) == 1
                  and pays[0]["event"] == "LATE_PAYMENT" and pays[0]["week"] == c["paid_week"] and len(defs) == 1
                  and defs[0]["week"] == due and not ends)
        elif st == ARREARS:
            ok = (s == T.IN_FORCE and c["paid_week"] == -1 and due < now and not pays and len(defs) == 1
                  and defs[0]["week"] == due and not ends)
        elif st == UNPAID_AT_END:
            ok = (s in (T.EXPIRED, T.TERMINATED) and c["paid_week"] == -1 and due <= last_in_force and not pays
                  and len(defs) == 1 and defs[0]["week"] == due and len(ends) == 1
                  and ends[0]["event"] == "UNPAID_AT_END" and ends[0]["week"] == int(t["closed_week"]))
        else:  # VOID
            ok = (s in (T.WITHDRAWN, T.REJECTED) and c["paid_week"] == -1 and not pays and not defs and len(ends) == 1
                  and ends[0]["event"] == "VOID" and ends[0]["week"] == int(t["closed_week"]))
        if not ok:
            return [f"{tag}: 배상 계약 {k}번({st})이 장부·일정과 맞지 않습니다"]
        for r in pays + defs + ends:
            if r["amount"] != c["amount"] or r["from_uid"] != rep["payer"] or r["to_uid"] != rep["payee"]:
                return [f"{tag}: 배상 계약 {k}번의 장부 금액·당사국이 다릅니다"]
    if any(r["contract"] >= want_n or r["contract"] < -1 for r in rows):
        return [f"{tag}: 없는 배상 계약의 장부가 있습니다"]
    # grants: at most one row per (week, region), only inside the grant weeks of the in-force period
    grant_rows = [r for r in rows if r["event"].startswith("GRANT")]
    if grant_rows and g is None:
        return [f"{tag}: 복구 조건 없이 복구 장부가 있습니다"]
    seen = set()
    for r in grant_rows:
        key = (r["week"], r["region_uid"])
        if key in seen or r["region_uid"] not in g["regions"] or r["amount"] != g["weekly"] \
                or r["from_uid"] != g["funder"] or r["contract"] != -1:
            return [f"{tag}: 민간 복구 장부가 겹치거나 조건과 다릅니다"]
        seen.add(key)
        if not (in_force_ever and int(t["entry_week"]) <= r["week"] <= last_in_force
                and r["week"] < int(t["entry_week"]) + g["weeks"]):
            return [f"{tag}: 민간 복구 장부가 지원 기간 밖입니다"]
        if (r["event"] == "GRANT") != (r["reason"] == ""):
            return [f"{tag}: 민간 복구 장부의 사유가 맞지 않습니다"]
    if g is not None and in_force_ever:
        last_grant = min(last_in_force, int(t["entry_week"]) + g["weeks"] - 1)
        n_weeks = max(0, last_grant - int(t["entry_week"]) + 1)
        if len(grant_rows) != n_weeks * len(g["regions"]):
            return [f"{tag}: 민간 복구 장부가 지원 주·지역마다 한 줄이 아닙니다(중복 또는 누락)"]
    return []


# --------------------------------------------------------------------------------------- read-only view
@dataclass(frozen=True, slots=True)
class RegionLayers:
    region_uid: int
    region_name: str
    legal_sovereign: str  # current owner code (region_owner_country_id)
    de_facto_control: str
    civil_admin: str


@dataclass(frozen=True, slots=True)
class PeaceRow:
    treaty_id: int
    party_codes: tuple[str, str]
    status_ko: str
    lines: tuple[str, ...]
    regions: tuple[RegionLayers, ...]
    paid_total: float
    arrears_total: float
    grant_total: float


@dataclass(frozen=True, slots=True)
class PeaceView:
    agreements: tuple[PeaceRow, ...]
    ledger_tail: tuple[str, ...]
    ledger_tail_treaty: tuple[int, ...] = ()  # the treaty id of each ledger_tail line (same order), exact match only

    def row(self, tid: int) -> PeaceRow | None:
        return next((a for a in self.agreements if a.treaty_id == int(tid)), None)


def _code(state, uid: int) -> str:
    r = T._row(state, uid)
    return str(state.country_idx_to_code[r]) if r >= 0 else f"UID {uid}(없음)"


def _region_name(state, ruid: int) -> str:
    r = _region_row(state, ruid)
    return str(state.region_display_names[r]) if r >= 0 else f"지역 UID {ruid}(없음)"


def view(state) -> PeaceView | None:
    b = block(state)
    if not b:
        return None
    rows = []
    for a in sorted(b["agreements"], key=lambda x: int(x["treaty_id"])):
        t = T._find(state, a["treaty_id"])
        led = [r for r in b["ledger"] if r["treaty_id"] == a["treaty_id"]]
        lines: list[str] = []
        rep = a["reparation"]
        paid = sum(float(c["amount"]) for c in a["contracts"] if c["status"] in (PAID, PAID_LATE))
        arrears = sum(float(c["amount"]) for c in a["contracts"] if c["status"] in (ARREARS, UNPAID_AT_END))
        if rep is not None:
            lines.append(f"배상: {_code(state, rep['payer'])} → {_code(state, rep['payee'])} {rep['amount']:,.1f} × "
                         f"{rep['count']}회(발효 주부터 {rep['first_offset']}주 뒤 첫 회, {rep['interval']}주 간격), 기존 국고에서만")
            for c in a["contracts"]:
                due = due_week(t, rep, c["k"]) if t["entry_week"] >= 0 else -1
                when = f"{due}주" if due >= 0 else "발효 예약 후 결정"
                extra = f", {c['paid_week']}주 지급" if c["paid_week"] >= 0 else ""
                why = next((REASON_KO[r["reason"]] for r in led if r["event"] == "DEFAULT"
                            and r["contract"] == c["k"]), "")
                lines.append(f"  {c['k'] + 1}회차 {when}: {CONTRACT_KO[c['status']]}{extra}"
                             + (f" — {why}" if why and c["status"] != PAID_LATE else ""))
        g = a["reconstruction"]
        grant_total = sum(float(r["amount"]) for r in led if r["event"] == "GRANT")
        if g is not None:
            lines.append(f"민간 복구: {_code(state, g['funder'])}가 지역마다 주 {g['weekly']:,.1f}을 {g['weeks']}주 동안 "
                         f"주민 현금으로 지원(지급 합계 {grant_total:,.1f}, 물리적 복구 모델 없음)")
        layers = []
        adm = a["admin"]
        region_uids = sorted(set((g["regions"] if g else []) + (adm["regions"] if adm else [])))
        for ruid in region_uids:
            r = _region_row(state, ruid)
            sov = _code(state, _owner_uid(state, r)) if r >= 0 else "없음"
            if adm is not None and ruid in adm["regions"]:
                i = adm["regions"].index(ruid)
                st = admin_status(state, a, t, i)
                who = _code(state, adm["administrator"])
                ca = (f"{who} 임시 민간 행정 유효" if st == "" else
                      f"{who} 임시 민간 행정 미발효" if st == "NOT_IN_FORCE" else
                      f"{who} 임시 민간 행정 종료(협정 종료, 권한 승계 없음)" if st == "ENDED" else
                      f"{who} 임시 민간 행정 중지 — {REASON_KO[st]}")
            else:
                ca = "없음"
            layers.append(RegionLayers(ruid, _region_name(state, ruid), sov,
                                       f"{sov} (점령 모델 없음: 법적 주권국과 같음, 별도 측정 아님)", ca))
        rows.append(PeaceRow(int(a["treaty_id"]), (t["codes"][0], t["codes"][1]), T.STATUS_KO[t["status"]],
                             tuple(lines), tuple(layers), paid, arrears, grant_total))
    tail, tail_ids = [], []
    for r in b["ledger"][-12:]:
        where = f" {_region_name(state, r['region_uid'])}" if r["region_uid"] >= 0 else ""
        k = f" {r['contract'] + 1}회차" if r["contract"] >= 0 else ""
        why = f" — {REASON_KO[r['reason']]}" if r["reason"] else ""
        tail.append(f"{r['week']}주 평화협정 {r['treaty_id']}{k}{where}: {EVENTS[r['event']]} {r['amount']:,.1f}{why}")
        tail_ids.append(int(r["treaty_id"]))
    return PeaceView(tuple(rows), tuple(reversed(tail)), tuple(reversed(tail_ids)))
