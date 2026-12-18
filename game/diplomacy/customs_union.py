"""ETS-M44: multilateral customs union on the common treaty flow (isolated 1836 treaty pilot, OFF by default).

Canon (master v4.4 §8.3.45, approved 2026-12-16): a customs union is a multilateral trade treaty that independent
states can join, shown in the diplomacy screen's treaty list as a trade-agreement type (no separate window). Its
parties, territory and exceptions, signature/ratification/entry-into-force/withdrawal state, internal duty freedom
and common external tariff must be visible. Its duty effect reaches only the territory of the provisions in force,
through the existing customs and settlement flow; non-members, not-yet-in-force members and excluded territory keep
their existing duty rules, and bonded transit does not by itself earn internal duty freedom. It is managed apart
from the German Confederation, personal unions and Habsburg internal jurisdiction (see ``relations_1836``). Member
markets and treasuries are never merged; sharing common duty revenue and running a joint body are later design.

How the engine settles duty (checked before this module, see docs/m4_4_scope_checklist.md D):

* export duty is paid per departing cargo, importer treasury to exporter treasury (``market`` route settlement);
* import duty is not paid per cargo: the importing market's buyers pay ``rate x import share`` on top of the price
  and it goes to their own treasury. That buyer surcharge is the existing customs flow this module uses;
* general goods are pooled per market each week (this week's production plus this week's arrivals). Buyers take
  the pool pro rata, so what is left unsold (and may be re-exported) has the pool's composition. Units bought are
  consumed by their buyers and never leave the market again.

What a union in force changes, only for markets whose every region is a member's own territory under the treaty
and only for general goods not excluded by the treaty:

* internal leg (both markets in the same union): no export duty. The duty not collected is booked once, here,
  never also as a bilateral treaty waiver;
* import duty of a member market: the free-circulation part of the arrivals pays nothing; every other arrival pays
  the common external tariff (CET) instead of the member's own trade-law import rate, through the buyer surcharge,
  so only on the external units actually bought (cleared) there;
* customs composition is kept per cargo in transit (``cargo``: [cargo id, union, free qty, external qty]). On an
  internal leg the cargo's free quantity is its share of the exporting pool that was in free circulation (own
  production in union territory plus arrivals' free parts); the rest is external and not yet cleared, and only that
  rest pays the CET where it is bought. Nothing is inferred from the last departure country: bonded transit
  X->A->B pays once, at B, and a mixed pool sold partly at A and partly re-exported to B pays for each external
  unit once, where it is consumed. A unit already cleared is consumed by its buyer and cannot be re-exported in
  this engine, so the free part of a cargo is union-origin goods (a cleared unit would count as free as well);
* strategic goods (47..56) keep their existing rules (regional stocks carried over weeks; technical exclusion).

The CET is an ad valorem isolated test value and is shown as synthetic everywhere. No historical tariff schedule is
used: the 1837-39 schedules post-date the start and the historical duties were per weight, not percentages.

Every change of a union is one ledger row applied by ``_step``; a loaded block is checked by replaying its ledger
from nothing and comparing the result with the saved unions, so a save can neither invent a state nor book a week
twice.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import numpy as np

from game.core.constants import (
    ESCROW_IN_TRANSIT,
    GENERAL_GOOD_END,
    GOOD_CODE_BY_ID,
    GOOD_DISPLAY_NAMES,
    MARKET_GOOD_COUNT,
    STRATEGIC_MARKET_START,
)
from game.diplomacy import treaties as _t

KEY = _t.CU_KEY  # optional key of SimState.m44_treaty: absent until the first union is proposed
TREATY_TYPE_CU = "treaty.customs_union"
TYPE_NAME = "통상 협정 · 관세동맹(다자)"

# TODO(balance): isolated synthetic test values, not adopted rules. The CET is NOT a historical tariff.
CET_MIN, CET_MAX, CET_DEFAULT = 0.0, 0.5, 0.125
CET_SYNTHETIC_LABEL = "합성 시험값(역사 관세 아님)"
ENTRY_DELAY_MIN, ENTRY_DELAY_MAX = _t.ENTRY_DELAY_MIN, _t.ENTRY_DELAY_MAX
DURATION_MIN, DURATION_MAX = _t.DURATION_MIN, _t.DURATION_MAX
ENTRY_DELAY_DEFAULT, DURATION_DEFAULT = _t.ENTRY_DELAY_DEFAULT, _t.DURATION_DEFAULT
NOTICE_WEEKS = _t.TERMINATION_NOTICE_WEEKS
MAX_INVITEES = 16

# union statuses (same words as the bilateral flow)
PROPOSED, SIGNED, RATIFIED, IN_FORCE = _t.PROPOSED, _t.SIGNED, _t.RATIFIED, _t.IN_FORCE
EXPIRED, TERMINATED, WITHDRAWN, REJECTED = _t.EXPIRED, _t.TERMINATED, _t.WITHDRAWN, _t.REJECTED
U_OPEN = (PROPOSED, SIGNED, RATIFIED, IN_FORCE)
U_STATUS_KO = {PROPOSED: "제안됨(초청국 서명 대기)", SIGNED: "서명 완료(비준 대기)", RATIFIED: "비준 완료(발효 예약)",
               IN_FORCE: "발효 중", EXPIRED: "만료", TERMINATED: "종료(회원 2국 미만)", WITHDRAWN: "철회",
               REJECTED: "불성립(서명국 2국 미만)"}
# member statuses
M_INVITED, M_SIGNED, M_RATIFIED, M_IN_FORCE = "INVITED", "SIGNED", "RATIFIED", "IN_FORCE"
M_DECLINED, M_WITHDRAWN, M_LEFT, M_ENDED = "DECLINED", "WITHDRAWN", "LEFT", "ENDED"
M_ACTIVE = (M_INVITED, M_SIGNED, M_RATIFIED, M_IN_FORCE)
M_STATUS_KO = {M_INVITED: "초청됨(서명 전)", M_SIGNED: "서명", M_RATIFIED: "비준(발효 예약)", M_IN_FORCE: "발효 중",
               M_DECLINED: "거절", M_WITHDRAWN: "발효 전 철회", M_LEFT: "탈퇴", M_ENDED: "조약 종료"}

ACTIONS = ("cu_propose", "cu_sign", "cu_decline", "cu_ratify", "cu_withdraw", "cu_leave")
REASON_KO: dict[str, str] = {
    "M44CU_BAD_PARTIES": f"초청국은 1~{MAX_INVITEES}개 나라, 서로 다르고 제안국이 아니어야 합니다",
    "M44CU_BAD_CET": f"공동 대외관세는 {CET_MIN:.0%}~{CET_MAX:.0%} 사이여야 합니다",
    "M44CU_BAD_GOODS": "제외 품목은 일반 재화 번호여야 합니다",
    "M44CU_BAD_REGIONS": "제외 영토에 존재하지 않는 지역이 있습니다",
    "M44CU_ALREADY_MEMBER": "당사국 가운데 이미 다른 관세동맹에 초청·서명·비준·발효 중인 나라가 있습니다",
    "M44CU_NO_TERRITORY": "제외 영토를 빼면 이 나라의 적용 영토가 없습니다",
    "M44CU_TOO_LATE": "지금 비준하면 발효 대기 뒤가 조약 종료 이후라 발효할 수 없습니다",
    "M44CU_NOT_INVITED": "초청을 받은 나라만 서명하거나 거절할 수 있습니다",
}
for _k, _v in REASON_KO.items():
    _t.REASON_KO.setdefault(_k, _v)  # one Korean text table for the treaty tab and the worker's refusals

EVENT_KO = {"PROPOSED": "관세동맹 제안", "SIGNED": "서명", "DECLINED": "거절", "RATIFIED": "비준",
            "WITHDRAWN": "발효 전 철회", "NOTICE": "탈퇴 통보", "IN_FORCE": "관세동맹 발효",
            "MEMBER_IN_FORCE": "회원 발효", "LEFT": "탈퇴", "EXPIRED": "만료", "IMPLEMENTED": "이행"}
_ROW_KEYS = frozenset({"week", "union_id", "event", "uid", "data"})
_U_KEYS = frozenset({"id", "type", "proposer", "cet_rate", "excluded_goods", "excluded_regions", "entry_delay",
                     "duration", "status", "proposed_week", "entry_week", "end_week", "end_reason", "closed_week",
                     "weeks_applied", "last_applied_week", "cet_total", "waived_total", "union_qty_total", "members"})
_M_KEYS = frozenset({"uid", "code", "status", "signed_week", "ratified_week", "entry_week", "notice_week",
                     "leave_week", "out_week", "territory"})
_BLOCK_KEYS = frozenset({"next_id", "unions", "ledger", "cargo"})
_QTY_TOL = 1e-9  # relative: a cargo's free + external quantities equal its escrow quantity
MEASURED = "measured"


def good_name(g: int) -> str:
    code = GOOD_CODE_BY_ID[int(g)]
    return GOOD_DISPLAY_NAMES.get(code, code)


def quote_duty(qty: float, price: float, rate: float) -> float:
    """Ad valorem duty quote: quantity x price x rate. The kernel's buyer surcharge settles the same product."""
    return float(qty) * float(price) * float(rate)


# ------------------------------------------------------------------------------------------------- block access
def block(state) -> dict | None:
    d = getattr(state, "m44_treaty", None)
    return d.get(KEY) if d else None


def _ensure(state) -> dict:
    d = state.m44_treaty
    if KEY not in d:
        d[KEY] = {"next_id": 1, "unions": [], "ledger": [], "cargo": []}
    return d[KEY]


def _find(b: dict, uid_: int) -> dict | None:
    for u in b["unions"]:
        if int(u["id"]) == int(uid_):
            return u
    return None


def _member(u: dict, uid: int) -> dict | None:
    for m in u["members"]:
        if int(m["uid"]) == int(uid):
            return m
    return None


def _count(u: dict, *statuses: str) -> int:
    return sum(1 for m in u["members"] if m["status"] in statuses)


def _row_of(state, uid: int) -> int:
    return _t._row(state, uid)


def _territory(state, c: int, excluded_regions) -> list[int]:
    """Region UIDs the member brings into the union: its own regions now, minus the treaty's excluded regions."""
    owned = np.nonzero(np.asarray(state.region_owner_country_id) == int(c))[0]
    ex = {int(x) for x in excluded_regions}
    return sorted(int(state.region_uid[r]) for r in owned if int(state.region_uid[r]) not in ex)


# ------------------------------------------------------------------------------------- one transition function
def _new_member(uid: int, code: str, status: str) -> dict:
    return {"uid": int(uid), "code": str(code), "status": status, "signed_week": -1, "ratified_week": -1,
            "entry_week": -1, "notice_week": -1, "leave_week": -1, "out_week": -1, "territory": []}


def _end_members(u: dict, week: int, statuses=(M_INVITED, M_SIGNED, M_RATIFIED, M_IN_FORCE)) -> None:
    for m in u["members"]:
        if m["status"] in statuses:
            m["status"], m["out_week"] = M_ENDED, int(week)


def _close(u: dict, status: str, week: int, reason: str = "") -> None:
    u["status"], u["closed_week"], u["end_reason"] = status, int(week), reason
    _end_members(u, week)


def _close_signing(u: dict, week: int) -> None:
    if u["status"] == PROPOSED and _count(u, M_INVITED) == 0:
        if _count(u, M_SIGNED) >= 2:
            u["status"] = SIGNED
        else:
            _close(u, REJECTED, week)


def _after_withdrawal(u: dict, m: dict, week: int) -> None:
    s = u["status"]
    if s == PROPOSED:
        if int(m["uid"]) == int(u["proposer"]) or _count(u, M_INVITED, M_SIGNED) < 2:
            _close(u, WITHDRAWN, week)
        else:
            _close_signing(u, week)
    elif s == SIGNED:
        if _count(u, M_SIGNED, M_RATIFIED) < 2:
            _close(u, WITHDRAWN, week)
    elif s == RATIFIED and _count(u, M_RATIFIED) < 2:
        if _count(u, M_SIGNED, M_RATIFIED) >= 2:
            u["status"], u["entry_week"], u["end_week"] = SIGNED, -1, -1  # schedule lapses until 2 ratify again
            for x in u["members"]:
                if x["status"] == M_RATIFIED:
                    x["entry_week"] = -1
        else:
            _close(u, WITHDRAWN, week)


def _step(b: dict, row: dict) -> None:
    """Apply one ledger row. Used by the engine for every change and by ``errors`` to replay a loaded block."""
    ev, w, uid, d = row["event"], int(row["week"]), int(row["uid"]), row["data"]
    if ev == "PROPOSED":
        u = {"id": int(row["union_id"]), "type": TREATY_TYPE_CU, "proposer": uid, "cet_rate": float(d["cet_rate"]),
             "excluded_goods": list(d["excluded_goods"]), "excluded_regions": list(d["excluded_regions"]),
             "entry_delay": int(d["entry_delay"]), "duration": int(d["duration"]), "status": PROPOSED,
             "proposed_week": w, "entry_week": -1, "end_week": -1, "end_reason": "", "closed_week": -1,
             "weeks_applied": 0, "last_applied_week": -1, "cet_total": 0.0, "waived_total": 0.0,
             "union_qty_total": 0.0, "members": []}
        for k, (muid, code) in enumerate(d["members"]):
            m = _new_member(muid, code, M_SIGNED if k == 0 else M_INVITED)
            if k == 0:
                m["signed_week"], m["territory"] = w, list(d["territory"])
            u["members"].append(m)
        b["unions"].append(u)
        b["next_id"] = max(int(b["next_id"]), u["id"] + 1)
        return
    u = _find(b, row["union_id"])
    if u is None:
        raise KeyError(f"union {row['union_id']}")
    m = _member(u, uid) if uid >= 0 else None
    if uid >= 0 and m is None:
        raise KeyError(f"member {uid}")
    if ev == "SIGNED":
        m["status"], m["signed_week"], m["territory"] = M_SIGNED, w, list(d["territory"])
        _close_signing(u, w)
    elif ev == "DECLINED":
        m["status"], m["out_week"] = M_DECLINED, w
        _close_signing(u, w)
    elif ev == "RATIFIED":
        m["status"], m["ratified_week"] = M_RATIFIED, w
        if u["status"] == SIGNED and _count(u, M_RATIFIED) >= 2:
            u["status"] = RATIFIED
            u["entry_week"] = w + u["entry_delay"]
            u["end_week"] = u["entry_week"] + u["duration"]
            for x in u["members"]:
                if x["status"] == M_RATIFIED:
                    x["entry_week"] = max(u["entry_week"], x["ratified_week"] + u["entry_delay"])
        elif u["status"] in (RATIFIED, IN_FORCE):
            m["entry_week"] = max(u["entry_week"], w + u["entry_delay"])
    elif ev == "WITHDRAWN":
        m["status"], m["out_week"] = M_WITHDRAWN, w
        _after_withdrawal(u, m, w)
    elif ev == "NOTICE":
        m["notice_week"], m["leave_week"] = w, min(w + NOTICE_WEEKS, u["end_week"])
    elif ev == "IN_FORCE":
        u["status"] = IN_FORCE
        for x in u["members"]:
            if x["status"] == M_RATIFIED and x["entry_week"] <= w:
                x["status"] = M_IN_FORCE
    elif ev == "MEMBER_IN_FORCE":
        m["status"] = M_IN_FORCE
    elif ev == "LEFT":
        m["status"], m["out_week"] = M_LEFT, w
        if _count(u, M_IN_FORCE) < 2:
            _close(u, TERMINATED, w, "TERMINATION")
    elif ev == "EXPIRED":
        _close(u, EXPIRED, w, "EXPIRY")
    elif ev == "IMPLEMENTED":
        u["weeks_applied"] += 1
        u["last_applied_week"] = w
        u["cet_total"] += float(d["cet"])
        u["waived_total"] += float(d["waived"])
        u["union_qty_total"] += float(d["union_qty"])
    else:
        raise KeyError(f"event {ev}")


def _emit(state, b: dict, union_id: int, event: str, uid: int = -1, data: dict | None = None) -> dict:
    row = {"week": int(state.current_week), "union_id": int(union_id), "event": event, "uid": int(uid),
           "data": data or {}}
    _step(b, row)
    b["ledger"].append(row)
    u = _find(b, union_id)
    return {"type": "CU_" + event, "union_id": int(union_id), "week": int(state.current_week),
            "country_uid": int(uid), "status": u["status"] if u else ""}


# --------------------------------------------------------------------------------- the one permission rule
def _active_union_of(b: dict | None, uid: int) -> dict | None:
    if not b:
        return None
    for u in b["unions"]:
        if u["status"] in U_OPEN:
            m = _member(u, uid)
            if m is not None and m["status"] in M_ACTIVE:
                return u
    return None


def _valid_good(g) -> bool:
    return _t._int(g) and 0 <= g < GENERAL_GOOD_END


def action_block(state, c: int, action: str, union_id: int = -1, *, invitees=(), cet_rate: float = CET_DEFAULT,
                 excluded_goods=(), excluded_regions=(), entry_delay: int = ENTRY_DELAY_DEFAULT,
                 duration: int = DURATION_DEFAULT) -> str | None:
    """Why country row ``c`` may not take ``action`` now (a REASON_KO code), or None. Changes nothing.

    The engine applies every customs-union command with this; the view precomputes it for the UI and the AI."""
    if not _t.is_on(state):
        return "M44A_OFF"
    n_c = _t._n_countries(state)
    if not (0 <= c < n_c) or action not in ACTIONS:
        return "M44A_BAD_COUNTRY"
    b = block(state)
    if action == "cu_propose":
        inv = list(invitees)
        if not (1 <= len(inv) <= MAX_INVITEES and all(_t._int(q) and 0 <= q < n_c for q in inv)
                and len(set(inv)) == len(inv) and c not in inv):
            return "M44CU_BAD_PARTIES"
        if not (_t._int(entry_delay) and _t._int(duration) and ENTRY_DELAY_MIN <= entry_delay <= ENTRY_DELAY_MAX
                and DURATION_MIN <= duration <= DURATION_MAX):
            return "M44A_BAD_TERMS"
        if not (_t._num(cet_rate) and CET_MIN <= float(cet_rate) <= CET_MAX):
            return "M44CU_BAD_CET"
        if not all(_valid_good(g) for g in excluded_goods) or len(set(excluded_goods)) != len(list(excluded_goods)):
            return "M44CU_BAD_GOODS"
        known = {int(x) for x in np.asarray(state.region_uid)}
        if not all(_t._int(x) and int(x) in known for x in excluded_regions) \
                or len(set(excluded_regions)) != len(list(excluded_regions)):
            return "M44CU_BAD_REGIONS"
        parties = [c, *inv]
        if not all(_t._has_market(state, p) for p in parties):
            return "M44A_NO_MARKET"
        if any(_t._trade_closed(state, p) for p in parties):
            return "M44A_TRADE_CLOSED"
        if any(_active_union_of(b, int(state.country_uid[p])) is not None for p in parties):
            return "M44CU_ALREADY_MEMBER"
        if not _territory(state, c, excluded_regions):
            return "M44CU_NO_TERRITORY"
        return None
    u = _find(b, union_id) if b else None
    if u is None:
        return "M44A_UNKNOWN_TREATY"
    me = int(state.country_uid[c])
    m = _member(u, me)
    if m is None:
        return "M44A_NOT_PARTY"
    st, ms = u["status"], m["status"]
    if action in ("cu_sign", "cu_decline"):
        if st != PROPOSED:
            return "M44A_WRONG_STAGE"
        if ms != M_INVITED:
            return "M44A_ALREADY_SIGNED" if ms == M_SIGNED else "M44CU_NOT_INVITED"
        if action == "cu_sign":
            if _t._trade_closed(state, c):
                return "M44A_TRADE_CLOSED"
            if not _territory(state, c, u["excluded_regions"]):
                return "M44CU_NO_TERRITORY"
        return None
    if action == "cu_ratify":
        if st not in (SIGNED, RATIFIED, IN_FORCE) or ms not in (M_SIGNED, M_RATIFIED):
            return "M44A_WRONG_STAGE"
        if ms == M_RATIFIED:
            return "M44A_ALREADY_RATIFIED"
        if _t._trade_closed(state, c):
            return "M44A_TRADE_CLOSED"
        if st in (RATIFIED, IN_FORCE) and max(u["entry_week"], int(state.current_week) + u["entry_delay"]) \
                >= u["end_week"]:
            return "M44CU_TOO_LATE"
        return None
    if action == "cu_withdraw":
        return None if st in U_OPEN and ms in (M_SIGNED, M_RATIFIED) else "M44A_WRONG_STAGE"
    # cu_leave: notice of withdrawal from a union in force
    if st != IN_FORCE or ms != M_IN_FORCE:
        return "M44A_WRONG_STAGE"
    if m["notice_week"] >= 0:
        return "M44A_NOTICE_GIVEN"
    return None


def apply(state, c: int, action: str, union_id: int = -1, *, invitees=(), cet_rate: float = CET_DEFAULT,
          excluded_goods=(), excluded_regions=(), entry_delay: int = ENTRY_DELAY_DEFAULT,
          duration: int = DURATION_DEFAULT) -> tuple[str, list[dict]]:
    """Apply one customs-union action of country row ``c`` (engine, command phase). Refused actions change nothing."""
    code = action_block(state, c, action, union_id, invitees=invitees, cet_rate=cet_rate,
                        excluded_goods=excluded_goods, excluded_regions=excluded_regions, entry_delay=entry_delay,
                        duration=duration)
    if code is not None:
        return code, []
    b = _ensure(state)
    me = int(state.country_uid[c])
    if action == "cu_propose":
        nid = int(b["next_id"])
        ex_r = sorted(int(x) for x in excluded_regions)
        members = [[int(state.country_uid[p]), str(state.country_idx_to_code[p])] for p in [c, *invitees]]
        data = {"members": members, "territory": _territory(state, c, ex_r), "cet_rate": float(cet_rate),
                "excluded_goods": sorted(int(g) for g in excluded_goods), "excluded_regions": ex_r,
                "entry_delay": int(entry_delay), "duration": int(duration)}
        return _t.OK, [_emit(state, b, nid, "PROPOSED", me, data)]
    u = _find(b, union_id)
    if action == "cu_sign":
        return _t.OK, [_emit(state, b, union_id, "SIGNED", me, {"territory": _territory(state, c,
                                                                                        u["excluded_regions"])})]
    event = {"cu_decline": "DECLINED", "cu_ratify": "RATIFIED", "cu_withdraw": "WITHDRAWN", "cu_leave": "NOTICE"}[action]
    return _t.OK, [_emit(state, b, union_id, event, me)]


# ------------------------------------------------------------------------------------------------ the calendar
def _due_rows(u: dict, week: int) -> list[tuple[str, int]]:
    """The calendar rows due for union ``u`` at ``week`` in the order they are applied (one at a time)."""
    if u["status"] == RATIFIED and week >= u["entry_week"]:
        return [("IN_FORCE", -1)]
    if u["status"] != IN_FORCE:
        return []
    if week >= u["end_week"]:
        return [("EXPIRED", -1)]
    for m in u["members"]:
        if m["status"] == M_RATIFIED and 0 <= m["entry_week"] <= week:
            return [("MEMBER_IN_FORCE", int(m["uid"]))]
    for m in u["members"]:
        if m["status"] == M_IN_FORCE and 0 <= m["leave_week"] <= week:
            return [("LEFT", int(m["uid"]))]
    return []


def advance_week_start(state) -> list[dict]:
    """After this week's commands, before any market: scheduled entry into force, members' entry, departures, end."""
    b = block(state)
    if not b:
        return []
    out: list[dict] = []
    week = int(state.current_week)
    for u in sorted(b["unions"], key=lambda x: int(x["id"])):
        while True:
            due = _due_rows(u, week)
            if not due:
                break
            ev, uid = due[0]
            out.append(_emit(state, b, int(u["id"]), ev, uid))
    return out


# --------------------------------------------------------------------------------------------- market arrays
def _covered_markets(state, u: dict) -> dict[int, int]:
    """{market row: member country row} for members in force whose market is wholly their own union territory."""
    out: dict[int, int] = {}
    owner = np.asarray(state.region_owner_country_id)
    rmk = np.asarray(state.region_market_id)
    ruid = np.asarray(state.region_uid)
    for m in u["members"]:
        if m["status"] != M_IN_FORCE:
            continue
        c = _row_of(state, m["uid"])
        if c < 0 or _t._trade_closed(state, c):
            continue
        terr = set(m["territory"])
        for mk in np.nonzero(np.asarray(state.market_owner_country_id) == c)[0]:
            regs = np.nonzero(rmk == mk)[0]
            if regs.shape[0] and all(int(owner[r]) == c and int(ruid[r]) in terr for r in regs):
                out[int(mk)] = c
    return out


def market_arrays(state):
    """(CustomsUnionArrays for the kernel, [union ids by index], {market: member row}) or None when no union is
    in force anywhere. Only general goods not excluded by the treaty are in scope."""
    from game.economy.market import CustomsUnionArrays

    b = block(state)
    if not b:
        return None
    unions = [u for u in sorted(b["unions"], key=lambda x: int(x["id"])) if u["status"] == IN_FORCE]
    n_mk, n_c = int(state.market_id.shape[0]), _t._n_countries(state)
    arr = CustomsUnionArrays.neutral(n_mk, n_c, int(state.escrow_status.shape[0]))
    if unions:
        arr.union_cet = np.array([float(u["cet_rate"]) for u in unions], dtype=np.float64)
        arr.union_scope = np.zeros((len(unions), MARKET_GOOD_COUNT), dtype=np.int8)
    covered: dict[int, int] = {}
    for k, u in enumerate(unions):
        arr.union_scope[k, :STRATEGIC_MARKET_START] = 1
        for g in u["excluded_goods"]:
            arr.union_scope[k, int(g)] = 0
        for mk, c in _covered_markets(state, u).items():
            arr.market_union[mk] = k
            covered[mk] = c
    return arr, [int(u["id"]) for u in unions], covered


def take_arrivals(state, flags: np.ndarray, arrays) -> None:
    """After stage 1 (actual delivery): the free part of a cargo delivered this week to a market of the same union in
    force adds to that market's free-circulation arrivals (its external part stays external); every settled cargo
    (delivered or lost) leaves the customs record."""
    b = block(state)
    if not b or not b["cargo"]:
        return
    status = {int(x[0]): (int(x[1]), float(x[2]), float(x[3])) for x in b["cargo"]}
    keep = []
    for slot in range(flags.shape[0]):
        if flags[slot] == 0:
            continue
        cid = int(state.escrow_cargo_id[slot])
        if cid not in status:
            continue
        union_id, free_q, _ext_q = status.pop(cid)
        if flags[slot] != 1 or arrays is None:
            continue
        arr, ids, _cov = arrays
        g = int(state.escrow_good_id[slot])
        dest = int(state.escrow_dest_region[slot])
        if not (0 <= g < GENERAL_GOOD_END) or dest < 0:
            continue
        mk = int(state.region_market_id[dest])
        k = int(arr.market_union[mk]) if 0 <= mk < arr.market_union.shape[0] else -1
        if k >= 0 and ids[k] == union_id and arr.union_scope[k, g]:
            arr.arrived_union[mk, g] += min(free_q, float(state.escrow_qty[slot]))
    in_transit = {int(state.escrow_cargo_id[s]) for s in np.nonzero(np.asarray(state.escrow_status) == ESCROW_IN_TRANSIT)[0]}
    for cid, (union_id, free_q, ext_q) in sorted(status.items()):
        if cid in in_transit:
            keep.append([cid, union_id, free_q, ext_q])
    b["cargo"] = keep


def record_week(state, arrays) -> list[dict]:
    """After stage 4: the customs composition of new internal-leg cargo, then one IMPLEMENTED row per union in force
    and this week's measured record by member (CET its buyers paid, free-circulation arrivals, export duty it did not
    collect on internal legs)."""
    b = block(state)
    if not b or arrays is None:
        return []
    arr, ids, covered = arrays
    out: list[dict] = []
    new = []
    for slot in np.nonzero(arr.dispatch_union >= 0)[0]:
        q = float(state.escrow_qty[slot])
        free_q = min(q, float(arr.dispatch_free_qty[slot]))
        new.append([int(state.escrow_cargo_id[slot]), int(ids[int(arr.dispatch_union[slot])]), free_q,
                    max(0.0, q - free_q)])
    if new:
        b["cargo"] = sorted(b["cargo"] + new)
    week = int(state.current_week)
    rows = []
    for k, union_id in enumerate(ids):
        u = _find(b, union_id)
        if u["status"] != IN_FORCE or int(u["last_applied_week"]) >= week:
            continue
        per = []
        for m in sorted(u["members"], key=lambda x: int(x["uid"])):
            c = _row_of(state, m["uid"])
            mks = [mk for mk, cc in sorted(covered.items()) if cc == c and int(arr.market_union[mk]) == k]
            if m["status"] != M_IN_FORCE or not mks:
                continue
            cet = qty = 0.0
            for mk in mks:
                cet += float(arr.cet_charged[mk])
                for g in range(GENERAL_GOOD_END):
                    qty += float(arr.arrived_union[mk, g])
            waived = 0.0
            for i in range(arr.waived_export.shape[1]):
                waived += float(arr.waived_export[c, i])
            per.append([int(union_id), int(m["uid"]), cet, qty, waived])
        cet_t = qty_t = waived_t = 0.0
        for r in per:
            cet_t += r[2]
            qty_t += r[3]
            waived_t += r[4]
        rows.extend(per)
        out.append(_emit(state, b, union_id, "IMPLEMENTED", -1, {"cet": cet_t, "waived": waived_t,
                                                                  "union_qty": qty_t}))
    b[MEASURED] = {"week": week, "rows": rows}
    return out


# -------------------------------------------------------------------------------------- save / hash / checks
def _num(x) -> bool:
    return _t._num(x)


def _row_ok(r: Any) -> bool:
    if not (isinstance(r, dict) and set(r) == _ROW_KEYS and _t._int(r["week"]) and _t._int(r["union_id"])
            and r["union_id"] > 0 and r["event"] in EVENT_KO and _t._int(r["uid"]) and isinstance(r["data"], dict)):
        return False
    d, ev = r["data"], r["event"]
    if ev == "PROPOSED":
        if set(d) != {"members", "territory", "cet_rate", "excluded_goods", "excluded_regions", "entry_delay",
                      "duration"}:
            return False
        mem = d["members"]
        ok = (isinstance(mem, list) and 2 <= len(mem) <= MAX_INVITEES + 1
              and all(isinstance(x, list) and len(x) == 2 and _t._int(x[0]) and isinstance(x[1], str) for x in mem)
              and len({x[0] for x in mem}) == len(mem) and mem[0][0] == r["uid"]
              and _num(d["cet_rate"]) and CET_MIN <= d["cet_rate"] <= CET_MAX
              and isinstance(d["excluded_goods"], list) and all(_valid_good(g) for g in d["excluded_goods"])
              and d["excluded_goods"] == sorted(set(d["excluded_goods"]))
              and isinstance(d["excluded_regions"], list) and all(_t._int(x) for x in d["excluded_regions"])
              and d["excluded_regions"] == sorted(set(d["excluded_regions"]))
              and _t._int(d["entry_delay"]) and ENTRY_DELAY_MIN <= d["entry_delay"] <= ENTRY_DELAY_MAX
              and _t._int(d["duration"]) and DURATION_MIN <= d["duration"] <= DURATION_MAX
              and _terr_ok(d["territory"]) and not set(d["territory"]) & set(d["excluded_regions"]))
        return ok
    if ev == "SIGNED":
        return set(d) == {"territory"} and _terr_ok(d["territory"]) and r["uid"] >= 0
    if ev == "IMPLEMENTED":
        return (set(d) == {"cet", "waived", "union_qty"} and all(_num(d[k]) and d[k] >= 0.0 for k in d)
                and r["uid"] == -1)
    if ev in ("IN_FORCE", "EXPIRED"):
        return not d and r["uid"] == -1
    return not d and r["uid"] >= 0


def _terr_ok(t: Any) -> bool:
    return isinstance(t, list) and len(t) >= 1 and all(_t._int(x) for x in t) and t == sorted(set(t))


def errors(state, raw: Any) -> list[str]:
    """Problems with the customs-union block (empty when sound). Replays the ledger with the same transition
    function and requires the saved unions to be exactly the result, every due calendar row to be there, one
    IMPLEMENTED row per week in force, and the customs-status record to name cargo in transit only."""
    bad = "관세동맹 기록이 손상되었습니다"
    try:
        if not (isinstance(raw, dict) and set(raw) in (_BLOCK_KEYS, _BLOCK_KEYS | {MEASURED})
                and _t._int(raw["next_id"]) and isinstance(raw["unions"], list) and isinstance(raw["ledger"], list)
                and isinstance(raw["cargo"], list)):
            return [bad + "(형식)"]
        now = int(state.current_week)
        ledger = raw["ledger"]
        for i, r in enumerate(ledger):
            if not _row_ok(r) or not (0 <= r["week"] < now) or (i and r["week"] < ledger[i - 1]["week"]):
                return [bad + f"(원장 {i}번 줄)"]
        rebuilt = {"next_id": 1, "unions": [], "ledger": [], "cargo": []}
        for r in ledger:
            if r["event"] == "PROPOSED":
                if r["union_id"] != rebuilt["next_id"]:
                    return [bad + "(동맹 번호 순서)"]
            elif _find(rebuilt, r["union_id"]) is None:
                return [bad + "(없는 동맹의 기록)"]
            _replay_guard(rebuilt, r)
            _step(rebuilt, r)
        if rebuilt["unions"] != raw["unions"] or rebuilt["next_id"] != raw["next_id"]:
            return [bad + "(동맹 상태가 원장 재생 결과와 다름)"]
        for u in raw["unions"]:
            if set(u) != _U_KEYS or any(set(m) != _M_KEYS for m in u["members"]):
                return [bad + "(항목 구성)"]
            for m in u["members"]:
                rr = _row_of(state, m["uid"])
                if rr < 0 or str(state.country_idx_to_code[rr]) != m["code"]:
                    return [bad + f"(회원 UID {m['uid']}가 상태의 나라와 맞지 않음)"]
            if _due_rows(u, now - 1):
                return [bad + f"(동맹 {u['id']}: 지난주까지 처리됐어야 할 발효·탈퇴·만료 기록이 없음)"]
            weeks = [r["week"] for r in ledger if r["union_id"] == u["id"] and r["event"] == "IMPLEMENTED"]
            if u["entry_week"] >= 0 and u["status"] in (IN_FORCE, EXPIRED, TERMINATED):
                last = now if u["status"] == IN_FORCE else u["closed_week"]
                want = list(range(u["entry_week"], last))
            else:
                want = []
            if weeks != want:
                return [bad + f"(동맹 {u['id']}: 이행 기록이 발효 주마다 한 번씩이 아님)"]
        known_u = {u["id"] for u in raw["unions"]}
        qty_of = _in_transit_qty(state)
        prev = None
        for x in raw["cargo"]:
            if not (isinstance(x, list) and len(x) == 4 and _t._int(x[0]) and _t._int(x[1]) and x[1] in known_u
                    and x[0] in qty_of and (prev is None or x[0] > prev) and _num(x[2]) and _num(x[3])
                    and x[2] > 0.0 and x[3] >= 0.0
                    and abs(x[2] + x[3] - qty_of[x[0]]) <= _QTY_TOL * max(1.0, qty_of[x[0]])):
                return [bad + "(화물 통관 상태 기록)"]
            prev = x[0]
        if MEASURED in raw:
            errs = _measured_errors(raw, now)
            if errs:
                return errs
        return []
    except (KeyError, TypeError, ValueError, AttributeError, IndexError) as exc:
        return [bad + f" ({exc})"]


def _in_transit_qty(state) -> dict[int, float]:
    st = np.asarray(state.escrow_status)
    return {int(state.escrow_cargo_id[s]): float(state.escrow_qty[s]) for s in np.nonzero(st == ESCROW_IN_TRANSIT)[0]}


def upgrade_legacy_cargo(state, raw: Any) -> None:
    """Saves written before the per-cargo composition (``[cargo id, union]`` rows) gave union status to a cargo only
    when its whole pool was in free circulation, so such a cargo was wholly free: ``[id, union, qty, 0.0]``. Rows that
    do not name a cargo in transit are left as they are for ``errors`` to refuse."""
    if not (isinstance(raw, dict) and isinstance(raw.get("cargo"), list)):
        return
    qty_of = _in_transit_qty(state)
    out = []
    for x in raw["cargo"]:
        if isinstance(x, list) and len(x) == 2 and _t._int(x[0]) and x[0] in qty_of:
            x = [x[0], x[1], qty_of[x[0]], 0.0]
        out.append(x)
    raw["cargo"] = out


def _replay_guard(b: dict, r: dict) -> None:
    """Rows a real run cannot write: an action on a member in the wrong state, a calendar row before it is due."""
    ev = r["event"]
    if ev == "PROPOSED":
        if any(_active_union_of(b, x[0]) is not None for x in r["data"]["members"]):
            raise ValueError("member already active elsewhere")
        return
    u = _find(b, r["union_id"])
    m = _member(u, r["uid"]) if r["uid"] >= 0 else None
    need = {"SIGNED": (PROPOSED, (M_INVITED,)), "DECLINED": (PROPOSED, (M_INVITED,)),
            "RATIFIED": ((SIGNED, RATIFIED, IN_FORCE), (M_SIGNED,)),
            "WITHDRAWN": (U_OPEN, (M_SIGNED, M_RATIFIED)), "NOTICE": (IN_FORCE, (M_IN_FORCE,))}
    if ev in need:
        us, mss = need[ev]
        us = (us,) if isinstance(us, str) else us
        if u["status"] not in us or m is None or m["status"] not in mss:
            raise ValueError(f"{ev} in wrong state")
        if ev == "NOTICE" and m["notice_week"] >= 0:
            raise ValueError("second notice")
        if ev == "RATIFIED" and u["status"] in (RATIFIED, IN_FORCE) \
                and max(u["entry_week"], r["week"] + u["entry_delay"]) >= u["end_week"]:
            raise ValueError("ratified too late")
    elif ev == "IMPLEMENTED":
        if u["status"] != IN_FORCE or u["last_applied_week"] >= r["week"]:
            raise ValueError("implementation outside force or twice")
    else:
        due = _due_rows(u, r["week"])
        if not due or due[0] != (ev, r["uid"]):
            raise ValueError(f"calendar row {ev} not due")


def _measured_errors(raw: dict, now: int) -> list[str]:
    bad = ["관세동맹의 지난주 실측 기록이 손상되었습니다"]
    m = raw[MEASURED]
    if not (isinstance(m, dict) and set(m) == {"week", "rows"} and _t._int(m["week"]) and m["week"] == now - 1
            and isinstance(m["rows"], list)):
        return bad
    sums: dict[int, list[float]] = {}
    prev = None
    for r in m["rows"]:
        if not (isinstance(r, list) and len(r) == 5 and _t._int(r[0]) and _t._int(r[1])
                and all(_num(x) and x >= 0.0 for x in r[2:]) and (prev is None or (r[0], r[1]) > prev)):
            return bad
        prev = (r[0], r[1])
        s = sums.setdefault(r[0], [0.0, 0.0, 0.0])
        s[0] += r[2]
        s[1] += r[4]
        s[2] += r[3]
    impl = {r["union_id"]: r["data"] for r in raw["ledger"] if r["event"] == "IMPLEMENTED" and r["week"] == m["week"]}
    if any(k not in impl for k in sums):
        return bad  # rows of a union that booked nothing that week
    for k, d in impl.items():  # a union in force with no covered member books zeros and has no rows
        s = sums.get(k, [0.0, 0.0, 0.0])
        if [d["cet"], d["waived"], d["union_qty"]] != s:
            return bad
    return []


# ------------------------------------------------------------------------------------------- read-only view
@dataclass(frozen=True, slots=True)
class MemberRow:
    uid: int
    code: str
    country_row: int
    status: str
    status_ko: str
    signed_week: int
    ratified_week: int
    entry_week: int
    leave_week: int
    out_week: int
    territory_count: int
    territory_names: tuple[str, ...]
    excluded_own: tuple[str, ...]  # its regions outside the union's territory now
    market_covered: bool  # union rules reach its market (in force and the whole market is union territory)
    why_not_covered: str


@dataclass(frozen=True, slots=True)
class UnionRow:
    union_id: int
    type_name: str
    status: str
    status_ko: str
    proposer_code: str
    cet_rate: float
    cet_label: str
    excluded_goods: tuple[str, ...]
    excluded_regions: tuple[str, ...]
    entry_delay: int
    duration: int
    proposed_week: int
    entry_week: int
    end_week: int
    weeks_applied: int
    cet_total: float
    waived_total: float
    union_qty_total: float
    members: tuple[MemberRow, ...]


@dataclass(frozen=True, slots=True)
class CustomsView:
    unions: tuple[UnionRow, ...]
    # (country row, union id, action) -> OK or code
    actions: dict = field(default_factory=dict)
    # country row -> OK or code for proposing a union with every other country at the default terms
    propose_all: dict = field(default_factory=dict)
    measured_week: int = -1
    # (union id, member uid) -> (CET its buyers paid, free-circulation arrivals, export duty not collected internally)
    measured: dict = field(default_factory=dict)
    ledger_tail: tuple[str, ...] = ()
    # country row -> OK or the code that keeps it out of any new union now (no market, isolationism, already in one)
    party: dict = field(default_factory=dict)
    # country row -> OK or M44CU_NO_TERRITORY when it has no region outside the treaty's excluded regions (none here)
    territory: dict = field(default_factory=dict)
    # read-only 1836 historical record (game.diplomacy.relations_1836), never applied to the game
    history_lines: tuple[str, ...] = ()

    def code(self, c: int, union_id: int, action: str) -> str:
        return self.actions.get((int(c), int(union_id), action), "M44A_UNKNOWN_TREATY")

    def propose_code(self, c: int, invitees) -> str:
        """The verdict of ``action_block(c, "cu_propose", invitees=...)`` at the default terms, from this view only
        (the UI's invitee check boxes). Same checks in the same order; tests compare both for every subset."""
        inv = [int(q) for q in invitees]
        n = len(self.party)
        if not (0 <= int(c) < n):
            return "M44A_BAD_COUNTRY"
        if not (1 <= len(inv) <= MAX_INVITEES and all(0 <= q < n for q in inv) and len(set(inv)) == len(inv)
                and int(c) not in inv):
            return "M44CU_BAD_PARTIES"
        parties = [int(c), *inv]
        for want in ("M44A_NO_MARKET", "M44A_TRADE_CLOSED", "M44CU_ALREADY_MEMBER"):
            if any(self.party[p] == want for p in parties):
                return want
        if self.territory.get(int(c), _t.OK) != _t.OK:
            return self.territory[int(c)]
        return _t.OK


def _region_name(state, region_uid: int) -> str:
    rows = np.nonzero(np.asarray(state.region_uid) == int(region_uid))[0]
    if rows.shape[0] != 1:
        return f"지역 UID {region_uid}"
    names = getattr(state, "region_idx_to_name", None)
    r = int(rows[0])
    if names is not None and r < len(names):
        return str(names[r])
    return str(state.region_idx_to_code[r]) if hasattr(state, "region_idx_to_code") else f"지역 {r}"


def view(state) -> CustomsView | None:
    if not _t.is_on(state):
        return None
    b = block(state) or {"next_id": 1, "unions": [], "ledger": [], "cargo": []}
    n_c = _t._n_countries(state)
    rows: list[UnionRow] = []
    actions: dict = {}
    for u in sorted(b["unions"], key=lambda x: int(x["id"])):
        cov = _covered_markets(state, u) if u["status"] == IN_FORCE else {}
        mrows = []
        for m in u["members"]:
            c = _row_of(state, m["uid"])
            terr = set(m["territory"])
            owned = [int(state.region_uid[r]) for r in np.nonzero(np.asarray(state.region_owner_country_id) == c)[0]]
            outside = tuple(_region_name(state, x) for x in owned if x not in terr) if terr else ()
            covered = c >= 0 and c in cov.values()
            if covered:
                why = ""
            elif m["status"] != M_IN_FORCE:
                why = "회원 미발효"
            elif _t._trade_closed(state, c):
                why = "교역법 고립주의"
            else:
                why = "시장의 일부 지역이 적용 영토 밖(시장 단위 정산이라 효과 없음)"
            mrows.append(MemberRow(int(m["uid"]), m["code"], c, m["status"], M_STATUS_KO[m["status"]],
                                   int(m["signed_week"]), int(m["ratified_week"]), int(m["entry_week"]),
                                   int(m["leave_week"]), int(m["out_week"]), len(terr),
                                   tuple(_region_name(state, x) for x in m["territory"]), outside, covered, why))
            if c >= 0 and u["status"] in U_OPEN:
                for a in ACTIONS[1:]:
                    actions[(c, int(u["id"]), a)] = action_block(state, c, a, int(u["id"])) or _t.OK
        rows.append(UnionRow(int(u["id"]), TYPE_NAME, u["status"], U_STATUS_KO[u["status"]],
                             u["members"][0]["code"], float(u["cet_rate"]), CET_SYNTHETIC_LABEL,
                             tuple(good_name(g) for g in u["excluded_goods"]),
                             tuple(_region_name(state, x) for x in u["excluded_regions"]), int(u["entry_delay"]),
                             int(u["duration"]), int(u["proposed_week"]), int(u["entry_week"]), int(u["end_week"]),
                             int(u["weeks_applied"]), float(u["cet_total"]), float(u["waived_total"]),
                             float(u["union_qty_total"]), tuple(mrows)))
    propose_all = {}
    party: dict[int, str] = {}
    terr: dict[int, str] = {}
    for c in range(n_c):
        others = tuple(q for q in range(n_c) if q != c)
        propose_all[c] = action_block(state, c, "cu_propose", invitees=others) or _t.OK
        if not _t._has_market(state, c):
            party[c] = "M44A_NO_MARKET"
        elif _t._trade_closed(state, c):
            party[c] = "M44A_TRADE_CLOSED"
        elif _active_union_of(block(state), int(state.country_uid[c])) is not None:
            party[c] = "M44CU_ALREADY_MEMBER"
        else:
            party[c] = _t.OK
        terr[c] = _t.OK if _territory(state, c, ()) else "M44CU_NO_TERRITORY"
    mw, md = -1, {}
    meas = b.get(MEASURED)
    if meas:
        mw = int(meas["week"])
        md = {(int(r[0]), int(r[1])): (float(r[2]), float(r[3]), float(r[4])) for r in meas["rows"]}
    codes = tuple(str(x) for x in state.country_idx_to_code)
    tail = []
    for r in b["ledger"][-12:]:
        who = ""
        if r["uid"] >= 0:
            rr = _row_of(state, r["uid"])
            who = codes[rr] if rr >= 0 else str(r["uid"])
        extra = ""
        if r["event"] == "IMPLEMENTED":
            extra = (f" 대외관세 {r['data']['cet']:,.1f} · 역내 면제 수출세 {r['data']['waived']:,.1f}"
                     f" · 역내 유통분 도착 {r['data']['union_qty']:,.1f}")
        tail.append(f"{r['week']}주 관세동맹 {r['union_id']} {EVENT_KO[r['event']]} {who}{extra}".rstrip())
    from game.diplomacy import relations_1836

    try:
        hist = tuple(relations_1836.display_lines())
    except (OSError, ValueError) as exc:  # the record is optional for play: say why it is missing
        hist = (f"역사 기록을 읽지 못했습니다: {exc}",)
    return CustomsView(tuple(rows), actions, propose_all, mw, md, tuple(reversed(tail)), party, terr, hist)


def totals_text(u: UnionRow) -> str:
    """The union table's running totals; a union that has not applied a single week shows that, not zeros."""
    if u.weeks_applied <= 0:
        return "미발효 · 측정 없음"
    return (f"대외관세 {u.cet_total:,.1f} · 면제 수출세 {u.waived_total:,.1f} · 역내 유통분 도착 "
            f"{u.union_qty_total:,.1f} ({u.weeks_applied}주 실측)")


def member_measure_text(cv: CustomsView, union_id: int, m: MemberRow) -> str:
    """Last week's measured record of one member, telling a measured zero apart from no measurement and why."""
    meas = cv.measured.get((int(union_id), int(m.uid)))
    if meas is not None:
        vals = (f"대외관세 {meas[0]:,.1f}, 역내 유통분 도착 {meas[1]:,.1f}, 면제 수출세 {meas[2]:,.1f}")
        zero = " (측정함: 실제 0)" if meas == (0.0, 0.0, 0.0) else ""
        return f"{cv.measured_week}주 실측: {vals}{zero}"
    if cv.measured_week < 0:
        return "실측: 미측정(아직 측정한 주가 없음)"
    if m.status != M_IN_FORCE:
        return f"실측: 미측정({m.status_ko} · 발효 회원만 측정)"
    if not m.market_covered:
        return f"실측: 미측정({m.why_not_covered} · 측정 대상 아님)"
    return f"실측: 미측정({cv.measured_week}주에 이 동맹의 이행 기록 없음)"
