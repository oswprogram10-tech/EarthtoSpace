"""ETS-M45-CIVIL-SLICE: isolated 1836 pilot — disaster relief grain procurement (one country, one good, one service).

Roadmap anchors: M4-5 row (Era 1~2 content: "생산/운송/유지/복귀의 원장, 민간 보급 우선"), 6A M4-4~5 ("게임 내
승인·예산·노동·민간 필수 서비스, 수송/공급 공유 용량, 취소·정산·귀환"), 6A economy "국가 조달 시범" ("기존 재화 한
품목과 한 국가로 시작한다. 법률 권한·재원→주문→실인도→정산과 민간 반응을 대조하며, 무재원·미인도·취소의 무정산과 저장
후 중복 지급이 없는지 확인한다"). The military part of M4-5 (formations, equipment, combat) is out of scope; only the
civilian supply vertical slice is built, inside the 1836 game world, without new goods, prices or engines.

OFF by default. Only an explicit isolated test run switches it on (``relief_pilot=True`` on the loader /
``SimulationCore.load_scenario``, or ``ETS_M45_RELIEF_PILOT=1`` read at scenario load), only for the 1836 scenario and
never together with the other experimental settings. When OFF, ``SimState.m45_relief`` is an empty dict: nothing is
computed, saved or hashed, and every default save is written byte for byte as before.

What runs when ON (all state in ``SimState.m45_relief``):

1. Disaster (synthetic candidate): a flood warning for Posen is issued when the pilot starts; a few weeks later the
   flood destroys a share of Posen's grain stockpile (recorded as lost goods). Posen's stock falls under the existing
   20 % emergency reserve, so its people's grain demand goes unmet through the normal market rule (nothing here
   changes the market). Measured on the real 1836 state: Prussia's existing strategic auto-reorder refills Posen in
   about one to two weeks, so relief ordered only after the flood mostly arrives when the gap is already closed;
   grain pre-positioned after the warning is what covers the flood week. Both cases are shown, with their reasons.
2. Authority / budget: the player's Prussia orders relief grain for the stricken region it governs. One rule
   (``place_block``) judges player, jurisdiction, the declared disaster, the canonical economic permission
   (perm.public_investment), one open order at a time, the amount, a route, and the available budget
   (treasury minus open commitments). A refusal changes nothing.
3. Order and capacity reservation: an accepted order earmarks the budget (no money moves) and reserves the weekly
   relief distribution capacity once. Nothing is created: no goods, no money.
4. Real delivery: every week after the normal market (stage 4) the order ships what is really there: grain above each
   source region's keep (half its capacity — above the existing 25 % reorder point — or several weeks of its own
   people's demand), over the leftover shared transport capacity, through the existing escrow (money leaves the
   treasury into escrow, goods leave the source stockpile). The relief purchase replaces part of the ordinary
   resupply instead of adding a second pull on the other regions' grain: the existing auto-reorder of the stricken
   region orders up to capacity minus everything it has or has coming, relief grain included. Whether it reorders
   at all is decided only on grain available now (FIX P1): relief cargo not yet arrived gives none, and held relief
   stock counts only as far as the reserved weekly capacity can really give it out to the people's real need
   while the reorder point would last; when the region is short, held relief grain beyond that goes back to the
   regional stockpile so the existing market feeds the people with it (``after_orders``).
   Supply protection (ETS-M45-CIVIL-SUPPLY-PROTECT): other regions' essential supply and the existing commitments
   come first. Before any relief grain is bought, the unchanged weekly tick is run PROTECT_HORIZON_WEEKS ahead from
   the week's start on a copy, with and without the purchase; only the largest share that leaves every region's
   people (the stricken region's included) with no smaller share of their grain need in any projected week is
   bought (partial), none: the order waits. The reason and the numbers are recorded and shown
   (``protect_allowance``).
   Long-term effect (ETS-M45-CIVIL-LONGWAIT): the 30-week check alone let relief bring the country's ordinary grain
   shortage forward (measured with the AI on: the first shortage after the flood moved from week 52 to week 32~37).
   The purchase now draws only on real surplus — grain the projected existing rules leave unused at each source
   until the network's next expected reorder (``_real_surplus``, an institutional priority) — and it is also refused
   if the projection shows it would bring that next ordinary reorder earlier or would lose part of it over the
   stricken store's limit on arrival (finite checks; the reorder week and the fill tolerance are kept per order so
   weekly purchases cannot creep). While an order only waits and nothing that decision rests on changed (no more grain or
   ordinary deliveries, demand, routes, disaster state, budget or buying power), the wait is kept without projecting
   again; any such change brings the full check back, and a kept wait never ships (``_inputs_unchanged``).
5. One settlement: the escrow pays the private seller (the source farm's owner) once, on arrival; a lost cargo is
   refunded to the treasury by the escrow. The pilot records every cargo id once (settled or refunded), and a reload
   checks the open cargo against the escrow ledger, so nothing is paid twice.
6. Service: delivered grain is moved out of the regional stockpile into the order's relief stock (counted in the
   goods total) and given only to the stricken people's unmet grain demand, up to the reserved weekly capacity.
   Nothing arrived or no capacity: nothing is given, and the reason is recorded.
7. Cancel / non-delivery: cancel stops new shipments and releases the unspent budget; cargo already on the way still
   arrives (or is refunded if lost). The reasons for any shortfall are recorded and shown.
8. Save / load: its own experimental envelope; the resumed game continues identically.

All numbers marked TODO(balance) are synthetic candidates for this pilot, not adopted balance.
"""

from __future__ import annotations

import copy
import functools
import json
import logging
import math
import os
import time
from dataclasses import dataclass
from typing import Any

import numpy as np

from game.economy import forecast_pair

log = logging.getLogger(__name__)

ENV_FLAG = "ETS_M45_RELIEF_PILOT"
SCENARIO_1836 = "scenario_1836"
PILOT_COUNTRY_CODE = "PRU"
GOOD_CODE = "goods.grain"
DISASTER_REGION_CODE = "hist1836.PRU_POSEN"
BLOCK_VERSION = 1
PERMISSION = "perm.public_investment"  # the state buys with public funds (canonical 8.3.15 permission row)

# Experimental save envelope (never a normal format number; normal saves are format 6).
EXPERIMENT_SAVE_FORMAT = 4501
EXPERIMENT_TAG = "ets.experiment.m45.relief_pilot"
EXPERIMENT_VERSION = 1
BASE_FORMAT = 6
CONTEXT_KIND = "m45_relief"

# TODO(balance): synthetic candidate values for this isolated pilot only (not adopted balance).
CANDIDATE_COEFF: dict[str, float] = {
    "disaster_week_offset": 4,  # weeks from the flood warning (pilot start) to the flood
    "disaster_destroy_share": 0.75,  # share of the stricken region's grain stockpile destroyed
    "order_window_weeks": 8,  # weeks an order may keep shipping before the rest expires
    "budget_margin": 1.10,  # earmark = qty x estimated unit cost x margin (prices move)
    "source_keep_share": 0.5,  # a source keeps this share of its capacity (above the 25 % reorder point) ...
    "source_keep_weeks": 8,  # ... or this many weeks of its own pops' demand, whichever is more
    "max_order_qty": 100000.0,
    "max_service_capacity": 2000.0,  # weekly relief distribution capacity a region can reserve
    "in_kind_value": 1.0,  # basket value of a given unit = this x local grain price (no money moves)
}

OK = "OK"
REASON_KO: dict[str, str] = {
    "M45_OFF": "구호 조달 시험판이 꺼져 있습니다",
    "M45_OTHER_COUNTRY": "이 시험판은 프로이센에서만 쓸 수 있습니다",
    "M45_NOT_PLAYER": "무권한: 조작국의 명령만 받습니다(시험판)",
    "M45_NOT_JURISDICTION": "무권한: 우리 나라가 다스리는 지역이 아닙니다",
    "M45_NO_DISASTER": "재해 예보·발생이 선포된 지역이 아닙니다",
    "M45_ORDER_OPEN": "이미 진행 중인 구호 발주가 있습니다(배급 용량은 한 번만 예약)",
    "M45_BAD_QTY": "발주량이 올바르지 않습니다",
    "M45_BAD_CAPACITY": "배급 용량이 올바르지 않습니다",
    "M45_NO_ROUTE": "곡물을 보낼 수 있는 국내 경로가 없습니다",
    "M45_NO_FUNDS": "무재원: 가용 예산(국고 - 진행 중 약정)이 모자랍니다",
    "M45_NOT_CANCELLABLE": "취소할 수 있는 진행 중 발주가 없습니다",
    "PERMISSION_RESTRICTED:" + PERMISSION: "무권한: 경제 체제 법이 공공 조달을 막습니다",
}

# Shortfall / status reasons recorded in the block (codes) and their Korean text.
WHY_KO: dict[str, str] = {
    "NO_SURPLUS": "출고할 여유 곡물이 없음(출발지 비축·자체 수요 보전)",
    "NO_TRANSPORT": "남은 운송 용량 없음",
    "WINDOW_CLOSED": "운송 창이 닫힘",
    "BLOCKED": "경로 봉쇄",
    "NO_ROUTE": "경로 없음",
    "BUDGET": "약정 예산 소진",
    "TREASURY": "국고 부족",
    "NO_SLOT": "화물 장부 칸 없음",
    "NORMAL_EN_ROUTE": "정상 보급이 이미 운송 중 — 같은 곡물 이중 조달 방지",
    "NATIONAL_SHORT": "국내 다른 지역도 재주문점 아래 — 그 지역 필수 수요 보전",
    "NOT_ARRIVED": "재화 미도착(구호 곡물 운송 중)",
    "EXHAUSTED": "구호 재고 소진: 도착한 구호 곡물을 모두 나눠 줌(더 올 구호 화물 없음)",
    "NOT_BOUGHT": "아직 사서 보낸 구호 곡물 없음(출고 대기 중)",
    "NONE_DELIVERED": "도착한 구호 곡물 없음 — 출고가 끝났고 운송 중인 화물도 없음",
    "CAPACITY": "배급 용량 부족",
    "NO_NEED": "부족분 없음",
    "LOST": "운송 중 손실(봉쇄) — 대금 국고 반환",
    "OVERFLOW": "도착지 보관 한도 초과분 소실",
    "EXPIRED": "기한 내 미출고분 취소",
    "CANCELLED": "플레이어 취소",
    "FILLED": "전량 출고",
    "JURISDICTION_LOST": "관할 상실",
    "RETURNED": "남은 구호 곡물을 지역 비축으로 돌려놓음",
    "RELEASED": "지역 곡물 부족 — 배급 용량으로 다 나눠 줄 수 없는 구호 재고를 지역 비축(시장)으로 돌려 정상 공급에 씀",
    "PROTECT_WAIT": "대기: 다른 지역 필수 공급·기존 약정 먼저 — 기존 규칙으로 앞을 계산하면 남는 실제 잉여가 없거나, "
                    "지금 사면 다른 지역(또는 이 지역) 주민이 받을 곡물이 줄거나 다음 일반 재주문이 앞당겨지거나 "
                    "도착지 창고 한도를 넘어 소실되거나 이 지역 주민에게 나눠지지 않고 남음",
    "PROTECT_PARTIAL": "일부 출고: 다른 지역 필수 공급·기존 약정 먼저 — 기존 규칙으로 앞을 계산해 실제 잉여 안에서, "
                       "어느 지역 주민의 곡물도 줄지 않고 다음 일반 재주문도 앞당기지 않으며 도착지 창고에 들어가고 이 지역 "
                       "주민에게 실제로 나눠질 만큼만 삼",
    "NO_REAL_SURPLUS": "실제 잉여 없음: 기존 규칙으로 앞을 계산하면 이 출발지 곡물은 일반 보급·자체 수요에 쓰이거나 "
                       "다음 일반 재주문을 앞당김",
    "PROTECT_UNCHECKED": "대기: 이번 주 공급 보호 계산을 할 수 없어 사지 않음",
    "NO_RELIEF_NEED": "대기: 구호로 채울 부족분 없음 — 기존 규칙으로 앞을 계산하면 이 지역 주민이 받지 못할 곡물이 없거나 "
                      "이미 오는 곡물·보유 구호 곡물로 채워짐(쓰이지 않을 곡물을 사서 옮기면 다음 일반 부족 때 다른 지역 "
                      "배분이 바뀜)",
}

EVENT_KO: dict[str, str] = {
    "M45_DISASTER": "홍수로 곡물 비축 손실",
    "M45_ORDER_PLACED": "구호 곡물 발주",
    "M45_ORDER_CANCELLED": "구호 발주 취소",
    "M45_DISPATCHED": "구호 곡물 출고",
    "M45_DELIVERED": "구호 곡물 도착·대금 정산",
    "M45_LOST": "구호 곡물 미인도(손실)·대금 반환",
    "M45_SERVICE": "구호 급식 제공",
    "M45_SERVICE_SHORT": "구호 급식 미제공·부족",
    "M45_DISPATCH_CLOSED": "구호 출고 종료",
    "M45_ORDER_CLOSED": "구호 발주 종료",
    "M45_STOCK_RETURNED": "남은 구호 곡물 지역 비축 반환",
    "M45_DISPATCH_HELD": "구호 출고 대기·일부 출고(다른 지역 필수 공급 보전)",
}

EPS = 1e-6
LOG_KEEP = 60
WAIT_WHYS = ("PROTECT_WAIT", "NO_RELIEF_NEED")  # waits decided by a full supply-protection check
HELD_WHYS = ("PROTECT_WAIT", "PROTECT_PARTIAL", "PROTECT_UNCHECKED", "NO_RELIEF_NEED")

# ETS-M45-CIVIL-SUPPLY-PROTECT: other regions' essential supply and the existing commitments come first.
# TODO(balance): candidate values of this isolated pilot (module constants, so the saved block does not change).
PROTECT_HORIZON_WEEKS = 30  # weeks the existing rules are projected ahead before relief grain is bought
PROTECT_TOLERANCE = 1e-3  # largest fall of any region's weekly grain fill ratio (0.1 percentage point) allowed
PROTECT_STEPS = (1.0, 0.5, 0.25, 0.125, 0.0625)  # shares of the possible shipment tried, largest first
PROTECT_REFINE = 3  # halvings between the largest share that passed and the smallest that failed
# ETS-M45-CIVIL-LONGWAIT: the purchase may not bring the ordinary network's next reorder point earlier.
PROTECT_RATE_WEEKS = 4  # last projected weeks a region's own net grain loss rate is measured over
PROTECT_REORDER_TOLERANCE = 0.25  # weeks the expected next reorder of the network may move earlier
PROTECT_RECHECK_QTY = 1.0  # grain: a change smaller than this does not bring back the full check while waiting
PROTECT_RECHECK_NEED_SHARE = 0.01  # a region's demand change smaller than this share does not either
PROTECT_OVERFLOW_TOLERANCE = 1.0  # grain of relief the purchase may add to what is lost over the stricken store's limit
# ETS-M45-CIVIL-FINALFIX: relief is bought only for the stricken people's projected unmet need, and must reach them.
PROTECT_USE_TOLERANCE = 1.0  # grain of a purchase that may fail to reach the stricken region's people in the projection
_WEEK_COPY: dict[int, tuple[int, Any]] = {}  # id(state) -> (week, state copy taken at the week start); never saved


class ReliefPilotError(ValueError):
    """The pilot cannot be switched on here, or its saved block is damaged."""


# ------------------------------------------------------------------------------------------------ switching on
def is_on(state) -> bool:
    return bool(getattr(state, "m45_relief", None))


def env_requested() -> bool:
    return os.environ.get(ENV_FLAG, "") == "1"


def maybe_enable(state, requested: bool | None, scenario_id: str) -> None:
    """Loader hook. ``requested`` None reads the environment flag; explicit True refuses a wrong scenario."""
    explicit = requested is not None
    want = env_requested() if requested is None else bool(requested)
    if not want:
        return
    why = ""
    if scenario_id != SCENARIO_1836 or int(state.pop_model_version) != 2:
        why = f"구호 조달 시험판은 1836 시나리오에서만 켤 수 있습니다(현재 {scenario_id or '?'})"
    elif getattr(state, "pol21", None) or getattr(state, "m43_farm", None) or getattr(state, "m44_treaty", None):
        why = "구호 조달 시험판은 다른 실험 설정(정치·농업·조약 시험판)과 함께 켤 수 없습니다"
    if why:
        if explicit:
            raise ReliefPilotError(why)
        log.warning("%s ignored: %s", ENV_FLAG, why)
        return
    enable(state)


def enable(state) -> None:
    codes = list(state.country_idx_to_code)
    if codes.count(PILOT_COUNTRY_CODE) != 1:
        raise ReliefPilotError("1836 상태에서 프로이센을 하나로 찾을 수 없습니다")
    c = codes.index(PILOT_COUNTRY_CODE)
    rcodes = list(state.region_idx_to_code)
    if rcodes.count(DISASTER_REGION_CODE) != 1:
        raise ReliefPilotError("1836 상태에서 포젠을 하나로 찾을 수 없습니다")
    r = rcodes.index(DISASTER_REGION_CODE)
    if int(state.region_owner_country_id[r]) != c:
        raise ReliefPilotError("포젠이 프로이센 영토가 아닙니다")
    state.m45_relief = {
        "version": BLOCK_VERSION,
        "scenario_id": SCENARIO_1836,
        "country_uid": int(state.country_uid[c]),
        "country_code": PILOT_COUNTRY_CODE,
        "good_code": GOOD_CODE,
        "coeff": {k: (float(v) if isinstance(v, float) else int(v)) for k, v in CANDIDATE_COEFF.items()},
        "disaster": {"region_uid": int(state.region_uid[r]), "region_code": DISASTER_REGION_CODE,
                     "warn_week": int(state.current_week),
                     "week": int(state.current_week) + int(CANDIDATE_COEFF["disaster_week_offset"]),
                     "struck": False, "destroyed": 0.0},
        "next_order_id": 1,
        "orders": [],
        "log": [],
    }
    forecast_pair.start_soon()  # ETS-M45-R10 (default OFF): the worker warms in the background, nobody waits for it


# ------------------------------------------------------------------------------------------------- lookups
def pilot_country(state) -> int:
    """Prussia's row (by permanent UID, code checked), or -1."""
    d = state.m45_relief
    rows = np.nonzero(np.asarray(state.country_uid, dtype=np.int64) == int(d["country_uid"]))[0]
    if rows.shape[0] != 1:
        return -1
    c = int(rows[0])
    return c if str(state.country_idx_to_code[c]) == d["country_code"] else -1


def region_row(state, uid: int) -> int:
    rows = np.nonzero(np.asarray(state.region_uid, dtype=np.int64) == int(uid))[0]
    return int(rows[0]) if rows.shape[0] == 1 else -1


def _good() -> int:
    from game.core.constants import GOOD_ID_BY_CODE

    return int(GOOD_ID_BY_CODE[GOOD_CODE])


def _sp() -> int:
    from game.core.constants import STOCKPILE_OFFSET

    return _good() - int(STOCKPILE_OFFSET)


def _country_eid(c: int) -> int:
    from game.core.constants import OWNER_COUNTRY, encode_owner_entity_id

    return int(encode_owner_entity_id(OWNER_COUNTRY, int(c)))


def open_order(state) -> dict | None:
    for o in state.m45_relief["orders"]:
        if o["status"] == "open":
            return o
    return None


def find_order(state, oid: int) -> dict | None:
    for o in state.m45_relief["orders"]:
        if int(o["id"]) == int(oid):
            return o
    return None


def outstanding(state) -> float:
    """Budget still earmarked by open orders (committed minus already spent into escrow)."""
    tot = 0.0
    for o in state.m45_relief["orders"]:
        if o["status"] == "open" and o["dispatch_open"]:
            tot += max(0.0, float(o["budget"]) - float(o["spent"]))
    return tot


def available_budget(state, c: int) -> float:
    return float(state.country_treasury[c]) - outstanding(state)


def _log(state, week: int, oid: int, kind: str, **kw) -> dict:
    ev = {"type": kind, "week": int(week), "order_id": int(oid), **kw}
    lg = state.m45_relief["log"]
    lg.append(copy.deepcopy(ev))
    if len(lg) > LOG_KEEP:
        del lg[: len(lg) - LOG_KEEP]
    return ev


# ---------------------------------------------------------------------------------------------- route costs
def _keep(state, r: int) -> float:
    """What a source region never ships: half its capacity (the existing auto-reorder starts at 25 %, so relief never
    triggers a source's own reorder) or several weeks of its own pops' grain demand, whichever is more."""
    g, sp = _good(), _sp()
    reserve = float(state.m45_relief["coeff"]["source_keep_share"]) * float(state.region_stockpile_max[r, sp])
    pops = np.nonzero((state.pop_region_id == r) & (state.pop_size > 0))[0]
    weekly = float(state.pop_order_good_qty[pops, g].sum()) if pops.shape[0] else 0.0
    return max(reserve, weekly * float(state.m45_relief["coeff"]["source_keep_weeks"]))


def _route(state, src: int, dst: int, hops, lens) -> tuple[list[int], str]:
    hlen = int(lens[src, dst])
    if hlen <= 0:
        return [], "NO_ROUTE"
    return [int(hops[src, dst, k]) for k in range(hlen)], ""


def _route_cost(state, path: list[int], src: int) -> tuple[float, float, str]:
    """(unit cost, remaining capacity, block code) of one route this week — the strategic reorder's own rule."""
    from game.economy.market import compute_effective_surcharge, compute_latitude_multiplier, compute_phase_penalty

    week = int(state.current_week)
    e0 = path[0]
    pp0 = float(compute_phase_penalty(week, int(state.edge_window_offset[e0]), int(state.edge_synodic_weeks[e0])))
    if pp0 >= 0.35:
        return 0.0, 0.0, "WINDOW_CLOSED"
    if float(state.edge_capacity_max[e0]) <= 0.0:
        return 0.0, 0.0, "BLOCKED"
    cap_rem = float(state.edge_capacity_max[e0]) - float(state.edge_capacity_used[e0])
    for eh in path[1:]:
        if eh < 0 or float(state.edge_capacity_max[eh]) <= 0.0:
            return 0.0, 0.0, "BLOCKED"
        cap_rem = min(cap_rem, float(state.edge_capacity_max[eh]))
    m = int(state.region_market_id[src])
    unit = float(state.market_current_price[m, _good()])
    prop = float(state.market_current_price[m, 50])
    for eh in path:
        pph = float(compute_phase_penalty(week, int(state.edge_window_offset[eh]), int(state.edge_synodic_weeks[eh])))
        rf = int(state.edge_from_region[eh])
        lat = float(compute_latitude_multiplier(float(state.region_latitude[rf]))) \
            if int(state.region_has_atmosphere[rf]) == 1 else 1.0
        unit += float(compute_effective_surcharge(float(state.edge_delta_v[eh]), prop, 0.05, 1.0, pph)) * lat
    if cap_rem <= 0.0:
        return unit, 0.0, "NO_TRANSPORT"
    return unit, cap_rem, ""


def _sources(state, c: int, dst: int) -> list[int]:
    """Source regions of the pilot country, deterministic order (region uid)."""
    rows = [r for r in range(int(state.region_id.shape[0]))
            if r != dst and int(state.region_owner_country_id[r]) == c]
    return sorted(rows, key=lambda r: int(state.region_uid[r]))


def estimate_unit_cost(state, c: int, dst: int) -> float | None:
    """Cheapest unit cost (price + transport surcharge) over the country's own routes now, or None (no route)."""
    from game.economy.logistics import build_region_path_tables

    hops, lens = build_region_path_tables(state)
    best = None
    for r in _sources(state, c, dst):
        path, why = _route(state, r, dst, hops, lens)
        if why:
            continue
        unit, _cap, why = _route_cost(state, path, r)
        if why in ("WINDOW_CLOSED", "BLOCKED"):
            continue
        best = unit if best is None else min(best, unit)
    return best


def _seller(state, src: int) -> tuple[int, str, int]:
    """The private seller paid on arrival: the owner of the source region's largest grain producer (building uid
    breaks ties); the region's owner country when no building there makes grain. (entity id, kind, uid)."""
    from game.core.constants import OWNER_CORP, OWNER_COUNTRY, OWNER_POP, decode_owner_entity_id

    g = _good()
    best, best_b = -1.0, -1
    for b in sorted(np.nonzero(state.bldg_region_id == src)[0].tolist(), key=lambda b: int(state.bldg_uid[b])):
        if int(state.bldg_is_bankrupt[b]) != 0:
            continue
        cap = 0.0
        for s in range(4):
            if int(state.bldg_out_good_ids[b, s]) == g:
                cap += float(state.bldg_out_qty_per_lvl[b, s]) * float(state.bldg_level[b])
        if cap > best + EPS:
            best, best_b = cap, b
    if best_b >= 0 and best > 0.0:
        eid = int(state.bldg_owner_entity_id[best_b])
        et, ei = decode_owner_entity_id(eid)
        if et == OWNER_POP and 0 <= ei < state.pop_uid.shape[0]:
            return eid, "pop", int(state.pop_uid[ei])
        if et == OWNER_COUNTRY and 0 <= ei < state.country_uid.shape[0]:
            return eid, "country", int(state.country_uid[ei])
        if et == OWNER_CORP and 0 <= ei < state.corp_id.shape[0]:
            return eid, "corp", int(ei)
    o = int(state.region_owner_country_id[src])
    return _country_eid(o), "country", int(state.country_uid[o])


def _seller_uid_of_eid(state, eid: int) -> tuple[str, int] | None:
    from game.core.constants import OWNER_CORP, OWNER_COUNTRY, OWNER_POP, decode_owner_entity_id

    et, ei = decode_owner_entity_id(int(eid))
    if et == OWNER_POP and 0 <= ei < state.pop_uid.shape[0]:
        return "pop", int(state.pop_uid[ei])
    if et == OWNER_COUNTRY and 0 <= ei < state.country_uid.shape[0]:
        return "country", int(state.country_uid[ei])
    if et == OWNER_CORP and 0 <= ei < state.corp_id.shape[0]:
        return "corp", int(ei)
    return None


# ------------------------------------------------------------------------------------------- order / cancel
def place_block(state, c: int, player: int, region: int, qty: float, capacity: float) -> tuple[str, dict]:
    """The one rule for a relief order (engine and UI): (code, details). OK only if every check passes."""
    if not is_on(state):
        return "M45_OFF", {}
    if not (0 <= c < state.country_id.shape[0]) or c != pilot_country(state):
        return "M45_OTHER_COUNTRY", {}
    if int(player) != c:
        return "M45_NOT_PLAYER", {}
    if not (0 <= int(region) < state.region_id.shape[0]) or int(state.region_owner_country_id[int(region)]) != c:
        return "M45_NOT_JURISDICTION", {}
    dis = state.m45_relief["disaster"]
    if int(state.region_uid[int(region)]) != int(dis["region_uid"]):
        return "M45_NO_DISASTER", {}  # the warning / flood is declared for one region only
    from game.politics.permissions import decide

    dec = decide(state, c, PERMISSION)
    if dec is not None and not dec.allowed:
        return dec.reason, {}
    if open_order(state) is not None:
        return "M45_ORDER_OPEN", {}
    co = state.m45_relief["coeff"]
    if not _num(qty) or not (1.0 <= float(qty) <= float(co["max_order_qty"])):
        return "M45_BAD_QTY", {}
    if not _num(capacity) or not (1.0 <= float(capacity) <= float(co["max_service_capacity"])):
        return "M45_BAD_CAPACITY", {}
    unit = estimate_unit_cost(state, c, int(region))
    if unit is None:
        return "M45_NO_ROUTE", {}
    budget = float(qty) * unit * float(co["budget_margin"])
    avail = available_budget(state, c)
    det = {"unit_estimate": unit, "budget": budget, "available": avail}
    if budget > avail + EPS:
        return "M45_NO_FUNDS", det
    return OK, det


def place(state, c: int, player: int, region: int, qty: float, capacity: float) -> tuple[str, list[dict]]:
    code, det = place_block(state, c, player, region, qty, capacity)
    if code != OK:
        return code, []
    d = state.m45_relief
    week = int(state.current_week)
    oid = int(d["next_order_id"])
    d["next_order_id"] = oid + 1
    d["orders"].append({
        "id": oid, "region_uid": int(state.region_uid[int(region)]), "placed_week": week,
        "deadline_week": week + int(d["coeff"]["order_window_weeks"]),
        "qty": float(qty), "capacity": float(capacity), "unit_estimate": float(det["unit_estimate"]),
        "budget": float(det["budget"]), "status": "open", "dispatch_open": True, "close_reason": "",
        "dispatched": 0.0, "delivered": 0.0, "lost": 0.0, "overflow": 0.0, "served": 0.0, "returned": 0.0,
        "stock": 0.0, "spent": 0.0, "settled": 0.0, "refunded": 0.0, "released": 0.0,
        "cargo": [], "done_cargo": [],
        "last_dispatch": {"week": -1, "shipped": 0.0, "why": ""},
        "last_service": {"week": -1, "need": 0.0, "served": 0.0, "short": 0.0, "why": ""},
    })
    return OK, [_log(state, week, oid, "M45_ORDER_PLACED", qty=float(qty), capacity=float(capacity),
                     budget=float(det["budget"]))]


def cancel_block(state, c: int, player: int, oid: int) -> str:
    if not is_on(state):
        return "M45_OFF"
    if not (0 <= c < state.country_id.shape[0]) or c != pilot_country(state):
        return "M45_OTHER_COUNTRY"
    if int(player) != c:
        return "M45_NOT_PLAYER"
    o = find_order(state, oid)
    if o is None or o["status"] != "open" or not o["dispatch_open"]:
        return "M45_NOT_CANCELLABLE"
    return OK


def cancel(state, c: int, player: int, oid: int) -> tuple[str, list[dict]]:
    code = cancel_block(state, c, player, oid)
    if code != OK:
        return code, []
    o = find_order(state, oid)
    return OK, [_close_dispatch(state, o, int(state.current_week), "CANCELLED", "M45_ORDER_CANCELLED")]


def _close_dispatch(state, o: dict, week: int, why: str, kind: str = "M45_DISPATCH_CLOSED") -> dict:
    """Stop shipping: the unspent earmark is released (it never left the treasury). Cargo already on the way
    still arrives (settled once) or is refunded if lost."""
    o["dispatch_open"] = False
    o["released"] = max(0.0, float(o["budget"]) - float(o["spent"]))
    o["close_reason"] = why
    return _log(state, week, int(o["id"]), kind, why=why, released=float(o["released"]),
                undispatched=max(0.0, float(o["qty"]) - float(o["dispatched"])))


# ------------------------------------------------------------------------------------------- weekly hooks
def week_start(state) -> list[dict]:
    """After the commands, before stage 1: the scheduled disaster and the jurisdiction check."""
    d = state.m45_relief
    week = int(state.current_week)
    out: list[dict] = []
    _WEEK_COPY.pop(id(state), None)
    if not _projecting(state) and any(o["status"] == "open" and o["dispatch_open"] for o in d["orders"]):
        # the week as it starts (after the commands): the projection replays this whole week from here
        _WEEK_COPY[id(state)] = (week, copy.deepcopy(state))
        forecast_pair.start_soon()  # ETS-M45-R9/R10 forecast pair (default OFF): (re)start the worker in the background
    dis = d["disaster"]
    if not dis["struck"] and week >= int(dis["week"]):
        r = region_row(state, int(dis["region_uid"]))
        if r >= 0:
            sp, g = _sp(), _good()
            lost = float(state.region_stockpile[r, sp]) * float(d["coeff"]["disaster_destroy_share"])
            state.region_stockpile[r, sp] -= lost
            state.tick_goods_lost[g] += lost
            dis["struck"] = True
            dis["destroyed"] = float(lost)
            dis["week"] = week
            out.append(_log(state, week, 0, "M45_DISASTER", region_uid=int(dis["region_uid"]), destroyed=float(lost)))
    c = pilot_country(state)
    for o in d["orders"]:
        if o["status"] != "open":
            continue
        r = region_row(state, int(o["region_uid"]))
        if r < 0 or int(state.region_owner_country_id[r]) != c:
            if o["dispatch_open"]:
                out.append(_close_dispatch(state, o, week, "JURISDICTION_LOST"))
            if float(o["stock"]) > EPS and r >= 0:
                out.append(_return_stock(state, o, r, week))
            if not o["cargo"] and float(o["stock"]) <= EPS:
                o["status"] = "closed"
                out.append(_log(state, week, int(o["id"]), "M45_ORDER_CLOSED", why=o["close_reason"],
                                delivered=float(o["delivered"]), served=float(o["served"]), lost=float(o["lost"])))
    return out


def pre_arrivals(state) -> dict[int, float]:
    """Stockpile of each destination region before stage 1 (to replay the escrow's storage order exactly)."""
    sp = _sp()
    out: dict[int, float] = {}
    for o in state.m45_relief["orders"]:
        r = region_row(state, int(o["region_uid"]))
        if o["cargo"] and r >= 0:
            out[r] = float(state.region_stockpile[r, sp])
    return out


def after_orders(state) -> list[dict]:
    """After stage 3, before the market: relief grain and the existing auto-reorder of the stricken region, told
    apart (ETS-M45-CIVIL-SLICE-FIX P1).

    The existing Earth rule is "reorder when stock + grain in transit is below the reorder point (25 % of
    capacity), then order up to capacity"; the kernel counts every cargo in transit, relief cargo included, and the
    relief stock is held outside the regional stockpile. Relief stock is not market stock: it can only feed the
    people at the reserved weekly capacity, and only their real need. Counting all of it as available used to lift
    the region over the reorder point and stop the ordinary resupply (10,000 held at 300 a week cut the flooded
    people's grain from 840 to 300). For that one region, in this order:

    1. Relief cover = relief grain that can really be given out while the reorder point would last: held stock, at
       most (reserved weekly capacity, but no more than this week's real need) x (weeks of need the reorder point
       stands for). Relief cargo not yet arrived gives no cover.
    2. If the region is short now (regional stock + ordinary grain in transit + relief cover is below the reorder
       point), held relief grain beyond its cover is put back into the regional stockpile (the existing return
       path, up to the stockpile limit; booked as returned), where the existing market rule gives it to the people.
    3. The existing rule then decides the reorder: triggered by what is available (regional stock + ordinary grain
       in transit + relief cover), ordering up to capacity minus everything the region already has or has coming
       (regional stock + all grain in transit, relief cargo included + held relief stock), so relief grain bought
       for the region replaces that much ordinary resupply and the national network is never drawn twice.

    Nothing changes while the order has no relief cargo and no relief stock."""
    from game.core.constants import ESCROW_IN_TRANSIT

    g, sp = _good(), _sp()
    week = int(state.current_week)
    out: list[dict] = []
    for o in state.m45_relief["orders"]:
        if o["status"] != "open":
            continue
        if float(o["stock"]) <= EPS and not o["cargo"]:
            continue
        r = region_row(state, int(o["region_uid"]))
        if r < 0 or int(state.region_has_atmosphere[r]) != 1:
            continue
        cap = float(state.region_stockpile_max[r, sp])
        if cap <= 0.0:
            continue
        mine = {int(cg["slot"]) for oo in state.m45_relief["orders"] for cg in oo["cargo"]}
        normal_tr = relief_tr = 0.0
        for es in range(int(state.escrow_status.shape[0])):  # the kernel's own sum, same slot order
            if int(state.escrow_status[es]) == ESCROW_IN_TRANSIT and int(state.escrow_dest_region[es]) == r \
                    and int(state.escrow_good_id[es]) == g:
                if es in mine:
                    relief_tr += float(state.escrow_qty[es])
                else:
                    normal_tr += float(state.escrow_qty[es])
        point = 0.25 * cap
        need = weekly_need(state, r)
        cover = relief_cover(o, need, point)
        if float(state.region_stockpile[r, sp]) + normal_tr + cover < point and float(o["stock"]) > cover + EPS:
            ev = _release_excess(state, o, r, week, float(o["stock"]) - cover)
            if ev is not None:
                out.append(ev)
            cover = relief_cover(o, need, point)
        stock = float(state.region_stockpile[r, sp])
        position = stock + normal_tr + relief_tr + float(o["stock"])
        state.region_reorder_req[r, sp] = max(0.0, cap - position) if stock + normal_tr + cover < point else 0.0
    return out


def weekly_need(state, r: int) -> float:
    """This week's grain demand of the region's people (their stage-3 orders)."""
    g = _good()
    pops = np.nonzero((state.pop_region_id == r) & (state.pop_size > 0))[0]
    return float(state.pop_order_good_qty[pops, g].sum()) if pops.size else 0.0


def relief_cover(o: dict, need: float, point: float) -> float:
    """Held relief grain that can really feed the people while the reorder point would last: at most
    min(reserved weekly capacity, weekly need) per week for point / need weeks (one week's capacity when there is
    no need this week)."""
    held = float(o["stock"])
    if need <= EPS:
        return max(0.0, min(held, float(o["capacity"])))
    rate = min(float(o["capacity"]), need)
    return max(0.0, min(held, rate * point / need))


def _release_excess(state, o: dict, r: int, week: int, excess: float) -> dict | None:
    """Held relief grain beyond its cover goes back to the regional stockpile (never above its limit; what does not
    fit stays held). Booked as returned, like the final return."""
    sp = _sp()
    cap = float(state.region_stockpile_max[r, sp])
    room = max(0.0, cap - float(state.region_stockpile[r, sp]))
    back = min(excess, room)
    if back <= EPS:
        return None
    state.region_stockpile[r, sp] += back
    o["stock"] = float(o["stock"]) - back
    o["returned"] = float(o["returned"]) + back
    return _log(state, week, int(o["id"]), "M45_STOCK_RETURNED", why="RELEASED", returned=back, excess=0.0)


def take_arrivals(state, flags: np.ndarray, pre: dict[int, float]) -> list[dict]:
    """After stage 1: book each relief cargo the escrow delivered (seller paid once by the escrow) or lost
    (buyer refunded by the escrow). Delivered grain leaves the regional stockpile for the order's relief stock."""
    from game.core.constants import ESCROW_DELIVERED, ESCROW_LOST

    g, sp = _good(), _sp()
    week = int(state.current_week)
    out: list[dict] = []
    stored_by_slot: dict[int, float] = {}
    for r, before in sorted(pre.items()):
        cap = float(state.region_stockpile_max[r, sp])
        room = max(0.0, cap - before) if cap > 0.0 else math.inf
        for i in range(int(flags.shape[0])):  # the escrow kernel stores a region's arrivals in slot order
            if int(flags[i]) != 1 or int(state.escrow_dest_region[i]) != r or int(state.escrow_good_id[i]) != g:
                continue
            q = float(state.escrow_qty[i])
            s = min(q, room)
            room -= s
            stored_by_slot[i] = s
    for o in state.m45_relief["orders"]:
        keep: list[dict] = []
        for cg in o["cargo"]:
            s, cid = int(cg["slot"]), int(cg["cargo_id"])
            same = 0 <= s < flags.shape[0] and int(state.escrow_cargo_id[s]) == cid
            flag = int(flags[s]) if same else 0
            if not same or flag == 0:
                keep.append(cg)
                continue
            if cid in o["done_cargo"]:  # never booked twice
                raise ReliefPilotError(f"구호 화물 {cid}가 이미 정산되었습니다")
            o["done_cargo"].append(cid)
            if flag == 1 and int(state.escrow_status[s]) == ESCROW_DELIVERED:
                r = region_row(state, int(o["region_uid"]))
                stored = float(stored_by_slot.get(s, 0.0))
                take = min(stored, float(state.region_stockpile[r, sp])) if r >= 0 else 0.0
                if r >= 0:
                    state.region_stockpile[r, sp] -= take
                o["stock"] = float(o["stock"]) + take
                o["delivered"] = float(o["delivered"]) + float(cg["qty"])
                o["overflow"] = float(o["overflow"]) + (float(cg["qty"]) - take)
                o["settled"] = float(o["settled"]) + float(cg["money"])
                out.append(_log(state, week, int(o["id"]), "M45_DELIVERED", cargo_id=cid, qty=float(cg["qty"]),
                                stored=take, money=float(cg["money"]), seller_kind=cg["seller_kind"],
                                seller_uid=int(cg["seller_uid"])))
            elif flag == 2 and int(state.escrow_status[s]) == ESCROW_LOST:
                o["lost"] = float(o["lost"]) + float(cg["qty"])
                o["refunded"] = float(o["refunded"]) + float(cg["money"])
                out.append(_log(state, week, int(o["id"]), "M45_LOST", cargo_id=cid, qty=float(cg["qty"]),
                                money=float(cg["money"]), why="LOST"))
            else:
                raise ReliefPilotError(f"구호 화물 {cid}의 원장 상태가 맞지 않습니다")
        o["cargo"] = keep
    return out


def after_market(state) -> list[dict]:
    """After stage 4 (normal clearing, strategic reorders and trade routes have used their share first):
    ship what is really available, then give the relief stock to the stricken people's unmet need."""
    out: list[dict] = []
    c = pilot_country(state)
    week = int(state.current_week)
    try:
        _after_market_orders(state, c, week, out)
    finally:
        _WEEK_COPY.pop(id(state), None)  # the week-start copy is only for this week's purchase decision
    return out


def _after_market_orders(state, c: int, week: int, out: list[dict]) -> None:
    for o in state.m45_relief["orders"]:
        if o["status"] != "open":
            continue
        r = region_row(state, int(o["region_uid"]))
        if r < 0 or c < 0 or int(state.region_owner_country_id[r]) != c:
            continue
        if o["dispatch_open"]:
            out.extend(_dispatch(state, o, c, r, week))
        out.extend(_serve(state, o, r, week))
        dis = state.m45_relief["disaster"]
        if not o["dispatch_open"] and not o["cargo"]:
            # held for the flood; once it has struck and normal supply is back (no unmet need this week and the
            # regional stock at or above the existing 25 % reorder point), the rest goes back to the stockpile
            sp = _sp()
            recovered = float(state.region_stockpile[r, sp]) >= 0.25 * float(state.region_stockpile_max[r, sp])
            if float(o["stock"]) > EPS and float(o["last_service"]["need"]) <= EPS and dis["struck"] \
                    and week > int(dis["week"]) and recovered:
                out.append(_return_stock(state, o, r, week))
            if float(o["stock"]) <= EPS:
                o["status"] = "closed"
                out.append(_log(state, week, int(o["id"]), "M45_ORDER_CLOSED", why=o["close_reason"],
                                delivered=float(o["delivered"]), served=float(o["served"]), lost=float(o["lost"])))


def _dispatch(state, o: dict, c: int, dst: int, week: int) -> list[dict]:
    out: list[dict] = []
    remaining = float(o["qty"]) - float(o["dispatched"])
    proj = _projecting(state)
    if proj:
        # inside a projection: buy exactly the shipment under test in the week it is tested, nothing later
        if week == int(proj["week"]) and float(proj["qty"]) >= 1.0 and remaining > EPS:
            plan, _whys = _plan(state, o, c, dst, remaining, _limits_rows(state, proj.get("limits")))
            shipped, _out = _ship(state, o, c, dst, week, plan, float(proj["qty"]))
            remaining -= shipped
        # afterwards the order stays as the game keeps it while it buys nothing more (ETS-M45-CIVIL-LONGWAIT): open,
        # its relief stock held for the stricken people as in the game, closed only when filled or expired. (The
        # earlier projection closed it at once, so held stock went back to the stockpile sooner than in the game.)
        if remaining <= EPS:
            _close_dispatch(state, o, week, "FILLED")
        elif week > int(o["deadline_week"]):
            _close_dispatch(state, o, week, "EXPIRED")
        return []
    if remaining <= EPS:
        return [_close_dispatch(state, o, week, "FILLED")]
    if week > int(o["deadline_week"]):
        return [_close_dispatch(state, o, week, "EXPIRED")]
    hold = ""
    if _normal_in_transit(state, o, dst) > EPS:
        # the existing auto-reorder is already moving national grain to this region: buying relief grain now would
        # draw the same short national stock twice (measured: other regions' own supply fell for a week)
        hold = "NORMAL_EN_ROUTE"
    elif _national_short(state, c, dst):
        # another region of the country is itself below the existing reorder point: relief grain bought now would
        # come out of the national stock that region's own people need next
        hold = "NATIONAL_SHORT"
    last = o["last_dispatch"]
    ref = last.get("reorder_ref")
    used = last.get("fall_used")
    counts = dict(last.get("checks") or {"full": 0, "reused": 0, "projections": 0})
    if hold:
        o["last_dispatch"] = {"week": week, "shipped": 0.0, "why": hold, "checks": counts}
        if ref is not None:
            o["last_dispatch"]["reorder_ref"] = ref
        if used is not None:
            o["last_dispatch"]["fall_used"] = used
        return []
    plan, whys = _plan(state, o, c, dst, remaining)
    possible = float(sum(p[1] for p in plan))
    allowed, prot, inputs = possible, None, None
    if possible >= 1.0:
        inputs = _wait_inputs(state, o, c, dst, remaining, possible)
        if last.get("why") in WAIT_WHYS and _inputs_unchanged(last.get("wait_inputs"), inputs):
            # Waiting, and nothing the decision rests on changed since the full check that decided to wait (no more
            # grain anywhere, no more could be bought, the same ordinary deliveries, demand, routes, route capacities
            # and disaster state): keep waiting without projecting again. A wait never ships, so no stale result is
            # ever used to buy; any change of those inputs brings back the full check (ETS-M45-CIVIL-LONGWAIT,
            # -FINALFIX).
            prot = dict(last.get("protect") or {})
            prot["possible"] = float(possible)
            prot["reused_weeks"] = int(prot.get("reused_weeks", 0)) + 1
            plan, allowed = [], 0.0
            inputs = last.get("wait_inputs")
            counts["reused"] += 1
        else:
            plan, allowed, prot = protect_allowance(state, o, c, dst, week, remaining, possible)
            counts["full"] += 1
            counts["projections"] += int(prot.get("projections", 0))
    before = str(last.get("why", ""))
    shipped, out = _ship(state, o, c, dst, week, plan, allowed)
    remaining -= shipped
    if remaining <= EPS:
        why = ""
    elif prot is not None and allowed + EPS < possible:
        if prot.get("unchecked"):
            why = "PROTECT_UNCHECKED"
        elif shipped > EPS:
            why = "PROTECT_PARTIAL"
        else:
            why = "NO_RELIEF_NEED" if prot.get("no_need") else "PROTECT_WAIT"
    else:
        why = _main_why(whys)
    o["last_dispatch"] = {"week": week, "shipped": float(shipped), "why": why, "checks": counts}
    if why in WAIT_WHYS and inputs is not None:
        if "room_bound" not in inputs:  # a fresh full check: whether the store's room or the people's need limited it
            inputs["room_bound"] = bool(prot.get("room_bound", False))
        o["last_dispatch"]["wait_inputs"] = inputs
    if prot is not None and "reorder_ref" in prot:
        ref = prot["reorder_ref"]
    if prot is not None and "fall_used" in prot and shipped > EPS:
        used = prot["fall_used"]  # only a purchase made spends the order's tolerance
    if ref is not None:
        o["last_dispatch"]["reorder_ref"] = ref
    if used is not None:
        o["last_dispatch"]["fall_used"] = used
    if prot is not None:
        o["last_dispatch"]["protect"] = prot
        if why in HELD_WHYS and (shipped > EPS or why != before):  # a partial purchase, or a new reason
            out.append(_log(state, week, int(o["id"]), "M45_DISPATCH_HELD", qty=float(shipped),
                            possible=float(possible), why=why))
    if remaining <= EPS:
        out.append(_close_dispatch(state, o, week, "FILLED"))
    return out


def _wait_inputs(state, o: dict, c: int, dst: int, remaining: float, possible: float) -> dict:
    """What a waiting decision rests on (ETS-M45-CIVIL-LONGWAIT), kept with the order so a resumed game decides as the
    continuous one: every region of the country (uid order) — grain stockpile, ordinary grain on its way there,
    its people's grain demand —, the route from each source (its state, its edges and each edge's transport capacity:
    ETS-M45-CIVIL-FINALFIX, a capacity change on an active route alone brings the full check back), the disaster
    state, the order's remaining quantity, how much could be bought this week (surplus above the keep, transport,
    budget, treasury, price), what the stricken region's store can still take, and which region that is."""
    from game.core.constants import ESCROW_IN_TRANSIT
    from game.economy.logistics import build_region_path_tables

    g, sp = _good(), _sp()
    mine = {int(cg["slot"]) for oo in state.m45_relief["orders"] for cg in oo["cargo"]}
    rows = sorted((r for r in range(int(state.region_id.shape[0])) if int(state.region_owner_country_id[r]) == c),
                  key=lambda r: int(state.region_uid[r]))
    tr = {r: 0.0 for r in rows}
    for es in range(int(state.escrow_status.shape[0])):
        if es in mine or int(state.escrow_status[es]) != ESCROW_IN_TRANSIT or int(state.escrow_good_id[es]) != g:
            continue
        d = int(state.escrow_dest_region[es])
        if d in tr:
            tr[d] += float(state.escrow_qty[es])
    hops, lens = build_region_path_tables(state)
    routes = []
    for src in _sources(state, c, dst):
        path, why = _route(state, src, dst, hops, lens)
        if not why:
            _unit, _cap, why = _route_cost(state, path, src)
        routes.append([why, [int(e) for e in path], [float(state.edge_capacity_max[e]) for e in path]])
    return {"uids": [int(state.region_uid[r]) for r in rows],
            "stock": [float(state.region_stockpile[r, sp]) for r in rows],
            "transit": [tr[r] for r in rows],
            "need": [weekly_need(state, r) for r in rows],
            "routes": routes, "struck": bool(state.m45_relief["disaster"]["struck"]),
            "remaining": float(remaining), "possible": float(possible), "room": _store_room(state, dst),
            "dst_uid": int(state.region_uid[dst])}


def _inputs_unchanged(old: dict | None, new: dict) -> bool:
    """True when nothing happened since the full check that decided to wait that could open a purchase: no region
    holds more grain than then, counting what is on its way (stock + ordinary transit), no new ordinary shipment
    started towards any region, each region's demand within PROTECT_RECHECK_NEED_SHARE of then, the same routes and
    disaster state, the same remaining quantity, no more could be bought (budget, price, transport, sources) and,
    when the stricken region's store was what limited the purchase, it cannot take more.
    Changes that only take grain away (people eating, an ordinary delivery arriving as foreseen) keep the wait: a
    purchase that was not possible from more grain is not possible from less. This holds for the stricken region too
    (ETS-M45-CIVIL-FINALFIX, where its people's projected need limits a purchase): its people eating as foreseen is in
    the projection already, and an unforeseen fall there below the existing reorder point starts its ordinary
    reorder — a new shipment towards it — which brings the full check back. Routes compare as a whole (ETS-M45-CIVIL-
    FINALFIX): state, edges and each edge's transport capacity, so a capacity change on an active route alone does."""
    if not isinstance(old, dict) or old.get("uids") != new["uids"] or old.get("routes") != new["routes"] \
            or old.get("struck") != new["struck"]:
        return False
    n = len(new["uids"])
    if not all(isinstance(old.get(k), list) and len(old[k]) == n and all(_num(x) for x in old[k])
               for k in ("stock", "transit", "need")) or not _num(old.get("remaining")) \
            or not _num(old.get("possible")) or not _num(old.get("room")) \
            or not isinstance(old.get("room_bound"), bool) or old.get("dst_uid") != new["dst_uid"]:
        return False  # a damaged or older record never keeps a wait: decide afresh
    q = PROTECT_RECHECK_QTY
    if abs(float(old["remaining"]) - new["remaining"]) > EPS or new["possible"] > float(old["possible"]) + q \
            or (old["room_bound"] and new["room"] > float(old["room"]) + q):
        return False
    for s0, t0, s1, t1 in zip(old["stock"], old["transit"], new["stock"], new["transit"]):
        if s1 + t1 > float(s0) + float(t0) + q or t1 > float(t0) + q:
            return False
    for a, b in zip(old["need"], new["need"]):
        if abs(b - float(a)) > PROTECT_RECHECK_NEED_SHARE * max(float(a), 1.0):
            return False
    return True


def _plan(state, o: dict, c: int, dst: int, remaining: float,
          limits: dict[int, float] | None = None) -> tuple[list[tuple], list[str]]:
    """What could be bought this week, source by source (uid order): grain above each source's keep, over the
    leftover shared transport, within the order's budget and the treasury. [(src, qty, path, unit)], reasons.
    With ``limits`` (source row -> its real surplus, ETS-M45-CIVIL-LONGWAIT) no source gives more than its real
    surplus, and the sources with the most real surplus are drawn first (ties: uid order)."""
    from game.economy.logistics import build_region_path_tables

    sp = _sp()
    hops, lens = build_region_path_tables(state)
    plan: list[tuple] = []
    whys: list[str] = []
    budget_left = float(o["budget"]) - float(o["spent"])
    treasury = float(state.country_treasury[c])
    used_edge: dict[int, float] = {}
    order = _sources(state, c, dst)
    if limits is not None:
        order = sorted(order, key=lambda r: (-float(limits.get(r, 0.0)), int(state.region_uid[r])))
    for src in order:
        if remaining <= EPS:
            break
        path, why = _route(state, src, dst, hops, lens)
        if why:
            whys.append(why)
            continue
        surplus = float(state.region_stockpile[src, sp]) - _keep(state, src)
        if surplus <= EPS:
            whys.append("NO_SURPLUS")
            continue
        if limits is not None:
            surplus = min(surplus, float(limits.get(src, 0.0)))
            if surplus < 1.0:
                whys.append("NO_REAL_SURPLUS")
                continue
        unit, cap_rem, why = _route_cost(state, path, src)
        if why:
            whys.append(why)
            continue
        cap_rem -= used_edge.get(path[0], 0.0)
        q = min(remaining, surplus, cap_rem, budget_left / unit if unit > 0 else remaining,
                treasury / unit if unit > 0 else remaining)
        if q < 1.0:  # whole-unit floor for a shipment: name the limit that bound
            bound = {"NO_SURPLUS": surplus, "NO_TRANSPORT": cap_rem, "BUDGET": budget_left / max(unit, EPS),
                     "TREASURY": treasury / max(unit, EPS)}
            whys.append(min(bound, key=lambda k: (bound[k], k)))
            continue
        plan.append((src, q, path, unit))
        remaining -= q
        budget_left -= q * unit
        treasury -= q * unit
        used_edge[path[0]] = used_edge.get(path[0], 0.0) + q
    return plan, whys


def _ship(state, o: dict, c: int, dst: int, week: int, plan: list[tuple], limit: float) -> tuple[float, list[dict]]:
    """Buy and dispatch the plan in its order, at most ``limit`` in all (whole-unit floor per shipment)."""
    from game.economy.escrow import dispatch_escrow_cargo

    g, sp = _good(), _sp()
    out: list[dict] = []
    shipped = 0.0
    for src, q_plan, path, unit in plan:
        q = min(q_plan, limit - shipped)
        if q < 1.0:
            break
        money = q * unit
        seller_eid, seller_kind, seller_uid = _seller(state, src)
        e0 = path[0]
        tw0 = int(state.edge_transit_weeks[e0])
        cid = int(state.escrow_next_cargo_id)
        slot = dispatch_escrow_cargo(state, e0, src, dst, _country_eid(c), seller_eid, money, g, q,
                                     week + (tw0 if tw0 >= 1 else 1), path)
        if slot < 0:
            break
        state.region_stockpile[src, sp] -= q
        state.country_treasury[c] -= money
        state.edge_capacity_used[e0] += np.float32(q)
        shipped += q
        o["dispatched"] = float(o["dispatched"]) + q
        o["spent"] = float(o["spent"]) + money
        o["cargo"].append({"cargo_id": cid, "slot": int(slot), "origin_uid": int(state.region_uid[src]),
                           "qty": float(q), "money": float(money), "week": week,
                           "seller_kind": seller_kind, "seller_uid": int(seller_uid)})
        out.append(_log(state, week, int(o["id"]), "M45_DISPATCHED", cargo_id=cid, origin_uid=int(state.region_uid[src]),
                        qty=float(q), money=float(money)))
    return shipped, out


# -------------------------------------------------------------------- supply protection (CIVIL-SUPPLY-PROTECT)
def _projecting(state) -> dict | None:
    """The projection settings when this state is a projection copy (never in a real game state)."""
    return state.m45_relief.get("projection") if is_on(state) else None


def _project(start, week: int, qty: float, limits: dict[int, float] | None = None, abort=None) -> tuple:
    """Run the existing rules (the unchanged weekly tick) for PROTECT_HORIZON_WEEKS from a copy of the week-start
    state, buying ``qty`` relief grain this week and none later. Returns per week and region the people's grain
    need and what they received (relief feeding included), the region's grain position (stockpile + all grain on
    its way there + held relief stock) and the grain on its way there; the relief grain lost over the stricken
    region's storage limit on arrival by the end (ETS-M45-CIVIL-LONGWAIT); the relief grain given out each week
    (ETS-M45-CIVIL-FINALFIX); and the projected week it stopped at (-1: ran to the end).

    ``abort(k, run)`` (ETS-M45-CIVIL-FINALFIX, a speed-up only): called after projected week k with the arrays so far;
    True stops the projection there. It is only used once the purchase under test has certainly failed, so a
    stopped projection never changes a decision."""
    from game.core.constants import ESCROW_IN_TRANSIT
    from game.core.engine import SimulationCore

    st = copy.deepcopy(start)
    st.m45_relief["projection"] = {"week": int(week), "qty": float(qty),
                                   "limits": {int(start.region_uid[r]): float(v) for r, v in (limits or {}).items()}}
    core = SimulationCore(st)
    g, sp = _good(), _sp()
    n = int(st.region_id.shape[0])
    need = np.zeros((PROTECT_HORIZON_WEEKS, n), dtype=np.float64)
    got = np.zeros((PROTECT_HORIZON_WEEKS, n), dtype=np.float64)
    pos = np.zeros((PROTECT_HORIZON_WEEKS, n), dtype=np.float64)
    trn = np.zeros((PROTECT_HORIZON_WEEKS, n), dtype=np.float64)
    srv = np.zeros(PROTECT_HORIZON_WEEKS, dtype=np.float64)
    stop = -1
    for k in range(PROTECT_HORIZON_WEEKS):
        served0 = float(sum(float(o["served"]) for o in st.m45_relief["orders"]))
        core.step_week()
        srv[k] = float(sum(float(o["served"]) for o in st.m45_relief["orders"])) - served0
        live = st.pop_size > 0
        rid = st.pop_region_id[live].astype(np.int64)
        need[k] = np.bincount(rid, weights=st.pop_order_good_qty[live, g], minlength=n)[:n]
        got[k] = np.bincount(rid, weights=st.pop_alloc_good_qty[live, g], minlength=n)[:n]
        m = (st.escrow_status == ESCROW_IN_TRANSIT) & (st.escrow_good_id == g)
        trn[k] = np.bincount(st.escrow_dest_region[m].astype(np.int64), weights=st.escrow_qty[m].astype(np.float64),
                             minlength=n)[:n]
        pos[k] = st.region_stockpile[:, sp] + trn[k]
        for o in st.m45_relief["orders"]:
            r = region_row(st, int(o["region_uid"]))
            if r >= 0:
                pos[k, r] += float(o["stock"])
        if abort is not None and abort(k, (need, got, pos, trn,
                                           float(sum(float(o["overflow"]) for o in st.m45_relief["orders"])))):
            stop = k
            break
    over = float(sum(float(o["overflow"]) for o in st.m45_relief["orders"]))
    return need, got, pos, trn, over, srv, stop


def _next_reorder(start, week: int, run: tuple) -> tuple[float, int]:
    """(week, region row) the country's ordinary supply network is expected to reach its next reorder point after
    the projection: each Earth region of the pilot country keeps losing grain at its own measured net rate of the
    last projected weeks (people and buildings eat, farms produce; no grain moves between regions while no region
    is below its reorder point), so the first to fall to the existing reorder point (25 % of capacity) is where the
    existing auto-reorder starts drawing on the other regions again. While grain is still moving between the
    regions at the end of the projection, the network is not settled: the end of the projection is returned."""
    pos, trn = run[2], run[3]
    sp = _sp()
    h = int(pos.shape[0])
    end = h - 1
    span = min(PROTECT_RATE_WEEKS, end)
    c = pilot_country(start)
    best, where = math.inf, -1
    for r in range(int(start.region_id.shape[0])):
        if int(start.region_owner_country_id[r]) != c or int(start.region_has_atmosphere[r]) != 1:
            continue
        cap = float(start.region_stockpile_max[r, sp])
        if cap <= 0.0:
            continue
        point = 0.25 * cap
        if float(trn[end - span:end + 1, r].max()) > EPS or float(pos[end - span:end + 1, r].min()) < point:
            t = float(week + end)  # grain still moving / below the reorder point: not settled within the projection
        else:
            rate = (float(pos[end - span, r]) - float(pos[end, r])) / span
            t = math.inf if rate <= EPS else float(week + end) + (float(pos[end, r]) - point) / rate
        if t < best:
            best, where = t, r
    return best, where


def _worst_fall(base: tuple, run: tuple) -> tuple[float, int, int]:
    """(largest fall of a region's weekly fill ratio, week offset, region row) of ``run`` against ``base``."""
    bn, bg = base[0], base[1]
    rn, rg = run[0], run[1]
    with np.errstate(divide="ignore", invalid="ignore"):
        bf = np.where(bn > EPS, bg / np.where(bn > EPS, bn, 1.0), 1.0)
        rf = np.where(rn > EPS, rg / np.where(rn > EPS, rn, 1.0), 1.0)
    fall = bf - rf
    k, r = np.unravel_index(int(np.argmax(fall)), fall.shape)
    return float(fall[k, r]), int(k), int(r)


def _week_of(t: float) -> float:
    """A week number for the saved record (-1.0: never — the network is not expected to reorder again)."""
    return -1.0 if math.isinf(t) else float(t)


def _inf_of(w: float) -> float:
    return math.inf if float(w) < 0.0 else float(w)


def _limits_rows(state, limits: dict | None) -> dict[int, float] | None:
    """Real-surplus limits kept by region uid (projection copies) back to region rows of ``state``."""
    if limits is None:
        return None
    rows = {int(u): r for r, u in enumerate(state.region_uid.tolist())}
    return {rows[int(u)]: float(v) for u, v in limits.items() if int(u) in rows}


def _real_surplus(start, week: int, base: tuple, t_next: float, dst: int) -> dict[int, float]:
    """Real surplus of each source (ETS-M45-CIVIL-LONGWAIT): the grain the existing rules leave unused there.

    From the projection of the existing rules alone (``base``: ordinary market, every region's auto-reorder, the
    stricken region's ordinary refill, trade routes, cargo already on the way): a source may give at most
    (a) what keeps it at or above its own keep (``_keep``) in every projected week — grain the ordinary network
        draws from it (other regions' reorders), its own people's need and the network's transport are untouched;
    (b) what keeps it above the existing reorder point (25 % of capacity) at its own measured net loss rate until
        the week the network is expected to reach its next reorder point (``_next_reorder``) — so the purchase
        never makes this source the first region to start the next round of auto-reorders.
    A source the existing rules draw down in the projection has (almost) no real surplus."""
    pos = base[2]
    sp = _sp()
    end = int(pos.shape[0]) - 1
    span = min(PROTECT_RATE_WEEKS, end)
    out: dict[int, float] = {}
    for r in _sources(start, pilot_country(start), dst):
        cap = float(start.region_stockpile_max[r, sp])
        if cap <= 0.0 or int(start.region_has_atmosphere[r]) != 1:
            continue
        a = float(pos[:, r].min()) - _keep(start, r)
        b = math.inf
        if not math.isinf(t_next) and t_next > float(week + end):
            rate = max(0.0, (float(pos[end - span, r]) - float(pos[end, r])) / span)
            b = float(pos[end, r]) - 0.25 * cap - rate * (t_next - float(week + end))
        out[r] = float(max(0.0, math.floor(min(a, b))))
    return out


def _week_fills(rn: np.ndarray, rg: np.ndarray) -> np.ndarray:
    """Each region's share of its people's grain need received in one projected week (1.0: no need)."""
    with np.errstate(divide="ignore", invalid="ignore"):
        return np.where(rn > EPS, rg / np.where(rn > EPS, rn, 1.0), 1.0)


def _relief_need(state, o: dict, base: tuple, dst: int, first: int) -> float:
    """Grain the stricken region's people are projected to go without under the existing rules that relief could
    still give them (ETS-M45-CIVIL-FINALFIX, an institutional limit): from projected week ``first`` (when grain
    bought now can arrive), each week's unmet grain need there, at most the reserved weekly capacity left after the
    relief grain already held or on its way is given out (whole units). Grain beyond this would only be stored and
    later returned to the regional stockpile: it feeds nobody now and moves grain the ordinary network would draw on
    in the next ordinary shortage (measured: 3,000 bought at week 16 and all returned changed the week-51
    shortage's distribution, 34 region-weeks worse)."""
    need, got, srv = base[0][:, dst], base[1][:, dst], base[5]
    cap = float(o["capacity"])
    tot = 0.0
    for k in range(max(0, int(first)), int(need.shape[0])):
        tot += max(0.0, min(cap - float(srv[k]), float(need[k]) - float(got[k])))
    return float(math.floor(tot + EPS))


def protect_allowance(state, o: dict, c: int, dst: int, week: int, remaining: float,
                      possible: float) -> tuple[list[tuple], float, dict]:
    """The plan and how much of it may be bought this week (ETS-M45-CIVIL-SUPPLY-PROTECT, -LONGWAIT, -FINALFIX).

    Other regions' essential supply and the existing commitments come first, computed by the existing market,
    stockpile and transport rules themselves: the unchanged weekly tick is run PROTECT_HORIZON_WEEKS ahead from this
    week's start on a copy, once with the existing commitments alone (no more relief purchase: ordinary market,
    auto-reorders of every region, the stricken region's ordinary refill included, trade routes, cargo already on
    the way, relief grain already held).
    1. Institutional priority (by construction): each source gives at most its real surplus (``_real_surplus``),
       sources with the most real surplus first; and no more is bought than the stricken people are projected to go
       without and relief can give them (``_relief_need``): no need, no purchase (wait).
    2. Check of the purchase (finite test): the tick is run again with the purchase under test. It is allowed only
       if no region's people (the stricken region's included) receive a smaller share of their grain need in any
       projected week, beyond PROTECT_TOLERANCE (one budget per order), the network's next expected reorder point
       does not come more than PROTECT_REORDER_TOLERANCE weeks earlier, no more than PROTECT_OVERFLOW_TOLERANCE of it
       would be lost over the stricken store's limit on arrival, and all of it but PROTECT_USE_TOLERANCE reaches the
       stricken region's people within the projection. The largest allowed share is bought (partial); none: wait.
       A projection under test stops as soon as one of these has certainly failed (speed only, same decision)."""
    entry = _WEEK_COPY.get(id(state))
    if entry is None or int(entry[0]) != int(week):
        # no week-start copy to project from (never in a normal tick): buy nothing rather than buy unchecked
        return [], 0.0, {"possible": float(possible), "surplus": 0.0, "allowed": 0.0,
                         "horizon": PROTECT_HORIZON_WEEKS, "unchecked": True, "checked_week": int(week)}
    start = entry[1]
    # ETS-M45-R9-FORECAST-PAIR (default OFF): the start goes to the second process now, so the transfer overlaps the
    # base run; see forecast_pair for which single trial may run there and why that is the serial result. A worker
    # not ready yet (R10) gives -1 at once: every projection runs here, as when OFF.
    pair = forecast_pair.session()
    token = pair.prepare(start, week) if pair is not None else -1
    try:
        return _protect_allowance(state, o, c, dst, week, remaining, possible, start, pair, token)
    finally:
        if pair is not None:
            pair.finish(token, False)


def _failed_so_far(bf_all: np.ndarray, fall_room: float, base_over: float, k: int, run: tuple) -> bool:
    """The early stop of a purchase under test (ETS-M45-CIVIL-FINALFIX, speed only): certain failure already (a fall
    beyond the allowance in projected week k, or more lost over the store's limit than the whole base run loses):
    the rest of the projection cannot change the decision. Module level so that the forecast pair's second process
    stops at exactly the same week (ETS-M45-R9-FORECAST-PAIR)."""
    fall_k = float(np.max(bf_all[k] - _week_fills(run[0][k], run[1][k])))
    return fall_k > fall_room or float(run[4]) - base_over > PROTECT_OVERFLOW_TOLERANCE


def _protect_allowance(state, o: dict, c: int, dst: int, week: int, remaining: float, possible: float,
                       start, pair, token: int) -> tuple[list[tuple], float, dict]:
    t_base = time.perf_counter()
    base = _project(start, week, 0.0)
    base_seconds = time.perf_counter() - t_base
    t_base, r_base = _next_reorder(start, week, base)
    # the order's reference: the next reorder expected before this order bought anything (first check). Every later
    # purchase is held to it as well, so purchases week after week cannot move it earlier bit by bit.
    ref = o["last_dispatch"].get("reorder_ref")
    ref = _inf_of(ref) if ref is not None else t_base
    # likewise the fill tolerance is one budget per order: each purchase is checked against the game as it is (with
    # the earlier purchases), so the falls its checks measured are added up and only the rest may be used
    used = float(o["last_dispatch"].get("fall_used", 0.0))
    fall_room = max(0.0, PROTECT_TOLERANCE - used)
    limits = _real_surplus(start, week, base, min(t_base, ref), dst)
    # what the stricken region's store can take now (its limit minus its stock and all grain on its way there):
    # more would be lost on arrival, so the purchase under test is no larger
    store = _store_room(state, dst)
    plan, _whys = _plan(state, o, c, dst, remaining, limits)
    first = min((max(1, int(state.edge_transit_weeks[p[2][0]])) for p in plan), default=1)
    need = _relief_need(state, o, base, dst, first)
    total = float(sum(p[1] for p in plan))
    room_bound = total > store and store <= need  # the store, not the real surplus or the need, limits the purchase
    need_bound = total > need and need < store  # the people's projected need limits it
    if room_bound or need_bound:
        plan, _whys = _plan(state, o, c, dst, min(remaining, store, need), limits)
    surplus = float(sum(p[1] for p in plan))
    info = {"possible": float(possible), "surplus": surplus, "store_room": float(store),
            "room_bound": bool(room_bound), "need": float(need), "need_bound": bool(need_bound), "allowed": 0.0,
            "horizon": PROTECT_HORIZON_WEEKS, "reorder_week": _week_of(t_base), "reorder_ref": _week_of(ref),
            "reorder_region_uid": int(state.region_uid[r_base]) if r_base >= 0 else -1, "fall_used": used,
            "checked_week": int(week)}
    if need < 1.0:
        info["no_need"] = True
    tried: dict[float, tuple] = {}
    info["projections"] = 1
    bf_all = _week_fills(base[0], base[1])
    base_over = float(base[4])
    served_base = float(base[5].sum())

    failed_so_far = functools.partial(_failed_so_far, bf_all, fall_room, base_over)
    # ETS-M45-R9-FORECAST-PAIR: the first two trials are fixed now (same start, limits and early stop; quantities
    # from PROTECT_STEPS[0] and [1]) and neither reads the other, so the second may run on the second process while
    # the first runs here. Its answer is used only if the serial check runs that same trial, once.
    spec = {"q": None, "taken": False}
    if pair is not None and token >= 0 and len(PROTECT_STEPS) > 1:
        q1, q2 = math.floor(surplus * PROTECT_STEPS[0]), math.floor(surplus * PROTECT_STEPS[1])
        if q1 >= 1.0 and q2 >= 1.0 and q2 != q1 and pair.submit(token, q2, limits, bf_all, fall_room, base_over):
            spec["q"] = float(q2)

    def ok(q: float) -> bool:
        info["projections"] += 1
        run = None
        if spec["q"] is not None and not spec["taken"] and float(q) == spec["q"]:
            spec["taken"] = True
            run = pair.take(token, q, base_seconds)
        if run is None:
            run = _project(start, week, q, limits, abort=failed_so_far)
        stop = int(run[6])
        span = PROTECT_HORIZON_WEEKS if stop < 0 else stop + 1
        fall = _week_fills(base[0][:span], base[1][:span]) - _week_fills(run[0][:span], run[1][:span])
        k, r = np.unravel_index(int(np.argmax(fall)), fall.shape)
        f = float(fall[k, r])
        lost = float(run[4]) - base_over
        if stop >= 0:
            tried[q] = (f, int(k), int(r), None, -1, lost, None)
            return False
        t_run, tr = _next_reorder(start, week, run)
        # relief grain given out to the stricken people in addition (the relief ledger's own service; their total
        # receipt is no measure: fed people order a little less afterwards)
        reached = float(run[5].sum()) - served_base
        tried[q] = (f, int(k), int(r), t_run, tr, lost, reached)
        # grain that would be lost over the stricken store's limit on arrival feeds nobody and is gone from the
        # country's stock for the ordinary supply later: it is not bought; nor is grain that would not reach the
        # stricken people within the projection (it would only be stored, then returned to the stockpile)
        return f <= fall_room and t_run >= ref - PROTECT_REORDER_TOLERANCE and lost <= PROTECT_OVERFLOW_TOLERANCE \
            and reached >= q - PROTECT_USE_TOLERANCE

    good, bad = 0.0, None
    for share in PROTECT_STEPS:
        q = math.floor(surplus * share)
        if q < 1.0:
            break
        if ok(q):
            good = q
            break
        bad = q
    if good > 0.0 and bad is not None:
        for _ in range(PROTECT_REFINE):
            mid = math.floor((good + bad) / 2.0)
            if mid <= good or mid >= bad:
                break
            if ok(mid):
                good = mid
            else:
                bad = mid
    if pair is not None:
        pair.finish(token, spec["q"] is not None and not spec["taken"])
    info["allowed"] = float(good)
    if good > 0.0:
        info["fall_used"] = used + max(0.0, float(tried[good][0]))
    if bad is not None:
        f, k, r, t_run, tr, lost, reached = tried[bad]
        info.update({"blocked_qty": float(bad), "fall": float(f), "fall_week": int(week + k),
                     "fall_region_uid": int(state.region_uid[r])})
        if lost > PROTECT_OVERFLOW_TOLERANCE:
            info["overflow_run"] = float(lost)
        if t_run is not None and t_run < ref - PROTECT_REORDER_TOLERANCE:
            info.update({"reorder_week_run": _week_of(t_run),
                         "reorder_run_region_uid": int(state.region_uid[tr]) if tr >= 0 else -1})
        if reached is not None and reached < bad - PROTECT_USE_TOLERANCE:
            info["unused_run"] = float(bad - max(0.0, reached))
    return plan, float(good), info


def _store_room(state, dst: int) -> float:
    """Grain the region's store can still take: its limit minus its stock and all grain on its way there (ordinary
    and relief), whole units (ETS-M45-CIVIL-LONGWAIT)."""
    from game.core.constants import ESCROW_IN_TRANSIT

    g, sp = _good(), _sp()
    m = (state.escrow_status == ESCROW_IN_TRANSIT) & (state.escrow_good_id == g) & (state.escrow_dest_region == dst)
    inbound = float(state.escrow_qty[m].sum())
    return float(max(0.0, math.floor(float(state.region_stockpile_max[dst, sp]) - float(state.region_stockpile[dst, sp])
                                     - inbound)))


def _normal_in_transit(state, o: dict, dst: int) -> float:
    """Ordinary (non-relief) grain on the way to the stricken region."""
    from game.core.constants import ESCROW_IN_TRANSIT

    g = _good()
    mine = {int(cg["slot"]) for oo in state.m45_relief["orders"] for cg in oo["cargo"]}
    tot = 0.0
    for es in range(int(state.escrow_status.shape[0])):
        if es in mine or int(state.escrow_status[es]) != ESCROW_IN_TRANSIT:
            continue
        if int(state.escrow_dest_region[es]) == dst and int(state.escrow_good_id[es]) == g:
            tot += float(state.escrow_qty[es])
    return tot


def _national_short(state, c: int, dst: int) -> bool:
    """True when any other region of the country holds less than the existing Earth reorder point (25 % of capacity)
    counting grain already on its way there — the national stock is short."""
    from game.core.constants import ESCROW_IN_TRANSIT

    g, sp = _good(), _sp()
    in_tr: dict[int, float] = {}
    for es in range(int(state.escrow_status.shape[0])):
        if int(state.escrow_status[es]) == ESCROW_IN_TRANSIT and int(state.escrow_good_id[es]) == g:
            d = int(state.escrow_dest_region[es])
            in_tr[d] = in_tr.get(d, 0.0) + float(state.escrow_qty[es])
    for r in _sources(state, c, dst):
        cap = float(state.region_stockpile_max[r, sp])
        if cap > 0.0 and float(state.region_stockpile[r, sp]) + in_tr.get(r, 0.0) < 0.25 * cap:
            return True
    return False


def _main_why(whys: list[str]) -> str:
    for w in ("BLOCKED", "WINDOW_CLOSED", "NO_TRANSPORT", "BUDGET", "TREASURY", "NO_SLOT", "NO_SURPLUS", "NO_ROUTE"):
        if w in whys:
            return w
    return "NO_SURPLUS" if not whys else whys[0]


def _serve(state, o: dict, r: int, week: int) -> list[dict]:
    """Relief feeding: only the unmet grain demand left by this week's market, up to the reserved capacity."""
    g = _good()
    pops = [int(p) for p in np.nonzero((state.pop_region_id == r) & (state.pop_size > 0))[0].tolist()]
    pops.sort(key=lambda p: int(state.pop_uid[p]))
    needs = [max(0.0, float(state.pop_order_good_qty[p, g]) - float(state.pop_alloc_good_qty[p, g])) for p in pops]
    need = float(sum(needs))
    stock = float(o["stock"])
    cap = float(o["capacity"])
    give = min(need, stock, cap)
    if need <= EPS:
        why = "NO_NEED"
    elif give + EPS >= need:
        why = ""
    elif stock > cap + EPS:
        why = "CAPACITY"  # more relief grain is held than the reserved weekly capacity can give out
    else:
        why = _stock_short_why(o, stock, cap)
    o["last_service"] = {"week": week, "need": need, "served": give if give > EPS else 0.0,
                         "short": max(0.0, need - give), "why": why}
    if need <= EPS:
        return []
    if give <= EPS:
        return [_log(state, week, int(o["id"]), "M45_SERVICE_SHORT", need=need, served=0.0, why=why)]
    price = float(state.market_current_price[int(state.region_market_id[r]), g])
    val = float(state.m45_relief["coeff"]["in_kind_value"]) * price
    for p, n in zip(pops, needs):
        if n <= 0.0:
            continue
        q = n * give / need
        state.pop_alloc_good_qty[p, g] += q
        state.pop_basket_spent[p] += q * val  # in-kind value for basket fulfilment only; no money moves
    state.tick_goods_consumed[g] += give
    o["stock"] = stock - give
    o["served"] = float(o["served"]) + give
    kind = "M45_SERVICE" if not why else "M45_SERVICE_SHORT"
    return [_log(state, week, int(o["id"]), kind, need=need, served=give, why=why)]


def _stock_short_why(o: dict, stock: float, cap: float) -> str:
    """Why held relief grain did not cover this week's need (ETS-M45-CIVIL-FINALFIX; the books are unchanged):
    still on its way (NOT_ARRIVED); the reserved capacity, while more can still be bought and the held grain fills it
    (CAPACITY); everything that arrived already given out, nothing on its way (EXHAUSTED); nothing arrived and none on
    its way — still waiting to buy (NOT_BOUGHT) or shipping over (NONE_DELIVERED). "Not arrived" used to be shown
    after everything had arrived and been given out (300 bought, 300 given)."""
    if o["cargo"]:
        return "NOT_ARRIVED"
    if o["dispatch_open"] and stock > EPS and stock + EPS >= cap:
        return "CAPACITY"
    if float(o["delivered"]) > EPS:
        return "EXHAUSTED"
    return "NOT_BOUGHT" if o["dispatch_open"] else "NONE_DELIVERED"


def _return_stock(state, o: dict, r: int, week: int) -> dict:
    """Unused relief grain goes back to the region's stockpile (up to its limit; any excess is recorded)."""
    g, sp = _good(), _sp()
    q = float(o["stock"])
    cap = float(state.region_stockpile_max[r, sp])
    room = max(0.0, cap - float(state.region_stockpile[r, sp])) if cap > 0.0 else q
    back = min(q, room)
    state.region_stockpile[r, sp] += back
    if q - back > 0.0:
        state.tick_goods_consumed[g] += q - back
        o["overflow"] = float(o["overflow"]) + (q - back)
    o["stock"] = 0.0
    o["returned"] = float(o["returned"]) + back
    return _log(state, week, int(o["id"]), "M45_STOCK_RETURNED", why="RETURNED", returned=back,
                excess=q - back)


# -------------------------------------------------------------------------------------- goods / save / hash
def relief_stock(state) -> float:
    if not is_on(state):
        return 0.0
    return float(sum(float(o["stock"]) for o in state.m45_relief["orders"]))


def encode(state) -> dict:
    return copy.deepcopy(state.m45_relief)


def decode(raw: Any, state) -> dict:
    if not isinstance(raw, dict):
        raise ReliefPilotError("구호 조달 시험판 블록이 사전이 아닙니다")
    d = copy.deepcopy(raw)
    keep = state.m45_relief
    state.m45_relief = d
    try:
        errs = errors(state)
    finally:
        state.m45_relief = keep
    if errs:
        raise ReliefPilotError("; ".join(errs[:3]))
    forecast_pair.start_soon()  # ETS-M45-R10 (default OFF): a loaded relief game; the worker warms in the background
    return d


def hash_update(h, state) -> None:
    h.update(b"m45_relief_pilot")
    h.update(json.dumps(state.m45_relief, sort_keys=True, separators=(",", ":")).encode("utf-8"))


def _num(x) -> bool:
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(float(x))


def _int(x) -> bool:
    return isinstance(x, int) and not isinstance(x, bool)


_ORDER_KEYS = frozenset({
    "id", "region_uid", "placed_week", "deadline_week", "qty", "capacity", "unit_estimate", "budget", "status",
    "dispatch_open", "close_reason", "dispatched", "delivered", "lost", "overflow", "served", "returned", "stock",
    "spent", "settled", "refunded", "released", "cargo", "done_cargo", "last_dispatch", "last_service"})
_CARGO_KEYS = frozenset({"cargo_id", "slot", "origin_uid", "qty", "money", "week", "seller_kind", "seller_uid"})
_MONEY_TOL = 1e-6


def errors(state) -> list[str]:
    """Problems with the pilot block (empty when OFF or sound). Every open cargo must still be the escrow's own
    in-transit record (same id, slot, goods, money, buyer and seller), and no cargo may be both open and settled:
    a reload can never pay or refund one twice."""
    d = getattr(state, "m45_relief", None)
    if not d:
        return []
    from game.core.constants import ESCROW_IN_TRANSIT

    out: list[str] = []
    try:
        if d.get("version") != BLOCK_VERSION or d.get("scenario_id") != SCENARIO_1836 \
                or d.get("country_code") != PILOT_COUNTRY_CODE or d.get("good_code") != GOOD_CODE:
            return ["구호 조달 시험판 블록의 판/시나리오/국가/품목 표시가 맞지 않습니다"]
        c = pilot_country(state)
        if c < 0:
            out.append("구호 조달 시험판 국가 UID가 프로이센 하나를 가리키지 않습니다")
        co = d["coeff"]
        if set(co) != set(CANDIDATE_COEFF) or not all(_num(v) and float(v) >= 0.0 for v in co.values()):
            out.append("구호 조달 시험판 계수가 손상되었습니다")
        dis = d["disaster"]
        if set(dis) != {"region_uid", "region_code", "warn_week", "week", "struck", "destroyed"} \
                or dis["region_code"] != DISASTER_REGION_CODE or not isinstance(dis["struck"], bool) \
                or not _int(dis["week"]) or not _int(dis["warn_week"]) or int(dis["warn_week"]) > int(dis["week"]) or not _num(dis["destroyed"]) or float(dis["destroyed"]) < 0.0 \
                or region_row(state, int(dis["region_uid"])) < 0:
            out.append("구호 조달 시험판 재해 기록이 손상되었습니다")
        if not _int(d["next_order_id"]) or not isinstance(d["orders"], list) or not isinstance(d["log"], list):
            return out + ["구호 조달 시험판 발주 목록이 손상되었습니다"]
        ids: set[int] = set()
        open_n = 0
        all_cargo: set[int] = set()
        for o in d["orders"]:
            if not isinstance(o, dict) or set(o) != _ORDER_KEYS or not _int(o["id"]) or o["id"] in ids \
                    or not (1 <= o["id"] < d["next_order_id"]) or o["status"] not in ("open", "closed") \
                    or not isinstance(o["dispatch_open"], bool) or not isinstance(o["cargo"], list) \
                    or not isinstance(o["done_cargo"], list):
                out.append("구호 발주 기록의 항목 구성이 손상되었습니다")
                continue
            ids.add(o["id"])
            oid = o["id"]
            nums = ("qty", "capacity", "unit_estimate", "budget", "dispatched", "delivered", "lost", "overflow",
                    "served", "returned", "stock", "spent", "settled", "refunded", "released")
            if not all(_num(o[k]) and float(o[k]) >= -_MONEY_TOL for k in nums):
                out.append(f"구호 발주 {oid}의 수량·금액이 유한한 0 이상의 수가 아닙니다")
                continue
            if o["status"] == "open":
                open_n += 1
            if o["status"] == "closed" and (o["dispatch_open"] or o["cargo"] or float(o["stock"]) > EPS):
                out.append(f"구호 발주 {oid}가 종료인데 출고·운송·재고가 남아 있습니다")
            if float(o["dispatched"]) > float(o["qty"]) + EPS or float(o["spent"]) > float(o["budget"]) + _MONEY_TOL:
                out.append(f"구호 발주 {oid}의 출고량·지출이 약정을 넘습니다")
            in_transit_q = 0.0
            in_transit_m = 0.0
            for cg in o["cargo"]:
                if not isinstance(cg, dict) or set(cg) != _CARGO_KEYS or not _int(cg["cargo_id"]) or not _int(cg["slot"]):
                    out.append(f"구호 발주 {oid}의 화물 기록이 손상되었습니다")
                    continue
                cid, s = cg["cargo_id"], cg["slot"]
                if cid in all_cargo or cid in o["done_cargo"]:
                    out.append(f"구호 화물 {cid}가 중복되었거나 이미 정산되었습니다(이중 정산 방지)")
                all_cargo.add(cid)
                ok = 0 <= s < state.escrow_status.shape[0] and int(state.escrow_cargo_id[s]) == cid \
                    and int(state.escrow_status[s]) == ESCROW_IN_TRANSIT \
                    and int(state.escrow_good_id[s]) == _good() \
                    and abs(float(state.escrow_qty[s]) - float(cg["qty"])) <= 1e-9 \
                    and abs(float(state.escrow_amount_money[s]) - float(cg["money"])) <= 1e-9 \
                    and int(state.escrow_dest_region[s]) == region_row(state, int(o["region_uid"])) \
                    and c >= 0 and int(state.escrow_buyer_entity_id[s]) == _country_eid(c) \
                    and _seller_uid_of_eid(state, int(state.escrow_seller_entity_id[s])) == (cg["seller_kind"], cg["seller_uid"])
                if not ok:
                    out.append(f"구호 화물 {cid}가 운송 장부(에스크로)의 운송 중 기록과 맞지 않습니다")
                in_transit_q += float(cg["qty"])
                in_transit_m += float(cg["money"])
            for cid in o["done_cargo"]:
                if not _int(cid):
                    out.append(f"구호 발주 {oid}의 정산 화물 번호가 손상되었습니다")
                    break
            if len(set(o["done_cargo"])) != len(o["done_cargo"]):
                out.append(f"구호 발주 {oid}의 정산 화물 번호가 중복되었습니다(이중 정산)")
            all_cargo.update(int(x) for x in o["done_cargo"] if _int(x))
            # the order's own books must balance: goods and money, so a reload cannot add any
            q_bal = float(o["dispatched"]) - (float(o["delivered"]) + float(o["lost"]) + in_transit_q)
            m_bal = float(o["spent"]) - (float(o["settled"]) + float(o["refunded"]) + in_transit_m)
            s_bal = float(o["delivered"]) - (float(o["overflow"]) + float(o["served"]) + float(o["returned"])
                                             + float(o["stock"]))
            if abs(q_bal) > 1e-6 or abs(m_bal) > 1e-6 or abs(s_bal) > 1e-6:
                out.append(f"구호 발주 {oid}의 출고·도착·손실·지급 장부가 맞지 않습니다")
        if open_n > 1:
            out.append("진행 중 구호 발주가 둘 이상입니다(배급 용량은 한 번만 예약)")
    except (KeyError, TypeError, ValueError, AttributeError) as exc:
        out.append(f"구호 조달 시험판 블록이 손상되었습니다 ({exc})")
    return out


# ------------------------------------------------------------------------------------------ read-only view
@dataclass(frozen=True, slots=True)
class ReliefOrderView:
    order_id: int
    region_id: int
    status: str
    dispatch_open: bool
    close_reason: str
    qty: float
    capacity: float
    budget: float
    dispatched: float
    in_transit: float
    delivered: float
    lost: float
    served: float
    stock: float
    returned: float
    overflow: float
    spent: float
    settled: float
    refunded: float
    released: float
    deadline_week: int
    last_dispatch_week: int
    last_shipped: float
    last_dispatch_why: str
    last_service_week: int
    last_need: float
    last_served: float
    last_short: float
    last_service_why: str
    # ETS-M45-CIVIL-SUPPLY-PROTECT: last purchase decision (-1 / 0 when none was projected)
    last_possible: float = 0.0
    last_allowed: float = 0.0
    protect_horizon: int = 0
    protect_blocked_qty: float = 0.0
    protect_fall: float = 0.0
    protect_week: int = -1
    protect_region_id: int = -1
    protect_region_name: str = ""
    # ETS-M45-CIVIL-LONGWAIT: real surplus, the network's next reorder week kept by the order (-1: none expected in
    # the projection), the earlier week the blocked purchase would have brought it to, and the waiting weeks decided
    # without a new projection because nothing relevant changed
    protect_surplus: float = 0.0
    protect_reorder_ref: float = -1.0
    protect_reorder_run: float = -1.0
    protect_reorder_run_region_name: str = ""
    protect_reused_weeks: int = 0
    protect_overflow_run: float = 0.0  # relief the blocked purchase would have lost over the store's limit
    # ETS-M45-CIVIL-FINALFIX: the stricken people's projected unmet need relief could still cover (the purchase limit),
    # the week the shown protection numbers were computed (a kept wait shows an earlier week's numbers), and relief
    # the blocked purchase would not have given out to the stricken people within the projection
    protect_need: float = -1.0
    protect_checked_week: int = -1
    protect_unused_run: float = 0.0
    # ETS-M45-CIVIL-CLOSEOUT (display only, read from the existing record): the share of the order's one fill-ratio
    # tolerance (PROTECT_TOLERANCE) its purchases have used so far (-1: none recorded), so a wait caused by a fall
    # beyond what is left of it can say so even when that fall is smaller than the tolerance itself
    protect_fall_used: float = -1.0


@dataclass(frozen=True, slots=True)
class ReliefView:
    country_idx: int
    disaster_region_id: int
    disaster_struck: bool
    disaster_week: int
    disaster_destroyed: float
    available_budget: float
    outstanding: float
    max_order_qty: float
    max_service_capacity: float
    unit_estimate: float  # -1 when no route now
    orders: tuple[ReliefOrderView, ...]
    log: tuple[dict, ...]
    # ETS-M45-CIVIL-CLOSEOUT-R3 (window only): the UI worker's load generation this view belongs to; the relief tab
    # puts it on the commands it sends so a click made on an earlier save's screen is never applied after a load
    timeline: int = -1


def view(state) -> ReliefView | None:
    if not is_on(state):
        return None
    d = state.m45_relief
    c = pilot_country(state)
    dis = d["disaster"]
    dr = region_row(state, int(dis["region_uid"]))
    unit = estimate_unit_cost(state, c, dr) if c >= 0 and dr >= 0 else None
    orders = []
    for o in d["orders"]:
        ld, ls = o["last_dispatch"], o["last_service"]
        pr = ld.get("protect") or {}
        orders.append(ReliefOrderView(
            int(o["id"]), region_row(state, int(o["region_uid"])), str(o["status"]), bool(o["dispatch_open"]),
            str(o["close_reason"]), float(o["qty"]), float(o["capacity"]), float(o["budget"]), float(o["dispatched"]),
            float(sum(float(cg["qty"]) for cg in o["cargo"])), float(o["delivered"]), float(o["lost"]),
            float(o["served"]), float(o["stock"]), float(o["returned"]), float(o["overflow"]), float(o["spent"]),
            float(o["settled"]), float(o["refunded"]), float(o["released"]), int(o["deadline_week"]),
            int(ld["week"]), float(ld["shipped"]), str(ld["why"]), int(ls["week"]), float(ls["need"]),
            float(ls["served"]), float(ls["short"]), str(ls["why"]),
            float(pr.get("possible", 0.0)), float(pr.get("allowed", 0.0)), int(pr.get("horizon", 0)),
            float(pr.get("blocked_qty", 0.0)), float(pr.get("fall", 0.0)), int(pr.get("fall_week", -1)),
            region_row(state, int(pr["fall_region_uid"])) if "fall_region_uid" in pr else -1,
            _region_name(state, region_row(state, int(pr["fall_region_uid"]))) if "fall_region_uid" in pr else "",
            float(pr.get("surplus", 0.0)), float(pr.get("reorder_ref", -1.0)), float(pr.get("reorder_week_run", -1.0)),
            _region_name(state, region_row(state, int(pr["reorder_run_region_uid"])))
            if int(pr.get("reorder_run_region_uid", -1)) >= 0 else "",
            int(pr.get("reused_weeks", 0)), float(pr.get("overflow_run", 0.0)), float(pr.get("need", -1.0)),
            int(pr.get("checked_week", -1)), float(pr.get("unused_run", 0.0)),
            float(pr.get("fall_used", -1.0)) if "possible" in pr and "fall_used" in pr else -1.0))
    return ReliefView(c, dr, bool(dis["struck"]), int(dis["week"]), float(dis["destroyed"]),
                      available_budget(state, c) if c >= 0 else 0.0, outstanding(state),
                      float(d["coeff"]["max_order_qty"]), float(d["coeff"]["max_service_capacity"]),
                      -1.0 if unit is None else float(unit), tuple(orders), tuple(copy.deepcopy(d["log"][-12:])))


def _region_name(state, r: int) -> str:
    if r < 0:
        return ""
    names = getattr(state, "region_display_names", None) or []
    return str(names[r]) if r < len(names) else str(state.region_idx_to_code[r])


def why_text(code: str) -> str:
    return WHY_KO.get(str(code), str(code)) if code else ""


# ------------------------------------------------------------------------------------------ save envelope
MSG_NEEDS_OPT_IN = ("M4-5 구호 조달 시험판 저장입니다. 구호 조달 시험판을 명시적으로 켠 1836 격리 실행에서만 열 수 "
                    "있습니다(현재 게임은 그대로)")
MSG_PLAIN_BLOCK = "구호 조달 시험판 블록이 다른 저장 형식에 들어 있습니다. 열지 않고 파일도 바꾸지 않습니다"


def is_payload(payload: Any) -> bool:
    return isinstance(payload, dict) and (payload.get("__experiment__") == EXPERIMENT_TAG
                                          or payload.get("__save_format__") == EXPERIMENT_SAVE_FORMAT)


def wrap(core, inner: dict) -> dict:
    from game.core.persistence import SaveLoadError

    st = core.state
    if not is_on(st):
        raise SaveLoadError("구호 조달 시험판 저장은 시험판을 켠 1836 실행에서만 쓸 수 있습니다")
    p = int(getattr(core, "player_country_id", -1))
    if not (0 <= p < int(st.country_id.shape[0])):
        raise SaveLoadError("조작국이 정해지지 않아 구호 조달 시험판 저장을 쓸 수 없습니다")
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
        raise SaveLoadError("알 수 없는 구호 조달 시험판 저장 형식입니다")
    if env.get("__experiment_version__") != EXPERIMENT_VERSION or env.get("base_format") != BASE_FORMAT:
        raise SaveLoadError("지원하지 않는 구호 조달 시험판 저장 판입니다")
    if env.get("scenario_id") != SCENARIO_1836 or ctx.scenario_id != SCENARIO_1836:
        raise SaveLoadError(f"다른 시나리오의 구호 조달 시험판 저장입니다({env.get('scenario_id')!r})")
    if env.get("geo_map_id") != ctx.geo_map_id:
        raise SaveLoadError("다른 지도의 구호 조달 시험판 저장입니다")
    inner, player = env.get("state"), env.get("player")
    if not isinstance(inner, dict) or inner.get("__save_format__") != BASE_FORMAT or not inner.get("m45_relief") \
            or inner.get("pol21") or inner.get("m43_farm") or inner.get("m44_treaty"):
        raise SaveLoadError("구호 조달 시험판 저장의 게임 상태가 형식 6 + 시험판 블록이 아닙니다(손상)")
    if not isinstance(player, dict) or not _int(player.get("uid")) or not isinstance(player.get("code"), str):
        raise SaveLoadError("구호 조달 시험판 저장의 조작국 기록이 없습니다(손상)")
    return inner, player


def resolve_player(state, player: dict) -> int:
    from game.core.persistence import SaveLoadError

    rows = np.nonzero(np.asarray(state.country_uid, dtype=np.int64) == int(player["uid"]))[0].tolist()
    if len(rows) != 1 or str(state.country_idx_to_code[int(rows[0])]) != player["code"]:
        raise SaveLoadError(f"구호 조달 시험판 저장의 조작국 UID {player['uid']}를 상태에서 찾을 수 없습니다")
    return int(rows[0])
