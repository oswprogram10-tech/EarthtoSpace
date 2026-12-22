"""ETS-M5B-1957-PROCUREMENT-GUARD-R1: read-only check of whether a construction order can get its strategic materials.

Why this exists. A building order takes its cash deposit at once, but the strategic part of its materials (propellants,
spacecraft modules ...) is only ever drawn from the site's own stockpile (engine ``_advance_construction_queue``: a
strategic good with nothing on hand stalls the project as ``MISSING_<good>``). Stockpiles are refilled by the automatic
strategic reorder in ``orders.stage3_aggregate_orders``, which skips every good whose stockpile cap is 0
(``if max_cap <= 0.0: continue``). In the 1957 start the four unbuilt space sites (Moon, Mars, low Earth orbit, Ceres)
have cap 0 for propellants and spacecraft modules, so an accepted order there never receives them: 0 of 200 points after
260 weeks, with the deposit held.

This module only READS the state and builds text. It changes no rule, number, cap, route, deposit or save, and it
invents no procurement path: it states what the existing rules do. ``tests/test_m5b_procurement_guard.py`` pins it.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from game.core.buildings import estimate_construction_deposit, get_construction_spec
from game.core.constants import (
    GOOD_CODE_BY_ID,
    GOOD_DISPLAY_NAMES,
    GOOD_ID_BY_CODE,
    STOCKPILE_OFFSET,
    STRATEGIC_MARKET_END,
    STRATEGIC_MARKET_START,
)

EPS = 1e-9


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
    text: str  # warning shown before the order ("" when nothing is blocked)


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


def queued_status_text(st, region: int, module_key: str, country_id: int) -> str:
    """Status of this country's order already queued for the building ("" if none): the engine's own fields only."""
    from game.core.buildings import canonical_building_key

    canon = canonical_building_key(module_key)
    for q in st.construction_queue:
        if int(q["region_id"]) != region or int(q["country_id"]) != country_id:
            continue
        if str(q.get("canonical_key", "")) != canon:
            continue
        why = str(q.get("stalled_reason", "") or "")
        if why.startswith("MISSING_"):
            code = why[len("MISSING_"):]
            gid = GOOD_ID_BY_CODE.get(code)
            why_txt = f"{_good_name(gid) if gid is not None else code} 부족"
        elif why:
            why_txt = why
        else:
            why_txt = "진행 중"
        buffered = q.get("materials_buffered") or {}
        got = ", ".join(f"{_good_name(int(g))} {float(v):g}" for g, v in sorted(buffered.items(), key=lambda kv: int(kv[0])) if float(v) > 0.0)
        return (
            f"주문 접수됨: 진행 {float(q['points_done']):g} / {float(q['required_points']):g} · 대기 사유: {why_txt}"
            f" · 예치금 ${float(q['escrow_cash']):,.3f}" + (f" · 확보한 자재: {got}" if got else "")
        )
    return ""


def build_note(st, region: int, module_key: str, country_id: int) -> str:
    """The single line the building tab shows for one building: the queued order's status, else the pre-order warning."""
    queued = queued_status_text(st, region, module_key, country_id)
    if queued:
        return queued
    chk = check_build_procurement(st, region, module_key)
    return chk.text if chk is not None else ""
