"""Why a space base's heat-rejection, power or life-support plant ran below full (read only).

A dying base looked the same whatever killed it. Two real cases (2035, Neo Bennu): the reactor stood beside 809 fuel and
ordered none because its cash only covered the wages; and the ice store was empty while the plant had plenty of cash. These
lines only tell such cases apart from the finished week's own figures. No rule, order, payment or saved value is touched.

R2: a cause is named only when the finished week proves it; otherwise the line gives the order and the receipt and says so.
The store on the screen is the one left AFTER the plant was served, so comparing it with the order proves nothing (5 fuel in
the store, 4.5 ordered, money for 1.4: 3.6 left, and the store was never short). What proves it is the settlement itself
(game.economy.market, strategic goods): every support plant is offered ``order * min(1, store / orders of the support
plants)`` and takes less only when its money for the week runs out. The store at that moment is bounded by the week's end:

- from below: what is left, less what the base made of the good later in the week, plus what the plants took;
- from above: exports never take a store below its 20 % reserve, so a store that ended under it exported nothing; then only
  other uses of the week (construction; ``tick_goods_consumed`` beyond the buildings' own inputs) can have lowered it.

"Money for the week" is not the plant's cash: stage 3 sets aside at most 1.5 times the order at an earlier price, so a rich
plant can run out of it. The cash on the screen is the week's end, after sales, wages and the refund of what was not spent.

Timing (stages 2 to 6 of a week): power and heat rejection run on the inputs received the week BEFORE, oxygen and water on
this week's. So an unpaid order darkens the base a week later, in a week whose own order may be complete."""

from __future__ import annotations

from fractions import Fraction
from math import isfinite

import numpy as np

from game.core.constants import (
    GOOD_CODE_BY_ID,
    GOOD_DISPLAY_NAMES,
    LOCAL_ELECTRICITY,
    LOCAL_GOOD_OFFSET,
    LOCAL_OXYGEN,
    LOCAL_WATER,
    MARKET_GOOD_COUNT,
    STOCKPILE_COUNT,
    STOCKPILE_OFFSET,
    TIER_LIFE_SUPPORT,
    TIER_POWER,
    TIER_RADIATOR,
)

FULL = 0.95  # above this share of the week's inputs the plant counts as running
RESERVE = 0.20  # the share of a store no export may touch (game.economy.market)
EPS = 1e-6
ONE = 0.01  # below this share the screen says "1% 미만"
UNSURE = "(저장 정밀도로는 바로 아래와 구분 안 됨)"
HALF_ULP = 2.0 ** -24  # an input ratio is stored as a float32: the engine's own figure was within this (relative) of it

CASH, STORE, BOTH, UNKNOWN = "cash", "store", "both", "unknown"


def _good(gid: int) -> str:
    code = GOOD_CODE_BY_ID[gid]
    return GOOD_DISPLAY_NAMES.get(code, code)


def _digits(x: float, digits: int) -> str:
    """At most ``digits`` decimals; a positive amount too small for them is "0.001 미만", so 0 is only written for a real 0."""
    text = f"{x:,.{digits}f}"
    text = text.rstrip("0").rstrip(".") if digits else text
    return f"{10.0 ** -digits:.{digits}f} 미만" if x > 0.0 and text == "0" else text


def _n(x: float) -> str:
    """Small amounts keep their decimals: 1.406 of 4.5 is the whole story."""
    return _digits(x, 0 if x >= 100.0 else 3)


def _left(x: float) -> str:
    """What is left in a store: 5 - 4.5 - 0.5 may leave a 1e-16 that is no stock."""
    return _n(0.0 if 0.0 < x <= 1e-9 else x)


def _pct(x: float) -> str:
    """0 % is only written for a real zero."""
    return "1% 미만" if 0.0 < x < 0.01 else f"{x:.0%}"


def _ratio(x: float) -> float:
    """The short decimal that is stored as the same float32 (0.35 for 0.3499999940395355), else ``x``. For the look of a
    figure only: which side of 1 % or 95 % it lies on is decided by ``_reaches`` and ``_share_reaches``."""
    near = round(x, 5)
    return near if near > 0.0 and np.float32(near) == np.float32(x) else x


def _at_least(part: float, whole: float, limit: float) -> bool:
    """``part >= limit x whole`` in exact arithmetic on the amounts as written (4.275 is 95 % of 4.5, 4.2749999999999995 is
    not); a quotient would round once more."""
    part, whole = float(part), float(whole)
    if not (isfinite(part) and isfinite(whole)):
        return part >= limit * whole
    return Fraction(repr(part)) >= Fraction(repr(limit)) * Fraction(repr(whole))


def _pair(more: float, less: float) -> tuple[str, str]:
    """Two amounts with the fewest decimals (at most 6) that tell them apart; the same text twice when even 6 do not."""
    a, b = _n(more), _n(less)
    if a == b and more != less:
        for digits in range(1 if more >= 100.0 else 4, 7):
            a, b = _digits(more, digits), _digits(less, digits)
            if a != b:
                break
    return a, b


def _side(x: Fraction, line: Fraction) -> int:
    return (x > line) - (x < line)


def _amount(got: float, text: str, wholes: tuple[float, ...]) -> str:
    """``text`` for a received amount, unless rounding put it on or across the 1 % or 95 % line of one of ``wholes``
    (0.044999982 of 4.5 reads 0.045, which is 1 %): then the amount itself, or the fewest decimals that keep its side."""
    if not isfinite(got) or got <= 0.0 or "미만" in text or not all(isfinite(w) for w in wholes):
        return text
    real = Fraction(repr(float(got)))
    lines = [Fraction(repr(limit)) * Fraction(repr(float(w))) for w in wholes if w > 0.0 for limit in (ONE, FULL)]

    def true(shown: str) -> bool:
        x = Fraction(shown.replace(",", ""))
        return all(_side(x, line) == _side(real, line) for line in lines)

    if true(text):
        return text
    for digits in (9, *range(1 if got >= 100.0 else 4, 18)):
        shown = _digits(got, digits)
        if "미만" not in shown and true(shown) and (digits != 9 or Fraction(shown.replace(",", "")) == real):
            return shown
    return repr(float(got))


def _of(order: float, got: float, need: float = 0.0) -> str:
    """"주문 X 중 Y": two different amounts never look the same, however close; beyond 6 decimals it is said in words."""
    a, b = _pair(order, got)
    if a != b:
        b = _amount(got, b, (order, need))
    return f"주문 {a} 중 전량보다 0.000001 미만 모자라게" if a == b and got < order else f"주문 {a} 중 {b}"


def _input_slots(st, b: int) -> list[int]:
    return [k for k in range(st.bldg_in_good_ids.shape[1])
            if 0 <= int(st.bldg_in_good_ids[b, k]) < MARKET_GOOD_COUNT and float(st.bldg_in_qty_per_lvl[b, k]) > 0.0]


def _need(st, b: int, slots: list[int]) -> dict[int, float] | None:
    """What each input slot needed this week (per level x level x crew x heat rejection), or None when it is not known.
    Level and crew may move after production (stages 6 to 8); the week-end figures count only when they give back exactly
    the ratio stage 5 stored, so this is the engine's own figure and not an estimate."""
    got = float(st.bldg_min_input_ratio[b])
    if not 0.0 < got < 1.0:
        return None
    run = float(st.bldg_level[b]) * float(st.bldg_employment_ratio[b]) * float(st.bldg_efficiency[b])
    need = {k: float(st.bldg_in_qty_per_lvl[b, k]) * run for k in slots}
    if not need or min(need.values()) <= 0.0:
        return None
    back = min(float(st.bldg_alloc_in_qty[b, k]) / q for k, q in need.items())
    return need if np.float32(back) == np.float32(got) else None


def _reaches(st, b: int, slots: list[int], limit: float) -> bool | None:
    """Did plant ``b`` get at least ``limit`` of its inputs this week? The stored ratio answers it, except when it is the
    very float32 that ``limit`` is stored as (0.95 and 0.949999999 both become 0.949999988): then the amounts themselves
    do, and None is left when they are not known."""
    got = float(st.bldg_min_input_ratio[b])
    if got >= limit:
        return True
    if got != float(np.float32(limit)):
        return False
    need = _need(st, b, slots)
    if need is not None:
        return all(_at_least(float(st.bldg_alloc_in_qty[b, k]), q, limit) for k, q in need.items())
    if float(st.bldg_efficiency[b]) >= 1.0 and any(
            not _at_least(float(st.bldg_alloc_in_qty[b, k]), float(st.bldg_submitted_in_qty[b, k]), limit) for k in slots):
        return False  # an order is never above the need, so the share of the need was lower still
    return None


def _share_text(x: float, reaches_one: bool | None) -> str:
    """The share of a plant already known to be below ``FULL``: 94.98 % is "95% 미만", never plain "95%"."""
    if reaches_one is None:
        return "1% 경계"
    text = "1% 미만" if x > 0.0 and not reaches_one else _pct(_ratio(x))
    return "95% 미만" if text == f"{FULL:.0%}" else text


def _store(st, r: int, gid: int) -> float | None:
    """What is left at the week's end, or None for a good that has no store."""
    sp = gid - STOCKPILE_OFFSET
    return float(st.region_stockpile[r, sp]) if 0 <= sp < STOCKPILE_COUNT else None


def why_short(st, r: int, b: int, k: int) -> str:
    """CASH, STORE or BOTH when the finished week proves why slot ``k`` of plant ``b`` got less than it ordered."""
    gid = int(st.bldg_in_good_ids[b, k])
    left = _store(st, r, gid)
    if left is None:
        return UNKNOWN  # a market-wide good: the week keeps no figure that tells the market's supply from the money
    here = np.asarray(st.bldg_region_id) == r
    uses = np.asarray(st.bldg_in_good_ids) == gid
    support = uses & (here & (np.asarray(st.bldg_tier) <= TIER_LIFE_SUPPORT))[:, None]
    orders = float(st.bldg_submitted_in_qty[support].sum())
    taken = float(st.bldg_alloc_in_qty[support].sum())
    order, got = float(st.bldg_submitted_in_qty[b, k]), float(st.bldg_alloc_in_qty[b, k])
    if order <= 0.0 or orders <= 0.0:
        return UNKNOWN
    makes = (np.asarray(st.bldg_out_good_ids) == gid) & here[:, None]
    made = np.asarray(st.bldg_out_qty_per_lvl) * (np.asarray(st.bldg_level) * np.asarray(st.bldg_min_input_ratio))[:, None]
    least = max(0.0, left - float(made[makes].sum())) + taken  # the store the plants were served from: at least this
    paid_out = got < order * min(1.0, least / orders) - EPS * order
    other_use = float(st.tick_goods_consumed[gid]) - float(st.bldg_alloc_in_qty[uses].sum())
    slack = EPS * max(1.0, float(st.tick_goods_consumed[gid]))
    most = left + max(0.0, other_use) + slack
    # under the reserve, so nothing was exported; and the week's own ledger is there to bound the other uses
    bounded = other_use >= -slack and most < RESERVE * float(st.region_stockpile_max[r, gid - STOCKPILE_OFFSET])
    empty = bounded and most + taken < orders - EPS * orders
    if paid_out:
        return BOTH if empty else CASH
    if empty and got >= order * (most + taken) / orders - EPS * order - slack:
        return STORE  # it took everything it was offered
    return UNKNOWN


def _slot_text(st, b: int, k: int, need: dict[int, float] | None) -> str:
    return (f"{_good(int(st.bldg_in_good_ids[b, k]))} "
            f"{_of(float(st.bldg_submitted_in_qty[b, k]), float(st.bldg_alloc_in_qty[b, k]), (need or {}).get(k, 0.0))} 받음")


def _received(st, r: int, b: int, k: int, need: dict[int, float] | None) -> str:
    gid = int(st.bldg_in_good_ids[b, k])
    left, why = _store(st, r, gid), why_short(st, r, b, k)
    price = float(st.market_current_price[int(st.region_market_id[r]), gid])
    text = _slot_text(st, b, k, need)
    if why == CASH:
        text += f": 창고에는 있었지만 이번 주 구매용으로 잡아 둔 돈이 모자람(시장 값 ${price:,.0f})"
    elif why == STORE:
        text += ": 창고 재고가 주문보다 적었음"
    elif why == BOTH:
        text += f": 창고 재고도 이번 주 구매용으로 잡아 둔 돈도 모자람(시장 값 ${price:,.0f})"
    else:
        text += ": 재고가 모자랐는지 돈이 모자랐는지는 기록만으로 알 수 없음"
    return text + ("" if left is None else f", 주말 비축 {_left(left)}")


def _effect(st, b: int) -> str:
    """When this week's receipt is felt."""
    tier = int(st.bldg_tier[b])
    if tier == TIER_POWER:
        return " → 다음 주 발전이 줄어듦"
    if tier == TIER_RADIATOR:
        return " → 다음 주 방열이 줄어듦"
    outs = {int(g) for g in st.bldg_out_good_ids[b]}
    return " → 이번 주 산소·물 생산이 줄어듦" if outs & {LOCAL_GOOD_OFFSET + LOCAL_OXYGEN, LOCAL_GOOD_OFFSET + LOCAL_WATER} else ""


def _plant(st, b: int, r: int) -> str:
    if int(st.bldg_is_bankrupt[b]) != 0:
        return "파산으로 멈춤"
    if float(st.bldg_throttle[b]) <= 1e-6:
        return ""  # switched off on purpose
    if float(st.bldg_employment_ratio[b]) <= 0.0:
        return "일하는 사람이 없어 멈춤"
    got = float(st.bldg_min_input_ratio[b])
    slots = _input_slots(st, b)
    runs = _reaches(st, b, slots, FULL)
    if runs or not slots:
        return ""
    cash, wages = float(st.bldg_cash_reserve[b]), float(st.bldg_expected_wages[b])
    money = f"주말 시설 현금 ${cash:,.0f}(구매할 때의 돈과 다름), 주간 임금 ${wages:,.0f}"
    one = _reaches(st, b, slots, ONE)
    if got <= 0.0 and all(float(st.bldg_alloc_in_qty[b, k]) > 0.0 for k in slots):
        got = EPS  # received, but too little for the stored ratio: not a zero
    head = f"이번 주 투입 {_share_text(got, one)}{UNSURE if one is None else ''}{_effect(st, b)}"

    def stores() -> str:
        gids = [int(st.bldg_in_good_ids[b, k]) for k in slots]
        return ", ".join(_good(g) + ("" if _store(st, r, g) is None else f" 주말 비축 {_left(_store(st, r, g))}") for g in gids)

    ordered = {k: float(st.bldg_submitted_in_qty[b, k]) for k in slots}
    if sum(ordered.values()) <= 0.0:
        if wages <= 0.0:  # no crew was counted when the week's orders were made (e.g. a plant finished this week)
            return f"{head} — 이번 주 주문 없음({stores()}; {money})"
        return f"{head} — 주문할 때 임금을 떼고 나면 살 돈이 없어 주문하지 못함({stores()}; {money})"
    need = _need(st, b, slots)
    amounts = ", ".join(_slot_text(st, b, k, need) for k in slots)
    if runs is None:  # on the line itself: no side, and so no cause, can be named
        return f"이번 주 투입이 95% 가동 기준의 경계{UNSURE} — {amounts} ({money})"
    less = _less_than_needed(st, b, slots, ordered)
    late = [k for k in slots if not _at_least(float(st.bldg_alloc_in_qty[b, k]), ordered[k], FULL)]
    if not late:  # at least 95 % of the order came and less than 95 % of the need: it ordered too little
        return f"{head} — 돈이 모자라 필요한 양보다 적게 주문({amounts}{less}; {stores()}; {money})"
    return f"{head} — {'; '.join(_received(st, r, b, k, need) for k in late)}{less} ({money})"


def _less_than_needed(st, b: int, slots: list[int], ordered: dict[int, float]) -> str:
    """The need beside an order that was cut below it (only lack of money does that); empty when it was not or is not known."""
    parts = []
    for k, need in (_need(st, b, slots) or {}).items():
        if ordered[k] < need:
            a, o = _pair(need, ordered[k])
            parts.append(f"{_good(int(st.bldg_in_good_ids[b, k]))} 필요량 " + (a if a != o else f"{a}(주문보다 0.000001 미만 많음)"))
    return ", " + ", ".join(parts) if parts else ""


def _ran(st, b: int) -> bool:
    """Plant ``b`` had its level, its crew and heat rejection when the generation was made (stage 2; none of them moves before
    stage 6), so only its inputs could stop it. A receipt alone proves the level and the crew: support plants order without
    looking at the heat rejection (stage 3), which is this week's own figure in ``bldg_efficiency``."""
    return float(st.bldg_efficiency[b]) > 0.0 and (float(st.bldg_alloc_in_qty[b].sum()) > 0.0 or (
        float(st.bldg_min_input_ratio[b]) <= 0.0 and float(st.bldg_expected_wages[b]) > 0.0))


def _heat_rejection(st, plants: list[int]) -> float | None:
    """The share of their waste heat the base could reject this week, one figure for all its power plants (stage 2); None
    when no plant was there to be counted (a plant finished this week still holds a 0 that means nothing)."""
    return next((float(st.bldg_efficiency[b]) for b in plants
                 if float(st.bldg_expected_wages[b]) > 0.0 or float(st.bldg_submitted_in_qty[b].sum()) > 0.0), None)


def _fuel_this_week(st, plants: list[int]) -> str:
    """What the power plants received this week, for next week; "as ordered" only when every order came in full. Empty when
    nothing was ordered or a plant's own line already gives the amounts."""
    if any(int(st.bldg_is_bankrupt[b]) != 0 or not _reaches(st, b, _input_slots(st, b), FULL) for b in plants):
        return ""
    orders = [(int(st.bldg_in_good_ids[b, k]), float(st.bldg_submitted_in_qty[b, k]), float(st.bldg_alloc_in_qty[b, k]))
              for b in plants for k in _input_slots(st, b) if float(st.bldg_submitted_in_qty[b, k]) > 0.0]
    if not orders:
        return ""
    if all(got == order for _g, order, got in orders):
        return "이번 주에는 주문대로 받아 다음 주 발전에 쓰임"
    return "이번 주 " + ", ".join(f"{_good(g)} {_of(order, got)} 받음" for g, order, got in orders) + "(다음 주 발전에 쓰임)"


def _capacity_run(st, b: int, slots: list[int]) -> float | None:
    """Level x crew x heat rejection of this week, as stage 5 used it: the need itself where it is known (``_need``), else
    ``received / (need per level x input ratio)``. The order must not stand in for it: this week's cash cuts the order, and would then move last week's figure. None when
    nothing was received, or when a full ratio only bounds it (heat rejection below 1)."""
    need = _need(st, b, slots)
    if need is not None:
        return need[slots[0]] / float(st.bldg_in_qty_per_lvl[b, slots[0]])
    ratio = float(st.bldg_min_input_ratio[b])
    if ratio <= 0.0 or (ratio >= 1.0 and float(st.bldg_efficiency[b]) < 1.0):
        return None
    return min(float(st.bldg_alloc_in_qty[b, k]) / float(st.bldg_in_qty_per_lvl[b, k]) for k in slots) / ratio


def _capacity(st, b: int) -> float:
    cap = float(st.bldg_power_cap_per_lvl[b])
    return cap * float(st.region_solar_flux[int(st.bldg_region_id[b])]) if float(st.bldg_heat_gen_per_lvl[b]) <= 0.0 else cap


def last_week_input(st, plants: list[int], made: float) -> float | None:
    """The share of the inputs the base's power plants got the week before, read back from this week's generation
    (generation = capacity x level x crew x heat rejection x last week's share), or None when the finished week does not
    prove it. It uses nothing that this week's order, cash, price or store can move, except to end up as None."""
    if not plants or float(st.region_power_override[int(st.bldg_region_id[plants[0]])]) >= 0.0:
        return None
    ran = [b for b in plants if _capacity(st, b) > 0.0 and _ran(st, b)]
    if made <= 0.0:  # a plant that could run made nothing: it had received nothing
        return 0.0 if any(_input_slots(st, b) for b in ran) else None
    full = 0.0
    for b in plants:
        slots = _input_slots(st, b)
        if not slots:
            return None  # a plant without inputs: its part of the generation is not recorded apart
        if b not in ran:
            if float(st.bldg_min_input_ratio[b]) <= 0.0 and int(st.bldg_is_bankrupt[b]) == 0:
                return None  # finished or staffed only after the week's orders: no trace of what it did
            continue
        run = _capacity_run(st, b, slots)
        if run is None:
            return None
        full += _capacity(st, b) * run
    return min(1.0, made / full) if full > 0.0 else None


def _share_reaches(st, plants: list[int], share: float, limit: float) -> bool | None:
    """The same question for last week, of which only the stored float32 is left (inside this week's generation): None when
    ``limit`` lies within what the stored figures can be off by."""
    if share <= 0.0:
        return False
    off = HALF_ULP * (1.0 + (len(plants) > 1)  # last week's ratio
                      + any(float(st.bldg_efficiency[b]) < 1.0 for b in plants)  # this week's heat rejection
                      + any(0.0 < float(st.bldg_min_input_ratio[b]) < 1.0 and _need(st, b, _input_slots(st, b)) is None
                            for b in plants))  # this week's ratio, where the need is not known
    return None if abs(share - limit) <= off * limit else share > limit


def _power_line(st, r: int) -> str:
    """This week's generation, when last week's inputs held it down or the base was short of power."""
    plants = [b for b in np.flatnonzero((np.asarray(st.bldg_region_id) == r) & (np.asarray(st.bldg_tier) == TIER_POWER)
                                        & (np.asarray(st.bldg_level) > 0)).tolist()
              if float(st.bldg_throttle[b]) > 1e-6
              and (int(st.bldg_is_bankrupt[b]) == 0 or float(st.bldg_expected_wages[b]) > 0.0)]  # bankrupt only since stage 7: it ran
    made, need, _price, short = (float(x) for x in st.region_local_goods[r, LOCAL_ELECTRICITY])
    share, heat = last_week_input(st, plants, made), _heat_rejection(st, plants)
    runs = None if share is None else _share_reaches(st, plants, share, FULL)
    low, edge = share is not None and runs is False, share is not None and runs is None
    if not (low or edge or short > 0.0 or (share is None and _below_size(st, plants, made))):
        return ""
    why = []
    if low:
        one = _share_reaches(st, plants, share, ONE)
        text = _share_text(share, one)
        why.append(f"지난주 투입이 {'평균 ' if len(plants) > 1 else ''}{text}{'이었' if text.endswith('미만') else '였'}기 때문"
                   + (UNSURE if one is None else "") + ". 발전은 지난주에 받은 물자로 돌아감")
    if edge:
        why.append("지난주 투입이 95% 가동 기준의 경계였음" + UNSURE)
    if heat is not None and heat < FULL:  # this week's own reason, kept apart from last week's fuel
        why.append(f"이번 주 방열이 발전소에 필요한 양의 {_pct(heat)}{'이었' if 0.0 < heat < 0.01 else '였'}음")
        if share is None:
            why.append("지난주 투입은 이번 주 기록만으로 알 수 없음")
    if not why:
        why.append("발전은 시설 규모, 인력, 햇빛, 방열, 지난주 투입으로 정해지며 어느 쪽인지는 기록만으로 알 수 없음")
    elif fuel := _fuel_this_week(st, plants):
        why.append(fuel)
    return f"이번 주 발전 {_n(made)}" + (f", 수요 {_n(need)}에 모자람" if short > 0.0 else "") + f" — {', '.join(why)}"


def _below_size(st, plants: list[int], made: float) -> bool:
    """Less was generated than plants of the week-end size and crew can: worth a line, but no proof of a cause."""
    return bool(plants) and all(_input_slots(st, b) for b in plants) and made < FULL * sum(
        _capacity(st, b) * float(st.bldg_level[b]) * float(st.bldg_employment_ratio[b]) for b in plants)


def base_lines(st, r: int) -> tuple[str, ...]:
    """What held the support plants of region ``r`` down in the finished week: first its generation, then one line per plant
    whose own inputs ran short, in building order; empty when nothing is wrong."""
    if int(st.region_has_atmosphere[r]) != 0 or int(st.current_week) <= 0:
        return ()
    power = _power_line(st, r)
    out = [power] if power else []
    for b in range(st.bldg_id.shape[0]):
        if int(st.bldg_region_id[b]) != r or int(st.bldg_tier[b]) > TIER_LIFE_SUPPORT or int(st.bldg_level[b]) <= 0:
            continue
        why = _plant(st, b, r)
        if why:
            name = st.bldg_display_names[b] if b < len(st.bldg_display_names) else f"시설 {b}"
            out.append(f"{name}: {why}")
    return tuple(out)
