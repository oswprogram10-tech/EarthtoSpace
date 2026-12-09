"""Stage 5: Actual-input-constrained production finalization."""

from __future__ import annotations

import numpy as np
from numba import njit, prange

from game.core.constants import (
    GENERAL_GOOD_END,
    GOOD_COUNT,
    LOCAL_INFRA_START,
    MARKET_GOOD_COUNT,
    STOCKPILE_OFFSET,
)
from game.core.indexes import SpatialIndex
from game.core.state import SimState


@njit(fastmath=False, nogil=True, parallel=True, cache=True)
def _stage5_compute_building_outputs_parallel(
    n_buildings: int,
    bldg_level: np.ndarray,
    bldg_employment_ratio: np.ndarray,
    bldg_efficiency: np.ndarray,
    bldg_min_input_ratio: np.ndarray,
    bldg_in_good_ids: np.ndarray,
    bldg_in_qty_per_lvl: np.ndarray,
    bldg_out_good_ids: np.ndarray,
    bldg_out_qty_per_lvl: np.ndarray,
    bldg_submitted_in_qty: np.ndarray,
    bldg_alloc_in_qty: np.ndarray,
    bldg_prev_tick_actual_output: np.ndarray,
    bldg_stage5_outputs: np.ndarray,
    bldg_is_bankrupt: np.ndarray,
    bldg_throttle: np.ndarray,
) -> None:
    """Parallel per-building production calculation without shared reductions."""
    for b in prange(n_buildings):
        if bldg_level[b] <= 0 or bldg_is_bankrupt[b] != 0 or float(bldg_throttle[b]) <= 1e-6:
            bldg_min_input_ratio[b] = np.float32(0.0)
            for slot in range(4):
                bldg_stage5_outputs[b, slot] = 0.0
                bldg_prev_tick_actual_output[b, slot] = 0.0
            continue
        lvl = float(bldg_level[b])
        emp = float(bldg_employment_ratio[b])
        eff = float(bldg_efficiency[b])
        active_scale = lvl * emp * eff

        min_ratio = 1.0
        has_market_req = False
        for slot in range(4):
            gid = int(bldg_in_good_ids[b, slot])
            if 0 <= gid < MARKET_GOOD_COUNT:
                req = bldg_in_qty_per_lvl[b, slot] * active_scale
                if req > 0.0:
                    has_market_req = True
                    r_val = bldg_alloc_in_qty[b, slot] / req
                    if r_val < min_ratio:
                        min_ratio = r_val
        if not has_market_req:
            min_ratio = 1.0
        if min_ratio < 0.0:
            min_ratio = 0.0
        elif min_ratio > 1.0:
            min_ratio = 1.0

        bldg_min_input_ratio[b] = np.float32(min_ratio)

        for slot in range(4):
            ogid = int(bldg_out_good_ids[b, slot])
            if ogid < 0:
                bldg_stage5_outputs[b, slot] = 0.0
                bldg_prev_tick_actual_output[b, slot] = 0.0
                continue
            out_qty = bldg_out_qty_per_lvl[b, slot] * active_scale * min_ratio
            bldg_stage5_outputs[b, slot] = out_qty
            if ogid < GENERAL_GOOD_END:
                bldg_prev_tick_actual_output[b, slot] = out_qty
            else:
                bldg_prev_tick_actual_output[b, slot] = 0.0


@njit(fastmath=False, nogil=True, cache=True)
def _stage5_commit_outputs_serial(
    n_regions: int,
    n_buildings: int,
    bldg_region_id: np.ndarray,
    bldg_out_good_ids: np.ndarray,
    bldg_stage5_outputs: np.ndarray,
    region_stockpile: np.ndarray,
    region_stockpile_max: np.ndarray,
    tick_goods_produced: np.ndarray,
    tick_goods_consumed: np.ndarray,
    reg_bldg_ptr: np.ndarray,
    reg_bldg_idx: np.ndarray,
) -> None:
    """Strictly serial RegionNode.id accumulation into stockpiles and mass-conservation metrics."""
    for r in range(n_regions):
        for _ix_b in range(reg_bldg_ptr[r], reg_bldg_ptr[r + 1]):  # M4-0 CSR: same members, same order
            b = reg_bldg_idx[_ix_b]
            if bldg_region_id[b] != r:
                continue
            for slot in range(4):
                ogid = int(bldg_out_good_ids[b, slot])
                if ogid < 0 or ogid >= GOOD_COUNT:
                    continue
                qty = bldg_stage5_outputs[b, slot]
                if qty <= 0.0:
                    continue
                tick_goods_produced[ogid] += qty
                if GENERAL_GOOD_END <= ogid < LOCAL_INFRA_START:
                    sp_idx = ogid - STOCKPILE_OFFSET
                    cap = region_stockpile_max[r, sp_idx]
                    if cap > 0.0:
                        room = max(0.0, cap - region_stockpile[r, sp_idx])
                        stored = min(qty, room)
                        overflow = qty - stored
                        region_stockpile[r, sp_idx] += stored
                        if overflow > 0.0:
                            tick_goods_consumed[ogid] += overflow
                    else:
                        region_stockpile[r, sp_idx] += qty
                elif ogid >= LOCAL_INFRA_START:
                    # Non-stockpilable local infra goods are produced & consumed immediately
                    tick_goods_consumed[ogid] += qty


def stage5_finalize_production(state: SimState) -> None:
    """Run Stage 5 parallel production + RegionNode.id serial stockpile commit."""
    n_buildings = state.bldg_id.shape[0]
    bldg_stage5_outputs = np.zeros((n_buildings, 4), dtype=np.float64)
    _stage5_compute_building_outputs_parallel(
        n_buildings,
        state.bldg_level,
        state.bldg_employment_ratio,
        state.bldg_efficiency,
        state.bldg_min_input_ratio,
        state.bldg_in_good_ids,
        state.bldg_in_qty_per_lvl,
        state.bldg_out_good_ids,
        state.bldg_out_qty_per_lvl,
        state.bldg_submitted_in_qty,
        state.bldg_alloc_in_qty,
        state.bldg_prev_tick_actual_output,
        bldg_stage5_outputs,
        state.bldg_is_bankrupt,
        state.bldg_throttle,
    )
    _six = SpatialIndex(state)
    _stage5_commit_outputs_serial(
        state.region_id.shape[0],
        n_buildings,
        state.bldg_region_id,
        state.bldg_out_good_ids,
        bldg_stage5_outputs,
        state.region_stockpile,
        state.region_stockpile_max,
        state.tick_goods_produced,
        state.tick_goods_consumed,
        _six.reg_bldg_ptr,
        _six.reg_bldg_idx,
    )
