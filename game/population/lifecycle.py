"""Stage 6 life-support judgment and Stage 8 pop SoL/wealth/demographics/turmoil lifecycle."""

from __future__ import annotations

import numpy as np
from numba import njit, prange

from game.core.constants import (
    ESCROW_IN_TRANSIT,
    MAX_POP_GROUPS_PER_REGION,
    OWNER_POP,
    GOOD_BASE_PRICES,
    GOOD_COUNT,
    LAW_SLOT_COLONY,
    LOCAL_GOOD_OFFSET,
    LOCAL_HABITATION,
    LOCAL_OXYGEN,
    LOCAL_SHIELDING,
    LOCAL_WATER,
    PROF_ENGINEER,
    PROF_LABORER,
    PROF_MACHINIST,
    PROFESSION_COUNT,
)
from game.core.indexes import SpatialIndex
from game.core.state import SimState
from game.core.uids import issue_pop_uid
from game.population import movement_ledger as _moves
from game.population.qualifications import stage8_qualifications_and_hiring

# TODO(balance): smallest Earth cohort that can spare a settler (it keeps 1,000 people and sends 1 per 250 above that)
MIGRATION_MIN_SOURCE_POP = 1250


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
    current_week: int,
    split_space_births: int,
    pop_region_id: np.ndarray,
    pop_size: np.ndarray,
    pop_wealth: np.ndarray,
    pop_sol: np.ndarray,
    pop_radical_ratio: np.ndarray,
    pop_loyalist_ratio: np.ndarray,
    pop_weekly_deaths: np.ndarray,
    pop_weekly_births: np.ndarray,
    pop_basket_target_cost: np.ndarray,
    pop_basket_spent: np.ndarray,
    pop_basket_fulfillment: np.ndarray,
    region_has_atmosphere: np.ndarray,
    region_local_goods: np.ndarray,
) -> None:
    """Stage 8 front half (parallel): update SoL, wealth, mortality, births, and radicalism per pop."""
    for p in prange(n_pops):
        pop_weekly_deaths[p] = 0
        pop_weekly_births[p] = 0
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

        # Demographics: SoL- & life-support-responsive weekly rates (# TODO(balance))
        if o2_def <= 0.0 and h2o_def <= 0.0 and hab_def <= 0.25:
            birth_rate = max(0.00018, 0.00055 - 0.000012 * max(0.0, min(25.0, new_sol - 8.0)))
        else:
            birth_rate = 0.0
        base_death = max(0.00008, 0.00032 - 0.000012 * max(0.0, min(18.0, new_sol - 5.0)))
        ls_death = 0.15 * o2_def + 0.05 * h2o_def
        total_death_rate = base_death + ls_death

        exp_d = float(sz) * total_death_rate
        deaths = int(exp_d)
        frac_d = exp_d - float(deaths)
        if current_week >= 4 or o2_def > 0.0 or h2o_def > 0.0:
            ph_d = float((((p + 17) * 2246822519 + (current_week + 5) * 3266489917) & 0xFFFF)) / 65536.0
            if frac_d > ph_d:
                deaths += 1
        if o2_def > 0.0 and deaths == 0:
            deaths = max(1, int(np.ceil(float(sz) * ls_death)))

        exp_b = float(sz) * birth_rate
        births = int(exp_b)
        frac_b = exp_b - float(births)
        if current_week >= 1:
            ph_b = float(((p * 2654435761 + current_week * 1013904223) & 0xFFFF)) / 65536.0
            if frac_b > ph_b:
                births += 1

        deaths = min(sz, deaths)
        pop_weekly_deaths[p] = deaths
        pop_weekly_births[p] = births
        if region_has_atmosphere[r] == 1 or not split_space_births:
            pop_size[p] = max(0, sz + births - deaths)
        else:
            # Space births are routed to the child generation cohort in the serial pass
            pop_size[p] = max(0, sz - deaths)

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
    reg_pop_ptr: np.ndarray,
    reg_pop_idx: np.ndarray,
) -> None:
    """Strictly serial RegionNode.id aggregation of deaths and turmoil."""
    for r in range(n_regions):
        deaths_sum = 0
        pop_sum = 0.0
        rad_weighted = 0.0
        unmet_weighted = 0.0
        for _ix_p in range(reg_pop_ptr[r], reg_pop_ptr[r + 1]):  # M4-0 CSR: same members, same order
            p = reg_pop_idx[_ix_p]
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


_MAX_POP_GROUPS_PER_REGION = MAX_POP_GROUPS_PER_REGION


def _append_pop_cohort(
    state: SimState,
    region_id: int,
    profession: int,
    culture: int,
    religion: int,
    generation: int,
    size: int,
    wealth: float,
    cash: float,
    sol: float,
    literacy: float,
    radical_ratio: float,
    loyalist_ratio: float,
    residency_years: float = 0.0,
    anchor_uid: int = -1,
    anchor_kind: int = 0,
) -> int:
    """Append a new PopGroup row across every pop_* SoA array consistently.

    B2-FIX-02 K4: the arrays are views of the first n rows of buffers with spare capacity (logical row count
    = len(state.pop_id), physical capacity = len(buffer)), so an append writes one row instead of copying all
    24 arrays. Values, order and UIDs are exactly those of the old copy-per-row version."""
    new_pid = int(state.pop_id.shape[0])
    vals = (new_pid, issue_pop_uid(state), region_id, profession, culture, religion, generation, residency_years,
            anchor_uid, anchor_kind, size, wealth, cash, sol, literacy, radical_ratio, loyalist_ratio, 0, 0, 0.0,
            0.0, 1.0)
    bufs, views = _pop_row_buffers(state, new_pid + 1)
    for name, v in zip(_POP_APPEND_FIELDS, vals):
        buf = bufs[name]
        buf[new_pid] = v
        views[name] = view = buf[: new_pid + 1]
        setattr(state, name, view)
    for name in _POP_APPEND_FIELDS_2D:
        buf = bufs[name]
        buf[new_pid] = 0
        views[name] = view = buf[: new_pid + 1]
        setattr(state, name, view)
    return new_pid


_POP_APPEND_FIELDS = (
    "pop_id", "pop_uid", "pop_region_id", "pop_profession", "pop_culture", "pop_religion", "pop_generation",
    "pop_residency_years", "pop_anchor_uid", "pop_anchor_kind", "pop_size", "pop_wealth", "pop_cash", "pop_sol",
    "pop_literacy", "pop_radical_ratio", "pop_loyalist_ratio", "pop_weekly_deaths", "pop_weekly_births",
    "pop_basket_target_cost", "pop_basket_spent", "pop_basket_fulfillment",
)
_POP_APPEND_FIELDS_2D = ("pop_order_good_qty", "pop_alloc_good_qty")
_POP_BUF_ATTR = "_pop_row_buffers"
POP_BUFFER_STATS = {"reallocations": 0, "bytes": 0}  # K4 benchmark counters (process-wide, never saved)


def _pop_row_buffers(state: SimState, need: int) -> tuple[dict[str, np.ndarray], dict[str, np.ndarray]]:
    """The spare-capacity buffers behind the pop arrays and the views last handed to the state.

    The buffers are reused only while every state array is still exactly (``is``) the view this function last
    set and the capacity suffices; anything that replaced an array (a load, a deep copy, a region split, a row
    permutation, a test) makes them rebuilt from the current arrays, so the buffers never hold stale data."""
    held = state.__dict__.get(_POP_BUF_ATTR)
    if held is not None:
        bufs, views = held
        # ``is`` the handed-out view AND still backed by our buffer: a deep copy keeps the identity between the
        # copied state arrays and the copied views but cuts them from the (separately copied) buffers
        if bufs["pop_id"].shape[0] >= need and all(
                getattr(state, name) is views[name] and views[name].base is bufs[name]
                for name in _POP_APPEND_FIELDS + _POP_APPEND_FIELDS_2D):
            return bufs, views
    n = int(state.pop_id.shape[0])
    cap = max(need, n + n // 2 + 64)
    bufs, views = {}, {}
    for name in _POP_APPEND_FIELDS + _POP_APPEND_FIELDS_2D:
        arr = getattr(state, name)
        if arr.shape[0] != n:
            raise ValueError(f"{name} has {arr.shape[0]} rows, pop_id {n}")
        buf = np.zeros((cap,) + arr.shape[1:], dtype=arr.dtype)
        buf[:n] = arr
        bufs[name] = buf
        views[name] = buf[:n]
        setattr(state, name, views[name])
        POP_BUFFER_STATS["reallocations"] += 1
        POP_BUFFER_STATS["bytes"] += buf.nbytes
    state.__dict__[_POP_BUF_ATTR] = (bufs, views)
    return bufs, views


def _merge_or_create_pop(
    state: SimState,
    index_map: dict[tuple[int, int, int, int, int], int],
    region_counts: dict[int, int],
    region_id: int,
    profession: int,
    culture: int,
    religion: int,
    generation: int,
    add_size: int,
    add_cash: float,
    ref_wealth: float,
    ref_sol: float,
    ref_lit: float,
    ref_rad: float,
    ref_loy: float,
) -> tuple[int, bool]:
    """Legacy (pop model 1) placement: returns (row, merged into a cohort with another key at the cap)."""
    if add_size <= 0:
        return -1, False
    key = (region_id, profession, culture, religion, generation)
    target = index_map.get(key)
    if target is None and region_counts.get(region_id, 0) >= _MAX_POP_GROUPS_PER_REGION:
        # Enforce regional cohort cap by merging into same-region cohort matching generation first
        for (mr, mp, mc, mrel, mg), idx in index_map.items():
            if mr == region_id and mg == generation:
                target = idx
                break
        if target is None:
            for (mr, mp, mc, mrel, mg), idx in index_map.items():
                if mr == region_id:
                    target = idx
                    break
    if target is not None:
        old_sz = int(state.pop_size[target])
        tot_sz = old_sz + add_size
        if tot_sz > 0:
            state.pop_wealth[target] = np.float32(
                (float(state.pop_wealth[target]) * old_sz + ref_wealth * add_size) / tot_sz
            )
            state.pop_sol[target] = np.float32(
                (float(state.pop_sol[target]) * old_sz + ref_sol * add_size) / tot_sz
            )
            state.pop_residency_years[target] = np.float32(
                (float(state.pop_residency_years[target]) * old_sz) / tot_sz
            )
        state.pop_size[target] = np.int32(tot_sz)
        state.pop_cash[target] = float(state.pop_cash[target]) + add_cash
        tkey = (int(state.pop_region_id[target]), int(state.pop_profession[target]), int(state.pop_culture[target]),
                int(state.pop_religion[target]), int(state.pop_generation[target]))
        return target, tkey != key

    pid = _append_pop_cohort(
        state,
        region_id=region_id,
        profession=profession,
        culture=culture,
        religion=religion,
        generation=generation,
        size=add_size,
        wealth=ref_wealth,
        cash=add_cash,
        sol=ref_sol,
        literacy=ref_lit,
        radical_ratio=ref_rad,
        loyalist_ratio=ref_loy,
        residency_years=0.0,
    )
    index_map[key] = pid
    region_counts[region_id] = region_counts.get(region_id, 0) + 1
    return pid, False


def _init_cohort_row(
    state: SimState,
    j: int,
    *,
    profession: int,
    culture: int,
    religion: int,
    generation: int,
    wealth: float,
    sol: float,
    literacy: float,
    radical_ratio: float,
    loyalist_ratio: float,
    residency_years: float = 0.0,
    anchor_uid: int = -1,
    anchor_kind: int = 0,
) -> None:
    """B2-K2: turn the empty, unreferenced row j into a new cohort, exactly as _append_pop_cohort would
    create it (size 0, cash 0, a new permanent UID). Every per-row state is set, so nothing of the old
    cohort (ratios, literacy, residency, anchor, basket, weekly counters, order rows) survives."""
    if int(state.pop_size[j]) != 0 or float(state.pop_cash[j]) != 0.0:
        raise ValueError(f"pop row {j} is not empty and cannot become a new cohort")
    state.pop_uid[j] = issue_pop_uid(state)
    state.pop_profession[j] = profession
    state.pop_culture[j] = culture
    state.pop_religion[j] = religion
    state.pop_generation[j] = generation
    state.pop_residency_years[j] = residency_years
    state.pop_anchor_uid[j] = anchor_uid
    state.pop_anchor_kind[j] = anchor_kind
    state.pop_wealth[j] = wealth
    state.pop_sol[j] = sol
    state.pop_literacy[j] = literacy
    state.pop_radical_ratio[j] = radical_ratio
    state.pop_loyalist_ratio[j] = loyalist_ratio
    state.pop_weekly_deaths[j] = 0
    state.pop_weekly_births[j] = 0
    state.pop_basket_target_cost[j] = 0.0
    state.pop_basket_spent[j] = 0.0
    state.pop_basket_fulfillment[j] = 1.0
    state.pop_order_good_qty[j] = 0
    state.pop_alloc_good_qty[j] = 0


def _merge_people_v2(
    state: SimState, target: int, add_size: int, add_cash: float, wealth: float, sol: float,
    literacy: float, radical_ratio: float, loyalist_ratio: float,
) -> None:
    """B2-K1: add people to an existing cohort. Wealth, SoL, literacy and the radical / loyalist ratios
    become the head-count-weighted mean of the cohort and the newcomers (the sums N x attribute are kept,
    up to the float32 storage of the attribute arrays); residency is diluted (newcomers have 0 years)."""
    old_sz = int(state.pop_size[target])
    tot = old_sz + add_size
    w_old, w_new = float(old_sz) / tot, float(add_size) / tot
    state.pop_wealth[target] = np.float32(float(state.pop_wealth[target]) * w_old + wealth * w_new)
    state.pop_sol[target] = np.float32(float(state.pop_sol[target]) * w_old + sol * w_new)
    state.pop_literacy[target] = np.float32(float(state.pop_literacy[target]) * w_old + literacy * w_new)
    state.pop_radical_ratio[target] = np.float32(float(state.pop_radical_ratio[target]) * w_old + radical_ratio * w_new)
    state.pop_loyalist_ratio[target] = np.float32(float(state.pop_loyalist_ratio[target]) * w_old + loyalist_ratio * w_new)
    state.pop_residency_years[target] = np.float32(float(state.pop_residency_years[target]) * w_old)
    state.pop_size[target] = np.int32(tot)
    state.pop_cash[target] = float(state.pop_cash[target]) + add_cash


def _recyclable_row(state: SimState, region_id: int) -> int:
    """Pop model 2: lowest empty row of the region that nothing refers to (size 0, cash exactly 0, not a
    building owner, not a buyer/seller of cargo in transit). An empty cohort is a neutral sentinel (8.3.31),
    so it may take a new key; this is what keeps the 48-row cap from fixing the culture/religion mix."""
    rows = np.flatnonzero((state.pop_region_id == region_id) & (state.pop_size == 0) & (state.pop_cash == 0.0))
    if rows.size == 0:
        return -1
    refs = [state.bldg_owner_entity_id]
    live = state.escrow_status == ESCROW_IN_TRANSIT
    refs += [state.escrow_buyer_entity_id[live], state.escrow_seller_entity_id[live]]
    ids = np.concatenate(refs).astype(np.int64)
    etype = (ids >> np.int64(56)) & np.int64(0xFF)
    used = set((ids[etype == OWNER_POP] & np.int64(0xFFFFFFFF)).tolist())
    for j in rows.tolist():
        if j not in used:
            return int(j)
    return -1


def _merge_or_create_pop_v2(
    state: SimState,
    index_map: dict[tuple[int, int, int, int, int], int],
    region_counts: dict[int, int],
    region_id: int,
    profession: int,
    culture: int,
    religion: int,
    generation: int,
    add_size: int,
    add_cash: float,
    ref_wealth: float,
    ref_sol: float,
    ref_lit: float,
    ref_rad: float,
    ref_loy: float,
) -> int:
    """Pop model 2 placement (8.3.38): only into a cohort with the same (region, profession, culture,
    religion, generation); at the 48-row cap an unreferenced empty row is re-keyed; otherwise -1 and
    nothing is changed (the caller keeps the people and cash where they are and logs a HOLD)."""
    if add_size <= 0:
        return -1
    key = (region_id, profession, culture, religion, generation)
    target = index_map.get(key)
    if target is None and region_counts.get(region_id, 0) >= _MAX_POP_GROUPS_PER_REGION:
        j = _recyclable_row(state, region_id)
        if j < 0:
            return -1
        old = (int(state.pop_region_id[j]), int(state.pop_profession[j]), int(state.pop_culture[j]),
               int(state.pop_religion[j]), int(state.pop_generation[j]))
        if index_map.get(old) == j:
            del index_map[old]
        _init_cohort_row(
            state, j, profession=profession, culture=culture, religion=religion, generation=generation,
            wealth=ref_wealth, sol=ref_sol, literacy=ref_lit, radical_ratio=ref_rad, loyalist_ratio=ref_loy,
        )
        index_map[key] = j
        target = j
    if target is not None:
        _merge_people_v2(state, int(target), add_size, add_cash, ref_wealth, ref_sol, ref_lit, ref_rad, ref_loy)
        return int(target)
    pid = _append_pop_cohort(
        state, region_id=region_id, profession=profession, culture=culture, religion=religion,
        generation=generation, size=add_size, wealth=ref_wealth, cash=add_cash, sol=ref_sol, literacy=ref_lit,
        radical_ratio=ref_rad, loyalist_ratio=ref_loy, residency_years=0.0,
    )
    index_map[key] = pid
    region_counts[region_id] = region_counts.get(region_id, 0) + 1
    return pid


def _stage8_apply_generations_and_migration_serial(state: SimState) -> None:
    """Route space births to child generations (0->1->2) and execute capped Earth->Space migration."""
    n_p = int(state.pop_id.shape[0])
    n_r = int(state.region_id.shape[0])
    pop_v2 = int(state.pop_model_version) == 2
    index_map: dict[tuple[int, int, int, int, int], int] = {}
    region_counts: dict[int, int] = {}
    maps_built = [False]

    def _maps() -> tuple[dict[tuple[int, int, int, int, int], int], dict[int, int]]:
        """Cohort key map and per-region counts, built on the first merge (M4-0).

        The keys (region, profession, culture, religion, generation) of pops 0..n_p-1 never change in
        this function and pops are only appended by merges, so building the maps lazily gives the same
        content and the same first-occurrence insertion order as building them up front. Weeks with no
        space birth and no migration skip the pass entirely. Columns are read as Python lists once.
        """
        if not maps_built[0]:
            maps_built[0] = True
            for p, key in enumerate(
                zip(
                    state.pop_region_id[:n_p].tolist(),
                    state.pop_profession[:n_p].tolist(),
                    state.pop_culture[:n_p].tolist(),
                    state.pop_religion[:n_p].tolist(),
                    state.pop_generation[:n_p].tolist(),
                )
            ):
                r = key[0]
                region_counts[r] = region_counts.get(r, 0) + 1
                if key not in index_map:
                    index_map[key] = p
        return index_map, region_counts

    # 1) Space birth child-generation split (never alter migrant's own generation)
    # Candidates (births > 0 in an airless region) are fixed for the loop: merging never changes a pop's
    # births, region or the region's atmosphere, and new pops have no births this week.
    birth_cands = np.nonzero(state.pop_weekly_births[:n_p] > 0)[0]
    if birth_cands.size:
        birth_cands = birth_cands[state.region_has_atmosphere[state.pop_region_id[birth_cands]] != 1]
    for p_np in birth_cands:
        p = int(p_np)
        births = int(state.pop_weekly_births[p])
        r = int(state.pop_region_id[p])
        if int(state.region_has_atmosphere[r]) == 1:
            continue
        child_gen = min(2, int(state.pop_generation[p]) + 1)
        kw = dict(
            region_id=r,
            profession=int(state.pop_profession[p]),
            culture=int(state.pop_culture[p]),
            religion=int(state.pop_religion[p]),
            generation=child_gen,
            add_size=births,
            add_cash=0.0,
            ref_wealth=float(state.pop_wealth[p]),
            ref_sol=float(state.pop_sol[p]),
            ref_lit=float(state.pop_literacy[p]),
            ref_rad=float(state.pop_radical_ratio[p]),
            ref_loy=float(state.pop_loyalist_ratio[p]),
        )
        if pop_v2:
            tgt = _merge_or_create_pop_v2(state, *_maps(), **kw)
            if tgt < 0:
                # No child cohort can be made: the newborns stay with their parents (nobody is lost)
                state.pop_size[p] = np.int32(int(state.pop_size[p]) + births)
                _moves.record(state, _moves.BIRTH, -1, p, births)
                _moves.record(state, _moves.HOLD, p, -1, births)
            else:
                _moves.record(state, _moves.BIRTH, -1, tgt, births)
        else:
            tgt, bad = _merge_or_create_pop(state, *_maps(), **kw)
            _moves.record(state, _moves.BIRTH, -1, tgt, births, incompatible=bad)

    # 2) Periodic policy/capacity-limited Earth -> Space migration (generation 0 settlers)
    if state.current_week <= 0 or state.current_week % 4 != 0:
        return

    n_e = int(state.edge_id.shape[0])
    has_leo_link = [False] * n_r
    max_spare_edge_cap = [0.0] * n_r
    for e in range(n_e):
        spare = max(0.0, float(state.edge_capacity_max[e]) - float(state.edge_capacity_used[e]))
        if spare <= 0.0:
            continue
        rf = int(state.edge_from_region[e])
        rt = int(state.edge_to_region[e])
        has_leo_link[rf] = True
        has_leo_link[rt] = True
        if spare > max_spare_edge_cap[rf]:
            max_spare_edge_cap[rf] = spare
        if spare > max_spare_edge_cap[rt]:
            max_spare_edge_cap[rt] = spare

    pop_sum_by_r = np.bincount(state.pop_region_id, weights=state.pop_size, minlength=n_r) if n_p > 0 else np.zeros(n_r, dtype=np.float64)
    # Jobs and residents per region and profession (residents of an airless region change only in its own turn below)
    jobs_by_r = np.zeros((n_r, PROFESSION_COUNT), dtype=np.int64)
    np.add.at(jobs_by_r, state.bldg_region_id, state.bldg_job_slots)
    people_by_r = np.zeros((n_r, PROFESSION_COUNT), dtype=np.int64)
    np.add.at(people_by_r, (state.pop_region_id, state.pop_profession), state.pop_size)
    # Earth worker pops per owner country, ascending pop index (membership cannot change in this loop:
    # migrants only land in airless regions and new pops lie beyond n_p).
    src_cands: dict[int, list[int]] | None = None
    atmo_py = state.region_has_atmosphere.tolist()
    # ETS-M5B settlement test (ON only): people reach the test base only by real passenger groups, never by this
    # step's "any edge touching the region has spare room" rule. -1 (nothing skipped) when OFF.
    closed_r = -1
    if state.m5b_settlement:
        from game.space.settlement import migration_closed_region

        closed_r = migration_closed_region(state)
    for r in range(n_r):
        if atmo_py[r] == 1 or r == closed_r:
            continue
        cur_pop = int(pop_sum_by_r[r])
        if cur_pop <= 0:
            continue
        hab_cap = float(state.region_local_goods[r, LOCAL_HABITATION, 0])
        spare_hab = hab_cap - float(cur_pop)
        if spare_hab < 40.0:
            continue
        if float(state.region_local_goods[r, LOCAL_OXYGEN, 3]) > 0.05 or float(state.region_local_goods[r, LOCAL_WATER, 3]) > 0.05:
            continue
        if float(state.region_turmoil[r]) > 0.45 or not has_leo_link[r]:
            continue

        oc = int(state.region_owner_country_id[r])
        col_law = int(state.country_laws[oc, LAW_SLOT_COLONY]) if state.country_laws.shape[1] > LAW_SLOT_COLONY else 1
        if col_law == 4:
            continue

        # Find highest-population Earth origin pop of same owner in worker professions
        if src_cands is None:
            src_cands = {}
            owner_py = state.region_owner_country_id.tolist()
            for p, (pr, prof) in enumerate(zip(state.pop_region_id[:n_p].tolist(), state.pop_profession[:n_p].tolist())):
                if atmo_py[pr] != 1:
                    continue
                if prof not in (PROF_ENGINEER, PROF_MACHINIST, PROF_LABORER):
                    continue
                src_cands.setdefault(owner_py[pr], []).append(p)
        # Send the worker profession the base lacks most, if a source cohort can spare anyone (ties: lower id).
        # The largest cohort alone is always laborers: Bennu got 1,700 of them for 80 jobs, its machinist and
        # miner jobs stayed empty for good, and it died out (docs/colony_longrun_collapse_r1_report.md).
        cands = src_cands.get(oc, ())
        open_jobs = jobs_by_r[r] - people_by_r[r]
        profs = {int(state.pop_profession[p]) for p in cands if int(state.pop_size[p]) >= MIGRATION_MIN_SOURCE_POP}
        if profs:
            wanted = min(profs, key=lambda q: (-open_jobs[q], q))
            if open_jobs[wanted] > 0:
                cands = [p for p in cands if int(state.pop_profession[p]) == wanted]
        src_p = -1
        best_sz = 0
        for p in cands:
            sz = int(state.pop_size[p])
            if sz > max(1000, best_sz):
                best_sz = sz
                src_p = p
        if src_p < 0:
            continue

        mig = min(10, int(spare_hab // 20.0), max(0, (best_sz - 1000) // 250), int(max_spare_edge_cap[r] * 0.05))
        if mig <= 0:
            continue
        cash_move = float(state.pop_cash[src_p]) * (float(mig) / float(best_sz))
        kw = dict(
            region_id=r,
            profession=int(state.pop_profession[src_p]),
            culture=int(state.pop_culture[src_p]),
            religion=int(state.pop_religion[src_p]),
            generation=0,
            add_size=mig,
            add_cash=cash_move,
            ref_wealth=float(state.pop_wealth[src_p]),
            ref_sol=float(state.pop_sol[src_p]),
            ref_lit=float(state.pop_literacy[src_p]),
            # B2-K3: a move is not a social change. Pop model 2 carries the source's radical ratio; the
            # legacy model keeps its fixed 0.05 settler value (legacy results unchanged).
            ref_rad=float(state.pop_radical_ratio[src_p]) if pop_v2 else 0.05,
            ref_loy=float(state.pop_loyalist_ratio[src_p]),
        )
        if pop_v2:
            # Place first: if no compatible cohort can take them, nobody moves (HOLD)
            tgt = _merge_or_create_pop_v2(state, *_maps(), **kw)
            if tgt < 0:
                _moves.record(state, _moves.HOLD, src_p, -1, mig)
                continue
            state.pop_size[src_p] = np.int32(best_sz - mig)
            state.pop_cash[src_p] = float(state.pop_cash[src_p]) - cash_move
            _moves.record(state, _moves.MIGRATION, src_p, tgt, mig, cash_move)
        else:
            state.pop_size[src_p] = np.int32(best_sz - mig)
            state.pop_cash[src_p] = float(state.pop_cash[src_p]) - cash_move
            tgt, bad = _merge_or_create_pop(state, *_maps(), **kw)
            _moves.record(state, _moves.MIGRATION, src_p, tgt, mig, cash_move, incompatible=bad)


def stage8_pops_lifecycle(state: SimState) -> None:
    """Run Stage 8 front half (parallel) and back half (serial barrier)."""
    enable_gen_split = bool(state.m2_space_enabled or state.m3_independence_enabled or state.m3_politics_enabled)
    _stage8_pops_parallel(
        state.pop_id.shape[0],
        int(state.current_week),
        1 if enable_gen_split else 0,
        state.pop_region_id,
        state.pop_size,
        state.pop_wealth,
        state.pop_sol,
        state.pop_radical_ratio,
        state.pop_loyalist_ratio,
        state.pop_weekly_deaths,
        state.pop_weekly_births,
        state.pop_basket_target_cost,
        state.pop_basket_spent,
        state.pop_basket_fulfillment,
        state.region_has_atmosphere,
        state.region_local_goods,
    )
    if _moves.current(state) is not None:
        n_p = int(state.pop_id.shape[0])
        rows = np.arange(n_p, dtype=np.int64)
        _moves.record_many(state, _moves.DEATH, rows, np.full(n_p, -1), state.pop_weekly_deaths[:n_p])
        # Births stay in their own cohort except space births with the generation split, which the serial
        # pass routes to the child cohort and records there.
        in_place = (state.region_has_atmosphere[state.pop_region_id[:n_p]] == 1) | (not enable_gen_split)
        b = np.where(in_place, state.pop_weekly_births[:n_p], 0)
        _moves.record_many(state, _moves.BIRTH, np.full(n_p, -1), rows, b)
    _six = SpatialIndex(state)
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
        _six.reg_pop_ptr,
        _six.reg_pop_idx,
    )
    if enable_gen_split:
        _stage8_apply_generations_and_migration_serial(state)
    stage8_qualifications_and_hiring(state)
