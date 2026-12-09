"""Stage 4: Strictly serial barrier for market clearing, logistics, and TradeRoute execution."""

from __future__ import annotations

import numpy as np
from numba import njit

from game.core.constants import (
    ESCROW_IN_TRANSIT,
    GENERAL_GOOD_END,
    GOOD_BASE_PRICES,
    GOOD_COUNT,
    LOCAL_ELECTRICITY,
    LOCAL_GOOD_OFFSET,
    LOCAL_HABITATION,
    LOCAL_SERVICES,
    LOCAL_SHIELDING,
    LOCAL_THERMAL,
    LOCAL_TRANSPORTATION,
    MARKET_GOOD_COUNT,
    OWNER_COUNTRY,
    STOCKPILE_COUNT,
    STOCKPILE_OFFSET,
    STRATEGIC_MARKET_END,
    STRATEGIC_MARKET_START,
    TIER_INDUSTRY,
    TIER_LIFE_SUPPORT,
    TIER_POWER,
    TIER_RADIATOR,
    TRADE_LAW_FREE_TRADE,
    TRADE_LAW_ISOLATIONISM,
    TRADE_LAW_MERCANTILISM,
    TRADE_LAW_PROTECTIONISM,
)
from game.core.state import SimState
from game.economy.escrow import dispatch_escrow_cargo_numba


@njit(fastmath=False, nogil=True, cache=True)
def compute_phase_penalty(current_week: int, window_offset: int, synodic_weeks: int) -> float:
    """Orbital synodic launch window phase penalty in [0.0, 1.0]."""
    if synodic_weeks <= 1:
        return 0.0
    return 0.5 * (1.0 - np.cos(2.0 * np.pi * float(current_week - window_offset) / float(synodic_weeks)))


@njit(fastmath=False, nogil=True, cache=True)
def compute_latitude_multiplier(latitude_rad: float) -> float:
    """Launch latitude multiplier: 1.0 + 0.4 * sin^2(|lat|)."""
    s = np.sin(abs(latitude_rad))
    return 1.0 + 0.4 * s * s


@njit(fastmath=False, nogil=True, cache=True)
def compute_effective_surcharge(
    delta_v: float,
    propellant_price: float,
    tech_base_mult: float,
    tech_swing_amp: float,
    phase_penalty: float,
) -> float:
    """Effective orbital surcharge per unit cargo."""
    return delta_v * propellant_price * tech_base_mult * (1.0 + tech_swing_amp * phase_penalty)


@njit(fastmath=False, nogil=True, cache=True)
def compute_clearing_price(p_base: float, supply: float, demand: float) -> float:
    """Victoria 3 nonlinear clearing price clamped to [0.25 * P_base, 1.75 * P_base]."""
    denom = max(supply, demand)
    if denom <= 0.0:
        return p_base
    p = p_base * (1.0 + 0.75 * (demand - supply) / denom)
    low = 0.25 * p_base
    high = 1.75 * p_base
    if p < low:
        return low
    if p > high:
        return high
    return p


@njit(fastmath=False, nogil=True, cache=True)
def _trade_law_tariffs(law: int) -> tuple[bool, float, float]:
    """Return (allowed, export_tariff_rate, import_tariff_rate)."""
    if law == TRADE_LAW_ISOLATIONISM:
        return False, 0.0, 0.0
    if law == TRADE_LAW_MERCANTILISM:
        return True, 0.05, 0.15
    if law == TRADE_LAW_PROTECTIONISM:
        return True, 0.05, 0.25
    return True, 0.0, 0.0  # FREE_TRADE


@njit(fastmath=False, nogil=True, cache=True)
def stage4_clear_markets_and_trade_kernel(
    current_week: int,
    n_countries: int,
    n_markets: int,
    n_regions: int,
    n_buildings: int,
    n_pops: int,
    n_edges: int,
    n_routes: int,
    escrow_next_cargo_id: np.int64,
    country_treasury: np.ndarray,
    country_laws: np.ndarray,
    country_bureaucracy: np.ndarray,
    market_owner_country_id: np.ndarray,
    market_base_price: np.ndarray,
    market_current_price: np.ndarray,
    market_prev_price: np.ndarray,
    market_buy_orders: np.ndarray,
    market_sell_orders: np.ndarray,
    region_owner_country_id: np.ndarray,
    region_market_id: np.ndarray,
    region_latitude: np.ndarray,
    region_has_atmosphere: np.ndarray,
    region_turmoil: np.ndarray,
    region_market_access: np.ndarray,
    region_local_goods: np.ndarray,
    region_stockpile: np.ndarray,
    region_stockpile_max: np.ndarray,
    region_reorder_req: np.ndarray,
    bldg_region_id: np.ndarray,
    bldg_tier: np.ndarray,
    bldg_level: np.ndarray,
    bldg_employment_ratio: np.ndarray,
    bldg_efficiency: np.ndarray,
    bldg_cash_reserve: np.ndarray,
    bldg_reserved_cash: np.ndarray,
    bldg_prev_tick_actual_output: np.ndarray,
    bldg_in_good_ids: np.ndarray,
    bldg_out_good_ids: np.ndarray,
    bldg_out_qty_per_lvl: np.ndarray,
    bldg_submitted_in_qty: np.ndarray,
    bldg_alloc_in_qty: np.ndarray,
    bldg_revenue: np.ndarray,
    bldg_input_cost: np.ndarray,
    pop_region_id: np.ndarray,
    pop_size: np.ndarray,
    pop_cash: np.ndarray,
    pop_basket_spent: np.ndarray,
    pop_order_good_qty: np.ndarray,
    pop_alloc_good_qty: np.ndarray,
    edge_from_region: np.ndarray,
    edge_to_region: np.ndarray,
    edge_delta_v: np.ndarray,
    edge_transit_weeks: np.ndarray,
    edge_synodic_weeks: np.ndarray,
    edge_window_offset: np.ndarray,
    edge_capacity_max: np.ndarray,
    edge_capacity_used: np.ndarray,
    route_active: np.ndarray,
    route_exporter_market: np.ndarray,
    route_importer_market: np.ndarray,
    route_edge_id: np.ndarray,
    route_good_id: np.ndarray,
    route_volume: np.ndarray,
    route_transport_cost: np.ndarray,
    route_export_tariff: np.ndarray,
    route_import_tariff: np.ndarray,
    route_deficit_streak: np.ndarray,
    escrow_cargo_id: np.ndarray,
    escrow_edge_id: np.ndarray,
    escrow_origin_region: np.ndarray,
    escrow_dest_region: np.ndarray,
    escrow_buyer_entity_id: np.ndarray,
    escrow_seller_entity_id: np.ndarray,
    escrow_amount_money: np.ndarray,
    escrow_good_id: np.ndarray,
    escrow_qty: np.ndarray,
    escrow_eta_week: np.ndarray,
    escrow_status: np.ndarray,
    tick_goods_consumed: np.ndarray,
) -> np.int64:
    """Strictly serial Stage 4 market clearing, logistics, strategic reorders, and TradeRoutes."""
    # Reset per-tick arrays
    bldg_alloc_in_qty[:, :] = 0.0
    bldg_revenue[:] = 0.0
    bldg_input_cost[:] = 0.0
    pop_alloc_good_qty[:, :] = 0.0
    pop_basket_spent[:] = 0.0
    edge_capacity_used[:] = 0.0
    market_sell_orders[:, :] = 0.0

    # Shift previous prices
    for m in range(n_markets):
        for g in range(GOOD_COUNT):
            market_prev_price[m, g] = market_current_price[m, g]

    # 1) Market Access per RegionNode in ascending RegionNode.id order
    for r in range(n_regions):
        total_cap = 0.0
        has_edge = False
        for e in range(n_edges):
            if edge_from_region[e] == r or edge_to_region[e] == r:
                total_cap += float(edge_capacity_max[e])
                has_edge = True
        edge_ratio = 1.0 if not has_edge else min(1.0, total_cap / max(1.0, float(np.sum(region_reorder_req[r]))))
        ma = edge_ratio * (1.0 - float(region_turmoil[r]) * 0.3)
        if ma < 0.0:
            ma = 0.0
        elif ma > 1.0:
            ma = 1.0
        region_market_access[r] = np.float32(ma)

    # Scratch arrays for market clearing
    bldg_supply_contrib = np.zeros(n_buildings, dtype=np.float64)
    market_surplus_after_local = np.zeros((n_markets, MARKET_GOOD_COUNT), dtype=np.float64)

    # 2) Clear each market in ascending order (0..n_markets-1) and each market good (0..56)
    for m in range(n_markets):
        m_owner = market_owner_country_id[m]
        for g in range(MARKET_GOOD_COUNT):
            is_strategic = g >= STRATEGIC_MARKET_START
            sp_idx = g - STOCKPILE_OFFSET

            # Compute total supply S in market m
            supply_ls = 0.0
            supply_gen = 0.0

            if not is_strategic:
                for b in range(n_buildings):
                    bldg_supply_contrib[b] = 0.0
                    if region_market_id[bldg_region_id[b]] != m:
                        continue
                    for slot in range(4):
                        if int(bldg_out_good_ids[b, slot]) == g:
                            amt = bldg_prev_tick_actual_output[b, slot]
                            if amt > 0.0:
                                bldg_supply_contrib[b] += amt
                                supply_gen += amt
                supply_ls = supply_gen
                # All general 47 good carryover expires/clears at end of Stage 4
                tick_goods_consumed[g] += supply_gen
            else:
                for r in range(n_regions):
                    if region_market_id[r] != m:
                        continue
                    st_amt = region_stockpile[r, sp_idx]
                    em_res = 0.20 * region_stockpile_max[r, sp_idx]
                    supply_ls += st_amt
                    supply_gen += max(0.0, st_amt - em_res)

            market_sell_orders[m, g] = supply_ls if is_strategic else supply_gen

            # Compute total demand D in market m (LS buildings + general buildings + pops)
            d_ls = 0.0
            d_bldg_gen = 0.0
            d_pop = 0.0
            for b in range(n_buildings):
                if region_market_id[bldg_region_id[b]] != m:
                    continue
                is_ls_b = bldg_tier[b] == TIER_LIFE_SUPPORT
                for slot in range(4):
                    if int(bldg_in_good_ids[b, slot]) == g:
                        q = bldg_submitted_in_qty[b, slot]
                        if q > 0.0:
                            if is_ls_b:
                                d_ls += q
                            else:
                                d_bldg_gen += q

            for p in range(n_pops):
                if region_market_id[pop_region_id[p]] != m or pop_size[p] <= 0:
                    continue
                q = pop_order_good_qty[p, g]
                if q > 0.0:
                    d_pop += q

            d_total = d_ls + d_bldg_gen + d_pop
            market_buy_orders[m, g] = d_total

            # Clearing price
            p_base = market_base_price[m, g]
            supply_for_price = supply_ls if is_strategic else supply_gen
            p_curr = compute_clearing_price(p_base, supply_for_price, d_total)
            market_current_price[m, g] = p_curr

            # Early skip if no buy orders (P0 Spec 1 §3.2 Stage 3 exception)
            if d_total <= 0.0:
                market_surplus_after_local[m, g] = supply_gen
                continue

            total_sold = 0.0
            total_money_paid = 0.0
            ls_sold = 0.0

            # Allocate Tier 2 Life Support first
            if d_ls > 0.0 and supply_ls > 0.0:
                ls_fill_ratio = 1.0 if supply_ls >= d_ls else (supply_ls / d_ls)
                for b in range(n_buildings):
                    if region_market_id[bldg_region_id[b]] != m or bldg_tier[b] != TIER_LIFE_SUPPORT:
                        continue
                    for slot in range(4):
                        if int(bldg_in_good_ids[b, slot]) == g:
                            want = bldg_submitted_in_qty[b, slot] * ls_fill_ratio
                            if want > 0.0:
                                affordable = bldg_reserved_cash[b] / p_curr if p_curr > 0.0 else want
                                filled = min(want, affordable)
                                if filled > 0.0:
                                    cost = filled * p_curr
                                    bldg_reserved_cash[b] -= cost
                                    bldg_input_cost[b] += cost
                                    bldg_alloc_in_qty[b, slot] += filled
                                    ls_sold += filled
                                    total_sold += filled
                                    total_money_paid += cost

            # Remaining supply for general buildings + pops
            if is_strategic:
                # General buyers cannot draw into emergency_reserve (0.20 * max_cap)
                rem_gen_supply = max(0.0, supply_gen - ls_sold)
            else:
                rem_gen_supply = max(0.0, supply_gen - ls_sold)

            d_gen = d_bldg_gen + d_pop
            if d_gen > 0.0 and rem_gen_supply > 0.0:
                gen_fill_ratio = 1.0 if rem_gen_supply >= d_gen else (rem_gen_supply / d_gen)

                for b in range(n_buildings):
                    if region_market_id[bldg_region_id[b]] != m or bldg_tier[b] == TIER_LIFE_SUPPORT:
                        continue
                    for slot in range(4):
                        if int(bldg_in_good_ids[b, slot]) == g:
                            want = bldg_submitted_in_qty[b, slot] * gen_fill_ratio
                            if want > 0.0:
                                affordable = bldg_reserved_cash[b] / p_curr if p_curr > 0.0 else want
                                filled = min(want, affordable)
                                if filled > 0.0:
                                    cost = filled * p_curr
                                    bldg_reserved_cash[b] -= cost
                                    bldg_input_cost[b] += cost
                                    bldg_alloc_in_qty[b, slot] += filled
                                    total_sold += filled
                                    total_money_paid += cost

                for p in range(n_pops):
                    if region_market_id[pop_region_id[p]] != m or pop_size[p] <= 0:
                        continue
                    want = pop_order_good_qty[p, g] * gen_fill_ratio
                    if want > 0.0:
                        affordable = pop_cash[p] / p_curr if p_curr > 0.0 else want
                        filled = min(want, affordable)
                        if filled > 0.0:
                            cost = filled * p_curr
                            pop_cash[p] -= cost
                            pop_basket_spent[p] += cost
                            pop_alloc_good_qty[p, g] += filled
                            total_sold += filled
                            total_money_paid += cost

            # Deduct consumed strategic goods from regional stockpiles & credit sellers 1:1
            if is_strategic:
                if total_sold > 0.0:
                    tick_goods_consumed[g] += total_sold
                    # First deduct building consumption from each building's own region stockpile (strict local tank isolation in space)
                    rem_to_deduct = total_sold
                    for b in range(n_buildings):
                        br = bldg_region_id[b]
                        if region_market_id[br] != m or rem_to_deduct <= 0.0:
                            continue
                        for slot in range(4):
                            if int(bldg_in_good_ids[b, slot]) == g:
                                b_used = bldg_alloc_in_qty[b, slot]
                                if b_used > 0.0 and region_stockpile[br, sp_idx] > 0.0:
                                    take = min(region_stockpile[br, sp_idx], min(b_used, rem_to_deduct))
                                    region_stockpile[br, sp_idx] -= take
                                    rem_to_deduct -= take
                    for r in range(n_regions):
                        if region_market_id[r] != m or rem_to_deduct <= 0.0:
                            continue
                        avail_r = region_stockpile[r, sp_idx]
                        if avail_r > 0.0:
                            take = min(avail_r, rem_to_deduct)
                            region_stockpile[r, sp_idx] -= take
                            rem_to_deduct -= take

                # Credit strategic producers in market m proportionally (or market owner if none)
                if total_money_paid > 0.0:
                    prod_cap_sum = 0.0
                    for b in range(n_buildings):
                        if region_market_id[bldg_region_id[b]] != m:
                            continue
                        for slot in range(4):
                            if int(bldg_out_good_ids[b, slot]) == g:
                                prod_cap_sum += (
                                    bldg_out_qty_per_lvl[b, slot]
                                    * float(bldg_level[b])
                                    * float(bldg_employment_ratio[b])
                                    * float(bldg_efficiency[b])
                                )
                    if prod_cap_sum > 0.0:
                        for b in range(n_buildings):
                            if region_market_id[bldg_region_id[b]] != m:
                                continue
                            b_cap = 0.0
                            for slot in range(4):
                                if int(bldg_out_good_ids[b, slot]) == g:
                                    b_cap += (
                                        bldg_out_qty_per_lvl[b, slot]
                                        * float(bldg_level[b])
                                        * float(bldg_employment_ratio[b])
                                        * float(bldg_efficiency[b])
                                    )
                            if b_cap > 0.0:
                                bldg_revenue[b] += total_money_paid * (b_cap / prod_cap_sum)
                    else:
                        country_treasury[m_owner] += total_money_paid

                # Compute remaining exportable surplus above emergency_reserve
                rem_surplus = 0.0
                for r in range(n_regions):
                    if region_market_id[r] != m:
                        continue
                    rem_surplus += max(0.0, region_stockpile[r, sp_idx] - 0.20 * region_stockpile_max[r, sp_idx])
                market_surplus_after_local[m, g] = rem_surplus
            else:
                # General goods: credit sellers proportionally to prevTickActualOutput
                if total_money_paid > 0.0 and supply_gen > 0.0:
                    for b in range(n_buildings):
                        if bldg_supply_contrib[b] > 0.0:
                            bldg_revenue[b] += total_money_paid * (bldg_supply_contrib[b] / supply_gen)
                market_surplus_after_local[m, g] = max(0.0, supply_gen - total_sold)

    # 3) Local Infrastructure & Public Life-Support Revenue Settlement (1:1 closed loop)
    for r in range(n_regions):
        r_owner = region_owner_country_id[r]

        # 3a) Pop payments for local infra goods (local.transportation..local.comms)
        for lg in range(2, 9):
            gid = LOCAL_GOOD_OFFSET + lg
            loc_sup = region_local_goods[r, lg, 0]
            loc_dem = 0.0
            for p in range(n_pops):
                if pop_region_id[p] == r and pop_size[p] > 0:
                    loc_dem += pop_order_good_qty[p, gid]
            if loc_dem <= 0.0:
                continue
            p_loc = region_local_goods[r, lg, 2]
            fill_r = 1.0 if (loc_sup <= 0.0 or loc_sup >= loc_dem) else (loc_sup / loc_dem)
            paid_sum = 0.0
            for p in range(n_pops):
                if pop_region_id[p] == r and pop_size[p] > 0:
                    want = pop_order_good_qty[p, gid] * fill_r
                    if want > 0.0:
                        aff = pop_cash[p] / p_loc if p_loc > 0.0 else want
                        filled = min(want, aff)
                        if filled > 0.0:
                            cost = filled * p_loc
                            pop_cash[p] -= cost
                            pop_basket_spent[p] += cost
                            pop_alloc_good_qty[p, gid] += filled
                            paid_sum += cost
            if paid_sum > 0.0:
                # Credit producers of local good gid (or power/service buildings) in region r
                cap_sum = 0.0
                for b in range(n_buildings):
                    if bldg_region_id[b] != r:
                        continue
                    for slot in range(4):
                        if int(bldg_out_good_ids[b, slot]) == gid:
                            cap_sum += bldg_out_qty_per_lvl[b, slot] * float(bldg_level[b]) * float(bldg_efficiency[b])
                if cap_sum > 0.0:
                    for b in range(n_buildings):
                        if bldg_region_id[b] != r:
                            continue
                        b_c = 0.0
                        for slot in range(4):
                            if int(bldg_out_good_ids[b, slot]) == gid:
                                b_c += bldg_out_qty_per_lvl[b, slot] * float(bldg_level[b]) * float(bldg_efficiency[b])
                        if b_c > 0.0:
                            bldg_revenue[b] += paid_sum * (b_c / cap_sum)
                else:
                    country_treasury[r_owner] += paid_sum

        # 3b) Public infrastructure & life-support upkeep contracts for non-market utility tiers
        if region_has_atmosphere[r] == 0:
            # Space nodes: State compensates Tier 0 Radiator, Tier 1 Power, Tier 2 Life Support/Hab/Shielding
            # for municipal utility output (1:1 treasury -> bldg_revenue)
            for b in range(n_buildings):
                if bldg_region_id[b] != r:
                    continue
                tier = bldg_tier[b]
                if tier == TIER_RADIATOR or tier == TIER_POWER or tier == TIER_LIFE_SUPPORT:
                    eff = float(bldg_efficiency[b])
                    if eff <= 0.0:
                        continue
                    # Compute local service value produced (normalized so MW/MWth tiers cover operating inputs)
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
                    # Cap by available treasury so treasury never goes below $0.0
                    contract = min(svc_val, country_treasury[r_owner])
                    if contract > 0.0:
                        country_treasury[r_owner] -= contract
                        bldg_revenue[b] += contract

    # 4) Strategic Stockpile Auto-Reorder Dispatch across LogisticsEdges in Launch Window
    for dest_r in range(n_regions):
        dest_owner = region_owner_country_id[dest_r]
        for gid in range(STRATEGIC_MARKET_START, STRATEGIC_MARKET_END):
            sp_idx = gid - STOCKPILE_OFFSET
            req = region_reorder_req[dest_r, sp_idx]
            if req <= 0.0:
                continue

            # Find connected edge in launch window with origin having surplus > 0
            for e in range(n_edges):
                if req <= 0.0:
                    break
                cap_rem = float(edge_capacity_max[e]) - float(edge_capacity_used[e])
                if cap_rem <= 0.0:
                    continue
                pp = compute_phase_penalty(current_week, int(edge_window_offset[e]), int(edge_synodic_weeks[e]))
                if pp >= 0.35:
                    continue

                orig_r = -1
                if edge_from_region[e] == dest_r:
                    orig_r = edge_to_region[e]
                elif edge_to_region[e] == dest_r:
                    orig_r = edge_from_region[e]
                if orig_r < 0:
                    continue

                avail_surplus = max(
                    0.0,
                    region_stockpile[orig_r, sp_idx] - 0.20 * region_stockpile_max[orig_r, sp_idx],
                )
                if avail_surplus <= 0.0:
                    continue

                m_orig = region_market_id[orig_r]
                unit_price = market_current_price[m_orig, gid]
                lat_mult = compute_latitude_multiplier(float(region_latitude[orig_r]))
                prop_price = market_current_price[m_orig, 50]  # goods.propellants
                surcharge = compute_effective_surcharge(
                    float(edge_delta_v[e]), prop_price, 0.05, 1.0, pp
                ) * lat_mult
                total_unit_cost = unit_price + surcharge

                max_by_cash = country_treasury[dest_owner] / total_unit_cost if total_unit_cost > 0.0 else req
                ship_qty = min(req, min(avail_surplus, min(cap_rem, max_by_cash)))
                if ship_qty < 1e-6:
                    continue

                total_money = ship_qty * total_unit_cost
                orig_owner = region_owner_country_id[orig_r]
                buyer_eid = (np.int64(OWNER_COUNTRY) << np.int64(56)) | (np.int64(dest_owner) & np.int64(0xFFFFFFFF))
                seller_eid = (np.int64(OWNER_COUNTRY) << np.int64(56)) | (np.int64(orig_owner) & np.int64(0xFFFFFFFF))

                eta = current_week + int(edge_transit_weeks[e])
                slot, escrow_next_cargo_id = dispatch_escrow_cargo_numba(
                    e,
                    orig_r,
                    dest_r,
                    buyer_eid,
                    seller_eid,
                    total_money,
                    gid,
                    ship_qty,
                    eta,
                    escrow_next_cargo_id,
                    escrow_cargo_id,
                    escrow_edge_id,
                    escrow_origin_region,
                    escrow_dest_region,
                    escrow_buyer_entity_id,
                    escrow_seller_entity_id,
                    escrow_amount_money,
                    escrow_good_id,
                    escrow_qty,
                    escrow_eta_week,
                    escrow_status,
                )
                if slot >= 0:
                    region_stockpile[orig_r, sp_idx] -= ship_qty
                    country_treasury[dest_owner] -= total_money
                    edge_capacity_used[e] += np.float32(ship_qty)
                    market_surplus_after_local[m_orig, gid] = max(0.0, market_surplus_after_local[m_orig, gid] - ship_qty)
                    req -= ship_qty
                    region_reorder_req[dest_r, sp_idx] = req

    # 5) Inter-Market TradeRoutes (P0 Spec 1 §4)
    if n_markets >= 2 and n_edges > 0:
        # Count active routes per country
        active_by_country = np.zeros(n_countries, dtype=np.int32)
        for tr in range(n_routes):
            if route_active[tr] == 1:
                imp_c = market_owner_country_id[route_importer_market[tr]]
                active_by_country[imp_c] += 1

        # Update existing active routes & prune < 0.5
        for tr in range(n_routes):
            if route_active[tr] != 1:
                continue
            exp_m = route_exporter_market[tr]
            imp_m = route_importer_market[tr]
            eid = route_edge_id[tr]
            gid = int(route_good_id[tr])

            exp_c = market_owner_country_id[exp_m]
            imp_c = market_owner_country_id[imp_m]
            exp_ok, exp_rate, _ = _trade_law_tariffs(int(country_laws[exp_c, 0]))
            imp_ok, _, imp_rate = _trade_law_tariffs(int(country_laws[imp_c, 0]))
            if not exp_ok or not imp_ok or edge_capacity_max[eid] <= 0.0:
                route_active[tr] = 0
                route_volume[tr] = 0.0
                continue

            pp = compute_phase_penalty(current_week, int(edge_window_offset[eid]), int(edge_synodic_weeks[eid]))
            p_exp = market_current_price[exp_m, gid]
            p_imp = market_current_price[imp_m, gid]
            t_cost = compute_effective_surcharge(float(edge_delta_v[eid]), market_current_price[exp_m, 50], 0.05, 1.0, pp)
            exp_t = p_exp * exp_rate
            imp_t = p_imp * imp_rate
            route_transport_cost[tr] = t_cost
            route_export_tariff[tr] = exp_t
            route_import_tariff[tr] = imp_t

            net_margin = p_imp - (p_exp + t_cost + exp_t + imp_t)
            if net_margin <= 0.0:
                route_deficit_streak[tr] += 1
            else:
                route_deficit_streak[tr] = 0
            sign_m = 1.0 if net_margin > 0.0 else (-1.0 if net_margin < 0.0 else 0.0)
            new_vol = route_volume[tr] * (1.0 + 0.10 * sign_m)
            max_cap = float(edge_capacity_max[eid])
            if new_vol > max_cap:
                new_vol = max_cap
            if new_vol < 0.5:
                route_active[tr] = 0
                route_volume[tr] = 0.0
                active_by_country[imp_c] = max(0, active_by_country[imp_c] - 1)
            else:
                route_volume[tr] = new_vol

        # Bootstrap new profitable routes (0 -> positive)
        for eid in range(n_edges):
            if edge_capacity_max[eid] <= 0.0:
                continue
            pp = compute_phase_penalty(current_week, int(edge_window_offset[eid]), int(edge_synodic_weeks[eid]))
            if pp >= 0.35:
                continue
            r_a = edge_from_region[eid]
            r_b = edge_to_region[eid]
            m_a = region_market_id[r_a]
            m_b = region_market_id[r_b]
            if m_a == m_b:
                continue

            for direction in range(2):
                exp_m = m_a if direction == 0 else m_b
                imp_m = m_b if direction == 0 else m_a
                exp_c = market_owner_country_id[exp_m]
                imp_c = market_owner_country_id[imp_m]
                exp_ok, exp_rate, _ = _trade_law_tariffs(int(country_laws[exp_c, 0]))
                imp_ok, _, imp_rate = _trade_law_tariffs(int(country_laws[imp_c, 0]))
                if not exp_ok or not imp_ok:
                    continue

                max_routes_allowed = 5 + int(max(0.0, float(country_bureaucracy[imp_c])) // 20.0)
                for gid in range(STRATEGIC_MARKET_START, MARKET_GOOD_COUNT):
                    if active_by_country[imp_c] >= max_routes_allowed:
                        break
                    surplus = market_surplus_after_local[exp_m, gid]
                    if surplus < 1.0:
                        continue

                    # Check if route already exists
                    exists = False
                    free_slot = -1
                    for tr in range(n_routes):
                        if route_active[tr] == 1:
                            if (
                                route_exporter_market[tr] == exp_m
                                and route_importer_market[tr] == imp_m
                                and int(route_good_id[tr]) == gid
                            ):
                                exists = True
                                break
                        elif free_slot == -1:
                            free_slot = tr
                    if exists or free_slot == -1:
                        continue

                    p_base = market_base_price[exp_m, gid]
                    p_exp = market_current_price[exp_m, gid]
                    p_imp = market_current_price[imp_m, gid]
                    t_cost = compute_effective_surcharge(float(edge_delta_v[eid]), market_current_price[exp_m, 50], 0.05, 1.0, pp)
                    exp_t = p_exp * exp_rate
                    imp_t = p_imp * imp_rate
                    net_margin = p_imp - (p_exp + t_cost + exp_t + imp_t)

                    if net_margin > 0.05 * p_base:
                        seed_vol = max(1.0, 0.05 * surplus)
                        route_active[free_slot] = 1
                        route_exporter_market[free_slot] = exp_m
                        route_importer_market[free_slot] = imp_m
                        route_edge_id[free_slot] = eid
                        route_good_id[free_slot] = np.int16(gid)
                        route_volume[free_slot] = seed_vol
                        route_transport_cost[free_slot] = t_cost
                        route_export_tariff[free_slot] = exp_t
                        route_import_tariff[free_slot] = imp_t
                        route_deficit_streak[free_slot] = 0
                        active_by_country[imp_c] += 1

        # Execute active strategic TradeRoutes with proportional contention allocation
        for exp_m in range(n_markets):
            for gid in range(STRATEGIC_MARKET_START, MARKET_GOOD_COUNT):
                surplus = market_surplus_after_local[exp_m, gid]
                if surplus <= 0.0:
                    continue
                req_sum = 0.0
                for tr in range(n_routes):
                    if route_active[tr] == 1 and route_exporter_market[tr] == exp_m and int(route_good_id[tr]) == gid:
                        eid = route_edge_id[tr]
                        pp = compute_phase_penalty(current_week, int(edge_window_offset[eid]), int(edge_synodic_weeks[eid]))
                        if pp < 0.35:
                            req_sum += route_volume[tr]
                if req_sum <= 0.0:
                    continue

                scale = 1.0 if surplus >= req_sum else (surplus / req_sum)
                sp_idx = gid - STOCKPILE_OFFSET

                for tr in range(n_routes):
                    if route_active[tr] != 1 or route_exporter_market[tr] != exp_m or int(route_good_id[tr]) != gid:
                        continue
                    eid = route_edge_id[tr]
                    pp = compute_phase_penalty(current_week, int(edge_window_offset[eid]), int(edge_synodic_weeks[eid]))
                    if pp >= 0.35:
                        continue
                    cap_rem = float(edge_capacity_max[eid]) - float(edge_capacity_used[eid])
                    qty = min(route_volume[tr] * scale, cap_rem)
                    if qty < 1e-6:
                        continue

                    imp_m = route_importer_market[tr]
                    # Map market -> representative region on this edge
                    r_from = edge_from_region[eid]
                    r_to = edge_to_region[eid]
                    orig_r = r_from if region_market_id[r_from] == exp_m else r_to
                    dest_r = r_to if orig_r == r_from else r_from

                    # Verify destination stockpile room if capped
                    dest_cap = region_stockpile_max[dest_r, sp_idx]
                    if dest_cap > 0.0:
                        room = max(0.0, dest_cap - region_stockpile[dest_r, sp_idx])
                        qty = min(qty, room)
                        if qty < 1e-6:
                            continue

                    avail_orig = max(0.0, region_stockpile[orig_r, sp_idx] - 0.20 * region_stockpile_max[orig_r, sp_idx])
                    qty = min(qty, avail_orig)
                    if qty < 1e-6:
                        continue

                    p_exp = market_current_price[exp_m, gid]
                    exp_t_unit = route_export_tariff[tr]
                    imp_t_unit = route_import_tariff[tr]
                    t_cost_unit = route_transport_cost[tr]
                    total_unit = p_exp + t_cost_unit + exp_t_unit + imp_t_unit

                    imp_c = market_owner_country_id[imp_m]
                    exp_c = market_owner_country_id[exp_m]
                    max_aff = country_treasury[imp_c] / total_unit if total_unit > 0.0 else qty
                    qty = min(qty, max_aff)
                    if qty < 1e-6:
                        continue

                    escrow_money = qty * (p_exp + t_cost_unit)
                    exp_tariff_total = qty * exp_t_unit
                    imp_tariff_total = qty * imp_t_unit
                    total_debit = escrow_money + exp_tariff_total + imp_tariff_total

                    buyer_eid = (np.int64(OWNER_COUNTRY) << np.int64(56)) | (np.int64(imp_c) & np.int64(0xFFFFFFFF))
                    seller_eid = (np.int64(OWNER_COUNTRY) << np.int64(56)) | (np.int64(exp_c) & np.int64(0xFFFFFFFF))
                    eta = current_week + int(edge_transit_weeks[eid])
                    slot, escrow_next_cargo_id = dispatch_escrow_cargo_numba(
                        eid,
                        orig_r,
                        dest_r,
                        buyer_eid,
                        seller_eid,
                        escrow_money,
                        gid,
                        qty,
                        eta,
                        escrow_next_cargo_id,
                        escrow_cargo_id,
                        escrow_edge_id,
                        escrow_origin_region,
                        escrow_dest_region,
                        escrow_buyer_entity_id,
                        escrow_seller_entity_id,
                        escrow_amount_money,
                        escrow_good_id,
                        escrow_qty,
                        escrow_eta_week,
                        escrow_status,
                    )
                    if slot >= 0:
                        region_stockpile[orig_r, sp_idx] -= qty
                        country_treasury[imp_c] -= total_debit
                        country_treasury[exp_c] += exp_tariff_total
                        country_treasury[imp_c] += imp_tariff_total
                        edge_capacity_used[eid] += np.float32(qty)
                        market_surplus_after_local[exp_m, gid] = max(0.0, market_surplus_after_local[exp_m, gid] - qty)

    return escrow_next_cargo_id


def stage4_clear_markets_and_trade(state: SimState) -> None:
    """Execute strictly serial Stage 4 barrier."""
    next_id = stage4_clear_markets_and_trade_kernel(
        state.current_week,
        state.country_id.shape[0],
        state.market_id.shape[0],
        state.region_id.shape[0],
        state.bldg_id.shape[0],
        state.pop_id.shape[0],
        state.edge_id.shape[0],
        state.route_id.shape[0],
        np.int64(state.escrow_next_cargo_id),
        state.country_treasury,
        state.country_laws,
        state.country_bureaucracy,
        state.market_owner_country_id,
        state.market_base_price,
        state.market_current_price,
        state.market_prev_price,
        state.market_buy_orders,
        state.market_sell_orders,
        state.region_owner_country_id,
        state.region_market_id,
        state.region_latitude,
        state.region_has_atmosphere,
        state.region_turmoil,
        state.region_market_access,
        state.region_local_goods,
        state.region_stockpile,
        state.region_stockpile_max,
        state.region_reorder_req,
        state.bldg_region_id,
        state.bldg_tier,
        state.bldg_level,
        state.bldg_employment_ratio,
        state.bldg_efficiency,
        state.bldg_cash_reserve,
        state.bldg_reserved_cash,
        state.bldg_prev_tick_actual_output,
        state.bldg_in_good_ids,
        state.bldg_out_good_ids,
        state.bldg_out_qty_per_lvl,
        state.bldg_submitted_in_qty,
        state.bldg_alloc_in_qty,
        state.bldg_revenue,
        state.bldg_input_cost,
        state.pop_region_id,
        state.pop_size,
        state.pop_cash,
        state.pop_basket_spent,
        state.pop_order_good_qty,
        state.pop_alloc_good_qty,
        state.edge_from_region,
        state.edge_to_region,
        state.edge_delta_v,
        state.edge_transit_weeks,
        state.edge_synodic_weeks,
        state.edge_window_offset,
        state.edge_capacity_max,
        state.edge_capacity_used,
        state.route_active,
        state.route_exporter_market,
        state.route_importer_market,
        state.route_edge_id,
        state.route_good_id,
        state.route_volume,
        state.route_transport_cost,
        state.route_export_tariff,
        state.route_import_tariff,
        state.route_deficit_streak,
        state.escrow_cargo_id,
        state.escrow_edge_id,
        state.escrow_origin_region,
        state.escrow_dest_region,
        state.escrow_buyer_entity_id,
        state.escrow_seller_entity_id,
        state.escrow_amount_money,
        state.escrow_good_id,
        state.escrow_qty,
        state.escrow_eta_week,
        state.escrow_status,
        state.tick_goods_consumed,
    )
    state.escrow_next_cargo_id = int(next_id)
