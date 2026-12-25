"""Stage 3/8 Pop 8-basket substitution consumption orders (P0 Spec 1 §5.1-5.2)."""

from __future__ import annotations

import numpy as np
from numba import njit, prange

from game.core.constants import (
    GOOD_COUNT,
    GOOD_ID_BY_CODE,
    LOCAL_GOOD_OFFSET,
    MARKET_GOOD_COUNT,
)
from game.core.indexes import SpatialIndex
from game.core.state import SimState

# 8 baskets: (base_qty_per_1k, min_sol, items: tuple[(good_id, weight, min_sol_item, min_era_item)])
# Encoded into flat NumPy arrays for Numba @njit execution.
BASKET_COUNT = 8
MAX_ITEMS_PER_BASKET = 4

BASKET_BASE_QTY = np.array([10.0, 3.0, 2.5, 2.0, 2.0, 1.0, 1.5, 2.0], dtype=np.float64)
BASKET_MIN_SOL = np.array([1.0, 10.0, 1.0, 1.0, 1.0, 1.0, 10.0, 1.0], dtype=np.float64)

BASKET_ITEM_COUNT = np.array([3, 3, 2, 3, 4, 2, 2, 4], dtype=np.int32)
BASKET_GOOD_IDS = np.full((BASKET_COUNT, MAX_ITEMS_PER_BASKET), -1, dtype=np.int16)
BASKET_WEIGHTS = np.zeros((BASKET_COUNT, MAX_ITEMS_PER_BASKET), dtype=np.float64)
BASKET_ITEM_MIN_SOL = np.ones((BASKET_COUNT, MAX_ITEMS_PER_BASKET), dtype=np.float64)
BASKET_ITEM_MIN_ERA = np.ones((BASKET_COUNT, MAX_ITEMS_PER_BASKET), dtype=np.int32)

_BASKET_SPEC = [
    # 1. Basic staple
    [("goods.grain", 1.0, 1.0, 1), ("goods.packaged_food", 1.2, 1.0, 1), ("goods.fish", 1.0, 1.0, 1)],
    # 2. Luxury food (SoL >= 10)
    [("goods.meat", 1.0, 10.0, 1), ("goods.fruit", 1.0, 10.0, 1), ("goods.sugar", 0.8, 10.0, 1)],
    # 3. Clothing
    [("goods.clothes", 1.0, 1.0, 1), ("goods.luxury_clothes", 1.5, 15.0, 1)],
    # 4. Housing/Furniture
    [("goods.furniture", 1.0, 1.0, 1), ("goods.luxury_furniture", 1.4, 15.0, 1), ("goods.porcelain", 1.3, 1.0, 1)],
    # 5. Leisure/Intoxicants
    [("goods.liquor", 1.0, 1.0, 1), ("goods.tobacco", 0.9, 1.0, 1), ("goods.tea_coffee", 1.0, 1.0, 1), ("goods.electronics", 1.6, 1.0, 4)],
    # 6. Healthcare
    [("goods.pharmaceuticals", 1.0, 1.0, 1), ("goods.zerog_bio", 2.0, 20.0, 5)],
    # 7. Mobility (SoL >= 10)
    [("local.transportation", 1.0, 10.0, 1), ("goods.automobiles", 1.5, 12.0, 3)],
    # 8. Local services & ultra-luxury
    [("local.services", 1.0, 1.0, 1), ("local.electricity", 0.8, 1.0, 1), ("local.comms", 0.7, 1.0, 4), ("goods.orbital_tourism", 2.0, 22.0, 5)],
]

for _b_idx, _items in enumerate(_BASKET_SPEC):
    for _i_idx, (_g_code, _w, _msol, _mera) in enumerate(_items):
        BASKET_GOOD_IDS[_b_idx, _i_idx] = GOOD_ID_BY_CODE[_g_code]
        BASKET_WEIGHTS[_b_idx, _i_idx] = _w
        BASKET_ITEM_MIN_SOL[_b_idx, _i_idx] = _msol
        BASKET_ITEM_MIN_ERA[_b_idx, _i_idx] = _mera


@njit(fastmath=False, nogil=True, cache=True)
def sol_tier_multiplier(sol: float) -> float:
    """Non-overlapping SoL tier multiplier: Lower [1,9], Middle [10,19], Upper [20,99]."""
    if sol < 10.0:
        t = (max(1.0, sol) - 1.0) / 8.0
        return 0.5 + 0.5 * t
    if sol < 20.0:
        t = (sol - 10.0) / 9.0
        return 1.0 + 0.5 * t
    t = min(1.0, (sol - 20.0) / 20.0)
    return 1.5 + 0.5 * t


@njit(fastmath=False, nogil=True, parallel=True, cache=True)
def _compute_pop_orders_parallel(
    n_pops: int,
    era: int,
    pop_region_id: np.ndarray,
    pop_size: np.ndarray,
    pop_sol: np.ndarray,
    pop_cash: np.ndarray,
    pop_basket_target_cost: np.ndarray,
    pop_order_good_qty: np.ndarray,
    region_market_id: np.ndarray,
    region_local_goods: np.ndarray,
    region_stockpile: np.ndarray,
    market_prev_price: np.ndarray,
    market_has_supply: np.ndarray,
    basket_base_qty: np.ndarray,
    basket_min_sol: np.ndarray,
    basket_item_count: np.ndarray,
    basket_good_ids: np.ndarray,
    basket_weights: np.ndarray,
    basket_item_min_sol: np.ndarray,
    basket_item_min_era: np.ndarray,
) -> None:
    """Compute each pop's 8-basket substitution orders in parallel (writes strictly to index p)."""
    for p in prange(n_pops):
        for g in range(GOOD_COUNT):
            pop_order_good_qty[p, g] = 0.0
        pop_basket_target_cost[p] = 0.0

        sz = pop_size[p]
        if sz <= 0:
            continue

        r = pop_region_id[p]
        m = region_market_id[r]
        sol = float(pop_sol[p])
        sol_mult = sol_tier_multiplier(sol)
        pop_k = float(sz) / 1000.0

        total_cost = 0.0

        for b in range(BASKET_COUNT):
            if sol < basket_min_sol[b]:
                continue
            b_qty = basket_base_qty[b] * pop_k * sol_mult
            icount = basket_item_count[b]

            # First pass: compute utility sum over eligible goods with available supply
            util_sum_avail = 0.0
            util_sum_all = 0.0
            for idx in range(icount):
                gid = int(basket_good_ids[b, idx])
                if gid < 0:
                    continue
                if sol < basket_item_min_sol[b, idx] or era < basket_item_min_era[b, idx]:
                    continue

                if gid < MARKET_GOOD_COUNT:
                    price = market_prev_price[m, gid]
                    avail = market_has_supply[m, gid] > 0
                else:
                    lg = gid - LOCAL_GOOD_OFFSET
                    price = region_local_goods[r, lg, 2]
                    avail = region_local_goods[r, lg, 0] > 0.0

                if price <= 0.0:
                    price = 1.0
                u = basket_weights[b, idx] / price
                util_sum_all += u
                if avail:
                    util_sum_avail += u

            use_avail_only = util_sum_avail > 0.0
            denom = util_sum_avail if use_avail_only else util_sum_all
            if denom <= 0.0:
                continue

            for idx in range(icount):
                gid = int(basket_good_ids[b, idx])
                if gid < 0:
                    continue
                if sol < basket_item_min_sol[b, idx] or era < basket_item_min_era[b, idx]:
                    continue

                if gid < MARKET_GOOD_COUNT:
                    price = market_prev_price[m, gid]
                    avail = market_has_supply[m, gid] > 0
                else:
                    lg = gid - LOCAL_GOOD_OFFSET
                    price = region_local_goods[r, lg, 2]
                    avail = region_local_goods[r, lg, 0] > 0.0

                if use_avail_only and not avail:
                    continue
                if price <= 0.0:
                    price = 1.0

                share = (basket_weights[b, idx] / price) / denom
                q = b_qty * share
                pop_order_good_qty[p, gid] += q
                total_cost += q * price

        pop_basket_target_cost[p] = total_cost
        cash = pop_cash[p]
        if total_cost > cash and total_cost > 0.0:
            budget_scale = max(0.0, cash / total_cost)
            for g in range(GOOD_COUNT):
                pop_order_good_qty[p, g] *= budget_scale


@njit(fastmath=False, nogil=True, cache=True)
def _aggregate_pop_orders_to_markets_serial(
    n_regions: int,
    n_pops: int,
    pop_region_id: np.ndarray,
    pop_order_good_qty: np.ndarray,
    region_market_id: np.ndarray,
    market_buy_orders: np.ndarray,
    reg_pop_ptr: np.ndarray,
    reg_pop_idx: np.ndarray,
) -> None:
    """Strictly serial RegionNode.id aggregation of pop orders into market_buy_orders."""
    for r in range(n_regions):
        m = region_market_id[r]
        for _ix_p in range(reg_pop_ptr[r], reg_pop_ptr[r + 1]):  # M4-0 CSR: same members, same order
            p = reg_pop_idx[_ix_p]
            if pop_region_id[p] != r:
                continue
            for g in range(MARKET_GOOD_COUNT):
                q = pop_order_good_qty[p, g]
                if q > 0.0:
                    market_buy_orders[m, g] += q


@njit(fastmath=False, nogil=True, cache=True)
def _build_supply_presence_mask(
    n_markets: int,
    n_regions: int,
    n_buildings: int,
    region_market_id: np.ndarray,
    region_stockpile: np.ndarray,
    region_stockpile_max: np.ndarray,
    bldg_region_id: np.ndarray,
    bldg_out_good_ids: np.ndarray,
    bldg_prev_tick_actual_output: np.ndarray,
) -> np.ndarray:
    """Mark which market goods have positive available supply in each market."""
    mask = np.zeros((n_markets, MARKET_GOOD_COUNT), dtype=np.int8)
    for b in range(n_buildings):
        m = region_market_id[bldg_region_id[b]]
        for slot in range(4):
            gid = int(bldg_out_good_ids[b, slot])
            if 0 <= gid < 47 and bldg_prev_tick_actual_output[b, slot] > 0.0:
                mask[m, gid] = 1
    for r in range(n_regions):
        m = region_market_id[r]
        for gid in range(47, MARKET_GOOD_COUNT):
            sp_idx = gid - 47
            if region_stockpile[r, sp_idx] > 0.20 * region_stockpile_max[r, sp_idx]:
                mask[m, gid] = 1
    return mask


def _subsistence():
    from game.economy import subsistence_trial  # ETS-M5B-SUBSISTENCE trial, ON only (it imports the population package)

    return subsistence_trial


def stage3_compute_pop_orders(state: SimState) -> None:
    """Compute Stage 3 pop 8-basket consumption orders and aggregate into markets."""
    n_markets = state.market_id.shape[0]
    n_regions = state.region_id.shape[0]
    n_buildings = state.bldg_id.shape[0]
    n_pops = state.pop_id.shape[0]

    supply_mask = _build_supply_presence_mask(
        n_markets,
        n_regions,
        n_buildings,
        state.region_market_id,
        state.region_stockpile,
        state.region_stockpile_max,
        state.bldg_region_id,
        state.bldg_out_good_ids,
        state.bldg_prev_tick_actual_output,
    )
    _compute_pop_orders_parallel(
        n_pops,
        state.era,
        state.pop_region_id,
        state.pop_size,
        state.pop_sol,
        state.pop_cash if not state.m5b_subsistence else _subsistence().order_cash(state),
        state.pop_basket_target_cost,
        state.pop_order_good_qty,
        state.region_market_id,
        state.region_local_goods,
        state.region_stockpile,
        state.market_prev_price,
        supply_mask,
        BASKET_BASE_QTY,
        BASKET_MIN_SOL,
        BASKET_ITEM_COUNT,
        BASKET_GOOD_IDS,
        BASKET_WEIGHTS,
        BASKET_ITEM_MIN_SOL,
        BASKET_ITEM_MIN_ERA,
    )
    if state.m5b_subsistence:
        _subsistence().eat_own(state)
    _six = SpatialIndex(state)
    _aggregate_pop_orders_to_markets_serial(
        n_regions,
        n_pops,
        state.pop_region_id,
        state.pop_order_good_qty,
        state.region_market_id,
        state.market_buy_orders,
        _six.reg_pop_ptr,
        _six.reg_pop_idx,
    )
