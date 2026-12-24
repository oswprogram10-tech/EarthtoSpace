"""ETS-M5C-D04-SETTLEMENT-A: public payment for the oxygen and water a base's residents really received (OFF by default).

User decision 2026-12-24 (direction A) on design v4.4 D04, R2D-APP-03 and UD-01/02. While a base is under the public
guarantee law, the country that governs it may sign a supply contract with its life-support plant. Every value of the
contract (unit price, quantity limit, designated budget, weeks) is typed by the player: the game has no default for any
of them and proposes none. Without a contract nothing is paid.

The week, in the existing 8 stages (nothing of them is changed):

1. After the commands: a reservation per contract, at most the residents' need x price, the contract's remaining
   quantity x price, its remaining budget and the money the treasury really has. It is a ceiling, not a transfer: no
   money moves and no other purchase waits for it.
2. Around stage 5: every unit in a base's tank is remembered with the week it was made, the plant that made it and what
   the running contract (stage 4 upkeep, unchanged) already paid for that unit. What was in the tank when the game
   started, or came from anywhere else, is "origin unknown".
3. After stage 6 took what the residents received (first in, first out): accepted units x price, less what the running
   contract already paid for the same units, limited by the reservation, the remaining budget and the treasury, moves
   once from the treasury to the plant. ``settled_week`` makes a second settlement of the same week impossible.

Never paid (HOLD, with a reason on the screen): units of unknown origin, units made before the contract started, units
whose running payment cannot be told apart, and every week without the law, the authority over the base or the supplier
the contract names. What the budget or the treasury could not cover is recorded as unpaid; it is not a debt, is not
carried over and nobody is charged for it later. Shortage stays shortage: no goods and no money are created.

OFF unless a game is started with ``m5c_delivery=True`` or ``ETS_M5C_DELIVERY_SETTLEMENT=1`` read at scenario load. OFF:
``SimState.m5c_delivery`` is an empty dict, nothing is computed, saved or hashed. ON is recorded in the game and saved only
in its own envelope, like the other test settings, and is not combined with them. Rows are found by permanent UID.
"""

from __future__ import annotations

import copy
import io
import json
import logging
import math
import os
from dataclasses import dataclass
from typing import Any

import numpy as np

from game.core.constants import (LAW_SLOT_LIFE_SUPPORT, LOCAL_GOOD_OFFSET, LOCAL_OXYGEN, LOCAL_WATER, OWNER_COUNTRY,
                                 STOCKPILE_OFFSET, decode_owner_entity_id)
from game.politics.registry import effective_law, registry

log = logging.getLogger(__name__)

ENV_FLAG = "ETS_M5C_DELIVERY_SETTLEMENT"
RULES_VERSION = 1
SCENARIOS = {"scenario_1836": 1836, "scenario_1957": 1957, "scenario_2035": 2035}
LAW_ID = "law.ls_public_guarantee"

EXPERIMENT_SAVE_FORMAT = 5301  # never a normal format number (normal saves are format 6)
EXPERIMENT_TAG = "ets.experiment.m5c.delivery_settlement"
EXPERIMENT_VERSION = 1
BASE_FORMAT = 6
CONTEXT_KIND = "m5c_delivery"
OTHER_BLOCKS = ("pol21", "m43_farm", "m44_treaty", "m45_relief", "m5a_journal", "m5b_settlement", "m5b_power",
                "m46_resources")

GOODS = (LOCAL_GOOD_OFFSET + LOCAL_OXYGEN, LOCAL_GOOD_OFFSET + LOCAL_WATER)
GOOD_KO = {GOODS[0]: "산소", GOODS[1]: "정제수"}
UNKNOWN_UID, UNKNOWN_WEEK, UNKNOWN_CREDIT = 0, -1, -1.0
EPS = 1e-6

# Results of a contract's week and refusals of a command; the screen and the worker show the same text.
OK = "OK"
H_LAW, H_AUTHORITY, H_SUPPLIER, H_NO_UNITS = "M5C_HOLD_LAW", "M5C_HOLD_AUTHORITY", "M5C_HOLD_SUPPLIER", "M5C_HOLD_UNITS"
H_LIMIT, H_BUDGET, H_TREASURY, H_PREPAID = "M5C_LIMIT", "M5C_BUDGET", "M5C_TREASURY", "M5C_PREPAID"
R_OFF, R_REGION, R_PLANT, R_OWNER, R_MIXED, R_VALUES, R_DUPLICATE, R_CONTRACT, R_ACTION = (
    "M5C_OFF", "M5C_REGION", "M5C_PLANT", "M5C_OWNER", "M5C_MIXED", "M5C_VALUES", "M5C_DUPLICATE", "M5C_CONTRACT",
    "M5C_ACTION")
REASON_KO = {
    OK: "정산함",
    H_LAW: "이 거점에 공공 생명유지 보장법이 적용되지 않아 보류",
    H_AUTHORITY: "계약한 나라가 이 거점을 다스리지 않아 보류",
    H_SUPPLIER: "계약한 설비가 없거나, 파산했거나, 주인이 바뀌어 보류",
    H_NO_UNITS: "이번 주 인도분에 이 계약으로 만든 물량이 없어 추가 지급 보류",
    H_LIMIT: "계약 수량을 모두 채움",
    H_BUDGET: "지정 예산이 모자라 일부 미지급",
    H_TREASURY: "국고 또는 예약 한도가 모자라 일부 미지급",
    H_PREPAID: "운영 계약금이 이미 같은 물량을 치러 추가 지급 없음",
    R_OFF: "실인도 정산 시험을 켜지 않은 게임입니다",
    R_REGION: "우리나라가 다스리는 우주 거점이 아닙니다",
    R_PLANT: "그 거점에 그 재화를 만드는 가동 가능한 생명유지 설비가 없습니다",
    R_OWNER: "설비 주인이 우리나라가 아닙니다. 상대가 계약에 동의했다는 근거가 없어 보류합니다",
    R_MIXED: "다른 재화도 파는 설비라 운영 계약금과 구분할 수 없어 보류합니다",
    R_VALUES: "단가·수량·예산은 0보다 큰 숫자, 기간은 1주 이상의 정수여야 합니다",
    R_DUPLICATE: "같은 설비·재화에 아직 끝나지 않은 계약이 있습니다",
    R_CONTRACT: "끝낼 수 있는 우리나라 계약이 아닙니다",
    R_ACTION: "알 수 없는 계약 명령입니다",
}

KIND_TEST, KIND_OLD, KIND_BAD = "[시험 전용 저장]", "[다른 판의 시험 저장]", "[잘못된 저장]"
NAME = "생명유지 실인도 정산 시험(M5-C)"
MSG_NEEDS_OPT_IN = (f"{KIND_TEST} {NAME}을 켠 게임의 저장입니다. 지금 게임은 그 시험을 켜지 않았습니다. "
                    f"{ENV_FLAG}=1 로 시작한 같은 시나리오의 게임에서 여세요")
MSG_PLAIN_BLOCK = f"{KIND_BAD} {NAME}만 쓰는 표시(m5c_delivery)가 다른 저장에 들어 있습니다. 열지 않고 파일도 바꾸지 않습니다"
MSG_BAD_MARK = f"{KIND_BAD} {NAME} 표식과 저장 형식 번호가 서로 맞지 않습니다. 열지 않고 파일도 바꾸지 않습니다"
MSG_OTHER_VERSION = f"{KIND_OLD} 이 게임과 판이 다른 {NAME} 저장입니다. 열지 않고 파일도 바꾸지 않습니다"


class DeliveryError(ValueError):
    """The setting cannot be switched on here, or its saved block is damaged."""


def _int(x) -> bool:
    return isinstance(x, int) and not isinstance(x, bool)


def _num(x) -> bool:
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)


def is_on(state) -> bool:
    return bool(getattr(state, "m5c_delivery", None))


def env_requested() -> bool:
    return os.environ.get(ENV_FLAG, "") == "1"


# ------------------------------------------------------------------------------------------------ switching on
def maybe_enable(state, requested: bool | None, scenario_id: str) -> None:
    """Loader hook. ``requested`` None reads the environment flag; an explicit True refuses a wrong start."""
    want = env_requested() if requested is None else bool(requested)
    if not want:
        return
    why = ""
    if SCENARIOS.get(scenario_id) != int(state.start_year):
        why = f"{NAME}은 1836·1957·2035 시나리오에서만 켤 수 있습니다(현재 {scenario_id or '?'})"
    elif any(getattr(state, n, None) for n in OTHER_BLOCKS):
        why = f"{NAME}은 다른 시험 설정과 함께 켤 수 없습니다"
    if why:
        if requested is not None:
            raise DeliveryError(why)
        log.warning("%s ignored: %s", ENV_FLAG, why)
        return
    state.m5c_delivery = {"version": RULES_VERSION, "scenario_id": scenario_id, "next_id": 1, "tanks": {}, "contracts": []}
    _reconcile(state)  # everything in the tanks now is of unknown origin


# ------------------------------------------------------------------------------------------------ rows
def _row(uids: np.ndarray, uid: int) -> int:
    hit = np.flatnonzero(uids == int(uid))
    return int(hit[0]) if hit.size == 1 else -1


def _bases(st) -> list[int]:
    return np.flatnonzero(st.region_has_atmosphere == 0).tolist()


def _tank(st, r: int, gid: int) -> float:
    return max(0.0, float(st.region_stockpile[r, gid - STOCKPILE_OFFSET]))


def _need(st, r: int) -> float:
    """Eligible residents x the existing need of one unit a week each (every resident; no job or income rule, UD-02)."""
    here = st.pop_region_id == r
    return float(np.maximum(st.pop_size[here], 0).sum())


def _makes(st, b: int, gid: int) -> bool:
    return gid in st.bldg_out_good_ids[b].tolist()


def _only_life_support(st, b: int) -> bool:
    return all(g < 0 or g in GOODS for g in st.bldg_out_good_ids[b].tolist())


def _law_on(st, r: int) -> bool:
    option = registry().option_at(LAW_SLOT_LIFE_SUPPORT, effective_law(st, r, LAW_SLOT_LIFE_SUPPORT))
    return option is not None and option.id == LAW_ID


def _hold(st, c: dict) -> tuple[str, int, int, int]:
    """(OK or the reason to hold, region row, plant row, payer row) of a contract in the state as it is now."""
    r, b, p = _row(st.region_uid, c["region_uid"]), _row(st.bldg_uid, c["plant_uid"]), _row(st.country_uid, c["payer_uid"])
    if r < 0 or p < 0 or int(st.region_owner_country_id[r]) != p:
        return H_AUTHORITY, r, b, p
    if b < 0 or int(st.bldg_region_id[b]) != r or int(st.bldg_level[b]) <= 0 or int(st.bldg_is_bankrupt[b]) != 0 \
            or not _makes(st, b, c["good"]) or decode_owner_entity_id(int(st.bldg_owner_entity_id[b])) != (OWNER_COUNTRY, p):
        return H_SUPPLIER, r, b, p
    return (OK if _law_on(st, r) else H_LAW), r, b, p


def _open(c: dict, week: int) -> bool:
    return c["start"] <= week < c["end"]


# ------------------------------------------------------------------------------------------------ the tank's origin record
def _lots(st, r: int, gid: int) -> list:
    return st.m5c_delivery["tanks"].setdefault(str(int(st.region_uid[r])), {}).setdefault(str(gid), [])


def _draw(lots: list, qty: float) -> list:
    """Take ``qty`` from the oldest units first; what the record does not hold comes back as origin unknown."""
    out, left, i = [], qty, 0
    while left > 0.0 and i < len(lots):
        take = min(left, lots[i][2])
        out.append([lots[i][0], lots[i][1], take, lots[i][3]])
        left -= take
        if take < lots[i][2]:
            lots[i][2] -= take
            break
        i += 1
    del lots[:i]
    if left > 0.0:
        out.append([UNKNOWN_WEEK, UNKNOWN_UID, left, UNKNOWN_CREDIT])
    return out


def _match(lots: list, tank: float) -> None:
    """Make the record hold what the tank holds: more in the tank is of unknown origin, less left the oldest units."""
    diff = tank - math.fsum(x[2] for x in lots)
    if abs(diff) <= EPS * max(1.0, tank) and (tank > 0.0 or not lots):
        return
    if diff > 0.0:
        lots.append([UNKNOWN_WEEK, UNKNOWN_UID, diff, UNKNOWN_CREDIT])
    elif tank <= 0.0:
        lots.clear()
    else:
        _draw(lots, -diff)


def _reconcile(st) -> None:
    for r in _bases(st):
        for gid in GOODS:
            _match(_lots(st, r, gid), _tank(st, r, gid))


def _outputs(st, b: int) -> dict[int, tuple[float, float]]:
    """{good: (units made this week, running payment per unit of capacity in use)}, after stage 5.

    The running contract (accounting.space_upkeep_contract_value) pays 25% of the price for the plant's capacity in use,
    and less when the treasury was short. The part of it on units really made has already paid for those units; the
    part on capacity that made nothing (no ice) is availability only and is left out."""
    scale = float(st.bldg_level[b]) * float(st.bldg_employment_ratio[b]) * float(st.bldg_efficiency[b])
    cap, worth = {}, {}
    for slot in range(4):
        gid = int(st.bldg_out_good_ids[b, slot])
        if gid in GOODS:
            q = float(st.bldg_out_qty_per_lvl[b, slot]) * scale
            cap[gid] = cap.get(gid, 0.0) + q
            worth[gid] = worth.get(gid, 0.0) + q * 0.25 * float(st.region_local_goods[st.bldg_region_id[b],
                                                                                    gid - LOCAL_GOOD_OFFSET, 2])
    paid, due = float(st.bldg_revenue[b]), math.fsum(worth.values())
    clear = _only_life_support(st, b) and paid <= due * (1.0 + 1e-9) + 1e-9
    share = paid / due if due > 0.0 else 0.0
    ratio = float(st.bldg_min_input_ratio[b])
    return {g: (q * ratio, (worth[g] * share / q) if clear else UNKNOWN_CREDIT) for g, q in cap.items() if q * ratio > 0.0}


def week_start(st) -> None:
    """After this week's commands: the reservations (contract order; one treasury is never promised twice)."""
    week, free = int(st.current_week), {}
    for c in st.m5c_delivery["contracts"]:
        c["reserved"] = 0.0
        if not _open(c, week):
            continue
        code, r, _b, p = _hold(st, c)
        if code != OK:
            continue
        have = free.setdefault(p, max(0.0, float(st.country_treasury[p])))
        want = min(_need(st, r), max(0.0, c["qty_limit"] - c["accepted"])) * c["unit_price"]
        c["reserved"] = max(0.0, min(want, c["budget"] - c["paid"], have))
        free[p] = have - c["reserved"]


def before_production(st) -> None:
    _reconcile(st)


def after_production(st) -> None:
    """Record this week's units by plant, in the order stage 5 stored them (a full tank keeps out the rest)."""
    week = int(st.current_week)
    for r in _bases(st):
        made = [(b, _outputs(st, b)) for b in np.flatnonzero(
            (st.bldg_region_id == r) & (st.bldg_level > 0) & np.isin(st.bldg_out_good_ids, GOODS).any(axis=1)).tolist()]
        for gid in GOODS:
            lots, tank = _lots(st, r, gid), _tank(st, r, gid)
            room = tank - math.fsum(x[2] for x in lots)
            for b, out in made:
                q, credit = out.get(gid, (0.0, 0.0))
                q = min(q, room)
                if q > EPS:
                    lots.append([week, int(st.bldg_uid[b]), q, credit])
                    room -= q
            _match(lots, tank)


# ------------------------------------------------------------------------------------------------ settlement
def settle(st) -> list[dict]:
    """After stage 6 (the residents have received their oxygen and water): pay each contract's accepted units, once."""
    d, week, taken = st.m5c_delivery, int(st.current_week), {}
    for r in _bases(st):
        for gid in GOODS:
            lots = _lots(st, r, gid)
            taken[(r, gid)] = _draw(lots, float(st.region_local_goods[r, gid - LOCAL_GOOD_OFFSET, 0]))
            _match(lots, _tank(st, r, gid))
    events = []
    for c in d["contracts"]:
        reserved, c["reserved"] = c["reserved"], 0.0
        if not _open(c, week) or c["settled_week"] >= week:
            continue
        c["settled_week"] = week
        code, r, b, p = _hold(st, c)
        rows = taken.get((r, c["good"]), [])
        last = {"week": week, "reserved": reserved, "delivered": math.fsum(x[2] for x in rows), "accepted": 0.0,
                "held": 0.0, "claim": 0.0, "prepaid": 0.0, "paid": 0.0, "unpaid": 0.0, "code": code}
        c["last"] = last
        if code != OK:
            last["held"] = last["delivered"]
            continue
        left, price = max(0.0, c["qty_limit"] - c["accepted"]), c["unit_price"]
        had_room = left > 0.0
        units = claim = prepaid = 0.0
        for x in rows:
            if x[1] != c["plant_uid"] or not c["start"] <= x[0] or x[3] < 0.0 or left <= 0.0:
                continue
            q = min(x[2], left)
            x[2] -= q  # a unit accepted under one contract is gone for every other
            left -= q
            already = min(price, x[3])
            units, prepaid, claim = units + q, prepaid + q * already, claim + q * (price - already)
        budget, cash = max(0.0, c["budget"] - c["paid"]), max(0.0, float(st.country_treasury[p]))
        pay = min(claim, reserved, budget, cash)
        if pay > 0.0:
            st.country_treasury[p] -= pay
            if float(st.bldg_throttle[b]) > 1e-6:
                st.bldg_revenue[b] += pay  # stage 7 books it with the rest of the plant's income
            else:
                st.bldg_cash_reserve[b] += pay  # a paused plant has no stage 7 books: straight into its own cash
        last.update(accepted=units, held=max(0.0, last["delivered"] - units), claim=claim, prepaid=prepaid, paid=pay,
                    unpaid=max(0.0, claim - pay))
        for k in ("accepted", "claim", "prepaid", "paid", "unpaid"):
            c[k] += last[k]
        if claim - pay > EPS * max(1.0, claim):
            last["code"] = H_BUDGET if budget <= min(reserved, cash) + EPS else H_TREASURY
        elif units <= 0.0:
            last["code"] = H_NO_UNITS if had_room else H_LIMIT
        elif claim <= 0.0:
            last["code"] = H_PREPAID
        events.append({"type": "M5C_DELIVERY_SETTLED", "country_id": p, "region_id": r, "contract_id": c["id"],
                       "good_id": c["good"], "accepted": units, "paid": pay, "unpaid": last["unpaid"]})
    return events


# ------------------------------------------------------------------------------------------------ commands
def _values_ok(price, qty, budget, weeks) -> bool:
    return all(_num(x) and x > 0.0 for x in (price, qty, budget)) and math.isfinite(price * qty) and _int(weeks) \
        and 1 <= weeks <= 1_000_000


def sign_block(st, cid: int, region_uid: int, plant_uid: int, good: int) -> str:
    """OK or why this country cannot sign for this plant and good (the values are checked by ``apply_command``)."""
    if not is_on(st):
        return R_OFF
    r, b = _row(st.region_uid, region_uid), _row(st.bldg_uid, plant_uid)
    if r < 0 or int(st.region_has_atmosphere[r]) != 0 or int(st.region_owner_country_id[r]) != cid:
        return R_REGION
    if not _law_on(st, r):
        return H_LAW
    if b < 0 or good not in GOODS or int(st.bldg_region_id[b]) != r or int(st.bldg_level[b]) <= 0 \
            or int(st.bldg_is_bankrupt[b]) != 0 or not _makes(st, b, good):
        return R_PLANT
    if decode_owner_entity_id(int(st.bldg_owner_entity_id[b])) != (OWNER_COUNTRY, cid):
        return R_OWNER
    if not _only_life_support(st, b):
        return R_MIXED
    payer, week = int(st.country_uid[cid]), int(st.current_week)
    if any(c["payer_uid"] == payer and c["plant_uid"] == plant_uid and c["good"] == good and week < c["end"]
           for c in st.m5c_delivery["contracts"]):
        return R_DUPLICATE
    return OK


def apply_command(st, cid: int, cmd) -> tuple[str, list[dict]]:
    """Sign or end a contract; a refusal changes nothing."""
    if not is_on(st):
        return R_OFF, []
    d, week, payer = st.m5c_delivery, int(st.current_week), int(st.country_uid[cid])
    if cmd.action == "sign":
        code = sign_block(st, cid, cmd.region_uid, cmd.plant_uid, cmd.good_id)
        if code != OK:
            return code, []
        if not _values_ok(cmd.unit_price, cmd.qty_limit, cmd.budget, cmd.weeks):
            return R_VALUES, []
        c = {"id": d["next_id"], "payer_uid": payer, "region_uid": int(cmd.region_uid), "plant_uid": int(cmd.plant_uid),
             "good": int(cmd.good_id), "unit_price": float(cmd.unit_price), "qty_limit": float(cmd.qty_limit),
             "budget": float(cmd.budget), "start": week, "end": week + int(cmd.weeks), "settled_week": week - 1,
             "reserved": 0.0, "accepted": 0.0, "claim": 0.0, "prepaid": 0.0, "paid": 0.0, "unpaid": 0.0, "last": {}}
        d["next_id"] += 1
        d["contracts"].append(c)
        return OK, [{"type": "M5C_DELIVERY_SIGNED", "country_id": cid, "contract_id": c["id"]}]
    if cmd.action == "end":
        c = next((c for c in d["contracts"] if c["id"] == cmd.contract_id), None)
        if c is None or c["payer_uid"] != payer or week >= c["end"] or cmd.region_uid not in (-1, c["region_uid"]):
            return R_CONTRACT, []
        c["end"] = week  # nothing made or delivered from this week on is settled; paid weeks stay as they are
        return OK, [{"type": "M5C_DELIVERY_ENDED", "country_id": cid, "contract_id": c["id"]}]
    return R_ACTION, []


# ------------------------------------------------------------------------------------------------ the screen (read-only)
@dataclass(frozen=True, slots=True)
class PlantOption:
    plant_uid: int
    good: int
    label: str
    block: str  # OK or why it cannot be signed


@dataclass(frozen=True, slots=True)
class ContractView:
    id: int
    title: str
    text: str
    can_end: bool


@dataclass(frozen=True, slots=True)
class BaseView:
    region_uid: int
    law_on: bool
    options: tuple[PlantOption, ...]
    contracts: tuple[ContractView, ...]
    unknown_stock: tuple[float, float]  # (oxygen, water) of unknown origin still in the tank


def _contract_view(st, c: dict) -> ContractView:
    from game.core.week_label import week_date

    week, start = int(st.current_week), int(st.start_year)
    code = _hold(st, c)[0]
    state = "끝남" if week >= c["end"] else ("진행 중" if code == OK else REASON_KO[code])
    text = (f"단가 {c['unit_price']:,.2f} | 수량 {c['accepted']:,.0f}/{c['qty_limit']:,.0f} | "
            f"예산 {c['paid']:,.0f}/{c['budget']:,.0f} 지급 | 미지급 기록 {c['unpaid']:,.0f} (빚이 아님) | "
            f"{week_date(c['end'], start)} 전까지 | {state}")
    x = c["last"]
    if x:
        text += (f"<br>{week_date(x['week'], start)}: 인도 {x['delivered']:,.0f}, 인정 {x['accepted']:,.0f}, "
                 f"보류 {x['held']:,.0f} | 청구 {x['claim']:,.0f} (운영 계약금이 이미 낸 {x['prepaid']:,.0f} 뺌) | "
                 f"지급 {x['paid']:,.0f}, 미지급 {x['unpaid']:,.0f} — {REASON_KO[x['code']]}")
    return ContractView(c["id"], f"계약 {c['id']} {GOOD_KO[c['good']]}", text, week < c["end"])


def income_last_week(st, r: int) -> float:
    """Contract payments in ``bldg_revenue`` of the plants at base r (any payer; a paused plant's went to its cash)."""
    uid, week = int(st.region_uid[r]), int(st.current_week) - 1
    return math.fsum(c["last"]["paid"] for c in st.m5c_delivery["contracts"]
                     if c["region_uid"] == uid and c["last"] and c["last"]["week"] == week
                     and float(st.bldg_throttle[_row(st.bldg_uid, c["plant_uid"])]) > 1e-6)


def base_view(st, r: int) -> BaseView:
    uid, cid = int(st.region_uid[r]), int(st.region_owner_country_id[r])
    payer, options = int(st.country_uid[cid]), []
    for b in np.flatnonzero((st.bldg_region_id == r) & (st.bldg_level > 0)).tolist():
        for gid in GOODS:
            if _makes(st, b, gid):
                pid = int(st.bldg_uid[b])
                options.append(PlantOption(pid, gid, f"{GOOD_KO[gid]} — 생명유지 설비 #{pid} (레벨 {int(st.bldg_level[b])})",
                                           sign_block(st, cid, uid, pid, gid)))
    mine = [c for c in st.m5c_delivery["contracts"] if c["region_uid"] == uid and c["payer_uid"] == payer]
    tanks = st.m5c_delivery["tanks"].get(str(uid), {})
    return BaseView(uid, _law_on(st, r), tuple(options), tuple(_contract_view(st, c) for c in mine),
                    tuple(math.fsum(x[2] for x in tanks.get(str(g), []) if x[1] == UNKNOWN_UID) for g in GOODS))


def views(st, p_cid: int) -> dict[int, BaseView] | None:
    """{region row: view} of the player's own space bases; None when OFF."""
    if not is_on(st):
        return None
    return {r: base_view(st, r) for r in _bases(st) if int(st.region_owner_country_id[r]) == p_cid}


def panel_text(v: BaseView) -> str:
    """The lines of the region window (rich text)."""
    lines = ["<b>[시험] 실인도 정산</b> 공공 생명유지 보장법 " + ("적용 중" if v.law_on else "적용 안 됨: 지급 보류")]
    lines += [f"<b>{c.title}</b> {c.text}" for c in v.contracts]
    if not v.contracts:
        lines.append("공급 계약 없음: 단가·예산의 근거가 없어 추가 지급 없음")
    if max(v.unknown_stock) > 0.5:
        lines.append(f"출처를 모르는 재고: 산소 {v.unknown_stock[0]:,.0f}, 정제수 {v.unknown_stock[1]:,.0f} "
                     "(먼저 나가며 추가 지급 없음)")
    return "<br>".join(lines)


# ------------------------------------------------------------------------------------------------ save, hash
_CONTRACT_INT = ("id", "payer_uid", "region_uid", "plant_uid", "good", "start", "end", "settled_week")
_CONTRACT_NUM = ("unit_price", "qty_limit", "budget", "reserved", "accepted", "claim", "prepaid", "paid", "unpaid")
_LAST_NUM = ("reserved", "delivered", "accepted", "held", "claim", "prepaid", "paid", "unpaid")
_TOTALS = ("accepted", "claim", "prepaid", "paid", "unpaid")
_WEEK_CODES = (OK, H_LAW, H_AUTHORITY, H_SUPPLIER, H_NO_UNITS, H_LIMIT, H_BUDGET, H_TREASURY, H_PREPAID)


def _priced(x: dict, price: float) -> bool:
    """Accepted units x price is all claimed or already paid by the running contract (float rounding apart)."""
    worth, split = x["accepted"] * price, x["claim"] + x["prepaid"]
    return abs(worth - split) <= 1e-9 * max(worth, split) + 1e-300


def _last_problem(c: dict, x: dict) -> bool:
    """The last week's record is not one that ``settle`` writes. Only what ``settle`` itself guarantees is asked."""
    if x["held"] != max(0.0, x["delivered"] - x["accepted"]) or x["accepted"] > x["delivered"] * (1 + 1e-9) + EPS \
            or x["unpaid"] != max(0.0, x["claim"] - x["paid"]) or x["paid"] > min(x["claim"], x["reserved"]) \
            or not _priced(x, c["unit_price"]):
        return True
    if x["code"] in (H_LAW, H_AUTHORITY, H_SUPPLIER):
        return any(x[k] != 0.0 for k in _TOTALS)
    if x["claim"] - x["paid"] > EPS * max(1.0, x["claim"]):
        return x["code"] not in (H_BUDGET, H_TREASURY)
    if x["accepted"] <= 0.0:
        return x["code"] != (H_NO_UNITS if c["qty_limit"] - c["accepted"] > 0.0 else H_LIMIT)
    return x["code"] != (H_PREPAID if x["claim"] <= 0.0 else OK)


def _record_problem(state, contracts: list, next_id: int) -> str:
    """What the contracts say together and about this game's rows. Contracts, countries, regions and plants are never
    removed from a game (one that lost its base, its plant or its independence war stays and is held), so a record that
    names what never was, or a gap in the numbers, is damage and not history."""
    if next_id != len(contracts) + 1 or any(c["id"] != i for i, c in enumerate(contracts, 1)):
        return "계약 번호가 이어지지 않습니다"
    bases, week = {int(state.region_uid[r]): r for r in _bases(state)}, int(state.current_week)
    ends, used, begun = {}, {}, 0
    for c in contracts:
        if _row(state.country_uid, c["payer_uid"]) < 0:
            return f"계약 {c['id']}의 지급자(UID {c['payer_uid']})가 이 게임에 없는 나라입니다"
        if c["region_uid"] not in bases or not 0 < c["plant_uid"] < int(state.next_bldg_uid):
            return f"계약 {c['id']}의 거점이나 설비가 이 게임에 없던 것입니다"
        key = (c["payer_uid"], c["plant_uid"], c["good"])
        if c["start"] < max(begun, ends.get(key, 0)):
            return f"계약 {c['id']}의 기간이 앞선 계약과 겹치거나 순서가 맞지 않습니다"
        begun, ends[key] = c["start"], c["end"]
        x = c["last"]
        if x and x["week"] == week - 1:  # what the residents received that week is still in the game's own books
            got = float(state.region_local_goods[bases[c["region_uid"]], c["good"] - LOCAL_GOOD_OFFSET, 0])
            at = (c["region_uid"], c["good"])
            left = got - used.get(at, 0.0)  # a contract sees what the ones before it have not accepted
            used[at] = used.get(at, 0.0) + x["accepted"]
            if abs(x["delivered"] - left) > EPS * max(1.0, got):
                return f"계약 {c['id']}의 마지막 인도량이 주민이 실제로 받은 양과 다릅니다"
    return ""


def _lots_problem(lots: Any, week: int, next_plant: int) -> bool:
    """Not a list of what the tank rules write: a unit is wholly of unknown origin, or has its week and a plant."""
    if not isinstance(lots, list) or not all(isinstance(x, list) and len(x) == 4 and _int(x[0]) and _int(x[1])
                                             and _num(x[2]) and _num(x[3]) and x[2] >= 0.0 for x in lots):
        return True
    known = [x for x in lots if x[1] != UNKNOWN_UID]
    return any((x[0], x[3]) != (UNKNOWN_WEEK, UNKNOWN_CREDIT) for x in lots if x[1] == UNKNOWN_UID) \
        or any(not 0 <= x[0] < week or not 0 < x[1] < next_plant or (x[3] < 0.0 and x[3] != UNKNOWN_CREDIT)
               for x in known) or any(a[0] > b[0] for a, b in zip(known, known[1:]))


def _contract_problem(c: Any, next_id: int, week: int) -> str:
    if not isinstance(c, dict) or set(c) != {*_CONTRACT_INT, *_CONTRACT_NUM, "last"} \
            or not all(_int(c[k]) for k in _CONTRACT_INT) or not all(_num(c[k]) and c[k] >= 0.0 for k in _CONTRACT_NUM):
        return "계약 항목의 모양이 맞지 않습니다"
    # every open week is settled exactly once, so the last settled week follows from the dates: a save that moved it back
    # (to be paid again) or forward is refused
    if not 0 < c["id"] < next_id or c["good"] not in GOODS or min(c["unit_price"], c["qty_limit"], c["budget"]) <= 0.0 \
            or not 0 <= c["start"] <= c["end"] or c["start"] > week or c["settled_week"] != min(c["end"], week) - 1:
        return f"계약 {c['id']}의 번호·재화·값·기간이 맞지 않습니다"
    if c["paid"] > c["budget"] * (1 + 1e-9) or c["accepted"] > c["qty_limit"] * (1 + 1e-9) or c["reserved"] != 0.0 \
            or abs(c["claim"] - c["paid"] - c["unpaid"]) > EPS * max(1.0, c["claim"]):
        return f"계약 {c['id']}의 지급 합계가 한도나 청구액과 맞지 않습니다"
    x = c["last"]
    if not _priced(c, c["unit_price"]):
        return f"계약 {c['id']}의 인정 수량이 청구액과 맞지 않습니다"
    if x == {}:
        if c["settled_week"] != c["start"] - 1:
            return f"계약 {c['id']}의 마지막 정산 기록이 없습니다"
        return f"계약 {c['id']}은 정산한 적이 없는데 누계가 있습니다" if any(c[k] != 0.0 for k in _TOTALS) else ""
    if not isinstance(x, dict) or set(x) != {*_LAST_NUM, "week", "code"} or x["week"] != c["settled_week"] \
            or not _int(x["week"]) or x["code"] not in _WEEK_CODES or not all(_num(x[k]) and x[k] >= 0.0 for k in _LAST_NUM) \
            or _last_problem(c, x):
        return f"계약 {c['id']}의 마지막 정산 기록이 맞지 않습니다"
    # the totals are sums that end with the last week's values
    first = c["settled_week"] == c["start"]
    if any(c[k] < x[k] or (first and c[k] != x[k]) for k in _TOTALS):
        return f"계약 {c['id']}의 누계가 마지막 정산보다 작거나 다릅니다"
    return ""


def errors(state) -> list[str]:
    """Problems with the block (empty when OFF or sound)."""
    d = getattr(state, "m5c_delivery", None)
    if not d:
        return []
    if not isinstance(d, dict) or set(d) != {"version", "scenario_id", "next_id", "tanks", "contracts"} \
            or not _int(d["version"]) or d["version"] != RULES_VERSION or not isinstance(d["scenario_id"], str) \
            or SCENARIOS.get(d["scenario_id"]) != int(state.start_year) or not _int(d["next_id"]) \
            or not isinstance(d["contracts"], list) or not isinstance(d["tanks"], dict):
        return [f"{NAME} 블록의 판·시나리오·구성이 맞지 않습니다"]
    if any(getattr(state, n, None) for n in OTHER_BLOCKS):
        return [f"{NAME} 블록이 다른 시험 설정과 함께 들어 있습니다"]
    week = int(state.current_week)
    for c in d["contracts"]:
        why = _contract_problem(c, d["next_id"], week)
        if why:
            return [f"{NAME}: {why}"]
    why = _record_problem(state, d["contracts"], d["next_id"])
    if why:
        return [f"{NAME}: {why}"]
    # every base keeps a record of both goods from the start on (stock of unknown origin is written down as such)
    if set(d["tanks"]) != {str(int(state.region_uid[r])) for r in _bases(state)}:
        return [f"{NAME}: 탱크 출처 기록이 빠졌거나 이 게임의 거점과 맞지 않습니다"]
    for uid, goods in d["tanks"].items():
        r = _row(state.region_uid, int(uid)) if isinstance(uid, str) and uid.isdigit() else -1
        if r < 0 or not isinstance(goods, dict) or set(goods) != {str(g) for g in GOODS}:
            return [f"{NAME}: 탱크 기록 {uid!r}이 이 게임의 거점과 맞지 않거나 재화가 빠졌습니다"]
        for gid, lots in goods.items():
            if _lots_problem(lots, week, int(state.next_bldg_uid)):
                return [f"{NAME}: 탱크 기록의 값이 맞지 않습니다"]
            tank = _tank(state, r, int(gid))
            if abs(math.fsum(x[2] for x in lots) - tank) > 10 * EPS * max(1.0, tank):
                return [f"{NAME}: 탱크 기록의 합계가 실제 재고와 다릅니다"]
    return []


def encode(state) -> dict:
    return copy.deepcopy(state.m5c_delivery)


def decode(raw: Any, state) -> dict:
    if not isinstance(raw, dict):
        raise DeliveryError(f"{NAME} 블록이 사전이 아닙니다")
    keep, state.m5c_delivery = state.m5c_delivery, copy.deepcopy(raw)
    try:
        errs, d = errors(state), state.m5c_delivery
    finally:
        state.m5c_delivery = keep
    if errs:
        raise DeliveryError("; ".join(errs))
    return d


def hash_update(h, state) -> None:
    h.update(b"m5c_delivery")
    h.update(json.dumps(state.m5c_delivery, sort_keys=True, separators=(",", ":")).encode("utf-8"))


def raw_marks_envelope(raw: bytes) -> bool:
    """True if any top-level envelope marker in the raw save bytes carries this test's value (never raises)."""
    import msgpack

    try:
        up = msgpack.Unpacker(io.BytesIO(raw), raw=False)
        for _ in range(up.read_map_header()):
            key = up.unpack()
            if key in ("__experiment__", "__save_format__"):
                val = up.unpack()
                if val == EXPERIMENT_TAG or (_int(val) and val == EXPERIMENT_SAVE_FORMAT):
                    return True
            else:
                up.skip()
    except Exception:
        return False
    return False


def strict_unpack(raw: bytes) -> dict:
    """Decode this test's save refusing any map with a repeated key (else equal to the normal decode)."""
    import msgpack

    from game.core.persistence import SaveLoadError
    from game.economy.power_rules import _no_repeated_keys, _RepeatedKey

    try:
        return msgpack.unpackb(raw, raw=False, object_pairs_hook=_no_repeated_keys)
    except _RepeatedKey as exc:
        raise SaveLoadError(f"{KIND_BAD} {NAME} 저장에 같은 키({exc.args[0]!r})가 두 번 이상 있습니다(손상)") from None
    except Exception as exc:
        raise SaveLoadError(f"{KIND_BAD} {NAME} 저장 데이터를 해독할 수 없습니다(손상)") from exc


def is_payload(payload: Any) -> bool:
    return isinstance(payload, dict) and (payload.get("__experiment__") == EXPERIMENT_TAG
                                          or payload.get("__save_format__") == EXPERIMENT_SAVE_FORMAT)


def wrap(core, inner: dict) -> dict:
    from game.core.persistence import SaveLoadError

    st, bad = core.state, errors(core.state)
    p = int(getattr(core, "player_country_id", -1))
    if bad or not is_on(st):
        raise SaveLoadError(bad[0] if bad else f"{NAME} 저장은 시험을 켠 게임에서만 쓸 수 있습니다")
    if not 0 <= p < int(st.country_id.shape[0]):
        raise SaveLoadError(f"조작국이 정해지지 않아 {NAME} 저장을 쓸 수 없습니다")
    return {"__save_format__": EXPERIMENT_SAVE_FORMAT, "__experiment__": EXPERIMENT_TAG,
            "__experiment_version__": EXPERIMENT_VERSION, "base_format": BASE_FORMAT,
            "scenario_id": st.m5c_delivery["scenario_id"], "geo_map_id": str(st.geo_map_id),
            "player": {"uid": int(st.country_uid[p]), "code": str(st.country_idx_to_code[p])}, "state": inner}


def unwrap(env: dict, ctx) -> tuple[dict, dict]:
    """Check an envelope against the running session's context: (inner payload, player record)."""
    from game.core.persistence import SaveLoadError

    if env.get("__experiment__") != EXPERIMENT_TAG or not _int(env.get("__save_format__")) \
            or env.get("__save_format__") != EXPERIMENT_SAVE_FORMAT:
        raise SaveLoadError(MSG_BAD_MARK)
    inner, player = env.get("state"), env.get("player")
    block = inner.get("m5c_delivery") if isinstance(inner, dict) else None
    versions = [(env.get("__experiment_version__"), EXPERIMENT_VERSION), (env.get("base_format"), BASE_FORMAT)]
    if isinstance(block, dict):
        versions.append((block.get("version"), RULES_VERSION))
    if any(not _int(v) for v, _want in versions):
        raise SaveLoadError(f"{KIND_BAD} {NAME} 저장의 판 번호가 손상되었습니다")
    if any(v != want for v, want in versions):
        raise SaveLoadError(MSG_OTHER_VERSION)
    if ctx is None or not getattr(ctx, "opt_in", False) or getattr(ctx, "kind", "") != CONTEXT_KIND:
        raise SaveLoadError(MSG_NEEDS_OPT_IN)
    if env.get("scenario_id") != ctx.scenario_id or env.get("geo_map_id") != ctx.geo_map_id:
        raise SaveLoadError(f"{KIND_BAD} 다른 시나리오나 지도의 {NAME} 저장입니다({env.get('scenario_id')!r})")
    if not isinstance(block, dict) or not block or not _int(inner.get("__save_format__")) \
            or inner.get("__save_format__") != BASE_FORMAT or block.get("scenario_id") != env.get("scenario_id") \
            or any(inner.get(n) for n in OTHER_BLOCKS):
        raise SaveLoadError(f"{KIND_BAD} {NAME} 저장의 게임 상태가 형식 6 + 시험 블록이 아닙니다(손상)")
    if not isinstance(player, dict) or not _int(player.get("uid")) or not isinstance(player.get("code"), str):
        raise SaveLoadError(f"{KIND_BAD} {NAME} 저장의 조작국 기록이 없습니다(손상)")
    return inner, player


def resolve_player(state, player: dict) -> int:
    from game.core.persistence import SaveLoadError

    c = _row(np.asarray(state.country_uid, dtype=np.int64), player["uid"])
    if c < 0 or str(state.country_idx_to_code[c]) != player["code"]:
        raise SaveLoadError(f"{KIND_BAD} {NAME} 저장의 조작국 UID {player['uid']}를 상태에서 찾을 수 없습니다")
    return c
