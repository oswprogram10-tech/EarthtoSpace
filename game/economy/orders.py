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
from game.core.indexes import build_edge_incidence
from game.core.state import SimState
from game.economy.logistics import build_region_supply_lead_weeks

# TODO(balance): extra weeks of local demand kept on top of the full-path resupply lead time.
REORDER_SAFETY_WEEKS = 12.0
# TODO(balance): minimum batch (fraction of stockpile cap) ordered once the reorder point is crossed.
REORDER_MIN_BATCH_FRAC = 0.25


@njit(fastmath=False, nogil=True, cache=True)
def _phase_penalty_numba(current_week: int, window_offset: int, synodic_weeks: int) -> float:
    if synodic_weeks <= 1:
        return 0.0
    return 0.5 * (1.0 - np.cos(2.0 * np.pi * float(current_week - window_offset) / float(synodic_weeks)))


@njit(fastmath=False, nogil=True, cache=True)
def space_reorder_levels(weekly_demand: float, max_cap: float, lead_weeks: float) -> tuple[float, float]:
    """(reorder point, order-up-to level) on inventory position (on hand + in transit) for a
    consuming space region. Shared by the engine (stage 3) and the AI supply budget so both use
    one rule. lead_weeks is the whole-path worst-case lead time (logistics.build_region_supply_lead_weeks).
    """
    buf_target = weekly_demand * (lead_weeks + REORDER_SAFETY_WEEKS)
    reorder_pt = max(0.50 * max_cap, buf_target)
    order_up_to = max(max_cap, reorder_pt + REORDER_MIN_BATCH_FRAC * max_cap)
    return reorder_pt, order_up_to


@njit(fastmath=False, nogil=True, cache=True)
def route_supply_position(
    n_regions: int,
    n_buildings: int,
    bldg_region_id: np.ndarray,
    bldg_in_good_ids: np.ndarray,
    bldg_submitted_in_qty: np.ndarray,
    region_has_atmosphere: np.ndarray,
    region_stockpile_max: np.ndarray,
    region_supply_lead_weeks: np.ndarray,
    edge_from_region: np.ndarray,
    edge_to_region: np.ndarray,
    edge_synodic_weeks: np.ndarray,
    edge_capacity_max: np.ndarray,
    escrow_status: np.ndarray,
    escrow_dest_region: np.ndarray,
    escrow_good_id: np.ndarray,
    escrow_qty: np.ndarray,
) -> tuple[np.ndarray, np.ndarray]:
    """(limit, in flight) [region, stock good]: up to where a trade route may fill a region, and what is already flying there.

    A route used to see only the empty room of the store. While cargo waited for a launch window the store stayed empty, so
    every route sent the same missing goods again every week: Mars had 31,051 modules in flight for a store of 600 and the
    table of cargo in flight was full for hundreds of weeks. The limit is the one the region's own reorder fills up to (stage 3
    below): the store, and for a space region that uses the good at least its use over the whole supply lead time.
    """
    n_sp = region_stockpile_max.shape[1]
    in_flight = np.zeros((n_regions, n_sp), dtype=np.float64)
    for es in range(escrow_status.shape[0]):
        if escrow_status[es] != ESCROW_IN_TRANSIT:
            continue
        r = int(escrow_dest_region[es])
        sp = int(escrow_good_id[es]) - STOCKPILE_OFFSET
        if 0 <= r < n_regions and 0 <= sp < n_sp:
            in_flight[r, sp] += escrow_qty[es]

    demand = np.zeros((n_regions, n_sp), dtype=np.float64)
    for b in range(n_buildings):
        for slot in range(4):
            sp = int(bldg_in_good_ids[b, slot]) - STOCKPILE_OFFSET
            if 0 <= sp < n_sp:
                demand[bldg_region_id[b], sp] += bldg_submitted_in_qty[b, slot]

    limit = region_stockpile_max.astype(np.float64)
    for r in range(n_regions):
        if region_has_atmosphere[r] != 0:
            continue
        gap = -1.0  # as in stage 3: the shortest wait for a window among the region's open edges
        for e in range(edge_capacity_max.shape[0]):
            if edge_capacity_max[e] > 0.0 and (edge_from_region[e] == r or edge_to_region[e] == r):
                syn = float(edge_synodic_weeks[e])
                g = 0.65 * syn if syn > 1.0 else 0.0
                if gap < 0.0 or g < gap:
                    gap = g
        lead = max(float(region_supply_lead_weeks[r]), gap, 0.0)
        for sp in range(n_sp):
            if demand[r, sp] > 0.0 and region_stockpile_max[r, sp] > 0.0:
                limit[r, sp] = space_reorder_levels(demand[r, sp], float(region_stockpile_max[r, sp]), lead)[1]
    return limit, in_flight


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
    region_supply_lead_weeks: np.ndarray,
    region_owner_country_id: np.ndarray,
    reg_edge_ptr: np.ndarray,
    reg_edge_idx: np.ndarray,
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

    # Countries whose own space colonies consume a strategic good: their Earth ports forward it
    n_owner = 0
    for r in range(n_regions):
        if region_owner_country_id[r] + 1 > n_owner:
            n_owner = region_owner_country_id[r] + 1
    owner_space_dem = np.zeros((max(1, n_owner), STOCKPILE_COUNT), dtype=np.float64)
    for r in range(n_regions):
        o = region_owner_country_id[r]
        if region_has_atmosphere[r] == 0 and 0 <= o < n_owner:
            for sp in range(STOCKPILE_COUNT):
                owner_space_dem[o, sp] += reg_strat_demand[r, sp]

    # M4-0: in-transit cargo per (destination region, strategic good) in one pass over the escrow slots
    # (was regions x goods x escrows); each sum still adds the slots in ascending order.
    intransit_by_rg = np.zeros((n_regions, STRATEGIC_MARKET_END - STRATEGIC_MARKET_START), dtype=np.float64)
    for es in range(escrow_status.shape[0]):
        if escrow_status[es] != ESCROW_IN_TRANSIT:
            continue
        d_r = escrow_dest_region[es]
        g_e = int(escrow_good_id[es])
        if 0 <= d_r < n_regions and STRATEGIC_MARKET_START <= g_e < STRATEGIC_MARKET_END:
            intransit_by_rg[d_r, g_e - STRATEGIC_MARKET_START] += escrow_qty[es]

    # Strategic stockpile auto-reorder detection with synodic gap safety buffer
    for r in range(n_regions):
        is_space = region_has_atmosphere[r] == 0
        has_edge = False
        min_syn_gap = 0.0
        first_edge = True
        for _ix_e in range(reg_edge_ptr[r], reg_edge_ptr[r + 1]):  # M4-0: incident edges, ascending
            e = reg_edge_idx[_ix_e]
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
            # Avoid Earth hubs hoarding water_ice when Earth has zero local water_ice demand, unless the
            # owner's own space colonies burn ice: the Earth port is their auto-reorder source.
            if not is_space and gid == 49 and loc_dem <= 0.0:
                o_r = region_owner_country_id[r]
                if not (0 <= o_r < n_owner and owner_space_dem[o_r, sp_idx] > 0.0):
                    continue
            order_up_to = max_cap
            if is_space and loc_dem > 0.0:
                # Inventory position (on hand + in transit) must cover demand for the whole-path
                # worst-case lead time: cargo waits for the window at every windowed hop, so the
                # adjacent edge's gap alone under-orders multi-window colonies (Ceres, Psyche).
                lead = region_supply_lead_weeks[r] if r < region_supply_lead_weeks.shape[0] else 0.0
                if lead < min_syn_gap:
                    lead = min_syn_gap
                reorder_pt, order_up_to = space_reorder_levels(loc_dem, max_cap, lead)
            elif is_space:
                reorder_pt = 0.50 * max_cap
            else:
                reorder_pt = 0.25 * max_cap
            # Account for cargo already in transit to region r
            in_transit = intransit_by_rg[r, gid - STRATEGIC_MARKET_START]

            effective_stock = region_stockpile[r, sp_idx] + in_transit
            if effective_stock < reorder_pt:
                region_reorder_req[r, sp_idx] = max(0.0, order_up_to - effective_stock)


def stage3_aggregate_orders(state: SimState) -> None:
    """Run Stage 3 building cash reservation & order aggregation."""
    reg_edge_ptr, reg_edge_idx = build_edge_incidence(state.edge_from_region, state.edge_to_region, state.region_id.shape[0])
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
        build_region_supply_lead_weeks(state),
        state.region_owner_country_id,
        reg_edge_ptr,
        reg_edge_idx,
    )
