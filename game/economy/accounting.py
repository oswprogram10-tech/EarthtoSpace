"""Stage 7: Accounting, single-owner dividend distribution, and conservation invariants."""

from __future__ import annotations

import numpy as np
from numba import njit, prange

from game.core.constants import (
    GENERAL_GOOD_END,
    GOOD_CODE_BY_ID,
    GOOD_COUNT,
    OWNER_CORP,
    OWNER_COUNTRY,
    OWNER_POP,
    PROFESSION_COUNT,
    PROF_UNEMPLOYED,
)
from game.core.state import SimState


@njit(fastmath=False, nogil=True, parallel=True, cache=True)
def _stage7_compute_pnl_parallel(
    n_buildings: int,
    bldg_region_id: np.ndarray,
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
            if float(bldg_employment_ratio[b]) < 1.0:
                bldg_wage_rate[b] *= 1.02
            bldg_is_bankrupt[b] = 0
        else:
            # Operating deficit check
            bldg_deficit_streak[b] += 1
            if bldg_cash_reserve[b] > 1e-9:
                # Cash-buffered temporary deficit: never trigger insolvency while solvent;
                # trim wage rate once streak persists or reserve buffer falls low.
                bldg_insolvent_streak[b] = 0
                low_buf = bldg_max_reserve[b] > 0.0 and bldg_cash_reserve[b] < 0.25 * bldg_max_reserve[b]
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
) -> None:
    """Strictly serial RegionNode.id barrier distributing wages, taxes, and ownerEntityId dividends."""
    for r in range(n_regions):
        r_owner = region_owner_country_id[r]

        # Compute total employed population in region r for wage distribution
        reg_worker_pop = 0.0
        for p in range(n_pops):
            if pop_region_id[p] == r and pop_size[p] > 0 and pop_profession[p] != PROF_UNEMPLOYED:
                reg_worker_pop += float(pop_size[p])

        reg_wages = 0.0
        for b in range(n_buildings):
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
            for p in range(n_pops):
                if pop_region_id[p] == r and pop_size[p] > 0 and pop_profession[p] != PROF_UNEMPLOYED:
                    pop_cash[p] += reg_wages * (float(pop_size[p]) / reg_worker_pop)


def stage7_accounting_and_dividends(state: SimState) -> None:
    """Execute Stage 7 PnL, wage/tax payment, and single-owner dividend distribution."""
    n_buildings = state.bldg_id.shape[0]
    bldg_dividend_out = np.zeros(n_buildings, dtype=np.float64)
    bldg_lost_out = np.zeros((n_buildings, 4), dtype=np.float64)
    _stage7_compute_pnl_parallel(
        n_buildings,
        state.bldg_region_id,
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
    )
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
