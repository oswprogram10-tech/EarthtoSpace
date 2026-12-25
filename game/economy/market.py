"""Stage 4: Strictly serial barrier for market clearing, physical stockpile isolation, multi-hop logistics, and TradeRoute execution."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from numba import njit

from game.core.constants import (
    ESCROW_IN_TRANSIT,
    GENERAL_GOOD_END,
    GOOD_BASE_PRICES,
    GOOD_COUNT,
    LAW_SLOT_TRADE,
    LOCAL_ELECTRICITY,
    LOCAL_GOOD_OFFSET,
    LOCAL_HABITATION,
    LOCAL_SERVICES,
    LOCAL_SHIELDING,
    LOCAL_THERMAL,
    LOCAL_TRANSPORTATION,
    MARKET_GOOD_COUNT,
    MAX_ROUTE_HOPS,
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
from game.core.indexes import SpatialIndex, build_market_good_csr, lookup_keys
from game.core.state import SimState
from game.economy.accounting import earth_grid_contract_value, space_upkeep_contract_value
from game.economy.escrow import dispatch_escrow_cargo_numba
from game.economy.boarding import order_of  # ETS-M5B-ROUTE-BOARDING-R3 (0 in every other game)
from game.economy.inbound import goes_first, landing_of, put_in_order, room_when_landing, send_off
from game.economy.inbound_fast import foresee, line_up, what_fits  # ETS-M5B-ROUTE-INTAKE-R2: the same answers with less work
from game.economy.logistics import (
    build_market_path_tables,
    build_region_path_tables,
    build_region_supply_lead_weeks,
)
from game.economy.orders import space_reorder_levels
from game.economy.route_intake import before_market


@njit(fastmath=False, nogil=True, cache=True)
def compute_phase_penalty(current_week: int, window_offset: int, synodic_weeks: int) -> float:
    """Orbital synodic launch window phase penalty in [0.0, 1.0]."""
    if synodic_weeks <= 1:
        return 0.0
    return 0.5 * (1.0 - np.cos(2.0 * np.pi * float(current_week - window_offset) / float(synodic_weeks)))


@njit(fastmath=False, nogil=True, cache=True)
def compute_latitude_multiplier(latitude_rad: float) -> float:
    """Unified launch latitude multiplier: 1.0 + 0.4 * sin^2(|lat_rad|)."""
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
def _freight_path_walks(
    orig_r: int,
    dest_r: int,
    path: np.ndarray,
    hlen: int,
    n_regions: int,
    edge_from_region: np.ndarray,
    edge_to_region: np.ndarray,
) -> bool:
    """ETS-M5B-CIVIL-CARGO-ENDPOINT-SAVE-R1: one cargo's recorded endpoints and path must agree.

    The same rule persistence.py applies to an in-transit cargo (_cargo_path_errors): the path is a walk over the
    route graph that starts at the origin region, ends at the destination region, uses each edge once, and every
    edge touches the region the walk has reached (edges are undirected). A cargo whose endpoints and path disagree
    would make the whole save unloadable, so it is never dispatched.
    """
    if hlen < 1 or hlen > path.shape[0] or orig_r < 0 or dest_r < 0 or orig_r >= n_regions or dest_r >= n_regions or orig_r == dest_r:
        return False
    node = orig_r
    for k in range(hlen):
        e = int(path[k])
        if e < 0 or e >= edge_from_region.shape[0]:
            return False
        for j in range(k):
            if int(path[j]) == e:
                return False
        a = int(edge_from_region[e])
        b = int(edge_to_region[e])
        if node == a:
            node = b
        elif node == b:
            node = a
        else:
            return False
    return node == dest_r


@njit(fastmath=False, nogil=True, cache=True)
def _freight_path_surcharge(
    path: np.ndarray,
    hlen: int,
    current_week: int,
    propellant_price: float,
    edge_from_region: np.ndarray,
    edge_delta_v: np.ndarray,
    edge_synodic_weeks: np.ndarray,
    edge_window_offset: np.ndarray,
    region_latitude: np.ndarray,
    region_has_atmosphere: np.ndarray,
) -> float:
    """Orbital surcharge per unit over a whole path: the same sum the route update and the bootstrap use."""
    total = 0.0
    for hk in range(hlen):
        eh = int(path[hk])
        pph = compute_phase_penalty(current_week, int(edge_window_offset[eh]), int(edge_synodic_weeks[eh]))
        rf = edge_from_region[eh]
        lat_m = compute_latitude_multiplier(float(region_latitude[rf])) if region_has_atmosphere[rf] == 1 else 1.0
        total += compute_effective_surcharge(float(edge_delta_v[eh]), propellant_price, 0.05, 1.0, pph) * lat_m
    return total


@njit(fastmath=False, nogil=True, cache=True)
def _civil_route_can_dispatch(
    tr: int,
    exp_m: int,
    imp_m: int,
    n_regions: int,
    route_hop_edges: np.ndarray,
    route_edge_id: np.ndarray,
    route_hop_count: np.ndarray,
    route_origin_region: np.ndarray,
    route_dest_region: np.ndarray,
    region_market_id: np.ndarray,
    mkt_orig_tbl: np.ndarray,
    mkt_dest_tbl: np.ndarray,
    edge_from_region: np.ndarray,
    edge_to_region: np.ndarray,
    reg_len_tbl: np.ndarray,
    reg_hops_tbl: np.ndarray,
    scratch: np.ndarray,
) -> bool:
    """ETS-M5B-CARGO-ALLOCATION-P2: can this civil route dispatch at all, by the endpoint rules of the dispatch itself?

    The same resolution the dispatch applies (the route's own regions while they belong to its markets, else the market tables,
    else the first edge; the R2 market-membership check; the R1 path walk with its region-path reroute). False means the
    dispatch of this route is refused whatever the quantity, so its request must not count in the proportional share
    denominator (it would shrink every valid route's share of the same export surplus). Quantity, capacity, phase window and
    treasury limits are not looked at here: those routes keep counting exactly as before.
    """
    hlen = int(route_hop_count[tr])
    if hlen <= 0:
        hlen = 1
    e0 = int(route_hop_edges[tr, 0]) if route_hop_edges[tr, 0] >= 0 else int(route_edge_id[tr])
    if e0 < 0:
        return False
    orig_r = int(route_origin_region[tr])
    dest_r = int(route_dest_region[tr])
    if orig_r < 0 or region_market_id[orig_r] != exp_m:
        orig_r = int(mkt_orig_tbl[exp_m, imp_m])
    if dest_r < 0 or region_market_id[dest_r] != imp_m:
        dest_r = int(mkt_dest_tbl[exp_m, imp_m])
    if orig_r < 0:
        orig_r = edge_from_region[e0] if region_market_id[edge_from_region[e0]] == exp_m else edge_to_region[e0]
    if dest_r < 0:
        dest_r = edge_to_region[e0] if orig_r == edge_from_region[e0] else edge_from_region[e0]
    if orig_r < 0 or dest_r < 0 or orig_r >= n_regions or dest_r >= n_regions:
        return False
    if region_market_id[orig_r] != exp_m or region_market_id[dest_r] != imp_m:
        return False
    for hk in range(scratch.shape[0]):
        if hk < hlen:
            eh = int(route_hop_edges[tr, hk])
            scratch[hk] = eh if eh >= 0 else e0
        else:
            scratch[hk] = -1
    if _freight_path_walks(orig_r, dest_r, scratch, hlen, n_regions, edge_from_region, edge_to_region):
        return True
    hl2 = int(reg_len_tbl[orig_r, dest_r])
    if hl2 <= 0 or hl2 > scratch.shape[0]:
        return False
    for hk in range(scratch.shape[0]):
        scratch[hk] = int(reg_hops_tbl[orig_r, dest_r, hk]) if hk < hl2 else -1
    return _freight_path_walks(orig_r, dest_r, scratch, hl2, n_regions, edge_from_region, edge_to_region)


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
def _top_up_reserved_cash(
    b: int,
    cost: float,
    bldg_cash_reserve: np.ndarray,
    bldg_reserved_cash: np.ndarray,
    bldg_expected_wages: np.ndarray,
    bldg_expected_tax: np.ndarray,
) -> None:
    """Power rules on (game.economy.power_rules): let a space base's power or heat-rejection plant pay this week's price out of its own cash.

    Stage 3 sets aside at most 1.5x last week's price. A price can rise more than fourfold in a week, and a reactor
    with a full store beside it and plenty of cash then got a third of its fuel and the base went short of power.
    Only the missing part is moved, never the money for this week's wages and tax, so a week without such a jump is
    computed exactly as before. Not for the others: life support has tanks to ride a jump out (buying at any price
    emptied M1's ice store sooner), and Earth's plants, whose grid is not a matter of life, bled their cash away.
    """
    missing = cost - bldg_reserved_cash[b]
    if missing <= 0.0:
        return
    free = bldg_cash_reserve[b] - bldg_expected_wages[b] - bldg_expected_tax[b]
    extra = min(missing, free)
    if extra > 0.0:
        bldg_cash_reserve[b] -= extra
        bldg_reserved_cash[b] += extra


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
def _strategic_export_reserve_table(
    n_regions: int,
    n_buildings: int,
    region_has_atmosphere: np.ndarray,
    region_stockpile_max: np.ndarray,
    region_supply_lead_weeks: np.ndarray,
    bldg_region_id: np.ndarray,
    bldg_level: np.ndarray,
    bldg_employment_ratio: np.ndarray,
    bldg_efficiency: np.ndarray,
    bldg_is_bankrupt: np.ndarray,
    bldg_in_good_ids: np.ndarray,
    bldg_submitted_in_qty: np.ndarray,
    bldg_out_good_ids: np.ndarray,
    bldg_out_qty_per_lvl: np.ndarray,
) -> np.ndarray:
    """[R, STOCKPILE_COUNT] quantity each region keeps for itself before exporting a strategic good.

    Pure depots keep 20% and consumers 50% of capacity (as before). A space colony that is a NET
    consumer of the good additionally keeps its own reorder point (orders.space_reorder_levels over
    its whole-path lead time), so it never sells off life-support stock it needs before the next
    resupply window (Psyche exported half its ice in the first 16 weeks otherwise). Net producers
    (e.g. Ceres ISRU ice) keep the plain 50% and still export. Computed once per tick.
    """
    n_sp = region_stockpile_max.shape[1]
    cons = np.zeros((n_regions, n_sp), dtype=np.float64)
    prod = np.zeros((n_regions, n_sp), dtype=np.float64)
    used = np.zeros((n_regions, n_sp), dtype=np.int8)
    for bb in range(n_buildings):
        r = bldg_region_id[bb]
        if r < 0 or r >= n_regions or bldg_is_bankrupt[bb] != 0 or bldg_level[bb] <= 0:
            continue
        for sl in range(4):
            ig = int(bldg_in_good_ids[bb, sl])
            if STOCKPILE_OFFSET <= ig < STOCKPILE_OFFSET + n_sp:
                used[r, ig - STOCKPILE_OFFSET] = 1
                cons[r, ig - STOCKPILE_OFFSET] += bldg_submitted_in_qty[bb, sl]
            og = int(bldg_out_good_ids[bb, sl])
            if STOCKPILE_OFFSET <= og < STOCKPILE_OFFSET + n_sp:
                prod[r, og - STOCKPILE_OFFSET] += (
                    bldg_out_qty_per_lvl[bb, sl]
                    * float(bldg_level[bb])
                    * min(1.0, float(bldg_employment_ratio[bb]))
                    * float(bldg_efficiency[bb])
                )
    keep = np.zeros((n_regions, n_sp), dtype=np.float64)
    for r in range(n_regions):
        lead = region_supply_lead_weeks[r] if r < region_supply_lead_weeks.shape[0] else 0.0
        for sp in range(n_sp):
            cap = region_stockpile_max[r, sp]
            if region_has_atmosphere[r] != 0 or used[r, sp] == 0:
                keep[r, sp] = 0.20 * cap
                continue
            k = 0.50 * cap
            net = cons[r, sp] - prod[r, sp]
            if net > 0.0:
                own_pt, _up_to = space_reorder_levels(net, cap, lead)
                k = max(k, min(cap, own_pt))
            keep[r, sp] = k
    return keep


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
    market_inbound_general_supply: np.ndarray,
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
    bldg_is_bankrupt: np.ndarray,
    bldg_cash_reserve: np.ndarray,
    bldg_reserved_cash: np.ndarray,
    bldg_expected_wages: np.ndarray,
    bldg_expected_tax: np.ndarray,
    power_rules: int,
    fair_export_share: int,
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
    route_hop_edges: np.ndarray,
    route_hop_count: np.ndarray,
    route_origin_region: np.ndarray,
    route_dest_region: np.ndarray,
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
    escrow_path_edges: np.ndarray,
    escrow_path_len: np.ndarray,
    escrow_current_hop: np.ndarray,
    escrow_waiting_window: np.ndarray,
    tick_goods_consumed: np.ndarray,
    mkt_orig_tbl: np.ndarray,
    mkt_dest_tbl: np.ndarray,
    mkt_hops_tbl: np.ndarray,
    mkt_len_tbl: np.ndarray,
    reg_hops_tbl: np.ndarray,
    reg_len_tbl: np.ndarray,
    n_cproj: int,
    cproj_market: np.ndarray,
    cproj_good_ids: np.ndarray,
    cproj_order_qty: np.ndarray,
    cproj_alloc_qty: np.ndarray,
    cproj_escrow_cash: np.ndarray,
    region_supply_lead_weeks: np.ndarray,
    reg_bldg_ptr: np.ndarray,
    reg_bldg_idx: np.ndarray,
    reg_pop_ptr: np.ndarray,
    reg_pop_idx: np.ndarray,
    mkt_bldg_ptr: np.ndarray,
    mkt_bldg_idx: np.ndarray,
    mkt_pop_ptr: np.ndarray,
    mkt_pop_idx: np.ndarray,
    mkt_reg_ptr: np.ndarray,
    mkt_reg_idx: np.ndarray,
    mg_out_ptr: np.ndarray,
    mg_out_idx: np.ndarray,
    mg_in_ptr: np.ndarray,
    mg_in_idx: np.ndarray,
    pair_export_waiver: np.ndarray,
    pair_waived_duty: np.ndarray,
    pair_charged_duty: np.ndarray,
    cu_market_union: np.ndarray,
    cu_union_cet: np.ndarray,
    cu_union_scope: np.ndarray,
    cu_arrived_union: np.ndarray,
    cu_dispatch_union: np.ndarray,
    cu_dispatch_free_qty: np.ndarray,
    cu_cet_charged: np.ndarray,
    cu_waived_export: np.ndarray,
    inbound_aware: int,
    in_land: np.ndarray,
    in_first: np.ndarray,
    in_after: np.ndarray,
    in_util: np.ndarray,
    in_other: np.ndarray,
    in_made: np.ndarray,
    in_site: np.ndarray,
    in_left: np.ndarray,
    in_lead: np.ndarray,
    in_booked: np.ndarray,
    in_by: int,
) -> np.int64:
    """Strictly serial Stage 4 market clearing, physical stockpile isolation, multi-hop logistics & TradeRoutes."""
    # Reset per-tick arrays (preserve edge_capacity_used from Stage 1 multi-hop departures)
    bldg_alloc_in_qty[:, :] = 0.0
    bldg_revenue[:] = 0.0
    bldg_input_cost[:] = 0.0
    pop_alloc_good_qty[:, :] = 0.0
    pop_basket_spent[:] = 0.0
    market_sell_orders[:, :] = 0.0
    if n_cproj > 0:
        cproj_alloc_qty[:, :] = 0.0

    # Shift previous prices
    for m in range(n_markets):
        for g in range(GOOD_COUNT):
            market_prev_price[m, g] = market_current_price[m, g]

    # 1) Market Access per RegionNode in ascending RegionNode.id order
    # M4-0: one pass over edges instead of edges x regions; per region the capacities are still added
    # in ascending edge order, so the sums are bit-identical to the old scan.
    reg_edge_cap = np.zeros(n_regions, dtype=np.float64)
    reg_has_edge = np.zeros(n_regions, dtype=np.int8)
    for e in range(n_edges):
        ra = edge_from_region[e]
        rb = edge_to_region[e]
        if 0 <= ra < n_regions:
            reg_edge_cap[ra] += float(edge_capacity_max[e])
            reg_has_edge[ra] = 1
        if rb != ra and 0 <= rb < n_regions:
            reg_edge_cap[rb] += float(edge_capacity_max[e])
            reg_has_edge[rb] = 1
    for r in range(n_regions):
        total_cap = reg_edge_cap[r]
        has_edge = reg_has_edge[r] != 0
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
    # General-good demand the market's own producers leave unmet this week: the most its importers can
    # sell. Routes used to grow 10% a week on price margin alone (BRZ shipped ~3,000 electronics a week
    # for ~300 of demand and its treasury paid for cargo that expired unsold).
    market_import_need = np.zeros((n_markets, MARKET_GOOD_COUNT), dtype=np.float64)
    # ETS-M44 customs union: the share of a union member market's pool of a general good this week that is in free
    # circulation in its union (own production in union territory plus the free parts of arrivals). The rest
    # is external goods not yet cleared. Buyers take both pro rata, so whatever leaves the pool unsold (re-export)
    # keeps the same composition: a departing cargo carries qty x share free and qty x (1 - share) not cleared.
    # 0 where no union is in force or the pool is empty (fail-closed: nothing is free unless shown).
    cu_free_frac = np.zeros((n_markets, MARKET_GOOD_COUNT), dtype=np.float64)

    # 2) Clear each market in ascending order (0..n_markets-1) and each market good (0..56)
    for m in range(n_markets):
        m_owner = market_owner_country_id[m]
        _, _, m_imp_rate = _trade_law_tariffs(int(country_laws[m_owner, LAW_SLOT_TRADE]))
        for g in range(MARKET_GOOD_COUNT):
            is_strategic = g >= STRATEGIC_MARKET_START
            sp_idx = g - STOCKPILE_OFFSET

            # Compute total supply S in market m
            supply_ls = 0.0
            supply_gen = 0.0
            arrived_gen = 0.0

            if not is_strategic:
                for _ix in range(mg_out_ptr[m * MARKET_GOOD_COUNT + g], mg_out_ptr[m * MARKET_GOOD_COUNT + g + 1]):  # M4-0: market buildings with g in a slot
                    b = mg_out_idx[_ix]
                    bldg_supply_contrib[b] = 0.0
                    if bldg_is_bankrupt[b] != 0 or bldg_level[b] <= 0 or region_market_id[bldg_region_id[b]] != m:
                        continue
                    for slot in range(4):
                        if int(bldg_out_good_ids[b, slot]) == g:
                            amt = bldg_prev_tick_actual_output[b, slot]
                            if amt > 0.0:
                                bldg_supply_contrib[b] += amt
                                supply_gen += amt
                if g < GENERAL_GOOD_END and m < market_inbound_general_supply.shape[0]:
                    arrived_gen = market_inbound_general_supply[m, g]
                    market_inbound_general_supply[m, g] = 0.0
                    supply_gen += arrived_gen
                if cu_market_union[m] >= 0 and supply_gen > 0.0:
                    cu_ext = arrived_gen - cu_arrived_union[m, g]
                    if cu_ext < 0.0:
                        cu_ext = 0.0
                    cu_free_frac[m, g] = max(0.0, min(1.0, (supply_gen - cu_ext) / supply_gen))
                supply_ls = supply_gen
                # All general 47 good supply clears/expires unless exported via Escrow below
                tick_goods_consumed[g] += supply_gen
            else:
                weekly_strat_prod = 0.0
                m_reorder_dem = 0.0
                m_excess_target = 0.0
                for _ix in range(mg_out_ptr[m * MARKET_GOOD_COUNT + g], mg_out_ptr[m * MARKET_GOOD_COUNT + g + 1]):  # M4-0: market buildings with g in a slot
                    b = mg_out_idx[_ix]
                    if bldg_is_bankrupt[b] != 0 or bldg_level[b] <= 0 or region_market_id[bldg_region_id[b]] != m:
                        continue
                    for slot in range(4):
                        if int(bldg_out_good_ids[b, slot]) == g:
                            weekly_strat_prod += (
                                bldg_out_qty_per_lvl[b, slot]
                                * float(bldg_level[b])
                                * float(bldg_employment_ratio[b])
                                * float(bldg_efficiency[b])
                            )
                for _ix in range(mkt_reg_ptr[m], mkt_reg_ptr[m + 1]):  # M4-0 CSR: same members, same order
                    r = mkt_reg_idx[_ix]
                    if region_market_id[r] != m:
                        continue
                    st_amt = region_stockpile[r, sp_idx]
                    max_cap_r = region_stockpile_max[r, sp_idx]
                    em_res = 0.20 * max_cap_r
                    tgt_res = em_res if region_has_atmosphere[r] == 1 else (0.50 * max_cap_r)
                    supply_ls += st_amt
                    supply_gen += max(0.0, st_amt - em_res)
                    m_excess_target += max(0.0, st_amt - tgt_res)
                    m_reorder_dem += region_reorder_req[r, sp_idx]

            market_sell_orders[m, g] = supply_ls if is_strategic else supply_gen

            # Compute total demand D in market m (essential Tier 0-2 utilities + general buildings + pops)
            d_ls = 0.0
            d_bldg_gen = 0.0
            d_pop = 0.0
            for _ix in range(mg_in_ptr[m * MARKET_GOOD_COUNT + g], mg_in_ptr[m * MARKET_GOOD_COUNT + g + 1]):  # M4-0: market buildings with g in a slot
                b = mg_in_idx[_ix]
                if region_market_id[bldg_region_id[b]] != m or bldg_is_bankrupt[b] != 0:
                    continue
                is_ls_b = bldg_tier[b] <= TIER_LIFE_SUPPORT
                for slot in range(4):
                    if int(bldg_in_good_ids[b, slot]) == g:
                        q = bldg_submitted_in_qty[b, slot]
                        if q > 0.0:
                            if is_ls_b:
                                d_ls += q
                            else:
                                d_bldg_gen += q

            for _ix in range(mkt_pop_ptr[m], mkt_pop_ptr[m + 1]):  # M4-0 CSR: same members, same order
                p = mkt_pop_idx[_ix]
                if region_market_id[pop_region_id[p]] != m or pop_size[p] <= 0:
                    continue
                q = pop_order_good_qty[p, g]
                if q > 0.0:
                    d_pop += q

            d_constr = 0.0
            for q_idx in range(n_cproj):
                if cproj_market[q_idx] != m:
                    continue
                for slot in range(4):
                    if int(cproj_good_ids[q_idx, slot]) == g:
                        cq = cproj_order_qty[q_idx, slot]
                        if cq > 0.0:
                            d_constr += cq

            d_total = d_ls + d_bldg_gen + d_pop + d_constr
            market_buy_orders[m, g] = d_total
            if not is_strategic:
                market_import_need[m, g] = max(0.0, d_total - (supply_gen - arrived_gen))

            # Clearing price
            p_base = market_base_price[m, g]
            if is_strategic:
                supply_for_price = weekly_strat_prod + max(m_excess_target, min(supply_gen, d_total))
                d_for_price = d_total + 0.15 * m_reorder_dem
            else:
                supply_for_price = supply_gen
                d_for_price = d_total
            p_curr = compute_clearing_price(p_base, supply_for_price, d_for_price)
            market_current_price[m, g] = p_curr

            # Early skip if no buy orders
            if d_total <= 0.0:
                market_surplus_after_local[m, g] = supply_gen
                continue

            # Effective import share for P2-3 domestic buyer import-tariff collection
            imp_share = 0.0
            if not is_strategic and arrived_gen > 0.0 and supply_gen > 0.0:
                imp_share = min(1.0, arrived_gen / supply_gen)
            elif is_strategic and supply_ls > 0.0:
                imp_route_vol = 0.0
                for tr in range(n_routes):
                    if route_active[tr] == 1 and route_importer_market[tr] == m and int(route_good_id[tr]) == g:
                        imp_route_vol += route_volume[tr]
                if imp_route_vol > 0.0:
                    imp_share = min(1.0, imp_route_vol / supply_ls)
            cu_u = cu_market_union[m]
            cu_on_g = (not is_strategic) and cu_u >= 0 and cu_union_scope[cu_u, g] != 0
            if cu_on_g:
                # ETS-M44 customs union in force here: arrivals in free circulation in the union pay no import duty;
                # every other arrival (non-member, excluded territory, the not-yet-cleared external part of a bonded
                # transit or re-export) pays the common external tariff instead of this member's own trade-law
                # rate, on the units bought here only. Same buyer settlement path.
                ext_arr = arrived_gen - cu_arrived_union[m, g]
                if ext_arr < 0.0:
                    ext_arr = 0.0
                imp_share = min(1.0, ext_arr / supply_gen) if (ext_arr > 0.0 and supply_gen > 0.0) else 0.0
                eff_buyer_tariff_mult = 1.0 + cu_union_cet[cu_u] * imp_share
            else:
                eff_buyer_tariff_mult = 1.0 + m_imp_rate * imp_share
            p_buyer = p_curr * eff_buyer_tariff_mult

            if not is_strategic:
                # General goods (0..46): pooled within domestic market m
                total_sold = 0.0
                total_money_paid = 0.0
                total_tariff_paid = 0.0
                ls_sold = 0.0

                if d_ls > 0.0 and supply_ls > 0.0:
                    ls_fill_ratio = 1.0 if supply_ls >= d_ls else (supply_ls / d_ls)
                    for _ix in range(mg_in_ptr[m * MARKET_GOOD_COUNT + g], mg_in_ptr[m * MARKET_GOOD_COUNT + g + 1]):  # M4-0: market buildings with g in a slot
                        b = mg_in_idx[_ix]
                        if bldg_is_bankrupt[b] != 0 or region_market_id[bldg_region_id[b]] != m or bldg_tier[b] > TIER_LIFE_SUPPORT:
                            continue
                        for slot in range(4):
                            if int(bldg_in_good_ids[b, slot]) == g:
                                want = bldg_submitted_in_qty[b, slot] * ls_fill_ratio
                                if want > 0.0:
                                    if power_rules and bldg_tier[b] <= TIER_POWER and region_has_atmosphere[bldg_region_id[b]] == 0:
                                        _top_up_reserved_cash(
                                            b, want * p_buyer, bldg_cash_reserve, bldg_reserved_cash, bldg_expected_wages, bldg_expected_tax
                                        )
                                    affordable = bldg_reserved_cash[b] / p_buyer if p_buyer > 0.0 else want
                                    filled = min(want, affordable)
                                    if filled > 0.0:
                                        base_cost = filled * p_curr
                                        t_cost_b = filled * (p_buyer - p_curr)
                                        tot_c = base_cost + t_cost_b
                                        bldg_reserved_cash[b] -= tot_c
                                        bldg_input_cost[b] += tot_c
                                        bldg_alloc_in_qty[b, slot] += filled
                                        ls_sold += filled
                                        total_sold += filled
                                        total_money_paid += base_cost
                                        total_tariff_paid += t_cost_b

                rem_gen_supply = max(0.0, supply_gen - ls_sold)
                d_gen = d_bldg_gen + d_pop + d_constr
                if d_gen > 0.0 and rem_gen_supply > 0.0:
                    gen_fill_ratio = 1.0 if rem_gen_supply >= d_gen else (rem_gen_supply / d_gen)

                    for _ix in range(mg_in_ptr[m * MARKET_GOOD_COUNT + g], mg_in_ptr[m * MARKET_GOOD_COUNT + g + 1]):  # M4-0: market buildings with g in a slot
                        b = mg_in_idx[_ix]
                        if bldg_is_bankrupt[b] != 0 or region_market_id[bldg_region_id[b]] != m or bldg_tier[b] <= TIER_LIFE_SUPPORT:
                            continue
                        for slot in range(4):
                            if int(bldg_in_good_ids[b, slot]) == g:
                                want = bldg_submitted_in_qty[b, slot] * gen_fill_ratio
                                if want > 0.0:
                                    affordable = bldg_reserved_cash[b] / p_buyer if p_buyer > 0.0 else want
                                    filled = min(want, affordable)
                                    if filled > 0.0:
                                        base_cost = filled * p_curr
                                        t_cost_b = filled * (p_buyer - p_curr)
                                        tot_c = base_cost + t_cost_b
                                        bldg_reserved_cash[b] -= tot_c
                                        bldg_input_cost[b] += tot_c
                                        bldg_alloc_in_qty[b, slot] += filled
                                        total_sold += filled
                                        total_money_paid += base_cost
                                        total_tariff_paid += t_cost_b

                    for q_idx in range(n_cproj):
                        if cproj_market[q_idx] != m:
                            continue
                        for slot in range(4):
                            if int(cproj_good_ids[q_idx, slot]) == g:
                                want = cproj_order_qty[q_idx, slot] * gen_fill_ratio
                                if want > 0.0:
                                    affordable = cproj_escrow_cash[q_idx] / p_buyer if p_buyer > 0.0 else want
                                    filled = min(want, affordable)
                                    if filled > 0.0:
                                        base_cost = filled * p_curr
                                        t_cost_q = filled * (p_buyer - p_curr)
                                        tot_c = base_cost + t_cost_q
                                        cproj_escrow_cash[q_idx] -= tot_c
                                        cproj_alloc_qty[q_idx, slot] += filled
                                        total_sold += filled
                                        total_money_paid += base_cost
                                        total_tariff_paid += t_cost_q

                    for _ix in range(mkt_pop_ptr[m], mkt_pop_ptr[m + 1]):  # M4-0 CSR: same members, same order
                        p = mkt_pop_idx[_ix]
                        if region_market_id[pop_region_id[p]] != m or pop_size[p] <= 0:
                            continue
                        want = pop_order_good_qty[p, g] * gen_fill_ratio
                        if want > 0.0:
                            affordable = pop_cash[p] / p_buyer if p_buyer > 0.0 else want
                            filled = min(want, affordable)
                            if filled > 0.0:
                                base_cost = filled * p_curr
                                t_cost_p = filled * (p_buyer - p_curr)
                                tot_c = base_cost + t_cost_p
                                pop_cash[p] -= tot_c
                                pop_basket_spent[p] += tot_c
                                pop_alloc_good_qty[p, g] += filled
                                total_sold += filled
                                total_money_paid += base_cost
                                total_tariff_paid += t_cost_p

                if total_tariff_paid > 0.0:
                    country_treasury[m_owner] += total_tariff_paid
                    if cu_on_g:
                        cu_cet_charged[m] += total_tariff_paid

                if total_money_paid > 0.0 and supply_gen > 0.0:
                    credited_local = 0.0
                    for _ix in range(mg_out_ptr[m * MARKET_GOOD_COUNT + g], mg_out_ptr[m * MARKET_GOOD_COUNT + g + 1]):  # M4-0: market buildings with g in a slot
                        b = mg_out_idx[_ix]
                        if bldg_supply_contrib[b] > 0.0:
                            share_rev = total_money_paid * (bldg_supply_contrib[b] / supply_gen)
                            bldg_revenue[b] += share_rev
                            credited_local += share_rev
                    rem_import_rev = max(0.0, total_money_paid - credited_local)
                    if rem_import_rev > 0.0:
                        country_treasury[m_owner] += rem_import_rev

                market_surplus_after_local[m, g] = max(0.0, supply_gen - total_sold)
            else:
                # P0-03 Strategic goods (47..56): strictly physical per-region stockpile clearing!
                # No region may consume another region's physical stockpile without escrow transport.
                rem_surplus_m = 0.0
                for _ix in range(mkt_reg_ptr[m], mkt_reg_ptr[m + 1]):  # M4-0 CSR: same members, same order
                    r = mkt_reg_idx[_ix]
                    if region_market_id[r] != m:
                        continue
                    r_owner = region_owner_country_id[r]
                    st_amt_r = region_stockpile[r, sp_idx]
                    em_res_r = 0.20 * region_stockpile_max[r, sp_idx]
                    avail_gen_r = max(0.0, st_amt_r - em_res_r)

                    # Sum local demand in region r only (Radiator/Power/LS utility tiers vs Industry/Pops)
                    d_ls_r = 0.0
                    d_bldg_gen_r = 0.0
                    d_pop_r = 0.0
                    for _ix in range(reg_bldg_ptr[r], reg_bldg_ptr[r + 1]):  # M4-0 CSR: same members, same order
                        b = reg_bldg_idx[_ix]
                        if bldg_region_id[b] != r or bldg_is_bankrupt[b] != 0:
                            continue
                        is_util_b = bldg_tier[b] <= TIER_LIFE_SUPPORT
                        for slot in range(4):
                            if int(bldg_in_good_ids[b, slot]) == g:
                                q = bldg_submitted_in_qty[b, slot]
                                if q > 0.0:
                                    if is_util_b:
                                        d_ls_r += q
                                    else:
                                        d_bldg_gen_r += q
                    for _ix in range(reg_pop_ptr[r], reg_pop_ptr[r + 1]):  # M4-0 CSR: same members, same order
                        p = reg_pop_idx[_ix]
                        if pop_region_id[p] != r or pop_size[p] <= 0:
                            continue
                        q = pop_order_good_qty[p, g]
                        if q > 0.0:
                            d_pop_r += q

                    sold_r = 0.0
                    ls_sold_r = 0.0
                    money_paid_r = 0.0
                    tariff_paid_r = 0.0

                    # Essential utilities (Radiator/Power/Life-Support) can draw up to full local stockpile st_amt_r
                    if d_ls_r > 0.0 and st_amt_r > 0.0:
                        ls_fill_r = 1.0 if st_amt_r >= d_ls_r else (st_amt_r / d_ls_r)
                        for _ix in range(reg_bldg_ptr[r], reg_bldg_ptr[r + 1]):  # M4-0 CSR: same members, same order
                            b = reg_bldg_idx[_ix]
                            if bldg_region_id[b] != r or bldg_is_bankrupt[b] != 0 or bldg_tier[b] > TIER_LIFE_SUPPORT:
                                continue
                            for slot in range(4):
                                if int(bldg_in_good_ids[b, slot]) == g:
                                    want = bldg_submitted_in_qty[b, slot] * ls_fill_r
                                    if want > 0.0:
                                        if power_rules and bldg_tier[b] <= TIER_POWER and region_has_atmosphere[bldg_region_id[b]] == 0:
                                            _top_up_reserved_cash(
                                                b, want * p_buyer, bldg_cash_reserve, bldg_reserved_cash, bldg_expected_wages, bldg_expected_tax
                                            )
                                        affordable = bldg_reserved_cash[b] / p_buyer if p_buyer > 0.0 else want
                                        filled = min(want, affordable)
                                        if filled > 0.0:
                                            base_cost = filled * p_curr
                                            t_cost_b = filled * (p_buyer - p_curr)
                                            tot_c = base_cost + t_cost_b
                                            bldg_reserved_cash[b] -= tot_c
                                            bldg_input_cost[b] += tot_c
                                            bldg_alloc_in_qty[b, slot] += filled
                                            ls_sold_r += filled
                                            sold_r += filled
                                            money_paid_r += base_cost
                                            tariff_paid_r += t_cost_b

                    # General industry (Tier 3) & pops CANNOT draw below regional emergency reserve (20%)
                    rem_gen_r = max(0.0, avail_gen_r - ls_sold_r)
                    d_gen_r = d_bldg_gen_r + d_pop_r
                    if d_gen_r > 0.0 and rem_gen_r > 0.0:
                        gen_fill_r = 1.0 if rem_gen_r >= d_gen_r else (rem_gen_r / d_gen_r)
                        for _ix in range(reg_bldg_ptr[r], reg_bldg_ptr[r + 1]):  # M4-0 CSR: same members, same order
                            b = reg_bldg_idx[_ix]
                            if bldg_region_id[b] != r or bldg_is_bankrupt[b] != 0 or bldg_tier[b] <= TIER_LIFE_SUPPORT:
                                continue
                            for slot in range(4):
                                if int(bldg_in_good_ids[b, slot]) == g:
                                    want = bldg_submitted_in_qty[b, slot] * gen_fill_r
                                    if want > 0.0:
                                        affordable = bldg_reserved_cash[b] / p_buyer if p_buyer > 0.0 else want
                                        filled = min(want, affordable)
                                        if filled > 0.0:
                                            base_cost = filled * p_curr
                                            t_cost_b = filled * (p_buyer - p_curr)
                                            tot_c = base_cost + t_cost_b
                                            bldg_reserved_cash[b] -= tot_c
                                            bldg_input_cost[b] += tot_c
                                            bldg_alloc_in_qty[b, slot] += filled
                                            sold_r += filled
                                            money_paid_r += base_cost
                                            tariff_paid_r += t_cost_b
                        for _ix in range(reg_pop_ptr[r], reg_pop_ptr[r + 1]):  # M4-0 CSR: same members, same order
                            p = reg_pop_idx[_ix]
                            if pop_region_id[p] != r or pop_size[p] <= 0:
                                continue
                            want = pop_order_good_qty[p, g] * gen_fill_r
                            if want > 0.0:
                                affordable = pop_cash[p] / p_buyer if p_buyer > 0.0 else want
                                filled = min(want, affordable)
                                if filled > 0.0:
                                    base_cost = filled * p_curr
                                    t_cost_p = filled * (p_buyer - p_curr)
                                    tot_c = base_cost + t_cost_p
                                    pop_cash[p] -= tot_c
                                    pop_basket_spent[p] += tot_c
                                    pop_alloc_good_qty[p, g] += filled
                                    sold_r += filled
                                    money_paid_r += base_cost
                                    tariff_paid_r += t_cost_p

                    if sold_r > 0.0:
                        sold_r = min(sold_r, region_stockpile[r, sp_idx])
                        region_stockpile[r, sp_idx] -= sold_r
                        tick_goods_consumed[g] += sold_r

                    if tariff_paid_r > 0.0:
                        country_treasury[m_owner] += tariff_paid_r

                    # Credit local producers in region r, or region stockpile owner if none
                    if money_paid_r > 0.0:
                        prod_cap_r = 0.0
                        for _ix in range(reg_bldg_ptr[r], reg_bldg_ptr[r + 1]):  # M4-0 CSR: same members, same order
                            b = reg_bldg_idx[_ix]
                            if bldg_is_bankrupt[b] != 0 or bldg_region_id[b] != r:
                                continue
                            for slot in range(4):
                                if int(bldg_out_good_ids[b, slot]) == g:
                                    prod_cap_r += (
                                        bldg_out_qty_per_lvl[b, slot]
                                        * float(bldg_level[b])
                                        * float(bldg_employment_ratio[b])
                                        * float(bldg_efficiency[b])
                                    )
                        if prod_cap_r > 0.0:
                            for _ix in range(reg_bldg_ptr[r], reg_bldg_ptr[r + 1]):  # M4-0 CSR: same members, same order
                                b = reg_bldg_idx[_ix]
                                if bldg_is_bankrupt[b] != 0 or bldg_region_id[b] != r:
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
                                    bldg_revenue[b] += money_paid_r * (b_cap / prod_cap_r)
                        else:
                            country_treasury[r_owner] += money_paid_r

                    rem_surplus_m += max(0.0, region_stockpile[r, sp_idx] - em_res_r)

                market_surplus_after_local[m, g] = rem_surplus_m

    # 3) Local Infrastructure & Public Life-Support Revenue Settlement (1:1 closed loop)
    for r in range(n_regions):
        r_owner = region_owner_country_id[r]

        # 3a) Pop payments for local infra goods (local.electricity .. local.shielding)
        for lg in range(2, 9):
            gid = LOCAL_GOOD_OFFSET + lg
            loc_sup = region_local_goods[r, lg, 0]
            loc_dem = 0.0
            for _ix in range(reg_pop_ptr[r], reg_pop_ptr[r + 1]):  # M4-0 CSR: same members, same order
                p = reg_pop_idx[_ix]
                if pop_region_id[p] == r and pop_size[p] > 0:
                    loc_dem += pop_order_good_qty[p, gid]
            if loc_dem <= 0.0:
                continue
            p_loc = region_local_goods[r, lg, 2]
            # Electricity (power rules on, game.economy.power_rules): stage 2 has just written what the facilities need;
            # the residents' order comes on top of it. Replacing it, as games without the rules still do, hides every
            # blackout from the screen, the AI and the independence rule. No other good has both: stage 2 writes no demand for transport, services and comms (last week's is still in the row).
            total_dem = loc_dem + (region_local_goods[r, lg, 1] if power_rules and lg == LOCAL_ELECTRICITY else 0.0)
            region_local_goods[r, lg, 1] = total_dem
            if loc_sup <= 0.0:
                region_local_goods[r, lg, 3] = 1.0
                continue
            fill_r = min(1.0, max(0.0, loc_sup / loc_dem))  # what residents get and pay is unchanged
            region_local_goods[r, lg, 3] = max(0.0, (total_dem - loc_sup) / total_dem)
            paid_sum = 0.0
            for _ix in range(reg_pop_ptr[r], reg_pop_ptr[r + 1]):  # M4-0 CSR: same members, same order
                p = reg_pop_idx[_ix]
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
                cap_sum = 0.0
                for _ix in range(reg_bldg_ptr[r], reg_bldg_ptr[r + 1]):  # M4-0 CSR: same members, same order
                    b = reg_bldg_idx[_ix]
                    if bldg_region_id[b] != r or bldg_is_bankrupt[b] != 0:
                        continue
                    for slot in range(4):
                        if int(bldg_out_good_ids[b, slot]) == gid:
                            cap_sum += bldg_out_qty_per_lvl[b, slot] * float(bldg_level[b]) * float(bldg_efficiency[b])
                if cap_sum > 0.0:
                    for _ix in range(reg_bldg_ptr[r], reg_bldg_ptr[r + 1]):  # M4-0 CSR: same members, same order
                        b = reg_bldg_idx[_ix]
                        if bldg_region_id[b] != r or bldg_is_bankrupt[b] != 0:
                            continue
                        b_c = 0.0
                        for slot in range(4):
                            if int(bldg_out_good_ids[b, slot]) == gid:
                                b_c += bldg_out_qty_per_lvl[b, slot] * float(bldg_level[b]) * float(bldg_efficiency[b])
                        if b_c > 0.0:
                            bldg_revenue[b] += paid_sum * (b_c / cap_sum)
                else:
                    country_treasury[r_owner] += paid_sum

        # 3b) Public infrastructure & life-support upkeep contracts for space utility tiers
        if region_has_atmosphere[r] == 0:
            for _ix in range(reg_bldg_ptr[r], reg_bldg_ptr[r + 1]):  # M4-0 CSR: same members, same order
                b = reg_bldg_idx[_ix]
                if bldg_region_id[b] != r or bldg_is_bankrupt[b] != 0 or bldg_level[b] <= 0:
                    continue
                tier = bldg_tier[b]
                if tier == TIER_RADIATOR or tier == TIER_POWER or tier == TIER_LIFE_SUPPORT:
                    eff = float(bldg_efficiency[b])
                    if eff <= 0.0:
                        continue
                    svc_val = space_upkeep_contract_value(
                        b, r, tier, eff, bldg_level, bldg_employment_ratio,
                        bldg_out_good_ids, bldg_out_qty_per_lvl, region_local_goods,
                    )
                    contract = min(svc_val, country_treasury[r_owner])
                    if contract > 0.0:
                        country_treasury[r_owner] -= contract
                        bldg_revenue[b] += contract
        elif region_has_atmosphere[r] == 1:
            # National industrial power-grid utility contract so Earth power plants remain solvent while treasury permits
            for _ix in range(reg_bldg_ptr[r], reg_bldg_ptr[r + 1]):  # M4-0 CSR: same members, same order
                b = reg_bldg_idx[_ix]
                if bldg_region_id[b] != r or bldg_is_bankrupt[b] != 0 or bldg_level[b] <= 0:
                    continue
                if bldg_tier[b] == TIER_POWER and country_treasury[r_owner] > 50_000.0:
                    eff = float(bldg_efficiency[b])
                    if eff <= 0.0:
                        continue
                    grid_need = earth_grid_contract_value(b, eff, bldg_level, bldg_employment_ratio)
                    contract = min(grid_need, max(0.0, country_treasury[r_owner] - 50_000.0))
                    if contract > 0.0:
                        country_treasury[r_owner] -= contract
                        bldg_revenue[b] += contract

    # Per-tick export reserve per (region, strategic good): computed once, used by §4 and §5
    export_keep = _strategic_export_reserve_table(
        n_regions, n_buildings, region_has_atmosphere, region_stockpile_max, region_supply_lead_weeks,
        bldg_region_id, bldg_level, bldg_employment_ratio, bldg_efficiency, bldg_is_bankrupt,
        bldg_in_good_ids, bldg_submitted_in_qty, bldg_out_good_ids, bldg_out_qty_per_lvl,
    )

    # 4) Strategic Stockpile Auto-Reorder Dispatch (direct + multi-hop within same market or owner)
    path_buf = np.full(MAX_ROUTE_HOPS, -1, dtype=np.int32)
    fill_buf = np.zeros(STRATEGIC_MARKET_END - STRATEGIC_MARKET_START, dtype=np.float64)
    gid_buf = np.zeros(STRATEGIC_MARKET_END - STRATEGIC_MARKET_START, dtype=np.int64)
    for dest_r in range(n_regions):
        dest_owner = region_owner_country_id[dest_r]
        dest_mkt = region_market_id[dest_r]
        # Emptiest store first: when the treasury cannot pay for every reorder, the good closest to running
        # out is bought before fuller ones (AI-off Shackleton died of no nuclear fuel with a full ice store
        # because goods were always paid for in id order). Stable insertion sort, ties by good id.
        n_sg = STRATEGIC_MARKET_END - STRATEGIC_MARKET_START
        for k in range(n_sg):
            g_k = STRATEGIC_MARKET_START + k
            cap_k = region_stockpile_max[dest_r, g_k - STOCKPILE_OFFSET]
            fill_buf[k] = region_stockpile[dest_r, g_k - STOCKPILE_OFFSET] / cap_k if cap_k > 0.0 else 1.0
            gid_buf[k] = g_k
            j = k
            while j > 0 and fill_buf[j - 1] > fill_buf[j]:
                tf = fill_buf[j - 1]
                fill_buf[j - 1] = fill_buf[j]
                fill_buf[j] = tf
                tg = gid_buf[j - 1]
                gid_buf[j - 1] = gid_buf[j]
                gid_buf[j] = tg
                j -= 1
        for k_ord in range(n_sg):
            gid = int(gid_buf[k_ord])
            sp_idx = gid - STOCKPILE_OFFSET
            req = region_reorder_req[dest_r, sp_idx]
            if req <= 0.0:
                continue

            for hop_pref in range(1, MAX_ROUTE_HOPS + 1):
                if req <= 0.0:
                    break
                for orig_r in range(n_regions):
                    if req <= 0.0:
                        break
                    if orig_r == dest_r:
                        continue
                    if int(reg_len_tbl[orig_r, dest_r]) != hop_pref:
                        continue
                    if region_market_id[orig_r] != dest_mkt and region_owner_country_id[orig_r] != dest_owner:
                        continue
                    # Depots keep 20%, consumers 50% or their own lead-time reorder point
                    keep_qty = export_keep[orig_r, sp_idx]
                    avail_surplus = max(0.0, region_stockpile[orig_r, sp_idx] - keep_qty)
                    if avail_surplus <= 0.0:
                        continue
                    hlen = hop_pref

                    # Check blockaded hops & bottleneck capacity; charge current-week capacity ONLY on hop 0 (P0-07)
                    e0 = int(reg_hops_tbl[orig_r, dest_r, 0])
                    pp0 = compute_phase_penalty(current_week, int(edge_window_offset[e0]), int(edge_synodic_weeks[e0]))
                    if pp0 >= 0.35:
                        continue
                    cap_rem = float(edge_capacity_max[e0]) - float(edge_capacity_used[e0])
                    blockaded = edge_capacity_max[e0] <= 0.0
                    if not blockaded:
                        for hk in range(1, hlen):
                            eh = int(reg_hops_tbl[orig_r, dest_r, hk])
                            if eh < 0 or edge_capacity_max[eh] <= 0.0:
                                blockaded = True
                                break
                            if float(edge_capacity_max[eh]) < cap_rem:
                                cap_rem = float(edge_capacity_max[eh])
                    if blockaded or cap_rem <= 0.0:
                        continue

                    m_orig = region_market_id[orig_r]
                    unit_price = market_current_price[m_orig, gid]
                    prop_price = market_current_price[m_orig, 50]
                    surcharge = 0.0
                    for hk in range(hlen):
                        eh = int(reg_hops_tbl[orig_r, dest_r, hk])
                        pph = compute_phase_penalty(current_week, int(edge_window_offset[eh]), int(edge_synodic_weeks[eh]))
                        rf = edge_from_region[eh]
                        lat_m = compute_latitude_multiplier(float(region_latitude[rf])) if region_has_atmosphere[rf] == 1 else 1.0
                        surcharge += compute_effective_surcharge(float(edge_delta_v[eh]), prop_price, 0.05, 1.0, pph) * lat_m
                    total_unit_cost = unit_price + surcharge

                    max_by_cash = country_treasury[dest_owner] / total_unit_cost if total_unit_cost > 0.0 else req
                    ship_qty = min(req, min(avail_surplus, min(cap_rem, max_by_cash)))
                    if ship_qty < 1e-6:
                        continue
                    for hk in range(MAX_ROUTE_HOPS):
                        path_buf[hk] = reg_hops_tbl[orig_r, dest_r, hk] if hk < hlen else -1
                    if inbound_aware == 2:  # B (ICE-R2 "I"): the refill order also sends only what fits in the week it lands
                        ship_qty = what_fits(
                            ship_qty, dest_r, gid, current_week, path_buf, hlen, escrow_status, escrow_cargo_id, escrow_good_id,
                            escrow_eta_week, escrow_edge_id, escrow_qty, escrow_path_edges, escrow_path_len, escrow_current_hop,
                            escrow_waiting_window, escrow_dest_region, edge_transit_weeks, edge_synodic_weeks, edge_window_offset,
                            edge_capacity_max, in_booked, in_first, in_after, in_land,
                            region_stockpile[dest_r, sp_idx], region_stockpile_max[dest_r, sp_idx], in_util[dest_r, sp_idx],
                            in_other[dest_r, sp_idx], in_made[dest_r, sp_idx], in_site[dest_r, sp_idx], in_left[dest_r, sp_idx], in_by,
                        )
                        if ship_qty < 1e-6:
                            continue

                    total_money = ship_qty * total_unit_cost
                    orig_owner = region_owner_country_id[orig_r]
                    buyer_eid = (np.int64(OWNER_COUNTRY) << np.int64(56)) | (np.int64(dest_owner) & np.int64(0xFFFFFFFF))
                    seller_eid = (np.int64(OWNER_COUNTRY) << np.int64(56)) | (np.int64(orig_owner) & np.int64(0xFFFFFFFF))

                    tw0 = int(edge_transit_weeks[e0])
                    eta = current_week + (tw0 if tw0 >= 1 else 1)
                    slot, escrow_next_cargo_id = dispatch_escrow_cargo_numba(
                        e0,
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
                        escrow_path_edges,
                        escrow_path_len,
                        escrow_current_hop,
                        escrow_waiting_window,
                        path_buf,
                        hlen,
                    )
                    if slot >= 0:
                        region_stockpile[orig_r, sp_idx] -= ship_qty
                        if inbound_aware != 0:  # counted at once by whatever asks later this week
                            in_land[slot], in_booked, in_crowded = send_off(
                                ship_qty, gid, current_week, path_buf, hlen, edge_transit_weeks, edge_synodic_weeks,
                                edge_window_offset, edge_capacity_max, in_booked,
                            )
                            if in_crowded == 0:
                                put_in_order(in_first, in_after, in_land, dest_r, sp_idx, slot)
                            else:  # who boards first is the cargo rule's to say: ask it about the whole table
                                in_new, in_booked = foresee(
                                    current_week, escrow_status, escrow_cargo_id, escrow_good_id, escrow_eta_week, escrow_edge_id,
                                    escrow_qty, escrow_path_edges, escrow_path_len, escrow_current_hop, escrow_waiting_window,
                                    edge_transit_weeks, edge_synodic_weeks, edge_window_offset, edge_capacity_max, in_by,
                                )
                                in_land[:] = in_new
                                line_up(in_land, escrow_dest_region, escrow_good_id, in_first, in_after)
                        country_treasury[dest_owner] -= total_money
                        edge_capacity_used[e0] += np.float32(ship_qty)
                        market_surplus_after_local[m_orig, gid] = max(0.0, market_surplus_after_local[m_orig, gid] - ship_qty)
                        req -= ship_qty
                        region_reorder_req[dest_r, sp_idx] = req

    # ETS-M5B-ROUTE-INTAKE-R2: the last answer of room_when_landing per store, for the landing week and stock it was asked with;
    # forgotten when the list of cargo on its way to that store changes. Everything else it depends on stands still this week.
    in_room = np.zeros(in_first.shape, dtype=np.float64)
    in_room_stock = np.zeros(in_first.shape, dtype=np.float64)
    in_room_week = np.full(in_first.shape, -1, dtype=np.int64)

    # 5) Inter-Market TradeRoutes (General 0..46 + Strategic 47..56, full multi-hop & tariff fix)
    if n_markets >= 2 and n_edges > 0:
        active_by_country = np.zeros(n_countries, dtype=np.int32)
        for tr in range(n_routes):
            if route_active[tr] == 1:
                imp_m = route_importer_market[tr]
                imp_c = market_owner_country_id[imp_m]
                active_by_country[imp_c] += 1

        # Two routes carrying the same good in opposite directions between the same two markets only move
        # stock back and forth, each leg paid by its importer (2035 AI-on: Bennu -> Moon 454 nuclear fuel a
        # week while Moon -> Bennu carried 371 back on BRZ's money). Only the larger leg runs; the smaller
        # one ships nothing and shrinks until it closes. Equal volumes: the older (lower id) route wins.
        route_reverse_dominated = np.zeros(n_routes, dtype=np.int8)
        for tr in range(n_routes):
            if route_active[tr] != 1:
                continue
            for tr2 in range(n_routes):
                if (
                    tr2 != tr
                    and route_active[tr2] == 1
                    and route_good_id[tr2] == route_good_id[tr]
                    and route_exporter_market[tr2] == route_importer_market[tr]
                    and route_importer_market[tr2] == route_exporter_market[tr]
                    and (route_volume[tr2] > route_volume[tr] or (route_volume[tr2] == route_volume[tr] and tr2 < tr))
                ):
                    route_reverse_dominated[tr] = 1
                    break

        # Update existing active routes & prune blockaded or < 0.5 volume
        for tr in range(n_routes):
            if route_active[tr] != 1:
                continue
            exp_m = route_exporter_market[tr]
            imp_m = route_importer_market[tr]
            gid = int(route_good_id[tr])

            exp_c = market_owner_country_id[exp_m]
            imp_c = market_owner_country_id[imp_m]
            exp_ok, exp_rate, _ = _trade_law_tariffs(int(country_laws[exp_c, LAW_SLOT_TRADE]))
            imp_ok, _, imp_rate = _trade_law_tariffs(int(country_laws[imp_c, LAW_SLOT_TRADE]))
            if pair_export_waiver[exp_c, imp_c] != 0:
                exp_rate = 0.0  # ETS-M44-A: a treaty in force between the two countries waives the export duty
            cu_ue = cu_market_union[exp_m]
            cu_ui = cu_market_union[imp_m]
            if cu_ui >= 0 and gid < STRATEGIC_MARKET_START and cu_union_scope[cu_ui, gid] != 0:
                if cu_ue == cu_ui:
                    exp_rate = 0.0  # ETS-M44 internal leg: no export duty between members' union territory
                    imp_rate = cu_union_cet[cu_ui] * (1.0 - cu_free_frac[exp_m, gid])
                else:
                    imp_rate = cu_union_cet[cu_ui]
            if not exp_ok or not imp_ok:
                route_active[tr] = 0
                route_volume[tr] = 0.0
                continue

            hlen = int(route_hop_count[tr])
            if hlen <= 0:
                hlen = 1
                route_hop_count[tr] = np.int8(1)
                route_hop_edges[tr, 0] = route_edge_id[tr]
            if route_origin_region[tr] < 0 and 0 <= mkt_orig_tbl[exp_m, imp_m]:
                route_origin_region[tr] = mkt_orig_tbl[exp_m, imp_m]
            if route_dest_region[tr] < 0 and 0 <= mkt_dest_tbl[exp_m, imp_m]:
                route_dest_region[tr] = mkt_dest_tbl[exp_m, imp_m]

            blockaded = False
            any_hop_closed = False
            max_cap = 1e18
            t_cost = 0.0
            prop_p = market_current_price[exp_m, 50]
            for hk in range(hlen):
                eh = int(route_hop_edges[tr, hk]) if hk < MAX_ROUTE_HOPS else -1
                if eh < 0:
                    eh = route_edge_id[tr]
                if eh < 0 or edge_capacity_max[eh] <= 0.0:
                    blockaded = True
                    break
                if float(edge_capacity_max[eh]) < max_cap:
                    max_cap = float(edge_capacity_max[eh])
                pph = compute_phase_penalty(current_week, int(edge_window_offset[eh]), int(edge_synodic_weeks[eh]))
                if pph >= 0.35:
                    any_hop_closed = True
                rf = edge_from_region[eh]
                lat_m = compute_latitude_multiplier(float(region_latitude[rf])) if region_has_atmosphere[rf] == 1 else 1.0
                t_cost += compute_effective_surcharge(float(edge_delta_v[eh]), prop_p, 0.05, 1.0, pph) * lat_m

            if blockaded:
                route_active[tr] = 0
                route_volume[tr] = 0.0
                continue

            p_exp = market_current_price[exp_m, gid]
            p_imp = market_current_price[imp_m, gid]
            exp_t = p_exp * exp_rate
            imp_t = p_imp * imp_rate
            route_transport_cost[tr] = t_cost
            route_export_tariff[tr] = exp_t
            route_import_tariff[tr] = imp_t

            net_margin = p_imp - (p_exp + t_cost + exp_t + imp_t)
            if gid < STRATEGIC_MARKET_START and market_import_need[imp_m, gid] <= 0.0 and net_margin > 0.0:
                # Price margin but nobody left to sell to: shrink instead of growing into expiring cargo
                net_margin = -1e-9
            if route_reverse_dominated[tr] != 0 and net_margin > 0.0:
                net_margin = -1e-9
            if any_hop_closed:
                # Hold deficit streak and route volume steady while waiting on synodic orbital alignment
                if net_margin > 0.0:
                    route_deficit_streak[tr] = 0
                    new_vol = min(max_cap, route_volume[tr] * 1.10)
                    route_volume[tr] = new_vol
            else:
                if net_margin <= 0.0:
                    route_deficit_streak[tr] += 1
                else:
                    route_deficit_streak[tr] = 0
                sign_m = 1.0 if net_margin > 0.0 else (-1.0 if net_margin < 0.0 else 0.0)
                new_vol = route_volume[tr] * (1.0 + 0.10 * sign_m)
                if new_vol > max_cap:
                    new_vol = max_cap
                if new_vol < 0.5:
                    route_active[tr] = 0
                    route_volume[tr] = 0.0
                    active_by_country[imp_c] = max(0, active_by_country[imp_c] - 1)
                else:
                    route_volume[tr] = new_vol

        # Bootstrap new profitable routes (0 -> positive) across all connected market pairs & 57 goods
        for exp_m in range(n_markets):
            exp_c = market_owner_country_id[exp_m]
            exp_ok, exp_rate, _ = _trade_law_tariffs(int(country_laws[exp_c, LAW_SLOT_TRADE]))
            if not exp_ok:
                continue
            for imp_m in range(n_markets):
                if exp_m == imp_m:
                    continue
                hlen = int(mkt_len_tbl[exp_m, imp_m])
                if hlen <= 0:
                    continue
                e0 = int(mkt_hops_tbl[exp_m, imp_m, 0])
                pp0 = compute_phase_penalty(current_week, int(edge_window_offset[e0]), int(edge_synodic_weeks[e0]))
                if pp0 >= 0.35:
                    continue

                imp_c = market_owner_country_id[imp_m]
                imp_ok, _, imp_rate = _trade_law_tariffs(int(country_laws[imp_c, LAW_SLOT_TRADE]))
                if not imp_ok:
                    continue

                # Compute multi-hop transport cost once per connected market pair
                t_cost = 0.0
                prop_p = market_current_price[exp_m, 50]
                pair_ok = True
                for hk in range(hlen):
                    eh = int(mkt_hops_tbl[exp_m, imp_m, hk])
                    if eh < 0 or edge_capacity_max[eh] <= 0.0:
                        pair_ok = False
                        break
                    pph = compute_phase_penalty(current_week, int(edge_window_offset[eh]), int(edge_synodic_weeks[eh]))
                    rf = edge_from_region[eh]
                    lat_m = compute_latitude_multiplier(float(region_latitude[rf])) if region_has_atmosphere[rf] == 1 else 1.0
                    t_cost += compute_effective_surcharge(float(edge_delta_v[eh]), prop_p, 0.05, 1.0, pph) * lat_m
                if not pair_ok:
                    continue

                max_routes_allowed = 8 + int(max(0.0, float(country_bureaucracy[imp_c])) // 20.0)
                # Bootstrap life-support & fuel strategic goods before luxury/general goods
                for g_step in range(MARKET_GOOD_COUNT):
                    if g_step == 0:
                        gid = 49
                    elif g_step == 1:
                        gid = 52
                    elif g_step == 2:
                        gid = 50
                    elif g_step == 3:
                        gid = 51
                    elif g_step == 4:
                        gid = 48
                    elif g_step == 5:
                        gid = 47
                    else:
                        gid = g_step - 6
                        if gid >= 47:
                            gid += 6
                    if active_by_country[imp_c] >= max_routes_allowed:
                        break
                    surplus = market_surplus_after_local[exp_m, gid]
                    if surplus < 1.0:
                        continue

                    exists = False
                    free_slot = -1
                    for tr in range(n_routes):
                        if route_active[tr] == 1:
                            if int(route_good_id[tr]) == gid and (
                                (route_exporter_market[tr] == exp_m and route_importer_market[tr] == imp_m)
                                or (route_exporter_market[tr] == imp_m and route_importer_market[tr] == exp_m)
                            ):
                                # Same route, or one already carrying this good the other way
                                exists = True
                                break
                        elif free_slot == -1:
                            free_slot = tr
                    if exists or free_slot == -1:
                        continue

                    p_base = market_base_price[exp_m, gid]
                    p_exp = market_current_price[exp_m, gid]
                    p_imp = market_current_price[imp_m, gid]
                    exp_t = p_exp * (0.0 if pair_export_waiver[exp_c, imp_c] != 0 else exp_rate)
                    imp_t = p_imp * imp_rate
                    cu_ui = cu_market_union[imp_m]
                    if cu_ui >= 0 and gid < STRATEGIC_MARKET_START and cu_union_scope[cu_ui, gid] != 0:
                        if cu_market_union[exp_m] == cu_ui:
                            exp_t = 0.0
                            imp_t = p_imp * cu_union_cet[cu_ui] * (1.0 - cu_free_frac[exp_m, gid])
                        else:
                            imp_t = p_imp * cu_union_cet[cu_ui]
                    net_margin = p_imp - (p_exp + t_cost + exp_t + imp_t)

                    if gid < STRATEGIC_MARKET_START and market_import_need[imp_m, gid] <= 0.0:
                        continue
                    if net_margin > 0.05 * p_base:
                        seed_vol = max(1.0, min(25.0, 0.05 * surplus))
                        route_active[free_slot] = 1
                        route_exporter_market[free_slot] = exp_m
                        route_importer_market[free_slot] = imp_m
                        route_edge_id[free_slot] = e0
                        route_origin_region[free_slot] = mkt_orig_tbl[exp_m, imp_m]
                        route_dest_region[free_slot] = mkt_dest_tbl[exp_m, imp_m]
                        route_hop_count[free_slot] = np.int8(hlen)
                        for hk in range(MAX_ROUTE_HOPS):
                            route_hop_edges[free_slot, hk] = mkt_hops_tbl[exp_m, imp_m, hk] if hk < hlen else -1
                        route_good_id[free_slot] = np.int16(gid)
                        route_volume[free_slot] = seed_vol
                        route_transport_cost[free_slot] = t_cost
                        route_export_tariff[free_slot] = exp_t
                        route_import_tariff[free_slot] = imp_t
                        route_deficit_streak[free_slot] = 0
                        active_by_country[imp_c] += 1

        # Execute active TradeRoutes: prioritize life-support & strategic fuel before commercial general goods (BUG-01)
        for exp_m in range(n_markets):
            for g_step in range(MARKET_GOOD_COUNT):
                if g_step == 0:
                    gid = 49
                elif g_step == 1:
                    gid = 52
                elif g_step == 2:
                    gid = 50
                elif g_step == 3:
                    gid = 47
                elif g_step == 4:
                    gid = 48
                elif g_step == 5:
                    gid = 51
                elif g_step < 10:
                    gid = g_step - 6 + 53
                else:
                    gid = g_step - 10
                    if gid >= 47:
                        gid += 10
                surplus = market_surplus_after_local[exp_m, gid]
                if surplus <= 0.0:
                    continue
                is_strat_g = gid >= STRATEGIC_MARKET_START
                sp_idx = gid - STOCKPILE_OFFSET

                req_sum = 0.0
                for tr in range(n_routes):
                    if route_reverse_dominated[tr] != 0:
                        continue
                    if route_active[tr] == 1 and route_exporter_market[tr] == exp_m and int(route_good_id[tr]) == gid:
                        e0 = int(route_hop_edges[tr, 0]) if route_hop_edges[tr, 0] >= 0 else int(route_edge_id[tr])
                        if e0 >= 0 and edge_capacity_max[e0] > 0.0:
                            pp0 = compute_phase_penalty(current_week, int(edge_window_offset[e0]), int(edge_synodic_weeks[e0]))
                            if pp0 < 0.35 or is_strat_g:
                                # ETS-M5B-CARGO-ALLOCATION-P2: a civil route whose dispatch is refused for its endpoints (no endpoint of
                                # its own market, no path) asks for nothing: it must not dilute the share of the valid routes.
                                if not is_strat_g and not _civil_route_can_dispatch(
                                    tr, exp_m, int(route_importer_market[tr]), n_regions, route_hop_edges, route_edge_id,
                                    route_hop_count, route_origin_region, route_dest_region, region_market_id, mkt_orig_tbl,
                                    mkt_dest_tbl, edge_from_region, edge_to_region, reg_len_tbl, reg_hops_tbl, path_buf,
                                ):
                                    continue
                                req_sum += route_volume[tr]
                if req_sum <= 0.0:
                    continue

                share_pool = surplus
                if fair_export_share and is_strat_g:
                    # Design 7.4: importers competing for one export surplus share it by requested volume. Only the
                    # stock above each region's export reserve (export_keep) can leave; `surplus` counts the stock
                    # above the 20% emergency reserve. Shares of that larger number let the first route slots take all
                    # that could leave, week after week, and the later ones (the hub's ice) shipped nothing.
                    share_pool = 0.0
                    for _ix in range(mkt_reg_ptr[exp_m], mkt_reg_ptr[exp_m + 1]):
                        oa = mkt_reg_idx[_ix]
                        share_pool += max(0.0, region_stockpile[oa, sp_idx] - export_keep[oa, sp_idx])
                    share_pool = min(share_pool, surplus)
                scale = 1.0 if share_pool >= req_sum else (share_pool / req_sum)

                for tr in range(n_routes):
                    if route_active[tr] != 1 or route_exporter_market[tr] != exp_m or int(route_good_id[tr]) != gid:
                        continue
                    if route_reverse_dominated[tr] != 0:
                        continue
                    imp_m = route_importer_market[tr]
                    hlen = int(route_hop_count[tr])
                    if hlen <= 0:
                        hlen = 1
                    e0 = int(route_hop_edges[tr, 0]) if route_hop_edges[tr, 0] >= 0 else int(route_edge_id[tr])
                    if e0 < 0:
                        continue

                    orig_r = int(route_origin_region[tr])
                    dest_r = int(route_dest_region[tr])
                    if orig_r < 0 or region_market_id[orig_r] != exp_m:
                        orig_r = int(mkt_orig_tbl[exp_m, imp_m])
                    if dest_r < 0 or region_market_id[dest_r] != imp_m:
                        dest_r = int(mkt_dest_tbl[exp_m, imp_m])
                    if orig_r < 0:
                        orig_r = edge_from_region[e0] if region_market_id[edge_from_region[e0]] == exp_m else edge_to_region[e0]
                    if dest_r < 0:
                        dest_r = edge_to_region[e0] if orig_r == edge_from_region[e0] else edge_from_region[e0]

                    for hk in range(MAX_ROUTE_HOPS):
                        if hk < hlen:
                            eh = int(route_hop_edges[tr, hk])
                            path_buf[hk] = eh if eh >= 0 else e0
                        else:
                            path_buf[hk] = -1

                    t_cost_unit = route_transport_cost[tr]

                    # For strategic goods, match actual exporting surplus region -> needy open-window destination
                    if is_strat_g:
                        best_score = -1e18
                        best_oa = -1
                        best_db = -1
                        best_hlen = 0
                        in_today = -1e18  # inbound: the best pair by today's rule, and whether its store has no limit at all
                        in_today_open = 0
                        in_open_oa = in_open_db = -1
                        in_open_hlen = 0
                        for oa in range(n_regions):
                            if region_market_id[oa] != exp_m:
                                continue
                            keep_oa = export_keep[oa, sp_idx]
                            avail_oa = max(0.0, region_stockpile[oa, sp_idx] - keep_oa)
                            if avail_oa < 1e-6:
                                continue
                            for db in range(n_regions):
                                if region_market_id[db] != imp_m:
                                    continue
                                rcap_db = region_stockpile_max[db, sp_idx]
                                room_db = max(0.0, rcap_db - region_stockpile[db, sp_idx]) if rcap_db > 0.0 else 1000.0
                                if room_db < 1e-6 and inbound_aware == 0:
                                    continue
                                cand_len = int(reg_len_tbl[oa, db])
                                if cand_len <= 0:
                                    continue
                                ce0 = int(reg_hops_tbl[oa, db, 0])
                                if ce0 < 0 or edge_capacity_max[ce0] <= 0.0:
                                    continue
                                if compute_phase_penalty(current_week, int(edge_window_offset[ce0]), int(edge_synodic_weeks[ce0])) >= 0.35:
                                    continue
                                c_blocked = False
                                for chk in range(1, cand_len):
                                    ceh = int(reg_hops_tbl[oa, db, chk])
                                    if ceh < 0 or edge_capacity_max[ceh] <= 0.0:
                                        c_blocked = True
                                        break
                                if c_blocked:
                                    continue
                                req_db = region_reorder_req[db, sp_idx]
                                # Prioritize starving or below-target space colonies needing this strategic good
                                fill_db = (region_stockpile[db, sp_idx] / rcap_db) if rcap_db > 0.0 else 1.0
                                if inbound_aware != 0:  # game.economy.inbound: room in the week it lands
                                    if room_db >= 1e-6:
                                        sc_pair = (10000.0 if req_db > 0.0 else 0.0) + (1.0 - fill_db) * 500.0 + min(avail_oa, room_db) - 50.0 * float(cand_len)
                                        if sc_pair > in_today:
                                            in_today = sc_pair
                                            in_today_open = 0
                                            if rcap_db <= 0.0:
                                                in_today_open = 1
                                                in_open_oa = oa
                                                in_open_db = db
                                                in_open_hlen = cand_len
                                    if rcap_db <= 0.0:
                                        continue
                                    in_cls = goes_first(gid)
                                    if in_lead[in_cls, oa, db] == 0:
                                        in_lead[in_cls, oa, db] = landing_of(
                                            1.0, gid, current_week, reg_hops_tbl[oa, db], cand_len, edge_transit_weeks,
                                            edge_synodic_weeks, edge_window_offset, edge_capacity_max, in_booked,
                                        )
                                    if best_oa >= 0:  # there is never more room than the store holds: can that still be the best pair?
                                        sc_pair = (10000.0 if req_db > 0.0 else 0.0) + (1.0 - fill_db) * 500.0 + min(avail_oa, rcap_db * (1.0 + 1e-9) + 1e-6) - 50.0 * float(cand_len)
                                        if sc_pair <= best_score:
                                            continue
                                    if in_room_week[db, sp_idx] != in_lead[in_cls, oa, db] or in_room_stock[db, sp_idx] != region_stockpile[db, sp_idx]:
                                        in_room[db, sp_idx] = room_when_landing(
                                            in_lead[in_cls, oa, db], current_week, in_first[db, sp_idx], in_after, in_land, escrow_qty,
                                            region_stockpile[db, sp_idx], rcap_db, in_util[db, sp_idx], in_other[db, sp_idx],
                                            in_made[db, sp_idx], in_site[db, sp_idx], in_left[db, sp_idx],
                                        )
                                        in_room_week[db, sp_idx] = in_lead[in_cls, oa, db]
                                        in_room_stock[db, sp_idx] = region_stockpile[db, sp_idx]
                                    room_db = in_room[db, sp_idx]
                                    if room_db < 1e-6:
                                        continue
                                sc_pair = (10000.0 if req_db > 0.0 else 0.0) + (1.0 - fill_db) * 500.0 + min(avail_oa, room_db) - 50.0 * float(cand_len)
                                if sc_pair > best_score:
                                    best_score = sc_pair
                                    best_oa = oa
                                    best_db = db
                                    best_hlen = cand_len
                        if inbound_aware != 0:
                            # Stores with a limit are judged. One without (limit 0) is served when today's rule picks it, never
                            # only because the others will be full; with nowhere left to send to, the route rests this week.
                            if in_today_open != 0:
                                best_oa = in_open_oa
                                best_db = in_open_db
                                best_hlen = in_open_hlen
                            elif best_oa < 0 and in_today > -1e17:
                                continue
                        if best_oa >= 0 and best_db >= 0:
                            orig_r = best_oa
                            dest_r = best_db
                            hlen = best_hlen
                            e0 = int(reg_hops_tbl[orig_r, dest_r, 0])
                            for hk in range(MAX_ROUTE_HOPS):
                                path_buf[hk] = int(reg_hops_tbl[orig_r, dest_r, hk]) if hk < hlen else -1
                            prop_p2 = market_current_price[exp_m, 50]
                            t_cost_unit = 0.0
                            for hk in range(hlen):
                                eh = int(path_buf[hk])
                                pph = compute_phase_penalty(current_week, int(edge_window_offset[eh]), int(edge_synodic_weeks[eh]))
                                rf = edge_from_region[eh]
                                lat_m = compute_latitude_multiplier(float(region_latitude[rf])) if region_has_atmosphere[rf] == 1 else 1.0
                                t_cost_unit += compute_effective_surcharge(float(edge_delta_v[eh]), prop_p2, 0.05, 1.0, pph) * lat_m

                    # ETS-M5B-CARGO-MARKET-ENDPOINT-R2: the origin and destination chosen above must really belong to the
                    # exporter and importer MARKET of this route. The route's own regions and the market tables are taken
                    # only while they do; but when neither exists (market pair with no replacement endpoint, e.g. after an
                    # independence with the external edges closed) the endpoint was taken from the first edge of the stored
                    # path WITHOUT looking at its market, so a seller dispatched stock of a region that belongs to another
                    # market and was paid for it (a physically valid path let the strict save check pass). With no endpoint
                    # of the right market, or no path for it, nothing is dispatched: no debit, no stock, no reservation.
                    # Cargo already in transit is not revalidated and persisted routes are not migrated: this is the check
                    # of a NEW dispatch only. Endpoints that do belong pass unchanged (valid trajectories are identical).
                    if (
                        orig_r < 0
                        or dest_r < 0
                        or orig_r >= n_regions
                        or dest_r >= n_regions
                        or region_market_id[orig_r] != exp_m
                        or region_market_id[dest_r] != imp_m
                    ):
                        continue

                    # ETS-M5B-CIVIL-CARGO-ENDPOINT-SAVE-R1: endpoints, path, freight cost and capacity of one cargo are
                    # chosen together. The block above keeps a route's own regions only while they still belong to its
                    # markets; when a region changed market (an independence, a transfer) the endpoint is taken from the
                    # market tables but the route's older path was kept, so the cargo named regions its path did not
                    # connect and no save of the game could be loaded again. Cargo whose endpoints and path agree is
                    # dispatched exactly as before. If they disagree, a civil cargo goes by the existing region-to-region
                    # path between the endpoints it already has (no new route, no new endpoint) with the freight cost of
                    # THAT path; with no such path, or for a strategic cargo that found no region pair, nothing is shipped.
                    if not _freight_path_walks(orig_r, dest_r, path_buf, hlen, n_regions, edge_from_region, edge_to_region):
                        if is_strat_g:
                            continue
                        if orig_r < 0 or dest_r < 0 or orig_r >= n_regions or dest_r >= n_regions or orig_r == dest_r:
                            continue
                        hl2 = int(reg_len_tbl[orig_r, dest_r])
                        if hl2 <= 0 or hl2 > MAX_ROUTE_HOPS:
                            continue
                        for hk in range(MAX_ROUTE_HOPS):
                            path_buf[hk] = int(reg_hops_tbl[orig_r, dest_r, hk]) if hk < hl2 else -1
                        hlen = hl2
                        if not _freight_path_walks(orig_r, dest_r, path_buf, hlen, n_regions, edge_from_region, edge_to_region):
                            continue
                        e0 = int(path_buf[0])
                        t_cost_unit = _freight_path_surcharge(
                            path_buf, hlen, current_week, market_current_price[exp_m, 50], edge_from_region, edge_delta_v,
                            edge_synodic_weeks, edge_window_offset, region_latitude, region_has_atmosphere,
                        )

                    pp0 = compute_phase_penalty(current_week, int(edge_window_offset[e0]), int(edge_synodic_weeks[e0]))
                    if pp0 >= 0.35:
                        continue

                    # Check blockades across all hops; enforce free capacity on hop 0 and structural max on downstream hops (P0-07)
                    cap_rem = float(edge_capacity_max[e0]) - float(edge_capacity_used[e0])
                    hop_blocked = edge_capacity_max[e0] <= 0.0
                    if not hop_blocked:
                        for hk in range(1, hlen):
                            eh = int(path_buf[hk])
                            if eh < 0 or edge_capacity_max[eh] <= 0.0:
                                hop_blocked = True
                                break
                            if float(edge_capacity_max[eh]) < cap_rem:
                                cap_rem = float(edge_capacity_max[eh])
                    if hop_blocked or cap_rem < 1e-6:
                        continue

                    qty = min(route_volume[tr] * scale, cap_rem)
                    if qty < 1e-6:
                        continue

                    if is_strat_g:
                        dest_cap = region_stockpile_max[dest_r, sp_idx]
                        if dest_cap > 0.0 and inbound_aware == 0:
                            room = max(0.0, dest_cap - region_stockpile[dest_r, sp_idx])
                            qty = min(qty, room)
                            if qty < 1e-6:
                                continue
                        keep_orig = export_keep[orig_r, sp_idx]
                        avail_orig = max(0.0, region_stockpile[orig_r, sp_idx] - keep_orig)
                        qty = min(qty, avail_orig)
                        if qty < 1e-6:
                            continue
                    else:
                        qty = min(qty, market_surplus_after_local[exp_m, gid])
                        qty = min(qty, market_import_need[imp_m, gid])
                        if qty < 1e-6:
                            continue

                    p_exp = market_current_price[exp_m, gid]
                    exp_t_unit = route_export_tariff[tr]
                    # P2-3: Import treasury pays only goods + transport + export tariff (NO self-refund of imp_tariff)
                    total_unit = p_exp + t_cost_unit + exp_t_unit

                    imp_c = market_owner_country_id[imp_m]
                    exp_c = market_owner_country_id[exp_m]
                    max_aff = country_treasury[imp_c] / total_unit if total_unit > 0.0 else qty
                    qty = min(qty, max_aff)
                    if qty < 1e-6:
                        continue
                    if inbound_aware != 0 and is_strat_g and region_stockpile_max[dest_r, sp_idx] > 0.0:
                        # asked last, about the load that will really leave: a smaller one may land sooner
                        qty = what_fits(
                            qty, dest_r, gid, current_week, path_buf, hlen, escrow_status, escrow_cargo_id, escrow_good_id,
                            escrow_eta_week, escrow_edge_id, escrow_qty, escrow_path_edges, escrow_path_len, escrow_current_hop,
                            escrow_waiting_window, escrow_dest_region, edge_transit_weeks, edge_synodic_weeks, edge_window_offset,
                            edge_capacity_max, in_booked, in_first, in_after, in_land,
                            region_stockpile[dest_r, sp_idx], region_stockpile_max[dest_r, sp_idx], in_util[dest_r, sp_idx],
                            in_other[dest_r, sp_idx], in_made[dest_r, sp_idx], in_site[dest_r, sp_idx], in_left[dest_r, sp_idx], in_by,
                        )
                        if qty < 1e-6:
                            continue

                    escrow_money = qty * (p_exp + t_cost_unit)
                    exp_tariff_total = qty * exp_t_unit
                    total_debit = escrow_money + exp_tariff_total

                    buyer_eid = (np.int64(OWNER_COUNTRY) << np.int64(56)) | (np.int64(imp_c) & np.int64(0xFFFFFFFF))
                    seller_eid = (np.int64(OWNER_COUNTRY) << np.int64(56)) | (np.int64(exp_c) & np.int64(0xFFFFFFFF))
                    tw0 = int(edge_transit_weeks[e0])
                    eta = current_week + (tw0 if tw0 >= 1 else 1)

                    slot, escrow_next_cargo_id = dispatch_escrow_cargo_numba(
                        e0,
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
                        escrow_path_edges,
                        escrow_path_len,
                        escrow_current_hop,
                        escrow_waiting_window,
                        path_buf,
                        hlen,
                    )
                    if slot >= 0:
                        if inbound_aware != 0:  # counted at once by whatever asks later this week, civil goods by their places
                            in_land[slot], in_booked, in_crowded = send_off(
                                qty, gid, current_week, path_buf, hlen, edge_transit_weeks, edge_synodic_weeks,
                                edge_window_offset, edge_capacity_max, in_booked,
                            )
                            if in_crowded != 0:
                                in_new, in_booked = foresee(
                                    current_week, escrow_status, escrow_cargo_id, escrow_good_id, escrow_eta_week, escrow_edge_id,
                                    escrow_qty, escrow_path_edges, escrow_path_len, escrow_current_hop, escrow_waiting_window,
                                    edge_transit_weeks, edge_synodic_weeks, edge_window_offset, edge_capacity_max, in_by,
                                )
                                in_land[:] = in_new
                                line_up(in_land, escrow_dest_region, escrow_good_id, in_first, in_after)
                                in_room_week[:, :] = -1
                            elif is_strat_g:
                                put_in_order(in_first, in_after, in_land, dest_r, sp_idx, slot)
                                in_room_week[dest_r, sp_idx] = -1
                        if is_strat_g:
                            region_stockpile[orig_r, sp_idx] -= qty
                        else:
                            # Unconsumed export cargo leaves local general pool into IN_TRANSIT escrow
                            tick_goods_consumed[gid] -= qty
                        country_treasury[imp_c] -= total_debit
                        country_treasury[exp_c] += exp_tariff_total
                        # ETS-M44-A: the export duty actually transferred on this departed cargo (output only)
                        pair_charged_duty[exp_c, imp_c] += exp_tariff_total
                        cu_ui = cu_market_union[imp_m]
                        cu_internal = (
                            cu_ui >= 0
                            and cu_market_union[exp_m] == cu_ui
                            and not is_strat_g
                            and cu_union_scope[cu_ui, gid] != 0
                        )
                        if cu_internal:
                            # ETS-M44 customs union: the export duty not collected on this internal leg, booked once
                            # here (never also as a bilateral treaty waiver), and the cargo's customs composition:
                            # its free-circulation quantity (pool share), the rest external and not yet cleared.
                            _, cu_law_rate, _ = _trade_law_tariffs(int(country_laws[exp_c, LAW_SLOT_TRADE]))
                            cu_waived_export[exp_c, imp_c] += qty * p_exp * cu_law_rate
                            cu_free_q = qty * cu_free_frac[exp_m, gid]
                            if cu_free_q > 0.0:
                                cu_dispatch_union[slot] = cu_ui
                                cu_dispatch_free_qty[slot] = cu_free_q
                        elif pair_export_waiver[exp_c, imp_c] != 0:
                            # ETS-M44-A implementation ledger: the duty the exporter did not collect on this cargo
                            _, waived_rate, _ = _trade_law_tariffs(int(country_laws[exp_c, LAW_SLOT_TRADE]))
                            pair_waived_duty[exp_c, imp_c] += qty * p_exp * waived_rate
                        if not is_strat_g:
                            market_import_need[imp_m, gid] = max(0.0, market_import_need[imp_m, gid] - qty)
                        edge_capacity_used[e0] += np.float32(qty)
                        market_surplus_after_local[exp_m, gid] = max(0.0, market_surplus_after_local[exp_m, gid] - qty)

    return escrow_next_cargo_id


@dataclass(slots=True)
class CustomsUnionArrays:
    """Inputs (first four) and outputs (last four) of the ETS-M44 customs-union path of the stage 4 kernel."""

    market_union: np.ndarray  # int16 [market] union index in force there, -1 none
    union_cet: np.ndarray  # float64 [union] common external tariff, ad valorem
    union_scope: np.ndarray  # int8 [union, market good] 1 = the union's rules apply to this good
    arrived_union: np.ndarray  # float64 [market, market good] this week's arrivals in free circulation (cargo free parts)
    dispatch_union: np.ndarray  # int16 [escrow slot] union index of an internal-leg cargo dispatched now with a
    #                             free-circulation part, else -1
    dispatch_free_qty: np.ndarray  # float64 [escrow slot] that cargo's free-circulation quantity (rest not cleared)
    cet_charged: np.ndarray  # float64 [market] CET the market's buyers paid this week
    waived_export: np.ndarray  # float64 [exporter, importer] export duty not collected on internal legs

    @classmethod
    def neutral(cls, n_markets: int, n_countries: int, n_escrows: int) -> CustomsUnionArrays:
        return cls(np.full(n_markets, -1, dtype=np.int16), np.zeros(1, dtype=np.float64),
                   np.zeros((1, MARKET_GOOD_COUNT), dtype=np.int8),
                   np.zeros((n_markets, MARKET_GOOD_COUNT), dtype=np.float64),
                   np.full(n_escrows, -1, dtype=np.int16), np.zeros(n_escrows, dtype=np.float64),
                   np.zeros(n_markets, dtype=np.float64),
                   np.zeros((n_countries, n_countries), dtype=np.float64))


def stage4_clear_markets_and_trade(
    state: SimState,
    cproj_market: np.ndarray | None = None,
    cproj_good_ids: np.ndarray | None = None,
    cproj_order_qty: np.ndarray | None = None,
    cproj_alloc_qty: np.ndarray | None = None,
    cproj_escrow_cash: np.ndarray | None = None,
    export_waiver: np.ndarray | None = None,
    waived_duty_out: np.ndarray | None = None,
    charged_duty_out: np.ndarray | None = None,
    customs: CustomsUnionArrays | None = None,
) -> None:
    """Execute strictly serial Stage 4 barrier.

    ``export_waiver`` [exporter, importer] (ETS-M44-A, treaties in force) waives the export duty between two
    countries; ``waived_duty_out`` receives the duty so waived and ``charged_duty_out`` the duty actually
    transferred, both summed over the cargo that really departed this week (the settlement's own quantities and
    rates). All default to zeros: no route changes, nothing is read back.

    ``customs`` (ETS-M44 customs union, game.diplomacy.customs_union) carries the union of each market in force, the
    common external tariff and scope of each union and this week's free-circulation arrivals; the kernel fills its
    outputs (CET collected, internal export duty waived, free quantity of each internal-leg cargo). None = no union:
    every array is empty/neutral and the kernel takes exactly the old path.
    """
    from game.space.settlement import shares_exports_by_volume  # lazy: game.space imports this package

    n_c = int(state.country_id.shape[0])
    if customs is None:
        customs = CustomsUnionArrays.neutral(int(state.market_id.shape[0]), n_c, int(state.escrow_status.shape[0]))
    if export_waiver is None:
        export_waiver = np.zeros((n_c, n_c), dtype=np.int8)
    if waived_duty_out is None:
        waived_duty_out = np.zeros((n_c, n_c), dtype=np.float64)
    if charged_duty_out is None:
        charged_duty_out = np.zeros((n_c, n_c), dtype=np.float64)
    mkt_orig, mkt_dest, mkt_hops, mkt_len = build_market_path_tables(state)
    reg_hops, reg_len = build_region_path_tables(state)
    six = SpatialIndex(state)  # M4-0 derived index, rebuilt from the current arrays every tick
    n_mk = int(state.market_id.shape[0])
    bldg_mkt = lookup_keys(state.bldg_region_id, state.region_market_id)
    mg_out_ptr, mg_out_idx = build_market_good_csr(bldg_mkt, state.bldg_out_good_ids, n_mk, MARKET_GOOD_COUNT)
    mg_in_ptr, mg_in_idx = build_market_good_csr(bldg_mkt, state.bldg_in_good_ids, n_mk, MARKET_GOOD_COUNT)
    if cproj_market is None:
        n_cproj = 0
        cproj_market = np.zeros(0, dtype=np.int32)
        cproj_good_ids = np.full((0, 4), -1, dtype=np.int16)
        cproj_order_qty = np.zeros((0, 4), dtype=np.float64)
        cproj_alloc_qty = np.zeros((0, 4), dtype=np.float64)
        cproj_escrow_cash = np.zeros(0, dtype=np.float64)
    else:
        n_cproj = int(cproj_market.shape[0])
        assert cproj_good_ids is not None and cproj_order_qty is not None and cproj_alloc_qty is not None and cproj_escrow_cash is not None

    ahead = before_market(state)  # ETS-M5B-ROUTE-INTAKE-COMPARE-R1 (OFF: zeros that are never read)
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
        state.market_inbound_general_supply,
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
        state.bldg_is_bankrupt,
        state.bldg_cash_reserve,
        state.bldg_reserved_cash,
        state.bldg_expected_wages,
        state.bldg_expected_tax,
        1 if state.m5b_power else 0,  # recorded in the game at its start, never read from the environment here
        1 if shares_exports_by_volume(state) else 0,  # likewise: the uncrewed Shackleton test only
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
        state.route_hop_edges,
        state.route_hop_count,
        state.route_origin_region,
        state.route_dest_region,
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
        state.escrow_path_edges,
        state.escrow_path_len,
        state.escrow_current_hop,
        state.escrow_waiting_window,
        state.tick_goods_consumed,
        mkt_orig,
        mkt_dest,
        mkt_hops,
        mkt_len,
        reg_hops,
        reg_len,
        n_cproj,
        cproj_market,
        cproj_good_ids,
        cproj_order_qty,
        cproj_alloc_qty,
        cproj_escrow_cash,
        build_region_supply_lead_weeks(state),
        six.reg_bldg_ptr,
        six.reg_bldg_idx,
        six.reg_pop_ptr,
        six.reg_pop_idx,
        six.mkt_bldg_ptr,
        six.mkt_bldg_idx,
        six.mkt_pop_ptr,
        six.mkt_pop_idx,
        six.mkt_reg_ptr,
        six.mkt_reg_idx,
        mg_out_ptr,
        mg_out_idx,
        mg_in_ptr,
        mg_in_idx,
        np.ascontiguousarray(export_waiver, dtype=np.int8),
        waived_duty_out,
        charged_duty_out,
        customs.market_union,
        customs.union_cet,
        customs.union_scope,
        customs.arrived_union,
        customs.dispatch_union,
        customs.dispatch_free_qty,
        customs.cet_charged,
        customs.waived_export,
        ahead.on,
        ahead.land,
        ahead.first,
        ahead.after,
        ahead.util,
        ahead.other,
        ahead.made,
        ahead.site,
        ahead.left,
        ahead.lead,
        ahead.booked,
        order_of(state),
    )
    state.escrow_next_cargo_id = int(next_id)
