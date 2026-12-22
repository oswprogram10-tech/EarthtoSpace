"""Why a space base's heat-rejection, power or life-support plant ran below full last week (read only).

A dying base looked the same whatever killed it. Two real cases (2035, Neo Bennu): the reactor stood beside 809 fuel and
ordered none because its cash only covered the wages; and the ice store was empty while the plant had plenty of cash. These
lines only tell such cases apart from the finished week's own figures. No rule, order, payment or saved value is touched."""

from __future__ import annotations

from game.core.constants import (
    GOOD_CODE_BY_ID,
    GOOD_DISPLAY_NAMES,
    MARKET_GOOD_COUNT,
    STOCKPILE_COUNT,
    STOCKPILE_OFFSET,
    TIER_LIFE_SUPPORT,
)

FULL = 0.95  # above this share of the week's inputs the plant counts as running


def _good(gid: int) -> str:
    code = GOOD_CODE_BY_ID[gid]
    return GOOD_DISPLAY_NAMES.get(code, code)


def _plant(st, b: int, r: int) -> str:
    if int(st.bldg_is_bankrupt[b]) != 0:
        return "파산으로 멈춤"
    if float(st.bldg_throttle[b]) <= 1e-6:
        return ""  # switched off on purpose
    if float(st.bldg_employment_ratio[b]) <= 0.0:
        return "일하는 사람이 없어 멈춤"
    got = float(st.bldg_min_input_ratio[b])
    if got >= FULL:
        return ""
    slots = [k for k in range(st.bldg_in_good_ids.shape[1])
             if 0 <= int(st.bldg_in_good_ids[b, k]) < MARKET_GOOD_COUNT and float(st.bldg_in_qty_per_lvl[b, k]) > 0.0]
    if not slots:
        return ""
    cash, wages = float(st.bldg_cash_reserve[b]), float(st.bldg_expected_wages[b])
    money = f"시설 현금 ${cash:,.0f}, 주간 임금 ${wages:,.0f}"

    def stock(k: int) -> float | None:
        sp = int(st.bldg_in_good_ids[b, k]) - STOCKPILE_OFFSET
        return float(st.region_stockpile[r, sp]) if 0 <= sp < STOCKPILE_COUNT else None

    def named(ks) -> str:
        return ", ".join(_good(int(st.bldg_in_good_ids[b, k])) + ("" if stock(k) is None else f" 비축 {stock(k):,.0f}") for k in ks)

    ordered = {k: float(st.bldg_submitted_in_qty[b, k]) for k in slots}
    if sum(ordered.values()) <= 0.0:
        return f"투입 {got:.0%} — 임금을 떼고 나면 살 돈이 없어 주문하지 못함({named(slots)}; {money})"
    late = [k for k in slots if float(st.bldg_alloc_in_qty[b, k]) < FULL * ordered[k]]
    if not late:  # everything it ordered came, so it ordered too little
        return f"투입 {got:.0%} — 돈이 모자라 필요한 양보다 적게 주문({named(slots)}; {money})"
    empty = [k for k in late if stock(k) is not None and stock(k) < ordered[k]]
    if empty:
        return f"투입 {got:.0%} — 창고에 물자가 모자람({named(empty)}; {money})"
    return f"투입 {got:.0%} — 주문한 만큼 받지 못함: 값이 오르거나 시장 물량이 모자람({named(late)}; {money})"


def base_lines(st, r: int) -> tuple[str, ...]:
    """One line per support plant of region ``r`` that ran short, in building order; empty when nothing is wrong."""
    if int(st.region_has_atmosphere[r]) != 0 or int(st.current_week) <= 0:
        return ()
    out = []
    for b in range(st.bldg_id.shape[0]):
        if int(st.bldg_region_id[b]) != r or int(st.bldg_tier[b]) > TIER_LIFE_SUPPORT or int(st.bldg_level[b]) <= 0:
            continue
        why = _plant(st, b, r)
        if why:
            name = st.bldg_display_names[b] if b < len(st.bldg_display_names) else f"시설 {b}"
            out.append(f"{name}: {why}")
    return tuple(out)
