"""Stage 3: Pre-verified buy order aggregation and cash reservation (reservedCash)."""

from __future__ import annotations

import numpy as np
from numba import njit

from game.core.constants import (
    ESCROW_IN_TRANSIT,
    LOCAL_GOOD_OFFSET,
    MARKET_GOOD_COUNT,
    PROFESSION_COUNT,
    STRATEGIC_MARKET_END,
    STRATEGIC_MARKET_START,
    STOCKPILE_COUNT,
    STOCKPILE_OFFSET,
    TIER_LIFE_SUPPORT,
)
from game.core.state import SimState


@njit(fastmath=False, nogil=True, cache=True)
def _phase_penalty_numba(current_week: int, window_offset: int, synodic_weeks: int) -> float:
    if synodic_weeks <= 1:
        return 0.0
    return 0.5 * (1.0 - np.cos(2.0 * np.pi * float(current_week - window_offset) / float(synodic_weeks)))


@njit(fastmath=False, nogil=True, cache=True)
def stage3_aggregate_orders_kernel(
    current_week: int,
    n_regions: int,
    n_buildings: int,
    n_edges: int,
    bldg_region_id: np.ndarray,
    bldg_tier: np.ndarray,
    bldg_level: np.ndarray,
    bldg_employment_ratio: np.ndarray,
    bldg_efficiency: np.ndarray,
    bldg_cash_reserve: np.ndarray,
    bldg_reserved_cash: np.ndarray,
    bldg_wage_rate: np.ndarray,
    bldg_employed_by_prof: np.ndarray,
    bldg_in_good_ids: np.ndarray,
    bldg_in_qty_per_lvl: np.ndarray,
    bldg_submitted_in_qty: np.ndarray,
    bldg_expected_wages: np.ndarray,
    bldg_expected_tax: np.ndarray,
    bldg_min_input_ratio: np.ndarray,
    bldg_is_bankrupt: np.ndarray,
    bldg_throttle: np.ndarray,
    region_market_id: np.ndarray,
    region_has_atmosphere: np.ndarray,
    market_prev_price: np.ndarray,
    market_buy_orders: np.ndarray,
    region_stockpile: np.ndarray,
    region_stockpile_max: np.ndarray,
    region_reorder_req: np.ndarray,
    edge_from_region: np.ndarray,
    edge_to_region: np.ndarray,
    edge_synodic_weeks: np.ndarray,
    edge_window_offset: np.ndarray,
    edge_capacity_max: np.ndarray,
    escrow_status: np.ndarray,
    escrow_dest_region: np.ndarray,
    escrow_good_id: np.ndarray,
    escrow_qty: np.ndarray,
) -> None:
    """Validate spendable_cash, freeze reservedCash, scale buy orders, and queue strategic reorders."""
    market_buy_orders[:, :] = 0.0
    region_reorder_req[:, :] = 0.0
    reg_strat_demand = np.zeros((n_regions, STOCKPILE_COUNT), dtype=np.float64)

    for b in range(n_buildings):
        r = bldg_region_id[b]
        m = region_market_id[r]

        if bldg_level[b] <= 0 or bldg_is_bankrupt[b] != 0 or float(bldg_throttle[b]) <= 1e-6:
            bldg_expected_wages[b] = 0.0
            bldg_expected_tax[b] = 0.0
            bldg_reserved_cash[b] = 0.0
            for slot in range(4):
                bldg_submitted_in_qty[b, slot] = 0.0
            if bldg_is_bankrupt[b] != 0 or bldg_level[b] <= 0:
                bldg_min_input_ratio[b] = np.float32(0.0)
            else:
                bldg_min_input_ratio[b] = np.float32(1.0)
            continue

        # Compute expected mandatory wages & tax
        emp_count = 0
        for p in range(PROFESSION_COUNT):
            emp_count += bldg_employed_by_prof[b, p]
        exp_wages = float(emp_count) * bldg_wage_rate[b]
        exp_tax = 0.0
        bldg_expected_wages[b] = exp_wages
        bldg_expected_tax[b] = exp_tax

        spendable_cash = max(0.0, bldg_cash_reserve[b] - (exp_wages + exp_tax))

        lvl = float(bldg_level[b])
        emp_r = float(bldg_employment_ratio[b])
        eff = float(bldg_efficiency[b])
        # Tier 0-2 essential utilities must still order fuel/alloys/ice to recover from outages
        scale_factor = (lvl * emp_r) if int(bldg_tier[b]) <= TIER_LIFE_SUPPORT else (lvl * emp_r * eff)

        desired_cost = 0.0
        has_market_input = False
        for slot in range(4):
            bldg_submitted_in_qty[b, slot] = 0.0
            gid = int(bldg_in_good_ids[b, slot])
            if 0 <= gid < MARKET_GOOD_COUNT:
                q = bldg_in_qty_per_lvl[b, slot] * scale_factor
                if q > 0.0:
                    has_market_input = True
                    desired_cost += q * market_prev_price[m, gid]

        if not has_market_input:
            bldg_min_input_ratio[b] = np.float32(1.0)
            bldg_reserved_cash[b] = 0.0
            continue

        if desired_cost > spendable_cash and desired_cost > 0.0:
            order_scale = spendable_cash / desired_cost
            reserved = spendable_cash
        else:
            order_scale = 1.0
            buffered = desired_cost * 1.50
            reserved = spendable_cash if buffered > spendable_cash else buffered

        bldg_cash_reserve[b] -= reserved
        bldg_reserved_cash[b] += reserved

        for slot in range(4):
            gid = int(bldg_in_good_ids[b, slot])
            if 0 <= gid < MARKET_GOOD_COUNT:
                q = bldg_in_qty_per_lvl[b, slot] * scale_factor * order_scale
                bldg_submitted_in_qty[b, slot] = q
                market_buy_orders[m, gid] += q
                if STRATEGIC_MARKET_START <= gid < STRATEGIC_MARKET_END:
                    reg_strat_demand[r, gid - STOCKPILE_OFFSET] += q

    # Strategic stockpile auto-reorder detection with synodic gap safety buffer
    for r in range(n_regions):
        is_space = region_has_atmosphere[r] == 0
        has_edge = False
        min_syn_gap = 0.0
        first_edge = True
        for e in range(n_edges):
            if edge_capacity_max[e] <= 0.0:
                continue
            if edge_from_region[e] == r or edge_to_region[e] == r:
                has_edge = True
                syn = float(edge_synodic_weeks[e])
                gap = 0.65 * syn if syn > 1.0 else 0.0
                if first_edge or gap < min_syn_gap:
                    min_syn_gap = gap
                    first_edge = False
        if not has_edge:
            continue

        for gid in range(STRATEGIC_MARKET_START, STRATEGIC_MARKET_END):
            sp_idx = gid - STOCKPILE_OFFSET
            max_cap = region_stockpile_max[r, sp_idx]
            if max_cap <= 0.0:
                continue
            loc_dem = reg_strat_demand[r, sp_idx]
            # Avoid Earth hubs hoarding water_ice when Earth has zero local water_ice demand
            if not is_space and gid == 49 and loc_dem <= 0.0:
                continue
            if is_space and loc_dem > 0.0:
                buf_target = loc_dem * (min_syn_gap + 12.0)
                reorder_pt = max(0.50 * max_cap, min(0.85 * max_cap, buf_target))
            elif is_space:
                reorder_pt = 0.50 * max_cap
            else:
                reorder_pt = 0.25 * max_cap
            # Account for cargo already in transit to region r
            in_transit = 0.0
            for es in range(escrow_status.shape[0]):
                if (
                    escrow_status[es] == ESCROW_IN_TRANSIT
                    and escrow_dest_region[es] == r
                    and int(escrow_good_id[es]) == gid
                ):
                    in_transit += escrow_qty[es]

            effective_stock = region_stockpile[r, sp_idx] + in_transit
            if effective_stock < reorder_pt:
                region_reorder_req[r, sp_idx] = max(0.0, max_cap - effective_stock)


def stage3_aggregate_orders(state: SimState) -> None:
    """Run Stage 3 building cash reservation & order aggregation."""
    stage3_aggregate_orders_kernel(
        state.current_week,
        state.region_id.shape[0],
        state.bldg_id.shape[0],
        state.edge_id.shape[0],
        state.bldg_region_id,
        state.bldg_tier,
        state.bldg_level,
        state.bldg_employment_ratio,
        state.bldg_efficiency,
        state.bldg_cash_reserve,
        state.bldg_reserved_cash,
        state.bldg_wage_rate,
        state.bldg_employed_by_prof,
        state.bldg_in_good_ids,
        state.bldg_in_qty_per_lvl,
        state.bldg_submitted_in_qty,
        state.bldg_expected_wages,
        state.bldg_expected_tax,
        state.bldg_min_input_ratio,
        state.bldg_is_bankrupt,
        state.bldg_throttle,
        state.region_market_id,
        state.region_has_atmosphere,
        state.market_prev_price,
        state.market_buy_orders,
        state.region_stockpile,
        state.region_stockpile_max,
        state.region_reorder_req,
        state.edge_from_region,
        state.edge_to_region,
        state.edge_synodic_weeks,
        state.edge_window_offset,
        state.edge_capacity_max,
        state.escrow_status,
        state.escrow_dest_region,
        state.escrow_good_id,
        state.escrow_qty,
    )
