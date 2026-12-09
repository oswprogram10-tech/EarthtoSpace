"""Stage 6 life-support judgment and Stage 8 pop SoL/wealth/demographics/turmoil lifecycle."""

from __future__ import annotations

import numpy as np
from numba import njit, prange

from game.core.constants import (
    GOOD_BASE_PRICES,
    GOOD_COUNT,
    LOCAL_GOOD_OFFSET,
    LOCAL_HABITATION,
    LOCAL_OXYGEN,
    LOCAL_SHIELDING,
    LOCAL_WATER,
)
from game.core.state import SimState
from game.population.qualifications import stage8_qualifications_and_hiring


@njit(fastmath=False, nogil=True, parallel=True, cache=True)
def _stage6_life_support_parallel(
    n_regions: int,
    n_pops: int,
    region_has_atmosphere: np.ndarray,
    region_stockpile: np.ndarray,
    region_local_goods: np.ndarray,
    pop_region_id: np.ndarray,
    pop_size: np.ndarray,
    region_cons_buf: np.ndarray,
    base_prices: np.ndarray,
) -> None:
    """Consume O2/H2O from regional tanks and record 5 life-support deficit ratios per region."""
    for r in prange(n_regions):
        region_cons_buf[r, LOCAL_GOOD_OFFSET + LOCAL_OXYGEN] = 0.0
        region_cons_buf[r, LOCAL_GOOD_OFFSET + LOCAL_WATER] = 0.0

        total_pop = 0.0
        for p in range(n_pops):
            if pop_region_id[p] == r and pop_size[p] > 0:
                total_pop += float(pop_size[p])

        if region_has_atmosphere[r] == 1:
            region_local_goods[r, LOCAL_OXYGEN, 0] = total_pop
            region_local_goods[r, LOCAL_OXYGEN, 1] = total_pop
            region_local_goods[r, LOCAL_OXYGEN, 3] = 0.0
            region_local_goods[r, LOCAL_WATER, 0] = total_pop
            region_local_goods[r, LOCAL_WATER, 1] = total_pop
            region_local_goods[r, LOCAL_WATER, 3] = 0.0
            continue

        # Oxygen draw from tank 10 (goodId 57)
        o2_avail = region_stockpile[r, 10]
        o2_used = min(total_pop, max(0.0, o2_avail))
        region_stockpile[r, 10] = max(0.0, o2_avail - o2_used)
        region_cons_buf[r, LOCAL_GOOD_OFFSET + LOCAL_OXYGEN] = o2_used
        region_local_goods[r, LOCAL_OXYGEN, 0] = o2_used
        region_local_goods[r, LOCAL_OXYGEN, 1] = total_pop
        region_local_goods[r, LOCAL_OXYGEN, 2] = base_prices[LOCAL_GOOD_OFFSET + LOCAL_OXYGEN]
        region_local_goods[r, LOCAL_OXYGEN, 3] = (
            0.0 if total_pop <= 0.0 else max(0.0, (total_pop - o2_used) / total_pop)
        )

        # Water draw from tank 11 (goodId 58)
        h2o_avail = region_stockpile[r, 11]
        h2o_used = min(total_pop, max(0.0, h2o_avail))
        region_stockpile[r, 11] = max(0.0, h2o_avail - h2o_used)
        region_cons_buf[r, LOCAL_GOOD_OFFSET + LOCAL_WATER] = h2o_used
        region_local_goods[r, LOCAL_WATER, 0] = h2o_used
        region_local_goods[r, LOCAL_WATER, 1] = total_pop
        region_local_goods[r, LOCAL_WATER, 2] = base_prices[LOCAL_GOOD_OFFSET + LOCAL_WATER]
        region_local_goods[r, LOCAL_WATER, 3] = (
            0.0 if total_pop <= 0.0 else max(0.0, (total_pop - h2o_used) / total_pop)
        )


@njit(fastmath=False, nogil=True, cache=True)
def _stage6_commit_ls_consumed_serial(
    n_regions: int,
    region_cons_buf: np.ndarray,
    tick_goods_consumed: np.ndarray,
) -> None:
    """Strictly serial RegionNode.id accumulation of O2/H2O consumption."""
    for r in range(n_regions):
        tick_goods_consumed[LOCAL_GOOD_OFFSET + LOCAL_OXYGEN] += region_cons_buf[
            r, LOCAL_GOOD_OFFSET + LOCAL_OXYGEN
        ]
        tick_goods_consumed[LOCAL_GOOD_OFFSET + LOCAL_WATER] += region_cons_buf[
            r, LOCAL_GOOD_OFFSET + LOCAL_WATER
        ]


@njit(fastmath=False, nogil=True, parallel=True, cache=True)
def _stage8_pops_parallel(
    n_pops: int,
    pop_region_id: np.ndarray,
    pop_size: np.ndarray,
    pop_wealth: np.ndarray,
    pop_sol: np.ndarray,
    pop_radical_ratio: np.ndarray,
    pop_loyalist_ratio: np.ndarray,
    pop_weekly_deaths: np.ndarray,
    pop_basket_target_cost: np.ndarray,
    pop_basket_spent: np.ndarray,
    pop_basket_fulfillment: np.ndarray,
    region_has_atmosphere: np.ndarray,
    region_local_goods: np.ndarray,
) -> None:
    """Stage 8 front half (parallel): update SoL, wealth, mortality, and radicalism per pop."""
    for p in prange(n_pops):
        pop_weekly_deaths[p] = 0
        sz = pop_size[p]
        if sz <= 0:
            continue

        r = pop_region_id[p]
        target_cost = pop_basket_target_cost[p]
        if target_cost > 0.0:
            fulfill = min(1.0, pop_basket_spent[p] / target_cost)
        else:
            fulfill = 1.0
        pop_basket_fulfillment[p] = fulfill

        o2_def = 0.0
        h2o_def = 0.0
        hab_def = 0.0
        sh_def = 0.0
        if region_has_atmosphere[r] == 0:
            o2_def = region_local_goods[r, LOCAL_OXYGEN, 3]
            h2o_def = region_local_goods[r, LOCAL_WATER, 3]
            hab_def = region_local_goods[r, LOCAL_HABITATION, 3]
            sh_def = region_local_goods[r, LOCAL_SHIELDING, 3]

        # Update wealth & SoL anchored to fulfillment while crashing sharply on life-support deficits
        cur_sol = float(pop_sol[p])
        cur_w = float(pop_wealth[p])
        ls_penalty = 5.0 * o2_def + 3.0 * h2o_def + 1.0 * hab_def
        wealth_delta = 0.015 * (fulfill - 0.92) - 0.5 * ls_penalty
        new_w = max(1.0, min(99.0, cur_w + wealth_delta))
        target_sol = max(1.0, min(99.0, new_w * (0.50 + 0.52 * fulfill) - ls_penalty))
        new_sol = max(1.0, min(99.0, cur_sol + 0.12 * (target_sol - cur_sol) - ls_penalty))
        pop_sol[p] = np.float32(new_sol)
        pop_wealth[p] = np.float32(new_w)

        # Mortality & Radicalism (acute deaths only from O2/H2O deprivation; steady-state baseline balanced)
        base_birth = 0.0001
        base_death = 0.0001
        ls_death = 0.15 * o2_def + 0.05 * h2o_def
        total_death_rate = base_death + ls_death

        deaths = int(float(sz) * total_death_rate)
        if o2_def > 0.0 and deaths == 0:
            deaths = max(1, int(np.ceil(float(sz) * ls_death)))
        births = int(float(sz) * base_birth) if o2_def <= 0.0 else 0

        deaths = min(sz, deaths)
        pop_weekly_deaths[p] = deaths
        pop_size[p] = max(0, sz + births - deaths)

        cur_rad = float(pop_radical_ratio[p])
        cur_loy = float(pop_loyalist_ratio[p])
        rad_delta = 0.25 * o2_def + 0.10 * h2o_def + 0.02 * max(0.0, 0.7 - fulfill)
        if o2_def <= 0.0 and h2o_def <= 0.0 and fulfill >= 0.85:
            rad_delta -= 0.002
        new_rad = max(0.0, min(1.0, cur_rad + rad_delta))
        new_loy = max(0.0, min(1.0 - new_rad, cur_loy - 0.5 * max(0.0, rad_delta)))
        pop_radical_ratio[p] = np.float32(new_rad)
        pop_loyalist_ratio[p] = np.float32(new_loy)


@njit(fastmath=False, nogil=True, cache=True)
def _stage8_aggregate_regions_serial(
    n_regions: int,
    n_pops: int,
    pop_region_id: np.ndarray,
    pop_size: np.ndarray,
    pop_radical_ratio: np.ndarray,
    pop_weekly_deaths: np.ndarray,
    pop_basket_fulfillment: np.ndarray,
    region_weekly_deaths: np.ndarray,
    region_turmoil: np.ndarray,
) -> None:
    """Strictly serial RegionNode.id aggregation of deaths and turmoil."""
    for r in range(n_regions):
        deaths_sum = 0
        pop_sum = 0.0
        rad_weighted = 0.0
        unmet_weighted = 0.0
        for p in range(n_pops):
            if pop_region_id[p] != r:
                continue
            deaths_sum += pop_weekly_deaths[p]
            sz = float(pop_size[p])
            if sz > 0.0:
                pop_sum += sz
                rad_weighted += sz * float(pop_radical_ratio[p])
                unmet_weighted += sz * max(0.0, 1.0 - pop_basket_fulfillment[p])
        region_weekly_deaths[r] = deaths_sum
        if pop_sum > 0.0:
            avg_rad = rad_weighted / pop_sum
            avg_unmet = unmet_weighted / pop_sum
            turm = avg_rad * 1.2 + avg_unmet * 0.5
            if turm < 0.0:
                turm = 0.0
            elif turm > 1.0:
                turm = 1.0
            region_turmoil[r] = np.float32(turm)


def stage6_life_support_judgment(state: SimState) -> None:
    """Run Stage 6 regional life-support O2/H2O draw and deficit calculation."""
    _stage6_life_support_parallel(
        state.region_id.shape[0],
        state.pop_id.shape[0],
        state.region_has_atmosphere,
        state.region_stockpile,
        state.region_local_goods,
        state.pop_region_id,
        state.pop_size,
        state.region_cons_buf,
        GOOD_BASE_PRICES,
    )
    _stage6_commit_ls_consumed_serial(
        state.region_id.shape[0],
        state.region_cons_buf,
        state.tick_goods_consumed,
    )


def stage8_pops_lifecycle(state: SimState) -> None:
    """Run Stage 8 front half (parallel) and back half (serial barrier)."""
    _stage8_pops_parallel(
        state.pop_id.shape[0],
        state.pop_region_id,
        state.pop_size,
        state.pop_wealth,
        state.pop_sol,
        state.pop_radical_ratio,
        state.pop_loyalist_ratio,
        state.pop_weekly_deaths,
        state.pop_basket_target_cost,
        state.pop_basket_spent,
        state.pop_basket_fulfillment,
        state.region_has_atmosphere,
        state.region_local_goods,
    )
    _stage8_aggregate_regions_serial(
        state.region_id.shape[0],
        state.pop_id.shape[0],
        state.pop_region_id,
        state.pop_size,
        state.pop_radical_ratio,
        state.pop_weekly_deaths,
        state.pop_basket_fulfillment,
        state.region_weekly_deaths,
        state.region_turmoil,
    )
    stage8_qualifications_and_hiring(state)
