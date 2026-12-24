"""Stage 7: Accounting, single-owner dividend distribution, and conservation invariants."""

from __future__ import annotations

import numpy as np
from numba import njit, prange

from game.core.constants import (
    GENERAL_GOOD_END,
    GOOD_CODE_BY_ID,
    GOOD_COUNT,
    LOCAL_GOOD_OFFSET,
    OWNER_CORP,
    OWNER_COUNTRY,
    OWNER_POP,
    PROFESSION_COUNT,
    PROF_UNEMPLOYED,
    TIER_LIFE_SUPPORT,
    TIER_POWER,
    TIER_RADIATOR,
)
from game.core.indexes import SpatialIndex
from game.core.state import SimState
from game.population import income_ledger as IL

# TODO(balance): public spending (government transfers to pops, HANDOFF §2 #1).
# Weeks of the country's own infrastructure upkeep the treasury always keeps back.
PUBLIC_RESERVE_WEEKS = 26.0
# Share of the treasury above that reserve the government may spend in one week.
PUBLIC_SPEND_RATE = 0.05
# Pops are topped up to this many weeks of their basket cost; richer pops get nothing.
PUBLIC_CASH_TARGET_WEEKS = 4.0

# TODO(balance): money recirculation (HANDOFF §2 #17). Space pops earn wages from treasury-paid utility
# contracts but have little to buy, and the 30% dividend withholding only leaves the investment pool for
# AI construction, so both piled up (AI off 1,000w: 75.6M and 80.6M) while Earth pops ran out of cash.
# Space-pop savings above this many weeks of basket cost are levied back to the region owner's treasury
# (Earth pops spend their cash on Earth markets and are left alone)...
SAVINGS_CAP_WEEKS = 52.0
# ...at this share of the excess per week.
SAVINGS_LEVY_RATE = 0.05
# Investment pool kept for construction deposits; the excess returns to the treasury at the same rate.
INVESTMENT_POOL_KEEP = 250000.0

# TODO(balance): a plant whose cash is below this share of its largest reserve is short of cash: wages are cut
# sooner and faster, and a space plant does not raise them.
LOW_CASH_BUFFER_SHARE = 0.25


@njit(fastmath=False, nogil=True, cache=True)
def space_upkeep_contract_value(
    b: int,
    r: int,
    tier: int,
    eff: float,
    bldg_level: np.ndarray,
    bldg_employment_ratio: np.ndarray,
    bldg_out_good_ids: np.ndarray,
    bldg_out_qty_per_lvl: np.ndarray,
    region_local_goods: np.ndarray,
) -> float:
    """Weekly treasury contract for a space utility building (radiator/power/life support)."""
    svc_val = 0.0
    for slot in range(4):
        ogid = int(bldg_out_good_ids[b, slot])
        if ogid >= LOCAL_GOOD_OFFSET:
            lg_idx = ogid - LOCAL_GOOD_OFFSET
            svc_val += (
                bldg_out_qty_per_lvl[b, slot]
                * float(bldg_level[b])
                * float(bldg_employment_ratio[b])
                * eff
                * 0.25
                * region_local_goods[r, lg_idx, 2]
            )
    if tier == TIER_RADIATOR or tier == TIER_POWER:
        svc_val = max(svc_val, float(bldg_level[b]) * 1200.0 * eff)
    return svc_val


@njit(fastmath=False, nogil=True, cache=True)
def earth_grid_contract_value(b: int, eff: float, bldg_level: np.ndarray, bldg_employment_ratio: np.ndarray) -> float:
    """Weekly national power-grid contract for an Earth power plant."""
    return float(bldg_level[b]) * 1200.0 * eff * min(1.0, float(bldg_employment_ratio[b]))


@njit(fastmath=False, nogil=True, cache=True)
def _public_spending_serial(
    n_regions: int,
    n_buildings: int,
    n_pops: int,
    n_countries: int,
    region_owner_country_id: np.ndarray,
    region_has_atmosphere: np.ndarray,
    region_local_goods: np.ndarray,
    bldg_region_id: np.ndarray,
    bldg_tier: np.ndarray,
    bldg_level: np.ndarray,
    bldg_is_bankrupt: np.ndarray,
    bldg_efficiency: np.ndarray,
    bldg_employment_ratio: np.ndarray,
    bldg_out_good_ids: np.ndarray,
    bldg_out_qty_per_lvl: np.ndarray,
    pop_region_id: np.ndarray,
    pop_size: np.ndarray,
    pop_cash: np.ndarray,
    pop_basket_target_cost: np.ndarray,
    country_treasury: np.ndarray,
    country_public_spent: np.ndarray,
    paid_pop: np.ndarray,
) -> None:
    """Government transfers: Country.treasury -> pops short of cash for their basket (closed money flow)."""
    # 1) Weekly infrastructure upkeep each treasury must keep funding (same formulas as stage 4 §3b)
    upkeep = np.zeros(n_countries, dtype=np.float64)
    for b in range(n_buildings):
        if bldg_is_bankrupt[b] != 0 or bldg_level[b] <= 0:
            continue
        r = bldg_region_id[b]
        c = region_owner_country_id[r]
        if c < 0 or c >= n_countries:
            continue
        eff = float(bldg_efficiency[b])
        if eff <= 0.0:
            continue
        tier = bldg_tier[b]
        if region_has_atmosphere[r] == 0:
            if tier == TIER_RADIATOR or tier == TIER_POWER or tier == TIER_LIFE_SUPPORT:
                upkeep[c] += space_upkeep_contract_value(
                    b, r, tier, eff, bldg_level, bldg_employment_ratio,
                    bldg_out_good_ids, bldg_out_qty_per_lvl, region_local_goods,
                )
        elif tier == TIER_POWER:
            upkeep[c] += earth_grid_contract_value(b, eff, bldg_level, bldg_employment_ratio)

    # 2) Cash shortfall of each pop against PUBLIC_CASH_TARGET_WEEKS of its basket cost
    need_sum = np.zeros(n_countries, dtype=np.float64)
    for p in range(n_pops):
        if pop_size[p] <= 0:
            continue
        c = region_owner_country_id[pop_region_id[p]]
        if c < 0 or c >= n_countries:
            continue
        need = PUBLIC_CASH_TARGET_WEEKS * pop_basket_target_cost[p] - pop_cash[p]
        if need > 0.0:
            need_sum[c] += need

    # 3) Budget = share of the treasury above the upkeep reserve, capped by total need
    pay_frac = np.zeros(n_countries, dtype=np.float64)
    for c in range(n_countries):
        country_public_spent[c] = 0.0
        if need_sum[c] <= 0.0:
            continue
        surplus = country_treasury[c] - PUBLIC_RESERVE_WEEKS * upkeep[c]
        if surplus <= 0.0:
            continue
        budget = min(PUBLIC_SPEND_RATE * surplus, need_sum[c])
        pay_frac[c] = budget / need_sum[c]

    # 4) Pay pops in index order; the treasury is debited exactly what was paid
    for p in range(n_pops):
        if pop_size[p] <= 0:
            continue
        c = region_owner_country_id[pop_region_id[p]]
        if c < 0 or c >= n_countries or pay_frac[c] <= 0.0:
            continue
        need = PUBLIC_CASH_TARGET_WEEKS * pop_basket_target_cost[p] - pop_cash[p]
        if need <= 0.0:
            continue
        pay = need * pay_frac[c]
        pop_cash[p] += pay
        country_treasury[c] -= pay
        country_public_spent[c] += pay
        paid_pop[p] = pay


@njit(fastmath=False, nogil=True, cache=True)
def _recirculate_savings_serial(
    n_pops: int,
    n_countries: int,
    region_owner_country_id: np.ndarray,
    region_has_atmosphere: np.ndarray,
    pop_region_id: np.ndarray,
    pop_size: np.ndarray,
    pop_cash: np.ndarray,
    pop_basket_target_cost: np.ndarray,
    country_investment_pool: np.ndarray,
    country_treasury: np.ndarray,
    levied: np.ndarray,
    levied_pop: np.ndarray,
    pool_returned: np.ndarray,
) -> None:
    for p in range(n_pops):
        if pop_size[p] <= 0 or region_has_atmosphere[pop_region_id[p]] != 0:
            continue
        cap = SAVINGS_CAP_WEEKS * max(0.0, pop_basket_target_cost[p])
        excess = pop_cash[p] - cap
        if excess <= 0.0:
            continue
        c = region_owner_country_id[pop_region_id[p]]
        if c < 0 or c >= n_countries:
            continue
        amt = SAVINGS_LEVY_RATE * excess
        pop_cash[p] -= amt
        country_treasury[c] += amt
        levied[c] += amt
        levied_pop[p] = amt
    for c in range(n_countries):
        excess_pool = country_investment_pool[c] - INVESTMENT_POOL_KEEP
        if excess_pool > 0.0:
            amt = SAVINGS_LEVY_RATE * excess_pool
            country_investment_pool[c] -= amt
            country_treasury[c] += amt
            levied[c] += amt
            pool_returned[c] = amt


def stage7_recirculate_savings(state: SimState) -> np.ndarray:
    """Stage 7a: return idle space-pop savings and investment-pool overflow to the treasury (money conserved)."""
    n_countries = int(state.country_treasury.shape[0])
    levied = np.zeros(n_countries, dtype=np.float64)
    n_p = int(state.pop_id.shape[0])
    levied_pop = np.zeros(n_p, dtype=np.float64)
    pool_returned = np.zeros(n_countries, dtype=np.float64)
    _recirculate_savings_serial(
        int(state.pop_id.shape[0]),
        n_countries,
        state.region_owner_country_id,
        state.region_has_atmosphere,
        state.pop_region_id,
        state.pop_size,
        state.pop_cash,
        state.pop_basket_target_cost,
        state.country_investment_pool,
        state.country_treasury,
        levied,
        levied_pop,
        pool_returned,
    )
    led = IL.current(state)
    if led is not None:
        p = np.nonzero(levied_pop)[0]
        led.add(IL.SAVINGS_LEVY, IL.ENT_POP, p, IL.ENT_COUNTRY,
                state.region_owner_country_id[state.pop_region_id[p]], levied_pop[p])
        c = np.nonzero(pool_returned)[0]
        led.add(IL.POOL_RETURN, IL.ENT_INVEST_POOL, c, IL.ENT_COUNTRY, c, pool_returned[c])
    return levied


def stage7_public_spending(state: SimState) -> np.ndarray:
    """Stage 7b: government transfers to pops; returns this week's spending per country."""
    n_countries = int(state.country_treasury.shape[0])
    spent = np.zeros(n_countries, dtype=np.float64)
    paid_pop = np.zeros(int(state.pop_id.shape[0]), dtype=np.float64)
    _public_spending_serial(
        int(state.region_id.shape[0]),
        int(state.bldg_id.shape[0]),
        int(state.pop_id.shape[0]),
        n_countries,
        state.region_owner_country_id,
        state.region_has_atmosphere,
        state.region_local_goods,
        state.bldg_region_id,
        state.bldg_tier,
        state.bldg_level,
        state.bldg_is_bankrupt,
        state.bldg_efficiency,
        state.bldg_employment_ratio,
        state.bldg_out_good_ids,
        state.bldg_out_qty_per_lvl,
        state.pop_region_id,
        state.pop_size,
        state.pop_cash,
        state.pop_basket_target_cost,
        state.country_treasury,
        spent,
        paid_pop,
    )
    led = IL.current(state)
    if led is not None:
        p = np.nonzero(paid_pop)[0]
        led.add(IL.PUBLIC_TRANSFER, IL.ENT_COUNTRY, state.region_owner_country_id[state.pop_region_id[p]],
                IL.ENT_POP, p, paid_pop[p])
    return spent


@njit(fastmath=False, nogil=True, parallel=True, cache=True)
def _stage7_compute_pnl_parallel(
    n_buildings: int,
    bldg_region_id: np.ndarray,
    region_has_atmosphere: np.ndarray,
    region_owner_country_id: np.ndarray,
    country_tax_level: np.ndarray,
    bldg_cash_reserve: np.ndarray,
    bldg_max_reserve: np.ndarray,
    bldg_revenue: np.ndarray,
    bldg_input_cost: np.ndarray,
    bldg_wage_rate: np.ndarray,
    bldg_employment_ratio: np.ndarray,
    bldg_job_slots: np.ndarray,
    bldg_employed_by_prof: np.ndarray,
    bldg_wages_paid: np.ndarray,
    bldg_taxes_paid: np.ndarray,
    bldg_dividend_out: np.ndarray,
    bldg_is_bankrupt: np.ndarray,
    bldg_deficit_streak: np.ndarray,
    bldg_insolvent_streak: np.ndarray,
    bldg_level: np.ndarray,
    bldg_throttle: np.ndarray,
    bldg_min_input_ratio: np.ndarray,
    bldg_prev_tick_actual_output: np.ndarray,
    bldg_lost_out: np.ndarray,
    week_start_cash: np.ndarray,
) -> None:
    """Parallel per-building PnL, reserve retention, and bankruptcy state transitions."""
    for b in prange(n_buildings):
        # Planned suspension / unbuilt facility: do not mark bankrupt or pay phantom wages
        if bldg_level[b] <= 0 or float(bldg_throttle[b]) <= 1e-6:
            bldg_wages_paid[b] = 0.0
            bldg_taxes_paid[b] = 0.0
            bldg_dividend_out[b] = 0.0
            bldg_deficit_streak[b] = 0
            bldg_insolvent_streak[b] = 0
            continue

        # Already bankrupt: remains closed with zero workforce & zero carryover output
        if bldg_is_bankrupt[b] != 0:
            for p in range(PROFESSION_COUNT):
                bldg_employed_by_prof[b, p] = 0
            bldg_employment_ratio[b] = np.float32(0.0)
            for slot in range(4):
                bldg_lost_out[b, slot] = bldg_prev_tick_actual_output[b, slot]
                bldg_prev_tick_actual_output[b, slot] = 0.0
            bldg_wages_paid[b] = 0.0
            bldg_taxes_paid[b] = 0.0
            bldg_dividend_out[b] = 0.0
            continue

        # A space plant short of cash at the start of the week does not bid wages up: people cannot commute to a base,
        # so a job nobody there can fill only drained the plant until it could not buy its fuel
        # (docs/colony_longrun_collapse_r1_report.md). Earth plants keep the old rule. The balance is the one before this
        # week's purchases (R3): stages 3 and 4 have already paid for the inputs out of bldg_cash_reserve by now.
        hold_wage = (
            region_has_atmosphere[bldg_region_id[b]] == 0
            and bldg_max_reserve[b] > 0.0
            and week_start_cash[b] < LOW_CASH_BUFFER_SHARE * bldg_max_reserve[b]
        )

        # Credit revenue to building cash reserve
        bldg_cash_reserve[b] += bldg_revenue[b]

        total_emp = 0
        total_slots = 0
        for p in range(PROFESSION_COUNT):
            total_emp += bldg_employed_by_prof[b, p]
            total_slots += bldg_job_slots[b, p]

        wages_due = float(total_emp) * bldg_wage_rate[b]
        # Pay wages capped by available cashReserve
        wages_paid = min(wages_due, max(0.0, bldg_cash_reserve[b]))
        bldg_cash_reserve[b] -= wages_paid
        bldg_wages_paid[b] = wages_paid

        net_before_tax = bldg_revenue[b] - bldg_input_cost[b] - wages_paid
        c_idx = region_owner_country_id[bldg_region_id[b]]
        t_lvl = int(country_tax_level[c_idx]) if 0 <= c_idx < country_tax_level.shape[0] else 2
        tax_rate = 0.05 * float(max(1, min(5, t_lvl)))
        tax_due = 0.0
        if net_before_tax > 0.0:
            tax_due = tax_rate * net_before_tax
        taxes_paid = min(tax_due, max(0.0, bldg_cash_reserve[b]))
        bldg_cash_reserve[b] -= taxes_paid
        bldg_taxes_paid[b] = taxes_paid

        net_profit = net_before_tax - taxes_paid
        dividend = 0.0

        # Require full wage coverage and positive profit to break deficit streak
        unpaid_wage_shortfall = wages_due > 1e-9 and wages_paid < wages_due * 0.99
        if net_profit > 0.0 and not unpaid_wage_shortfall:
            bldg_deficit_streak[b] = 0
            bldg_insolvent_streak[b] = 0
            retained = 0.0
            if bldg_cash_reserve[b] < bldg_max_reserve[b]:
                retained = min(0.50 * net_profit, bldg_max_reserve[b] - bldg_cash_reserve[b])
            # Dividend cannot exceed cashReserve beyond retained buffer
            avail_for_div = max(0.0, bldg_cash_reserve[b] - retained)
            dividend = min(net_profit - retained, avail_for_div)
            bldg_cash_reserve[b] -= dividend
            if float(bldg_employment_ratio[b]) < 1.0 and not hold_wage:
                bldg_wage_rate[b] *= 1.02
            bldg_is_bankrupt[b] = 0
        else:
            # Operating deficit check
            bldg_deficit_streak[b] += 1
            if bldg_cash_reserve[b] > 1e-9:
                # Cash-buffered temporary deficit: never trigger insolvency while solvent;
                # trim wage rate once streak persists or reserve buffer falls low.
                bldg_insolvent_streak[b] = 0
                low_buf = bldg_max_reserve[b] > 0.0 and bldg_cash_reserve[b] < LOW_CASH_BUFFER_SHARE * bldg_max_reserve[b]
                if bldg_deficit_streak[b] >= 4 or (low_buf and bldg_deficit_streak[b] >= 2):
                    w_decay = 0.96 if low_buf else 0.98
                    bldg_wage_rate[b] = max(0.1, bldg_wage_rate[b] * w_decay)
            else:
                bldg_cash_reserve[b] = 0.0
                bldg_wage_rate[b] = max(0.1, bldg_wage_rate[b] * 0.85)
                if total_emp > 0:
                    new_emp_total = 0
                    for p in range(PROFESSION_COUNT):
                        cur = bldg_employed_by_prof[b, p]
                        if cur > 0:
                            cut = max(1, int(cur * 0.06))
                            nxt = max(0, cur - cut)
                            bldg_employed_by_prof[b, p] = nxt
                            new_emp_total += nxt
                    if total_slots > 0:
                        bldg_employment_ratio[b] = np.float32(float(new_emp_total) / float(total_slots))
                # Sustained insolvency after cash depletion
                bldg_insolvent_streak[b] += 1
                wage_insolvent = wages_due > 1e-9 and wages_paid < wages_due * 0.5 and bldg_insolvent_streak[b] >= 8
                operational_collapse = bldg_insolvent_streak[b] >= 12 and (
                    total_emp == 0
                    or float(bldg_min_input_ratio[b]) < 0.10
                    or bldg_revenue[b] < 0.5 * (wages_due + bldg_input_cost[b])
                )
                if wage_insolvent or operational_collapse:
                    bldg_is_bankrupt[b] = 1
                    for p in range(PROFESSION_COUNT):
                        bldg_employed_by_prof[b, p] = 0
                    bldg_employment_ratio[b] = np.float32(0.0)
                    for slot in range(4):
                        bldg_lost_out[b, slot] = bldg_prev_tick_actual_output[b, slot]
                        bldg_prev_tick_actual_output[b, slot] = 0.0

        bldg_dividend_out[b] = dividend


@njit(fastmath=False, nogil=True, cache=True)
def _stage7_distribute_transfers_serial(
    n_regions: int,
    n_buildings: int,
    n_pops: int,
    region_owner_country_id: np.ndarray,
    bldg_region_id: np.ndarray,
    bldg_owner_entity_id: np.ndarray,
    bldg_wages_paid: np.ndarray,
    bldg_taxes_paid: np.ndarray,
    bldg_dividend_out: np.ndarray,
    bldg_cash_reserve: np.ndarray,
    pop_region_id: np.ndarray,
    pop_profession: np.ndarray,
    pop_size: np.ndarray,
    pop_cash: np.ndarray,
    country_treasury: np.ndarray,
    country_investment_pool: np.ndarray,
    corp_hq_country_id: np.ndarray,
    corp_capital: np.ndarray,
    bldg_out_good_ids: np.ndarray,
    bldg_lost_out: np.ndarray,
    tick_goods_lost: np.ndarray,
    reg_bldg_ptr: np.ndarray,
    reg_bldg_idx: np.ndarray,
    reg_pop_ptr: np.ndarray,
    reg_pop_idx: np.ndarray,
) -> None:
    """Strictly serial RegionNode.id barrier distributing wages, taxes, and ownerEntityId dividends."""
    for r in range(n_regions):
        r_owner = region_owner_country_id[r]

        # Compute total employed population in region r for wage distribution
        reg_worker_pop = 0.0
        for _ix_p in range(reg_pop_ptr[r], reg_pop_ptr[r + 1]):  # M4-0 CSR: same members, same order
            p = reg_pop_idx[_ix_p]
            if pop_region_id[p] == r and pop_size[p] > 0 and pop_profession[p] != PROF_UNEMPLOYED:
                reg_worker_pop += float(pop_size[p])

        reg_wages = 0.0
        for _ix_b in range(reg_bldg_ptr[r], reg_bldg_ptr[r + 1]):  # M4-0 CSR: same members, same order
            b = reg_bldg_idx[_ix_b]
            if bldg_region_id[b] != r:
                continue

            # Taxes -> Country.treasury
            tax = bldg_taxes_paid[b]
            if tax > 0.0:
                country_treasury[r_owner] += tax

            # Account for liquidated general-good output on bankruptcy strictly in RegionNode.id serial order
            for slot in range(4):
                lq = bldg_lost_out[b, slot]
                if lq > 0.0:
                    ogid = int(bldg_out_good_ids[b, slot])
                    if 0 <= ogid < GENERAL_GOOD_END:
                        tick_goods_lost[ogid] += lq

            # Collect wages for region pops (or fallback to owner country if 0 pops)
            w = bldg_wages_paid[b]
            if w > 0.0:
                if reg_worker_pop > 0.0:
                    reg_wages += w
                else:
                    country_treasury[r_owner] += w

            # Single-owner dividend payout
            div = bldg_dividend_out[b]
            if div > 0.0:
                oeid = bldg_owner_entity_id[b]
                etype = int((oeid >> np.int64(56)) & np.int64(0xFF))
                eidx = int(oeid & np.int64(0xFFFFFFFF))
                if etype == OWNER_COUNTRY and 0 <= eidx < country_treasury.shape[0]:
                    country_treasury[eidx] += div
                elif etype == OWNER_POP and 0 <= eidx < pop_cash.shape[0]:
                    # 30% mandatory withholding into Country.investmentPool (P0 Spec 1 §3.2 Stage 7)
                    inv = 0.30 * div
                    pop_cash[eidx] += div - inv
                    p_country = region_owner_country_id[pop_region_id[eidx]]
                    country_investment_pool[p_country] += inv
                elif etype == OWNER_CORP and 0 <= eidx < corp_capital.shape[0]:
                    corp_capital[eidx] += div
                else:
                    bldg_cash_reserve[b] += div

        # Distribute region wages to employed pops proportionally to pop_size
        if reg_wages > 0.0 and reg_worker_pop > 0.0:
            for _ix_p in range(reg_pop_ptr[r], reg_pop_ptr[r + 1]):  # M4-0 CSR: same members, same order
                p = reg_pop_idx[_ix_p]
                if pop_region_id[p] == r and pop_size[p] > 0 and pop_profession[p] != PROF_UNEMPLOYED:
                    pop_cash[p] += reg_wages * (float(pop_size[p]) / reg_worker_pop)


def stage7_accounting_and_dividends(state: SimState, week_start_cash: np.ndarray | None = None) -> None:
    """Execute Stage 7 PnL, wage/tax payment, and single-owner dividend distribution.

    ``week_start_cash`` is every building's cash before the week's first payment; the engine takes it. Without it
    (stage 7 called on its own, nothing bought before) the present balance is that balance.
    """
    if week_start_cash is None:
        week_start_cash = state.bldg_cash_reserve.copy()
    n_buildings = state.bldg_id.shape[0]
    bldg_dividend_out = np.zeros(n_buildings, dtype=np.float64)
    bldg_lost_out = np.zeros((n_buildings, 4), dtype=np.float64)
    pop_v2 = int(state.pop_model_version) == 2
    # B2: the PnL may cut jobs after paying wages; the wage split needs the jobs held when they were paid
    emp_at_pay = state.bldg_employed_by_prof.copy() if pop_v2 else None
    _stage7_compute_pnl_parallel(
        n_buildings,
        state.bldg_region_id,
        state.region_has_atmosphere,
        state.region_owner_country_id,
        state.country_tax_level,
        state.bldg_cash_reserve,
        state.bldg_max_reserve,
        state.bldg_revenue,
        state.bldg_input_cost,
        state.bldg_wage_rate,
        state.bldg_employment_ratio,
        state.bldg_job_slots,
        state.bldg_employed_by_prof,
        state.bldg_wages_paid,
        state.bldg_taxes_paid,
        bldg_dividend_out,
        state.bldg_is_bankrupt,
        state.bldg_deficit_streak,
        state.bldg_insolvent_streak,
        state.bldg_level,
        state.bldg_throttle,
        state.bldg_min_input_ratio,
        state.bldg_prev_tick_actual_output,
        bldg_lost_out,
        week_start_cash,
    )
    if pop_v2:
        from game.economy.income_v2 import stage7_distribute_v2

        stage7_distribute_v2(state, emp_at_pay, bldg_dividend_out, bldg_lost_out)
        return
    _six = SpatialIndex(state)
    _stage7_distribute_transfers_serial(
        state.region_id.shape[0],
        n_buildings,
        state.pop_id.shape[0],
        state.region_owner_country_id,
        state.bldg_region_id,
        state.bldg_owner_entity_id,
        state.bldg_wages_paid,
        state.bldg_taxes_paid,
        bldg_dividend_out,
        state.bldg_cash_reserve,
        state.pop_region_id,
        state.pop_profession,
        state.pop_size,
        state.pop_cash,
        state.country_treasury,
        state.country_investment_pool,
        state.corp_hq_country_id,
        state.corp_capital,
        state.bldg_out_good_ids,
        bldg_lost_out,
        state.tick_goods_lost,
        _six.reg_bldg_ptr,
        _six.reg_bldg_idx,
        _six.reg_pop_ptr,
        _six.reg_pop_idx,
    )


def verify_invariants(
    state: SimState,
    goods_start: np.ndarray,
    money_start: float,
    goods_tol: float = 1e-6,
    money_tol: float = 1e-4,
) -> None:
    """Verify P0 Spec 1 §6.1 Mass Conservation and §6.2 Closed Money Loop."""
    goods_end = state.snapshot_all_goods()
    for g in range(GOOD_COUNT):
        expected = goods_start[g] + state.tick_goods_produced[g] - state.tick_goods_consumed[g] - state.tick_goods_lost[g]
        err = abs(goods_end[g] - expected)
        if err >= goods_tol:
            raise RuntimeError(
                f"ERR_CONSERVATION_MASS_VIOLATION: {GOOD_CODE_BY_ID[g]} "
                f"end={goods_end[g]:.8f} expected={expected:.8f} err={err:.8e}"
            )

    money_end = state.total_system_money()
    expected_money = money_start + state.tick_money_minted - state.tick_money_burned
    money_err = abs(money_end - expected_money)
    if money_err >= money_tol:
        raise RuntimeError(
            f"ERR_ACCOUNTING_MONEY_VIOLATION: end={money_end:.6f} "
            f"expected={expected_money:.6f} err={money_err:.6e}"
        )
