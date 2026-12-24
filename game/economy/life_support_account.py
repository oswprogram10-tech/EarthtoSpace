"""ETS-M5C-D04-LIFESUPPORT-R1: who really gets and who really pays for a space base's oxygen and water (read-only).

What the week does today, whichever life-support law (D04) is in force:

- Need and delivery: every resident needs one unit of each a week and the base's own tank gives what it has. Too little
  is shared in the same proportion by everybody in the base; income, job and cash play no part (stage 6).
- Residents pay nothing: oxygen and water are in no basket, so no resident orders or buys them.
- The treasury of the country that governs the base pays each plant a running contract, up to what it has (stage 4,
  ``accounting.space_upkeep_contract_value``). It follows the plant's capacity in use, not the units delivered.

The law itself is read by the independence rule (extraction +25 under the market option, a base's own law first), the
interest groups' approval and the AI. The payment contracts of the design (v4.4 D04, UD-01) are not in the game yet:
this module shows what happened and computes no payment, share or price of its own. The game keeps no record of how much
each base made, so that is not shown.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from game.core.constants import (LAW_SLOT_LIFE_SUPPORT, LAYER_EARTH, LOCAL_GOOD_OFFSET, LOCAL_OXYGEN, LOCAL_WATER,
                                 STOCKPILE_OFFSET)
from game.politics.laws import LAW_OPTION_BY_ID
from game.politics.registry import effective_law, registry

GOODS = (LOCAL_OXYGEN, LOCAL_WATER)
_GIDS = tuple(LOCAL_GOOD_OFFSET + g for g in GOODS)


@dataclass(frozen=True, slots=True)
class LifeSupportAccount:
    """Last week's oxygen and water of one space base; pairs are (oxygen, water)."""

    region_id: int
    need: tuple[float, float]
    delivered: tuple[float, float]
    stock: tuple[float, float]  # left in the tank now
    residents_paid: float
    treasury_paid: float | None  # None: a plant also sells something else, so its income cannot be told apart
    law: str  # name of the option in force now ("" = none)
    own_law: bool  # the base's own exception, not its country's law
    own_law_until: int  # the week tick (0-based) that exception ends (-1 = open end, or no exception)
    # the same week as the screen's date shows it ("2035년 W04"; "" = no end): the first week the country's law is used
    own_law_until_date: str = ""
    delivery_rule: bool = False  # ETS-M5C-D04-SETTLEMENT-A is on: payments by contract are shown on their own lines


def _own_law(st, r: int) -> tuple[bool, int]:
    week = int(st.current_week)
    rows = np.flatnonzero((st.lawovr_region_uid == int(st.region_uid[r])) & (st.lawovr_slot == LAW_SLOT_LIFE_SUPPORT))
    for k in rows.tolist():
        until = int(st.lawovr_until_week[k])
        if int(st.lawovr_since_week[k]) <= week and (until < 0 or week < until):
            return True, until
    return False, -1


def _delivered_payment(st, r: int) -> float:
    """What supply contracts paid into these plants' income last week (0 while the setting is OFF)."""
    if not st.m5c_delivery:
        return 0.0
    from game.economy.delivery_settlement import income_last_week

    return income_last_week(st, r)


def account(st, r: int) -> LifeSupportAccount:
    outs = st.bldg_out_good_ids
    plants = np.flatnonzero((st.bldg_region_id == r) & np.isin(outs, _GIDS).any(axis=1))
    mixed = bool(((outs[plants] >= 0) & ~np.isin(outs[plants], _GIDS)).any())
    here = st.pop_region_id == r
    row = st.region_local_goods[r]
    option = registry().option_at(LAW_SLOT_LIFE_SUPPORT, effective_law(st, r, LAW_SLOT_LIFE_SUPPORT))
    own, until = _own_law(st, r)
    from game.core.state_diff import _format_week_date  # the top bar's own 1-based year/week (lazy: it imports us)

    until_date = _format_week_date(until, int(st.start_year)) if own and until >= 0 else ""
    return LifeSupportAccount(
        region_id=r,
        need=tuple(float(row[g, 1]) for g in GOODS),
        delivered=tuple(float(row[g, 0]) for g in GOODS),
        stock=tuple(float(st.region_stockpile[r, gid - STOCKPILE_OFFSET]) for gid in _GIDS),
        residents_paid=float(sum((st.pop_alloc_good_qty[here, gid] * row[g, 2]).sum() for g, gid in zip(GOODS, _GIDS))),
        treasury_paid=None if mixed else float(st.bldg_revenue[plants].sum()) - _delivered_payment(st, r),
        law="" if option is None else LAW_OPTION_BY_ID[option.id].name,
        own_law=own, own_law_until=until, own_law_until_date=until_date,
        delivery_rule=bool(st.m5c_delivery))


def accounts(st, p_cid: int) -> dict[int, LifeSupportAccount]:
    """Inhabited space bases the player may look into: explored ones and their own. Nothing before the first week."""
    if int(st.current_week) <= 0:
        return {}
    out = {}
    for r in np.flatnonzero(st.region_layer != LAYER_EARTH).tolist():
        if not st.region_explored[r] and int(st.region_owner_country_id[r]) != p_cid:
            continue
        a = account(st, r)
        if max(a.need) > 0.0:
            out[r] = a
    return out


def panel_text(a: LifeSupportAccount) -> str:
    """The lines of the region window (rich text)."""
    def pair(v) -> str:
        return f"산소 {v[0]:,.0f}, 정제수 {v[1]:,.0f}"

    short = max(1.0 - d / n if n > 0.0 else 0.0 for d, n in zip(a.delivered, a.need))
    lines = [f"<b>지난주 산소·정제수</b> 필요: {pair(a.need)} | 인도: {pair(a.delivered)} | 탱크에 남음: {pair(a.stock)}"]
    if short > 0.0:
        lines.append(f"부족: 필요량의 {short * 100:.1f}%까지 못 받음 (거점 주민 모두 같은 비율)")
    who = "주민 요금 없음" if a.residents_paid <= 0.0 else f"주민 {a.residents_paid:,.0f}"
    if a.treasury_paid is None:
        who += " | 국고 운영 계약금: 다른 판매와 섞여 구분할 수 없음"
    else:
        who += f" | 국고 운영 계약금 {a.treasury_paid:,.0f} (인도량이 아니라 설비 가동 능력 기준)"
    lines.append(f"낸 쪽: {who}")
    if not a.own_law:
        where = "본국 법"
    elif a.own_law_until < 0:
        where = "이 거점만의 법, 기한 없음"
    else:
        where = f"이 거점만의 법, {a.own_law_until_date}부터는 본국 법"
    lines.append(f"생명유지 법: {a.law or '없음'} ({where}) — "
                 + ("위의 배분과 운영 계약금은 어느 법에서나 같음" if a.delivery_rule else "위의 배분과 지급은 어느 법에서나 같음"))
    return "<br>".join(lines)
