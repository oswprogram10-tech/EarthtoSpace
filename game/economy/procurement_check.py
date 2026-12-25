"""ETS-M5B-1957-PROCUREMENT-GUARD-R2: read-only notice about strategic materials of a construction order.

Why this exists. A building order takes its cash deposit at once, but the strategic part of its materials (propellants,
spacecraft modules ...) is only ever drawn from the site's own stockpile (``game.economy.construction.ConstructionQueue.advance``: a
strategic good with nothing on hand stalls the project as ``MISSING_<good>``). Stockpiles are refilled by the automatic
strategic reorder in ``orders.stage3_aggregate_orders``, which skips every good whose stockpile cap is 0
(``if max_cap <= 0.0: continue``). In the 1957 start the four unbuilt space sites (Moon, Mars, low Earth orbit, Ceres)
have cap 0 for propellants and spacecraft modules, so an accepted order there never receives them: 0 of 200 points after
260 weeks, with the deposit held.

SCOPE (R2): only those four sites of a game that started in 1957. Everywhere else (2035, 1836, the M1 start, old saves
without a start year) the function says nothing: the construction queue's other waits (capacity, pause) are not this
notice's business.

This module only READS the state and builds text. It changes no rule, number, cap, route, deposit or save, and it
invents no procurement path: it states what the existing rules do. ``tests/test_m5b_procurement_guard.py`` pins it.
"""

from __future__ import annotations

from dataclasses import dataclass

from game.core.buildings import canonical_building_key, estimate_construction_deposit, get_construction_spec
from game.core.constants import (
    GOOD_CODE_BY_ID,
    GOOD_DISPLAY_NAMES,
    GOOD_ID_BY_CODE,
    STOCKPILE_OFFSET,
    STRATEGIC_MARKET_END,
    STRATEGIC_MARKET_START,
)
from game.core.construction_status import WAITING_TEXT

EPS = 1e-9
SCOPE_START_YEAR = 1957
SCOPE_SITE_CODES = ("earth_leo_hub", "luna_shackleton", "mars_arcadia", "asteroid_ceres")


@dataclass(frozen=True, slots=True)
class MaterialLine:
    """One strategic material of a building, as the existing rules see it at one site."""

    good_id: int
    name: str
    need: float  # whole order
    on_hand: float  # site stockpile now
    cap: float  # site stockpile cap (0 = the automatic reorder never asks for it)
    blocked: bool  # cap 0 and less on hand than the order needs


@dataclass(frozen=True, slots=True)
class ProcurementCheck:
    blocked: bool
    lines: tuple[MaterialLine, ...]  # strategic materials only (general goods are bought on the market)
    deposit_cash: float  # what the engine would take now (same formula as the order)
    text: str  # warning shown before an order ("" when nothing is blocked)


def in_scope(st, region: int) -> bool:
    """The 1957 start's four unbuilt space sites; nothing else."""
    if int(getattr(st, "start_year", 0)) != SCOPE_START_YEAR:
        return False
    return 0 <= region < len(st.region_idx_to_code) and st.region_idx_to_code[region] in SCOPE_SITE_CODES


def _good_name(gid: int) -> str:
    code = GOOD_CODE_BY_ID[gid] if 0 <= gid < len(GOOD_CODE_BY_ID) else str(gid)
    return GOOD_DISPLAY_NAMES.get(code, code)


def check_build_procurement(st, region: int, module_key: str) -> ProcurementCheck | None:
    """None when the building has no construction spec or needs no strategic material."""
    spec = get_construction_spec(module_key)
    if spec is None:
        return None
    lines: list[MaterialLine] = []
    for gid in sorted(spec.materials):
        if not (STRATEGIC_MARKET_START <= gid < STRATEGIC_MARKET_END):
            continue
        sp = gid - STOCKPILE_OFFSET
        need = float(spec.materials[gid])
        on_hand = float(st.region_stockpile[region, sp])
        cap = float(st.region_stockpile_max[region, sp])
        lines.append(MaterialLine(gid, _good_name(gid), need, on_hand, cap, bool(cap <= 0.0 and on_hand + EPS < need)))
    if not lines:
        return None
    mkt = int(st.region_market_id[region])
    prices = st.market_current_price[mkt] if 0 <= mkt < int(st.market_id.shape[0]) else None
    deposit = float(estimate_construction_deposit(spec, prices))
    blocked = tuple(m for m in lines if m.blocked)
    text = ""
    if blocked:
        goods = "·".join(m.name for m in blocked)
        nums = ", ".join(f"{m.name} 필요 {m.need:g} / 보유 {m.on_hand:g}" for m in blocked)
        text = (
            f"자재 조달 안내: 이 거점은 {goods}의 비축 상한이 0이라 자재 자동 요청이 생기지 않습니다 ({nums}). "
            f"지금 주문하면 예치금 약 ${deposit:,.0f}가 묶이고 건설은 자동으로는 시작되지 않습니다. "
            "접수된 주문을 이 화면에서 취소하거나 예치금을 돌려받는 수단은 없습니다."
        )
    return ProcurementCheck(bool(blocked), tuple(lines), deposit, text)


def _orders(st, region: int, module_key: str, country_id: int) -> list[dict]:
    canon = canonical_building_key(module_key)
    return [
        q
        for q in st.construction_queue
        if int(q["region_id"]) == region and int(q["country_id"]) == country_id and str(q.get("canonical_key", "")) == canon
    ]


def _reason_text(st, item: dict, country_id: int, shortages: list[str]) -> str:
    """The order's CURRENT wait, in words. A verified material shortage is stated as such; the engine's own code is
    translated (never shown raw) and used only when nothing else explains the wait."""
    why = str(item.get("stalled_reason", "") or "")
    if why == "PAUSED" and int(st.country_construction_paused[country_id]) == 1:
        return "국가 건설 일시중지"
    if why.startswith("MISSING_"):
        gid = GOOD_ID_BY_CODE.get(why[len("MISSING_"):])
        return f"{_good_name(gid) if gid is not None else '자재'} 부족"
    if why == "INSUFFICIENT_ESCROW":
        return "예치금 부족"
    if why == "NO_MATERIALS" or shortages:
        return "자재 부족"
    if 0 <= country_id < len(st.country_construction_capacity) and float(st.country_construction_capacity[country_id]) <= 0.0:
        return "국가 건설 능력 대기"
    if why in ("PAUSED", "WAITING_CAPACITY"):  # its turn did not come; a lifted pause stays recorded until it does
        return WAITING_TEXT
    return "진행 중"


def _order_line(st, region: int, item: dict, country_id: int, index: int) -> str:
    """One queued order: progress, current wait, the held deposit and each material still missing (have / need)."""
    buffered = item.get("materials_buffered") or {}
    short: list[str] = []
    for gs, qty in sorted((item.get("materials_remaining") or {}).items(), key=lambda kv: int(kv[0])):
        gid, need = int(gs), float(qty)
        if need <= EPS:
            continue
        if STRATEGIC_MARKET_START <= gid < STRATEGIC_MARKET_END:
            sp = gid - STOCKPILE_OFFSET
            have, cap = float(st.region_stockpile[region, sp]), float(st.region_stockpile_max[region, sp])
            if have + EPS < need:
                short.append(f"{_good_name(gid)} {have:g}/{need:g}" + (" (상한 0·자동 요청 없음)" if cap <= 0.0 else ""))
        else:
            have = float(buffered.get(gs, 0.0))
            if have + EPS < need:
                short.append(f"{_good_name(gid)} {have:g}/{need:g}")
    done = ", ".join(
        f"{_good_name(int(g))} {float(v):g}" for g, v in sorted(buffered.items(), key=lambda kv: int(kv[0])) if float(v) > 0.0
    )
    parts = [
        f"{index}) 진행 {float(item['points_done']):g} / {float(item['required_points']):g}",
        f"대기: {_reason_text(st, item, country_id, short)}",
        f"예치금 ${float(item['escrow_cash']):,.3f}",
    ]
    if short:
        parts.append("부족한 자재(보유/필요): " + ", ".join(short))
    if done:
        parts.append("확보한 일반 자재: " + done)
    return " · ".join(parts)


def queued_status_text(st, region: int, module_key: str, country_id: int) -> str:
    """Every order of this country queued for the building ("" if none): count, total held deposit, one line each.
    Only the engine's own fields are read."""
    orders = _orders(st, region, module_key, country_id)
    if not orders:
        return ""
    total = sum(float(q["escrow_cash"]) for q in orders)
    head = f"주문 {len(orders)}건 접수됨 · 예치금 합계 ${total:,.3f}"
    return "\n".join([head] + [_order_line(st, region, q, country_id, i) for i, q in enumerate(orders, 1)])


def build_note(st, region: int, module_key: str, country_id: int) -> str:
    """What the building tab shows for one building ("" outside the 1957 four-site scope): the status of every queued
    order, then (if another order would meet the same wall) the pre-order warning, which stays."""
    if not in_scope(st, region):
        return ""
    queued = queued_status_text(st, region, module_key, country_id)
    chk = check_build_procurement(st, region, module_key)
    warn = chk.text if chk is not None else ""
    return "\n\n".join(x for x in (queued, warn) if x)
