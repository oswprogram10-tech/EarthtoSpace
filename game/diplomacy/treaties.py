"""ETS-M44-A: one common peacetime treaty flow and one trade clause (isolated test setting, OFF by default).

Canon (roadmap M4-4, 2026-12-15/17): "제안·서명·비준·발효·이행·비용을 공통 모델로 먼저 연결한다"; customs unions are a
trade-agreement type on the diplomacy screen's treaty list, "별도 조약창이나 자동 시장·국고 통합은 범위에 넣지 않는다".
Before this module the only treaty in the game was the equatorial launch-site lease (``game.space.leases``), signed in
one step with no ratification or scheduled entry. Trade customs come from the trade law only
(``game.economy.market._trade_law_tariffs``). Nothing here changes either of them.

What it adds when ON (all state lives in ``SimState.m44_treaty``; an empty dict means OFF):

* one treaty life cycle shared by every country, player or AI::

      PROPOSED --partner signs--> SIGNED --both ratify--> RATIFIED --entry week--> IN_FORCE --end week--> EXPIRED
         |  partner declines -> REJECTED                                              |  notice -> TERMINATED
         +-- either party withdraws before entry into force -> WITHDRAWN -------------+

  The proposer's offer is its signature. Ratification by both parties schedules entry into force
  ``entry_delay`` weeks after the last ratification; the treaty then runs ``duration`` weeks unless a party gives
  ``TERMINATION_NOTICE_WEEKS`` notice. Who may do what, and why not, is one function (``action_block``): the engine
  applies commands with it, and the read-only view gives the UI and the AI the very same codes.
* one trade clause, ``CLAUSE_EXPORT_DUTY_WAIVER``: while the treaty is IN_FORCE, a trade route between a market of one
  party and a market of the other charges no export duty (the 5% of mercantilism/protectionism in 1836). Only the
  duty on those routes changes; import duty, every other route, prices, markets and treasuries keep their own rules,
  no market or treasury is merged. Before entry into force and after it ends the duty is charged as before.
  The duty a party did not receive is booked per week in the treaty's implementation ledger (exact amount the market
  kernel waived, by direction), at most once per treaty and week; a reload never books a week again.
* one measured record, ``measured``: the export duty charged and waived last week by country pair, summed by the market
  kernel over the cargo that actually departed in that week's settlement (its own quantities and rates). The treaty
  screen and the AI read only this record; planned route volumes are never used. Before the first measured week (or
  after loading a save written before this record existed) it is absent and shown as "not measured".

Countries are recorded by permanent UID. Switched on only by an explicit isolated choice (``treaty_pilot=True`` on the
loader / ``SimulationCore.load_scenario`` or ``ETS_M44A_TREATY_PILOT=1`` read at scenario load), only for the 1836
scenario and never together with the M4-2.1B/C political experiment or the M4-3C farm pilot. Saved only inside its
own experimental envelope (``EXPERIMENT_SAVE_FORMAT``), which every existing loader and every session that is not an
opted-in 1836 treaty run refuses. The Zollverein / Steuerverein members, territories, dates and common external
tariff are a later pilot; they are a treaty relation of their own, distinct from the German Confederation and from
the Habsburg composite monarchy, and nothing here models them.
"""

from __future__ import annotations

import copy
import json
import logging
import math
import os
from dataclasses import dataclass, field
from typing import Any

import numpy as np

log = logging.getLogger(__name__)

ENV_FLAG = "ETS_M44A_TREATY_PILOT"
SCENARIO_1836 = "scenario_1836"
BLOCK_VERSION = 1

EXPERIMENT_SAVE_FORMAT = 4401  # never a normal format number; normal saves are format 6
EXPERIMENT_TAG = "ets.experiment.m44a.peace_treaty"
EXPERIMENT_VERSION = 1
BASE_FORMAT = 6
CONTEXT_KIND = "m44a_treaty"

TREATY_TYPE_TRADE = "treaty.trade_agreement"
CLAUSE_EXPORT_DUTY_WAIVER = "clause.trade.mutual_export_duty_waiver"
# ETS-M44 peace agreement, civil implementation only (game.diplomacy.peace_civil): same life cycle and permission
# rule; its terms and contract ledger live in the treaty block's optional "peace_civil" part.
TREATY_TYPE_PEACE = "treaty.peace_agreement"
CLAUSE_PEACE_CIVIL = "clause.peace.civil_implementation"
TYPE_NAMES = {TREATY_TYPE_TRADE: "통상 협정", TREATY_TYPE_PEACE: "평화협정(민간 이행)"}
CLAUSE_NAMES = {CLAUSE_EXPORT_DUTY_WAIVER: "양국 간 교역로 수출세 상호 면제",
                CLAUSE_PEACE_CIVIL: "배상 분할 지급·민간 복구 지원·임시 민간 행정"}
CLAUSE_SUMMARY = {
    CLAUSE_EXPORT_DUTY_WAIVER: ("발효 중에만 두 나라 시장 사이 교역로의 수출세(교역법 세율)를 걷지 않음. 수입세·다른 나라 "
                                "교역로·시장·국고는 그대로"),
    CLAUSE_PEACE_CIVIL: ("발효 중에만 기존 국고에서 배상 분할금·민간 복구 지원금을 계약별로 지급하고 임시 민간 행정 권한을 "
                         "기록. 법적 주권·사실상 통제는 바꾸지 않음"),
}
CLAUSE_TYPE = {CLAUSE_EXPORT_DUTY_WAIVER: TREATY_TYPE_TRADE, CLAUSE_PEACE_CIVIL: TREATY_TYPE_PEACE}

# TODO(balance): isolated test bounds and defaults, not adopted rules (canon gives no numbers for treaty timing).
ENTRY_DELAY_MIN, ENTRY_DELAY_MAX, ENTRY_DELAY_DEFAULT = 1, 26, 4
DURATION_MIN, DURATION_MAX, DURATION_DEFAULT = 12, 260, 52
TERMINATION_NOTICE_WEEKS = 4

PROPOSED, SIGNED, RATIFIED, IN_FORCE = "PROPOSED", "SIGNED", "RATIFIED", "IN_FORCE"
EXPIRED, TERMINATED, WITHDRAWN, REJECTED = "EXPIRED", "TERMINATED", "WITHDRAWN", "REJECTED"
OPEN_STATUSES = (PROPOSED, SIGNED, RATIFIED, IN_FORCE)
CLOSED_STATUSES = (EXPIRED, TERMINATED, WITHDRAWN, REJECTED)
STATUS_KO = {PROPOSED: "제안됨(상대 서명 대기)", SIGNED: "서명 완료(비준 대기)", RATIFIED: "비준 완료(발효 예약)",
             IN_FORCE: "발효 중", EXPIRED: "만료", TERMINATED: "종료(통보)", WITHDRAWN: "철회", REJECTED: "거절"}

ACTIONS = ("propose", "sign", "decline", "ratify", "withdraw", "terminate")
OK = "OK"
REASON_KO: dict[str, str] = {
    "M44A_OFF": "조약 시험 설정이 꺼져 있습니다",
    "M44A_BAD_COUNTRY": "존재하지 않는 나라입니다",
    "M44A_SELF": "자기 나라와는 조약을 맺을 수 없습니다",
    "M44A_UNKNOWN_CLAUSE": "알 수 없는 조항입니다",
    "M44A_BAD_TERMS": (f"발효 대기는 {ENTRY_DELAY_MIN}~{ENTRY_DELAY_MAX}주, 기간은 {DURATION_MIN}~{DURATION_MAX}주여야 "
                       "합니다"),
    "M44A_NO_MARKET": "한쪽 나라에 시장이 없어 통상 조항이 적용될 곳이 없습니다",
    "M44A_TRADE_CLOSED": "한쪽 나라의 교역법이 고립주의라 통상 조항이 의미가 없습니다",
    "M44A_DUPLICATE": "두 나라 사이에 같은 조항의 조약이 이미 진행 중이거나 발효 중입니다",
    "M44A_UNKNOWN_TREATY": "그런 조약이 없습니다",
    "M44A_NOT_PARTY": "이 조약의 당사국이 아닙니다",
    "M44A_WRONG_STAGE": "지금 단계에서는 할 수 없습니다",
    "M44A_ALREADY_SIGNED": "이미 서명했습니다",
    "M44A_PARTNER_ONLY": "제안을 받은 나라만 서명하거나 거절할 수 있습니다",
    "M44A_ALREADY_RATIFIED": "이미 비준했습니다",
    "M44A_NOTICE_GIVEN": "이미 종료를 통보했습니다",
    "M44P_TERMS_REQUIRED": "평화협정은 이행 조건(배상·복구·민간 행정)과 함께 평화협정 제안으로만 낼 수 있습니다",
    "M44P_NO_UNILATERAL_END": "평화협정 민간 이행 조항은 일방 종료 통보로 끝낼 수 없습니다(계약 기간 만료로만 종료)",
}
EVENT_KO = {"PROPOSED": "제안", "SIGNED": "서명", "DECLINED": "거절", "RATIFIED": "비준", "SCHEDULED": "발효 예약",
            "IN_FORCE": "발효", "IMPLEMENTED": "이행", "NOTICE": "종료 통보", "EXPIRED": "만료", "TERMINATED": "종료",
            "WITHDRAWN": "철회"}


class TreatyPilotError(ValueError):
    """The pilot cannot be switched on here, or its saved block is damaged."""


# ------------------------------------------------------------------------------------------------ switching on
def is_on(state) -> bool:
    return bool(getattr(state, "m44_treaty", None))


def env_requested() -> bool:
    return os.environ.get(ENV_FLAG, "") == "1"


def maybe_enable(state, requested: bool | None, scenario_id: str, *, allow_pol21: bool = False) -> None:
    """Loader hook. ``requested`` None reads the environment flag; explicit True refuses a wrong setting.

    ``allow_pol21`` is True only for the explicit ETS-M44 ideology diplomacy switch
    (``game.diplomacy.ideology_diplomacy``): the one way the treaty pilot runs together with the political experiment.
    """
    explicit = requested is not None
    want = env_requested() if requested is None else bool(requested)
    if not want:
        return
    why = ""
    if scenario_id != SCENARIO_1836 or int(state.pop_model_version) != 2:
        why = f"조약 시험판은 1836 시나리오에서만 켤 수 있습니다(현재 {scenario_id or '?'})"
    elif getattr(state, "pol21", None) and not allow_pol21:
        why = "조약 시험판은 M4-2.1B/C 정치 실험과 함께 켤 수 없습니다"
    elif getattr(state, "m43_farm", None):
        why = "조약 시험판은 M4-3C 농업 시험판과 함께 켤 수 없습니다"
    if why:
        if explicit:
            raise TreatyPilotError(why)
        log.warning("%s ignored: %s", ENV_FLAG, why)
        return
    enable(state)


def enable(state) -> None:
    state.m44_treaty = {"version": BLOCK_VERSION, "scenario_id": SCENARIO_1836, "next_treaty_id": 1,
                        "treaties": [], "ledger": []}


# ------------------------------------------------------------------------------------------------- lookups
def _row(state, uid: int) -> int:
    rows = np.nonzero(np.asarray(state.country_uid, dtype=np.int64) == int(uid))[0]
    return int(rows[0]) if rows.shape[0] == 1 else -1


def _find(state, tid: int) -> dict | None:
    for t in state.m44_treaty["treaties"]:
        if int(t["id"]) == int(tid):
            return t
    return None


def _n_countries(state) -> int:
    return int(state.country_id.shape[0])


def _has_market(state, c: int) -> bool:
    return bool(np.any(np.asarray(state.market_owner_country_id) == c))


def _trade_closed(state, c: int) -> bool:
    from game.core.constants import LAW_SLOT_TRADE, TRADE_LAW_ISOLATIONISM

    return int(state.country_laws[c, LAW_SLOT_TRADE]) == TRADE_LAW_ISOLATIONISM


def _pair_open(state, a_uid: int, b_uid: int, clause: str) -> dict | None:
    """The open (not closed) treaty with this clause between the two parties, if any."""
    want = {int(a_uid), int(b_uid)}
    for t in state.m44_treaty["treaties"]:
        if t["status"] in OPEN_STATUSES and clause in t["clauses"] and set(int(u) for u in t["parties"]) == want:
            return t
    return None


# --------------------------------------------------------------------------------- the one permission rule
def action_block(state, c: int, action: str, tid: int = -1, *, partner: int = -1,
                 clause: str = CLAUSE_EXPORT_DUTY_WAIVER, entry_delay: int = ENTRY_DELAY_DEFAULT,
                 duration: int = DURATION_DEFAULT, peace_terms_checked: bool = False) -> str | None:
    """Why country row ``c`` may not take ``action`` now (a code of REASON_KO), or None when it may.

    The engine applies every treaty command with this, and ``view`` precomputes it for the UI and the AI, so a
    button, an AI decision and the engine can never disagree. Nothing is changed here.
    """
    if not is_on(state):
        return "M44A_OFF"
    n_c = _n_countries(state)
    if not (0 <= c < n_c) or action not in ACTIONS:
        return "M44A_BAD_COUNTRY"
    if action == "propose":
        if not (0 <= partner < n_c):
            return "M44A_BAD_COUNTRY"
        if partner == c:
            return "M44A_SELF"
        if clause not in CLAUSE_NAMES:
            return "M44A_UNKNOWN_CLAUSE"
        if not (_int(entry_delay) and _int(duration) and ENTRY_DELAY_MIN <= entry_delay <= ENTRY_DELAY_MAX
                and DURATION_MIN <= duration <= DURATION_MAX):
            return "M44A_BAD_TERMS"
        if clause == CLAUSE_PEACE_CIVIL:
            # no market or trade-law condition; the terms are checked by game.diplomacy.peace_civil first
            if not peace_terms_checked:
                return "M44P_TERMS_REQUIRED"
            if _pair_open(state, int(state.country_uid[c]), int(state.country_uid[partner]), clause) is not None:
                return "M44A_DUPLICATE"
            return None
        if not (_has_market(state, c) and _has_market(state, partner)):
            return "M44A_NO_MARKET"
        if _trade_closed(state, c) or _trade_closed(state, partner):
            return "M44A_TRADE_CLOSED"
        if _pair_open(state, int(state.country_uid[c]), int(state.country_uid[partner]), clause) is not None:
            return "M44A_DUPLICATE"
        return None
    t = _find(state, tid)
    if t is None:
        return "M44A_UNKNOWN_TREATY"
    me = int(state.country_uid[c])
    parties = [int(u) for u in t["parties"]]
    if me not in parties:
        return "M44A_NOT_PARTY"
    st = t["status"]
    trade = CLAUSE_EXPORT_DUTY_WAIVER in t["clauses"]
    if action in ("sign", "decline"):
        if st != PROPOSED:
            return "M44A_WRONG_STAGE"
        if me != parties[1]:
            return "M44A_ALREADY_SIGNED" if action == "sign" else "M44A_PARTNER_ONLY"
        if action == "sign":
            other = _row(state, parties[0])
            if other < 0:
                return "M44A_BAD_COUNTRY"
            if trade and (_trade_closed(state, c) or _trade_closed(state, other)):
                return "M44A_TRADE_CLOSED"
        return None
    if action == "ratify":
        if st != SIGNED:
            return "M44A_WRONG_STAGE"
        if str(me) in t["ratifications"]:
            return "M44A_ALREADY_RATIFIED"
        other = _row(state, parties[1] if me == parties[0] else parties[0])
        if other < 0:
            return "M44A_BAD_COUNTRY"
        if trade and (_trade_closed(state, c) or _trade_closed(state, other)):
            return "M44A_TRADE_CLOSED"
        return None
    if action == "withdraw":
        return None if st in (PROPOSED, SIGNED, RATIFIED) else "M44A_WRONG_STAGE"
    # terminate
    if st != IN_FORCE:
        return "M44A_WRONG_STAGE"
    if not trade:
        return "M44P_NO_UNILATERAL_END"
    if t["end_reason"] == "TERMINATION":
        return "M44A_NOTICE_GIVEN"
    return None


# --------------------------------------------------------------------------------------- engine application
def _log(state, week: int, tid: int, event: str, uid: int = -1, ab: float = 0.0, ba: float = 0.0) -> None:
    state.m44_treaty["ledger"].append({"week": int(week), "treaty_id": int(tid), "event": event,
                                       "country_uid": int(uid), "amount_ab": float(ab), "amount_ba": float(ba)})


def _event(t: dict, kind: str, week: int, c: int = -1, **extra) -> dict:
    return {"type": "TREATY_" + kind, "treaty_id": int(t["id"]), "country_id": int(c), "week": int(week),
            "parties": tuple(t["codes"]), "status": t["status"], **extra}


def apply(state, c: int, action: str, tid: int = -1, *, partner: int = -1, clause: str = CLAUSE_EXPORT_DUTY_WAIVER,
          entry_delay: int = ENTRY_DELAY_DEFAULT, duration: int = DURATION_DEFAULT,
          peace_terms_checked: bool = False) -> tuple[str, list[dict]]:
    """Apply one treaty action of country row ``c`` (engine, command phase). Refused actions change nothing."""
    code = action_block(state, c, action, tid, partner=partner, clause=clause, entry_delay=entry_delay,
                        duration=duration, peace_terms_checked=peace_terms_checked)
    if code is not None:
        return code, []
    d = state.m44_treaty
    week = int(state.current_week)
    me = int(state.country_uid[c])
    if action == "propose":
        tid = int(d["next_treaty_id"])
        d["next_treaty_id"] = tid + 1
        you = int(state.country_uid[partner])
        t = {"id": tid, "type": CLAUSE_TYPE[clause], "clauses": [clause], "parties": [me, you],
             "codes": [str(state.country_idx_to_code[c]), str(state.country_idx_to_code[partner])],
             "status": PROPOSED, "proposed_week": week, "signatures": {str(me): week}, "ratifications": {},
             "entry_delay": int(entry_delay), "duration": int(duration), "entry_week": -1, "end_week": -1,
             "end_reason": "", "notice_week": -1, "notice_by": -1, "closed_week": -1, "closed_by": -1,
             "weeks_applied": 0, "last_applied_week": -1, "waived_ab": 0.0, "waived_ba": 0.0}
        d["treaties"].append(t)
        _log(state, week, tid, "PROPOSED", me)
        return OK, [_event(t, "PROPOSED", week, c)]
    t = _find(state, tid)
    if action == "sign":
        t["signatures"][str(me)] = week
        t["status"] = SIGNED
        _log(state, week, tid, "SIGNED", me)
        return OK, [_event(t, "SIGNED", week, c)]
    if action == "decline":
        t["status"], t["closed_week"], t["closed_by"] = REJECTED, week, me
        _log(state, week, tid, "DECLINED", me)
        return OK, [_event(t, "REJECTED", week, c)]
    if action == "ratify":
        t["ratifications"][str(me)] = week
        _log(state, week, tid, "RATIFIED", me)
        evs = [_event(t, "RATIFIED", week, c)]
        if len(t["ratifications"]) == 2:
            t["status"] = RATIFIED
            t["entry_week"] = week + int(t["entry_delay"])
            t["end_week"] = t["entry_week"] + int(t["duration"])
            _log(state, week, tid, "SCHEDULED")
            evs.append(_event(t, "SCHEDULED", week, c, entry_week=t["entry_week"], end_week=t["end_week"]))
        return OK, evs
    if action == "withdraw":
        t["status"], t["closed_week"], t["closed_by"] = WITHDRAWN, week, me
        _log(state, week, tid, "WITHDRAWN", me)
        return OK, [_event(t, "WITHDRAWN", week, c)]
    # terminate: notice; the treaty stays in force until the notice runs out (or its own end, if sooner)
    t["end_week"] = min(int(t["end_week"]), week + TERMINATION_NOTICE_WEEKS)
    t["end_reason"], t["notice_week"], t["notice_by"] = "TERMINATION", week, me
    _log(state, week, tid, "NOTICE", me)
    return OK, [_event(t, "NOTICE", week, c, end_week=t["end_week"])]


def advance_week_start(state) -> list[dict]:
    """Calendar step after this week's commands, before any market runs: scheduled entry into force, then end."""
    if not is_on(state):
        return []
    week = int(state.current_week)
    out: list[dict] = []
    for t in sorted(state.m44_treaty["treaties"], key=lambda x: int(x["id"])):
        if t["status"] == RATIFIED and week >= int(t["entry_week"]):
            t["status"] = IN_FORCE
            _log(state, week, t["id"], "IN_FORCE")
            out.append(_event(t, "IN_FORCE", week))
        if t["status"] == IN_FORCE and week >= int(t["end_week"]):
            kind = "TERMINATED" if t["end_reason"] == "TERMINATION" else "EXPIRED"
            if kind == "EXPIRED":
                t["end_reason"] = "EXPIRY"
            t["status"] = TERMINATED if kind == "TERMINATED" else EXPIRED
            t["closed_week"] = int(t["end_week"])
            _log(state, week, t["id"], kind)
            out.append(_event(t, kind, week))
    return out


def in_force_pairs(state) -> list[tuple[dict, int, int]]:
    """(treaty, row of first party, row of second party) of every treaty in force whose parties resolve."""
    out = []
    for t in sorted(state.m44_treaty["treaties"], key=lambda x: int(x["id"])):
        if t["status"] != IN_FORCE or CLAUSE_EXPORT_DUTY_WAIVER not in t["clauses"]:
            continue
        a, b = _row(state, t["parties"][0]), _row(state, t["parties"][1])
        if a >= 0 and b >= 0:
            out.append((t, a, b))
    return out


def export_waiver_matrix(state) -> np.ndarray:
    """[exporter row, importer row] = 1 where an in-force treaty waives the export duty (zeros when OFF)."""
    n_c = _n_countries(state)
    m = np.zeros((n_c, n_c), dtype=np.int8)
    if is_on(state):
        for _t, a, b in in_force_pairs(state):
            m[a, b] = 1
            m[b, a] = 1
    return m


def record_implementation(state, waived: np.ndarray) -> list[dict]:
    """Book this week's waived duty (from the market kernel) once per in-force treaty; never twice for a week."""
    if not is_on(state):
        return []
    week = int(state.current_week)
    out: list[dict] = []
    for t, a, b in in_force_pairs(state):
        if int(t["last_applied_week"]) >= week:
            continue  # already booked this week
        ab, ba = float(waived[a, b]), float(waived[b, a])
        t["weeks_applied"] = int(t["weeks_applied"]) + 1
        t["last_applied_week"] = week
        t["waived_ab"] = float(t["waived_ab"]) + ab
        t["waived_ba"] = float(t["waived_ba"]) + ba
        _log(state, week, t["id"], "IMPLEMENTED", -1, ab, ba)
        if ab > 0.0 or ba > 0.0:
            out.append(_event(t, "IMPLEMENTED", week, amount_ab=ab, amount_ba=ba))
    return out


def record_week(state, charged: np.ndarray, waived: np.ndarray) -> list[dict]:
    """After stage 4 (ON only): the implementation ledger, then this week's measured duty by country pair.

    ``charged`` and ``waived`` are the market kernel's sums over the cargo that departed in this week's settlement:
    the duty transferred, and the duty a treaty in force waived (quantity x price x the trade-law rate). Only pairs
    with a non-zero amount are kept; a pair absent from a measured week had no taxed departure (a measured zero).
    """
    if not is_on(state):
        return []
    out = record_implementation(state, waived)
    uid = np.asarray(state.country_uid, dtype=np.int64)
    rows = []
    for e, i in zip(*np.nonzero((charged != 0.0) | (waived != 0.0))):
        if int(e) != int(i):
            rows.append([int(uid[e]), int(uid[i]), float(charged[e, i]), float(waived[e, i])])
    rows.sort(key=lambda r: (r[0], r[1]))
    state.m44_treaty[MEASURED] = {"week": int(state.current_week), "rows": rows}
    return out


def measured(state) -> tuple[int, dict]:
    """(measured week or -1 when not measured, {(exporter row, importer row): (charged, waived)})."""
    m = state.m44_treaty.get(MEASURED) if is_on(state) else None
    if not m:
        return -1, {}
    out = {}
    for eu, iu, ch, wv in m["rows"]:
        e, i = _row(state, eu), _row(state, iu)
        if e >= 0 and i >= 0:
            out[(e, i)] = (float(ch), float(wv))
    return int(m["week"]), out


# -------------------------------------------------------------------------------------- save / hash / checks
def encode(state) -> dict:
    return copy.deepcopy(state.m44_treaty)


def decode(raw: Any, state) -> dict:
    if not isinstance(raw, dict):
        raise TreatyPilotError("조약 시험판 블록이 사전이 아닙니다")
    d = copy.deepcopy(raw)
    if CU_KEY in d:
        from game.diplomacy.customs_union import upgrade_legacy_cargo

        upgrade_legacy_cargo(state, d[CU_KEY])  # [id, union] rows of the first customs-union candidate
    keep = state.m44_treaty
    state.m44_treaty = d
    try:
        errs = errors(state)
    finally:
        state.m44_treaty = keep
    if errs:
        raise TreatyPilotError("; ".join(errs[:3]))
    return d


def hash_update(h, state) -> None:
    h.update(b"m44a_treaty_pilot")
    h.update(json.dumps(state.m44_treaty, sort_keys=True, separators=(",", ":")).encode("utf-8"))


def _int(x) -> bool:
    return isinstance(x, int) and not isinstance(x, bool)


def _num(x) -> bool:
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(float(x))


_KEYS = frozenset({"version", "scenario_id", "next_treaty_id", "treaties", "ledger"})
CU_KEY = "customs_unions"  # optional: absent until the first customs union is proposed (game.diplomacy.customs_union)
PEACE_KEY = "peace_civil"  # optional: absent until the first peace agreement is proposed (game.diplomacy.peace_civil)
MEASURED = "measured"  # optional: absent until the first week is measured (and in saves from before this record)
_T_KEYS = frozenset({"id", "type", "clauses", "parties", "codes", "status", "proposed_week", "signatures",
                     "ratifications", "entry_delay", "duration", "entry_week", "end_week", "end_reason", "notice_week",
                     "notice_by", "closed_week", "closed_by", "weeks_applied", "last_applied_week", "waived_ab",
                     "waived_ba"})
_L_KEYS = frozenset({"week", "treaty_id", "event", "country_uid", "amount_ab", "amount_ba"})


def errors(state) -> list[str]:
    """Problems with the treaty block (empty when OFF or sound).

    A loaded block must be exactly what the life cycle can produce: types, statuses, weeks and parties agree, the
    implementation totals equal the ledger and every in-force week is booked exactly once, so a reload can neither
    apply a treaty twice nor revive one that has ended.
    """
    d = getattr(state, "m44_treaty", None)
    if not d:
        return []
    try:
        extra = set(d) - _KEYS
        if not extra <= {MEASURED, CU_KEY, PEACE_KEY} or d["version"] != BLOCK_VERSION \
                or d["scenario_id"] != SCENARIO_1836:
            return ["조약 시험판 블록의 항목/판/시나리오가 맞지 않습니다"]
        if not (_int(d["next_treaty_id"]) and isinstance(d["treaties"], list) and isinstance(d["ledger"], list)):
            return ["조약 시험판 블록의 형식이 손상되었습니다"]
        now = int(state.current_week)
        out: list[str] = []
        ledger = d["ledger"]
        for i, row in enumerate(ledger):
            if not (isinstance(row, dict) and set(row) == _L_KEYS and _int(row["week"]) and _int(row["treaty_id"])
                    and row["event"] in EVENT_KO and _int(row["country_uid"]) and _num(row["amount_ab"])
                    and _num(row["amount_ba"]) and float(row["amount_ab"]) >= 0.0 and float(row["amount_ba"]) >= 0.0
                    and 0 <= row["week"] < now):
                return out + [f"조약 원장 {i}번 줄이 손상되었습니다"]
            if i and row["week"] < ledger[i - 1]["week"]:
                return out + ["조약 원장의 주 순서가 뒤바뀌었습니다"]
        ids: set[int] = set()
        open_pairs: set[tuple[int, int, str]] = set()
        for t in d["treaties"]:
            errs = _treaty_errors(state, t, now, ledger)
            if errs:
                out.extend(errs)
                continue
            if t["id"] in ids:
                out.append(f"조약 번호 {t['id']}가 겹칩니다")
            ids.add(t["id"])
            if t["status"] in OPEN_STATUSES:
                key = (min(t["parties"]), max(t["parties"]), t["clauses"][0])
                if key in open_pairs:
                    out.append(f"같은 두 나라·조항의 조약이 둘 이상 진행 중입니다(조약 {t['id']})")
                open_pairs.add(key)
        if ids and d["next_treaty_id"] <= max(ids):
            out.append("다음 조약 번호가 기존 번호보다 작습니다")
        known = {t.get("id") for t in d["treaties"] if isinstance(t, dict)}  # damaged ones are reported above
        if any(row["treaty_id"] not in known for row in ledger):
            out.append("조약 원장에 없는 조약의 기록이 있습니다")
        if MEASURED in d and not out:
            out.extend(_measured_errors(state, d[MEASURED], now, ledger))
        if CU_KEY in d and not out:
            from game.diplomacy.customs_union import errors as _cu_errors

            out.extend(_cu_errors(state, d[CU_KEY]))
        if PEACE_KEY in d and not out:
            from game.diplomacy.peace_civil import errors as _peace_errors

            out.extend(_peace_errors(state, d[PEACE_KEY]))
        elif not out and any(CLAUSE_PEACE_CIVIL in t["clauses"] for t in d["treaties"]):
            out.append("평화협정이 있는데 이행 조건 기록이 없습니다")
        return out
    except (KeyError, TypeError, ValueError, AttributeError) as exc:
        return [f"조약 시험판 블록이 손상되었습니다 ({exc})"]


def _treaty_errors(state, t: Any, now: int, ledger: list[dict]) -> list[str]:
    tag = f"조약 {t.get('id', '?') if isinstance(t, dict) else '?'}"
    if not (isinstance(t, dict) and set(t) == _T_KEYS):
        return [f"{tag}: 항목 구성이 맞지 않습니다"]
    if not (_int(t["id"]) and t["id"] > 0 and t["type"] in TYPE_NAMES and isinstance(t["clauses"], list)
            and len(t["clauses"]) == 1 and t["clauses"][0] in CLAUSE_NAMES and CLAUSE_TYPE[t["clauses"][0]] == t["type"]):
        return [f"{tag}: 번호·유형·조항이 손상되었습니다"]
    p, codes = t["parties"], t["codes"]
    if not (isinstance(p, list) and len(p) == 2 and all(_int(u) for u in p) and p[0] != p[1]
            and isinstance(codes, list) and len(codes) == 2 and all(isinstance(x, str) for x in codes)):
        return [f"{tag}: 당사국 기록이 손상되었습니다"]
    rows = [_row(state, u) for u in p]
    if any(r < 0 for r in rows) or [str(state.country_idx_to_code[r]) for r in rows] != codes:
        return [f"{tag}: 당사국 UID가 상태의 나라와 맞지 않습니다"]
    ints = ("proposed_week", "entry_delay", "duration", "entry_week", "end_week", "notice_week", "notice_by",
            "closed_week", "closed_by", "weeks_applied", "last_applied_week")
    if not (all(_int(t[k]) for k in ints) and _num(t["waived_ab"]) and _num(t["waived_ba"])
            and t["waived_ab"] >= 0.0 and t["waived_ba"] >= 0.0 and t["status"] in STATUS_KO
            and t["end_reason"] in ("", "EXPIRY", "TERMINATION")
            and isinstance(t["signatures"], dict) and isinstance(t["ratifications"], dict)
            and all(isinstance(k, str) and _int(v) for k, v in {**t["signatures"], **t["ratifications"]}.items())):
        return [f"{tag}: 값의 형식이 손상되었습니다"]
    if not (ENTRY_DELAY_MIN <= t["entry_delay"] <= ENTRY_DELAY_MAX and DURATION_MIN <= t["duration"] <= DURATION_MAX):
        return [f"{tag}: 발효 대기·기간이 허용 범위 밖입니다"]
    s, pw = t["status"], t["proposed_week"]
    a, b = str(p[0]), str(p[1])
    sig, rat = t["signatures"], t["ratifications"]
    out: list[str] = []
    if not (0 <= pw < now) or sig.get(a) != pw or not set(sig) <= {a, b} or not set(rat) <= {a, b}:
        return [f"{tag}: 제안·서명 기록이 맞지 않습니다"]
    signed = b in sig
    if signed and not (pw <= sig[b] < now):
        out.append(f"{tag}: 서명 주가 맞지 않습니다")
    if rat and (not signed or any(not (sig[b] <= w < now) for w in rat.values())):
        out.append(f"{tag}: 비준이 서명보다 앞서거나 미래입니다")
    ratified = len(rat) == 2
    never = (t["weeks_applied"] == 0 and t["last_applied_week"] == -1 and t["waived_ab"] == 0.0
             and t["waived_ba"] == 0.0)
    no_notice = t["notice_week"] == -1 and t["notice_by"] == -1
    if ratified:
        sched = max(rat.values()) + t["entry_delay"]
        if t["entry_week"] != sched:
            out.append(f"{tag}: 발효 예약 주가 비준과 맞지 않습니다")
    elif t["entry_week"] != -1 or t["end_week"] != -1:
        out.append(f"{tag}: 비준 전인데 발효 예약이 있습니다")
    open_rec = t["closed_week"] == -1 and t["closed_by"] == -1
    if s == PROPOSED:
        ok = not signed and not rat and open_rec and t["end_reason"] == "" and no_notice and never
    elif s == SIGNED:
        ok = signed and not ratified and open_rec and t["end_reason"] == "" and no_notice and never
    elif s == RATIFIED:
        ok = (ratified and t["entry_week"] >= now and t["end_week"] == t["entry_week"] + t["duration"] and open_rec
              and t["end_reason"] == "" and no_notice and never)
    elif s in (IN_FORCE, EXPIRED, TERMINATED):
        ok = ratified and t["entry_week"] < now
        full = t["entry_week"] + t["duration"]
        if t["end_reason"] == "TERMINATION":
            pid = {p[0], p[1]}
            ok = ok and t["notice_by"] in pid and t["entry_week"] <= t["notice_week"] < now \
                and t["end_week"] == min(full, t["notice_week"] + TERMINATION_NOTICE_WEEKS)
        else:
            ok = ok and no_notice and t["end_week"] == full
        if s == IN_FORCE:
            ok = ok and t["end_reason"] in ("", "TERMINATION") and t["end_week"] >= now and open_rec \
                and t["weeks_applied"] == now - t["entry_week"]
        else:
            want = "TERMINATION" if s == TERMINATED else "EXPIRY"
            ok = ok and t["end_reason"] == want and t["closed_week"] == t["end_week"] < now and t["closed_by"] == -1 \
                and t["weeks_applied"] == t["end_week"] - t["entry_week"]
        if ok and t["weeks_applied"] > 0:
            ok = t["last_applied_week"] == t["entry_week"] + t["weeks_applied"] - 1
        elif ok:
            ok = t["last_applied_week"] == -1
    else:  # WITHDRAWN / REJECTED: never in force
        ok = (t["end_reason"] == "" and no_notice and never and t["closed_by"] in (p[0], p[1])
              and 0 <= t["closed_week"] < now and t["closed_week"] >= pw)
        if s == REJECTED:
            ok = ok and not signed and t["closed_by"] == p[1]
        if ok and ratified:
            ok = t["closed_week"] <= t["entry_week"] and t["end_week"] == t["entry_week"] + t["duration"]
    if not ok:
        out.append(f"{tag}: 상태 {s}와 기록이 맞지 않습니다")
    if out:
        return out
    # implementation ledger: one IMPLEMENTED row per in-force week, totals equal the rows (same order of addition)
    rows = [r for r in ledger if r["treaty_id"] == t["id"] and r["event"] == "IMPLEMENTED"]
    weeks = [r["week"] for r in rows]
    expected = list(range(t["entry_week"], t["entry_week"] + t["weeks_applied"])) if t["weeks_applied"] else []
    if weeks != expected:
        return [f"{tag}: 이행 기록이 발효 기간의 주마다 한 번씩이 아닙니다(중복 또는 누락)"]
    ab = ba = 0.0
    for r in rows:
        ab += float(r["amount_ab"])
        ba += float(r["amount_ba"])
    if ab != float(t["waived_ab"]) or ba != float(t["waived_ba"]):
        return [f"{tag}: 이행 합계가 원장과 다릅니다"]
    return []


def _measured_errors(state, m: Any, now: int, ledger: list[dict]) -> list[str]:
    """The measured record is last week's settlement and agrees with that week's implementation rows exactly."""
    bad = ["조약 시험판의 지난주 실측 수출세 기록이 손상되었습니다"]
    if not (isinstance(m, dict) and set(m) == {"week", "rows"} and _int(m["week"]) and m["week"] == now - 1
            and isinstance(m["rows"], list)):
        return bad
    seen: list[tuple[int, int]] = []
    waived: dict[tuple[int, int], float] = {}
    charged: dict[tuple[int, int], float] = {}
    for r in m["rows"]:
        if not (isinstance(r, list) and len(r) == 4 and _int(r[0]) and _int(r[1]) and r[0] != r[1]
                and _row(state, r[0]) >= 0 and _row(state, r[1]) >= 0 and _num(r[2]) and _num(r[3])
                and r[2] >= 0.0 and r[3] >= 0.0 and (r[2] > 0.0 or r[3] > 0.0)):
            return bad
        key = (r[0], r[1])
        if seen and key <= seen[-1]:
            return bad  # sorted, one row per pair
        seen.append(key)
        charged[key], waived[key] = float(r[2]), float(r[3])
    # the waived duty of that week is exactly the implementation rows of the treaties then in force
    covered: set[tuple[int, int]] = set()
    by_id = {t["id"]: t for t in state.m44_treaty["treaties"]}
    for row in ledger:
        if row["event"] != "IMPLEMENTED" or row["week"] != m["week"]:
            continue
        if CLAUSE_EXPORT_DUTY_WAIVER not in by_id[row["treaty_id"]]["clauses"]:
            continue  # ETS-M44 peace agreement: its weekly row carries no duty (amounts in its own ledger)
        a, b = (int(u) for u in by_id[row["treaty_id"]]["parties"])
        for key, amount in (((a, b), row["amount_ab"]), ((b, a), row["amount_ba"])):
            covered.add(key)
            if waived.get(key, 0.0) != float(amount) or charged.get(key, 0.0) != 0.0:
                return bad
    if any(wv > 0.0 and key not in covered for key, wv in waived.items()):
        return bad
    return []


# ------------------------------------------------------------------------------------------ read-only view
@dataclass(frozen=True, slots=True)
class TreatyRow:
    treaty_id: int
    type_name: str
    clause_ids: tuple[str, ...]
    clause_names: tuple[str, ...]
    party_ids: tuple[int, int]
    party_codes: tuple[str, str]
    status: str
    status_ko: str
    proposed_week: int
    signed_codes: tuple[str, ...]
    ratified_codes: tuple[str, ...]
    entry_delay: int
    duration: int
    entry_week: int
    end_week: int
    end_reason: str
    weeks_applied: int
    waived_ab: float
    waived_ba: float


@dataclass(frozen=True, slots=True)
class LeaseRow:
    """An existing launch-site lease (game.space.leases), shown read-only in the same treaty list."""

    lessee_code: str
    host_code: str
    region_name: str
    weekly_fee: float
    signed_week: int
    expires_week: int


@dataclass(frozen=True, slots=True)
class TreatyView:
    current_week: int
    country_codes: tuple[str, ...]
    treaties: tuple[TreatyRow, ...]
    # (country row, treaty id, action) -> OK or a REASON_KO code, for every open treaty and party
    actions: dict = field(default_factory=dict)
    # (country row, partner row) -> OK or code for proposing the one clause with the default terms
    propose: dict = field(default_factory=dict)
    # last measured week (-1: not measured yet) and, for it, (exporter row, importer row) -> (export duty charged,
    # export duty waived by a treaty in force), both from the cargo that actually departed; absent pair = measured 0
    measured_week: int = -1
    measured_duty: dict = field(default_factory=dict)
    ledger_tail: tuple[str, ...] = ()
    leases: tuple[LeaseRow, ...] = ()
    # ETS-M44 multilateral customs unions (game.diplomacy.customs_union.CustomsView), same isolated setting
    customs: object | None = None
    # ETS-M44 ideology diplomacy (game.diplomacy.ideology_diplomacy.IdeologyView): None unless the political
    # experiment runs together with this pilot; the AI and the UI read the same preference records from it
    ideology: object | None = None
    # ETS-M44 peace agreements, civil implementation (game.diplomacy.peace_civil.PeaceView); None until proposed
    peace: object | None = None

    def code(self, c: int, tid: int, action: str) -> str:
        return self.actions.get((int(c), int(tid), action), "M44A_UNKNOWN_TREATY")

    @property
    def measured(self) -> bool:
        return self.measured_week >= 0

    def law_duty(self, exporter: int, importer: int) -> float | None:
        """Export duty the trade law put on last week's actual departures (charged + waived); None = not measured."""
        if self.measured_week < 0:
            return None
        ch, wv = self.measured_duty.get((int(exporter), int(importer)), (0.0, 0.0))
        return ch + wv


def view(state) -> TreatyView | None:
    if not is_on(state):
        return None
    d = state.m44_treaty
    n_c = _n_countries(state)
    codes = tuple(str(x) for x in state.country_idx_to_code)
    rows: list[TreatyRow] = []
    actions: dict = {}
    for t in sorted(d["treaties"], key=lambda x: int(x["id"])):
        pr = (_row(state, t["parties"][0]), _row(state, t["parties"][1]))
        by_uid = dict(zip((str(u) for u in t["parties"]), t["codes"]))
        rows.append(TreatyRow(int(t["id"]), TYPE_NAMES[t["type"]], tuple(t["clauses"]),
                              tuple(CLAUSE_NAMES[k] for k in t["clauses"]), pr, (t["codes"][0], t["codes"][1]),
                              t["status"], STATUS_KO[t["status"]], int(t["proposed_week"]),
                              tuple(by_uid[k] for k in t["signatures"]), tuple(by_uid[k] for k in t["ratifications"]),
                              int(t["entry_delay"]), int(t["duration"]), int(t["entry_week"]), int(t["end_week"]),
                              t["end_reason"], int(t["weeks_applied"]), float(t["waived_ab"]), float(t["waived_ba"])))
        if t["status"] in OPEN_STATUSES:
            for c in pr:
                if c >= 0:
                    for a in ACTIONS[1:]:
                        actions[(c, int(t["id"]), a)] = action_block(state, c, a, int(t["id"])) or OK
    propose = {(c, q): action_block(state, c, "propose", partner=q) or OK
               for c in range(n_c) for q in range(n_c) if c != q}
    tail = []
    by_tid = {int(t["id"]): tuple(t["clauses"]) for t in d["treaties"]}
    for row in d["ledger"][-12:]:
        waiver = CLAUSE_EXPORT_DUTY_WAIVER in by_tid.get(row["treaty_id"], ())
        extra = (f" 면제 {row['amount_ab']:,.1f} / {row['amount_ba']:,.1f}"
                 if row["event"] == "IMPLEMENTED" and waiver else "")
        who = next((codes[r] for r in [_row(state, row["country_uid"])] if r >= 0), "") if row["country_uid"] >= 0 else ""
        tail.append(f"{row['week']}주 조약 {row['treaty_id']} {EVENT_KO[row['event']]} {who}{extra}".rstrip())
    leases = tuple(LeaseRow(str(x.get("lessee_tag", "")), str(x.get("host_tag", "")), str(x.get("host_region_name", "")),
                            float(x.get("weekly_fee", 0.0)), int(x.get("signed_week", 0)),
                            int(x.get("expires_week", -1))) for x in state.lease_treaties)
    mweek, mduty = measured(state)
    from game.diplomacy import customs_union as _cu
    from game.diplomacy import peace_civil as _peace

    tv = TreatyView(int(state.current_week), codes, tuple(rows), actions, propose, mweek, mduty,
                    tuple(reversed(tail)), leases, _cu.view(state), peace=_peace.view(state))
    from game.diplomacy import ideology_diplomacy as _ideo

    if _ideo.is_on(state):
        from dataclasses import replace

        tv = replace(tv, ideology=_ideo.view(state, tv))
    return tv


# ------------------------------------------------------------------------------------------ save envelope
MSG_NEEDS_OPT_IN = ("M4-4A 조약 시험판 저장입니다. 조약 시험판을 명시적으로 켠 1836 격리 실행에서만 열 수 있습니다"
                    "(현재 게임은 그대로)")
MSG_PLAIN_BLOCK = "일반 저장 형식에 조약 시험판 블록이 들어 있습니다. 열지 않고 파일도 바꾸지 않습니다"


def is_payload(payload: Any) -> bool:
    return isinstance(payload, dict) and (payload.get("__experiment__") == EXPERIMENT_TAG
                                          or payload.get("__save_format__") == EXPERIMENT_SAVE_FORMAT)


def wrap(core, inner: dict) -> dict:
    from game.core.persistence import SaveLoadError

    st = core.state
    if not is_on(st):
        raise SaveLoadError("조약 시험판 저장은 시험판을 켠 1836 실행에서만 쓸 수 있습니다")
    p = int(getattr(core, "player_country_id", -1))
    if not (0 <= p < int(st.country_id.shape[0])):
        raise SaveLoadError("조작국이 정해지지 않아 조약 시험판 저장을 쓸 수 없습니다")
    return {"__save_format__": EXPERIMENT_SAVE_FORMAT, "__experiment__": EXPERIMENT_TAG,
            "__experiment_version__": EXPERIMENT_VERSION, "base_format": BASE_FORMAT,
            "scenario_id": SCENARIO_1836, "geo_map_id": str(st.geo_map_id),
            "player": {"uid": int(st.country_uid[p]), "code": str(st.country_idx_to_code[p])},
            "state": inner}


def unwrap(env: dict, ctx) -> tuple[dict, dict]:
    """Check an envelope against the running session's context: (inner payload, player record)."""
    from game.core.persistence import SaveLoadError

    if ctx is None or not getattr(ctx, "opt_in", False) or getattr(ctx, "kind", "") != CONTEXT_KIND:
        raise SaveLoadError(MSG_NEEDS_OPT_IN)
    if env.get("__experiment__") != EXPERIMENT_TAG or env.get("__save_format__") != EXPERIMENT_SAVE_FORMAT:
        raise SaveLoadError("알 수 없는 조약 시험판 저장 형식입니다")
    if env.get("__experiment_version__") != EXPERIMENT_VERSION or env.get("base_format") != BASE_FORMAT:
        raise SaveLoadError("지원하지 않는 조약 시험판 저장 판입니다")
    if env.get("scenario_id") != SCENARIO_1836 or ctx.scenario_id != SCENARIO_1836:
        raise SaveLoadError(f"다른 시나리오의 조약 시험판 저장입니다({env.get('scenario_id')!r})")
    if env.get("geo_map_id") != ctx.geo_map_id:
        raise SaveLoadError("다른 지도의 조약 시험판 저장입니다")
    inner, player = env.get("state"), env.get("player")
    if not isinstance(inner, dict) or inner.get("__save_format__") != BASE_FORMAT or not inner.get("m44_treaty") \
            or inner.get("pol21") or inner.get("m43_farm"):
        raise SaveLoadError("조약 시험판 저장의 게임 상태가 형식 6 + 조약 블록이 아닙니다(손상)")
    if not isinstance(player, dict) or not _int(player.get("uid")) or not isinstance(player.get("code"), str):
        raise SaveLoadError("조약 시험판 저장의 조작국 기록이 없습니다(손상)")
    return inner, player


def resolve_player(state, player: dict) -> int:
    from game.core.persistence import SaveLoadError

    r = _row(state, player["uid"])
    if r < 0 or str(state.country_idx_to_code[r]) != player["code"]:
        raise SaveLoadError(f"조약 시험판 저장의 조작국 UID {player['uid']}를 상태에서 찾을 수 없습니다")
    return r
