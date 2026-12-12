"""Stage 1 & Stage 6 EscrowLedger clearance, dispatch, and reserved cash release."""

from __future__ import annotations

import numpy as np
from numba import njit, prange

from game.core.constants import (
    ESCROW_DELIVERED,
    ESCROW_EMPTY,
    ESCROW_IN_TRANSIT,
    ESCROW_LOST,
    GENERAL_GOOD_END,
    LOCAL_INFRA_START,
    MAX_ROUTE_HOPS,
    OWNER_CORP,
    OWNER_COUNTRY,
    OWNER_POP,
    STOCKPILE_OFFSET,
)
from game.core.numeric_contract import NUMERIC_CONTRACT_DET_B_COS, phase_penalty_b_cos
from game.core.state import SimState


@njit(fastmath=False, nogil=True, cache=True)
def _phase_penalty_escrow(current_week: int, window_offset: int, synodic_weeks: int) -> float:
    if synodic_weeks <= 1:
        return 0.0
    return 0.5 * (1.0 - np.cos(2.0 * np.pi * float(current_week - window_offset) / float(synodic_weeks)))


@njit(fastmath=False, nogil=True, cache=True)
def _phase_penalty_escrow_c(current_week: int, window_offset: int, synodic_weeks: int, numeric_contract: int) -> float:
    """B2-DET-02: 0 (LEGACY_A0) = _phase_penalty_escrow unchanged; 1 (DETERMINISTIC_B_COS) = det_cos."""
    if numeric_contract == NUMERIC_CONTRACT_DET_B_COS:
        return phase_penalty_b_cos(current_week, window_offset, synodic_weeks)
    return _phase_penalty_escrow(current_week, window_offset, synodic_weeks)


@njit(fastmath=False, nogil=True, cache=True)
def _credit_owner_entity(
    owner_entity_id: np.int64,
    amount: float,
    country_treasury: np.ndarray,
    pop_cash: np.ndarray,
    corp_capital: np.ndarray,
) -> None:
    etype = int((owner_entity_id >> np.int64(56)) & np.int64(0xFF))
    eidx = int(owner_entity_id & np.int64(0xFFFFFFFF))
    if etype == OWNER_COUNTRY and 0 <= eidx < country_treasury.shape[0]:
        country_treasury[eidx] += amount
    elif etype == OWNER_POP and 0 <= eidx < pop_cash.shape[0]:
        pop_cash[eidx] += amount
    elif etype == OWNER_CORP and 0 <= eidx < corp_capital.shape[0]:
        corp_capital[eidx] += amount


@njit(fastmath=False, nogil=True, cache=True)
def _stage1_advance_multihop_and_mark_c(
    current_week: int,
    escrow_status: np.ndarray,
    escrow_good_id: np.ndarray,
    escrow_eta_week: np.ndarray,
    escrow_edge_id: np.ndarray,
    escrow_qty: np.ndarray,
    escrow_path_edges: np.ndarray,
    escrow_path_len: np.ndarray,
    escrow_current_hop: np.ndarray,
    escrow_waiting_window: np.ndarray,
    edge_transit_weeks: np.ndarray,
    edge_synodic_weeks: np.ndarray,
    edge_window_offset: np.ndarray,
    edge_capacity_max: np.ndarray,
    edge_capacity_used: np.ndarray,
    ready_flags: np.ndarray,
    numeric_contract: int,
) -> None:
    """Advance multi-hop cargo legs, enforce intermediate synodic waiting, and mark deliveries/losses."""
    n_escrows = escrow_status.shape[0]
    for i in range(n_escrows):
        ready_flags[i] = 0

    # Two-pass priority on bottleneck hops: essential life-support & energy goods first (BUG-01)
    for pass_prio in range(2):
        for i in range(n_escrows):
            if escrow_status[i] != ESCROW_IN_TRANSIT:
                continue
            eg = int(escrow_good_id[i])
            is_essential = (
                eg == 49  # goods.water_ice
                or eg == 52  # goods.nuclear_fuel
                or eg == 50  # goods.propellants
                or eg == 47  # goods.packaged_food
                or eg == 48  # goods.grain
                or eg == 57  # local.oxygen
                or eg == 58  # local.water
            )
            if pass_prio == 0 and not is_essential:
                continue
            if pass_prio == 1 and is_essential:
                continue

            cur_hop = int(escrow_current_hop[i])
            plen = int(escrow_path_len[i])
            if plen < 1:
                plen = 1
            eid = int(escrow_path_edges[i, cur_hop]) if (0 <= cur_hop < MAX_ROUTE_HOPS and escrow_path_edges[i, cur_hop] >= 0) else int(escrow_edge_id[i])

            if escrow_waiting_window[i] == 1:
                if eid < 0 or edge_capacity_max[eid] <= 0.0:
                    ready_flags[i] = 2  # LOST: blockaded while waiting at hub
                    continue
                pp = _phase_penalty_escrow_c(current_week, int(edge_window_offset[eid]), int(edge_synodic_weeks[eid]), numeric_contract)
                cap_rem = float(edge_capacity_max[eid]) - float(edge_capacity_used[eid])
                if pp < 0.35 and cap_rem >= escrow_qty[i] - 1e-9:
                    escrow_waiting_window[i] = 0
                    edge_capacity_used[eid] += np.float32(escrow_qty[i])
                    tw = int(edge_transit_weeks[eid])
                    escrow_eta_week[i] = current_week + (tw if tw >= 1 else 1)
                continue

            if escrow_eta_week[i] <= current_week:
                if eid >= 0 and edge_capacity_max[eid] <= 0.0:
                    ready_flags[i] = 2  # LOST due to blocked current leg
                elif cur_hop + 1 < plen:
                    next_hop = cur_hop + 1
                    next_eid = int(escrow_path_edges[i, next_hop]) if next_hop < MAX_ROUTE_HOPS else -1
                    escrow_current_hop[i] = np.int8(next_hop)
                    escrow_edge_id[i] = next_eid
                    if next_eid < 0 or edge_capacity_max[next_eid] <= 0.0:
                        ready_flags[i] = 2  # LOST: next hop blockaded
                        continue
                    pp_next = _phase_penalty_escrow_c(
                        current_week, int(edge_window_offset[next_eid]), int(edge_synodic_weeks[next_eid]), numeric_contract
                    )
                    cap_rem = float(edge_capacity_max[next_eid]) - float(edge_capacity_used[next_eid])
                    if pp_next < 0.35 and cap_rem >= escrow_qty[i] - 1e-9:
                        escrow_waiting_window[i] = 0
                        edge_capacity_used[next_eid] += np.float32(escrow_qty[i])
                        tw_next = int(edge_transit_weeks[next_eid])
                        escrow_eta_week[i] = current_week + (tw_next if tw_next >= 1 else 1)
                    else:
                        escrow_waiting_window[i] = 1
                else:
                    ready_flags[i] = 1  # DELIVERED at final destination


@njit(fastmath=False, nogil=True, cache=True)
def _stage1_advance_multihop_and_mark(
    current_week: int,
    escrow_status: np.ndarray,
    escrow_good_id: np.ndarray,
    escrow_eta_week: np.ndarray,
    escrow_edge_id: np.ndarray,
    escrow_qty: np.ndarray,
    escrow_path_edges: np.ndarray,
    escrow_path_len: np.ndarray,
    escrow_current_hop: np.ndarray,
    escrow_waiting_window: np.ndarray,
    edge_transit_weeks: np.ndarray,
    edge_synodic_weeks: np.ndarray,
    edge_window_offset: np.ndarray,
    edge_capacity_max: np.ndarray,
    edge_capacity_used: np.ndarray,
    ready_flags: np.ndarray,
) -> None:
    """LEGACY_A0 entry point kept with its original signature (direct callers and tests)."""
    _stage1_advance_multihop_and_mark_c(
        current_week, escrow_status, escrow_good_id, escrow_eta_week, escrow_edge_id, escrow_qty, escrow_path_edges,
        escrow_path_len, escrow_current_hop, escrow_waiting_window, edge_transit_weeks, edge_synodic_weeks,
        edge_window_offset, edge_capacity_max, edge_capacity_used, ready_flags, 0,
    )


@njit(fastmath=False, nogil=True, cache=True)
def _stage1_apply_escrows_serial(
    n_regions: int,
    ready_flags: np.ndarray,
    escrow_origin_region: np.ndarray,
    escrow_dest_region: np.ndarray,
    escrow_buyer_entity_id: np.ndarray,
    escrow_seller_entity_id: np.ndarray,
    escrow_amount_money: np.ndarray,
    escrow_good_id: np.ndarray,
    escrow_qty: np.ndarray,
    escrow_status: np.ndarray,
    region_owner_country_id: np.ndarray,
    region_market_id: np.ndarray,
    region_stockpile: np.ndarray,
    region_stockpile_max: np.ndarray,
    market_inbound_general_supply: np.ndarray,
    country_treasury: np.ndarray,
    country_loss_account: np.ndarray,
    pop_cash: np.ndarray,
    corp_capital: np.ndarray,
    tick_goods_consumed: np.ndarray,
    tick_goods_lost: np.ndarray,
    escrow_settled_count_by_region: np.ndarray,
) -> None:
    n_escrows = ready_flags.shape[0]
    # Strict RegionNode.id ascending barrier order
    for r in range(n_regions):
        dest_m = region_market_id[r]
        for i in range(n_escrows):
            if escrow_dest_region[i] != r:
                continue
            flag = ready_flags[i]
            if flag == 0:
                continue

            gid = int(escrow_good_id[i])
            qty = escrow_qty[i]
            money = escrow_amount_money[i]

            if flag == 1:
                if 0 <= gid < GENERAL_GOOD_END:
                    if 0 <= dest_m < market_inbound_general_supply.shape[0]:
                        market_inbound_general_supply[dest_m, gid] += qty
                elif STOCKPILE_OFFSET <= gid < LOCAL_INFRA_START:
                    sp_idx = gid - STOCKPILE_OFFSET
                    if 0 <= sp_idx < region_stockpile.shape[1]:
                        cap = region_stockpile_max[r, sp_idx]
                        if cap > 0.0:
                            room = max(0.0, cap - region_stockpile[r, sp_idx])
                            stored = min(qty, room)
                            overflow = qty - stored
                            region_stockpile[r, sp_idx] += stored
                            if overflow > 0.0:
                                tick_goods_consumed[gid] += overflow
                        else:
                            region_stockpile[r, sp_idx] += qty

                _credit_owner_entity(
                    escrow_seller_entity_id[i],
                    money,
                    country_treasury,
                    pop_cash,
                    corp_capital,
                )
                escrow_status[i] = ESCROW_DELIVERED
                escrow_settled_count_by_region[r] += 1
            elif flag == 2:
                orig = escrow_origin_region[i]
                orig_owner = region_owner_country_id[orig] if orig >= 0 else 0
                if 0 <= orig_owner < country_loss_account.shape[0]:
                    country_loss_account[orig_owner] += money
                _credit_owner_entity(
                    escrow_buyer_entity_id[i],
                    money,
                    country_treasury,
                    pop_cash,
                    corp_capital,
                )
                if 0 <= gid < tick_goods_lost.shape[0]:
                    tick_goods_lost[gid] += qty
                escrow_status[i] = ESCROW_LOST


@njit(fastmath=False, nogil=True, cache=True)
def dispatch_escrow_cargo_numba(
    edge_id: int,
    origin_region: int,
    dest_region: int,
    buyer_entity_id: np.int64,
    seller_entity_id: np.int64,
    amount_money: float,
    good_id: int,
    qty: float,
    eta_week: int,
    next_cargo_id: np.int64,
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
    path_edges: np.ndarray,
    path_len: int,
) -> tuple[int, np.int64]:
    """Insert an IN_TRANSIT cargo into the fixed EscrowLedger pool with full multi-hop metadata."""
    n_escrows = escrow_status.shape[0]
    slot = -1
    for i in range(n_escrows):
        if escrow_status[i] == ESCROW_EMPTY:
            slot = i
            break
    if slot == -1:
        for i in range(n_escrows):
            if escrow_status[i] != ESCROW_IN_TRANSIT:
                slot = i
                break
    if slot == -1:
        return -1, next_cargo_id

    escrow_cargo_id[slot] = next_cargo_id
    escrow_edge_id[slot] = edge_id
    escrow_origin_region[slot] = origin_region
    escrow_dest_region[slot] = dest_region
    escrow_buyer_entity_id[slot] = buyer_entity_id
    escrow_seller_entity_id[slot] = seller_entity_id
    escrow_amount_money[slot] = amount_money
    escrow_good_id[slot] = np.int16(good_id)
    escrow_qty[slot] = qty
    escrow_eta_week[slot] = eta_week
    escrow_status[slot] = ESCROW_IN_TRANSIT
    eff_len = path_len if path_len >= 1 else 1
    if eff_len > MAX_ROUTE_HOPS:
        eff_len = MAX_ROUTE_HOPS
    escrow_path_len[slot] = np.int8(eff_len)
    escrow_current_hop[slot] = np.int8(0)
    escrow_waiting_window[slot] = np.int8(0)
    for k in range(MAX_ROUTE_HOPS):
        escrow_path_edges[slot, k] = path_edges[k] if k < eff_len else -1
    if eff_len == 1 and escrow_path_edges[slot, 0] < 0:
        escrow_path_edges[slot, 0] = edge_id
    return slot, next_cargo_id + np.int64(1)


@njit(fastmath=False, nogil=True, cache=True)
def stage6_release_reserved_cash_kernel(
    bldg_cash_reserve: np.ndarray,
    bldg_reserved_cash: np.ndarray,
) -> None:
    """Return any unused reservedCash back to cashReserve (1:1 closed loop)."""
    for b in range(bldg_cash_reserve.shape[0]):
        rem = bldg_reserved_cash[b]
        if rem > 0.0:
            bldg_cash_reserve[b] += rem
            bldg_reserved_cash[b] = 0.0


def stage1_clear_escrows(state: SimState) -> None:
    """Run Stage 1: reset weekly capacity, advance multi-hop legs, and serially settle arrivals."""
    state.edge_capacity_used.fill(0.0)
    n_escrows = state.escrow_status.shape[0]
    ready_flags = np.zeros(n_escrows, dtype=np.int8)
    _stage1_advance_multihop_and_mark_c(
        state.current_week,
        state.escrow_status,
        state.escrow_good_id,
        state.escrow_eta_week,
        state.escrow_edge_id,
        state.escrow_qty,
        state.escrow_path_edges,
        state.escrow_path_len,
        state.escrow_current_hop,
        state.escrow_waiting_window,
        state.edge_transit_weeks,
        state.edge_synodic_weeks,
        state.edge_window_offset,
        state.edge_capacity_max,
        state.edge_capacity_used,
        ready_flags,
        int(state.numeric_contract),
    )
    _stage1_apply_escrows_serial(
        state.region_id.shape[0],
        ready_flags,
        state.escrow_origin_region,
        state.escrow_dest_region,
        state.escrow_buyer_entity_id,
        state.escrow_seller_entity_id,
        state.escrow_amount_money,
        state.escrow_good_id,
        state.escrow_qty,
        state.escrow_status,
        state.region_owner_country_id,
        state.region_market_id,
        state.region_stockpile,
        state.region_stockpile_max,
        state.market_inbound_general_supply,
        state.country_treasury,
        state.country_loss_account,
        state.pop_cash,
        state.corp_capital,
        state.tick_goods_consumed,
        state.tick_goods_lost,
        state.escrow_settled_count_by_region,
    )


def dispatch_escrow_cargo(
    state: SimState,
    edge_id: int,
    origin_region: int,
    dest_region: int,
    buyer_entity_id: int,
    seller_entity_id: int,
    amount_money: float,
    good_id: int,
    qty: float,
    eta_week: int,
    path_edges: tuple[int, ...] | list[int] | None = None,
) -> int:
    """Python wrapper to dispatch cargo into SimState.EscrowLedger."""
    p_arr = np.full(MAX_ROUTE_HOPS, -1, dtype=np.int32)
    if path_edges:
        plen = min(MAX_ROUTE_HOPS, len(path_edges))
        for k in range(plen):
            p_arr[k] = np.int32(path_edges[k])
    else:
        plen = 1
        p_arr[0] = np.int32(edge_id)

    slot, next_id = dispatch_escrow_cargo_numba(
        edge_id,
        origin_region,
        dest_region,
        np.int64(buyer_entity_id),
        np.int64(seller_entity_id),
        float(amount_money),
        int(good_id),
        float(qty),
        int(eta_week),
        np.int64(state.escrow_next_cargo_id),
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
        p_arr,
        plen,
    )
    state.escrow_next_cargo_id = int(next_id)
    return slot


def stage6_release_reserved_cash(state: SimState) -> None:
    """Release any unspent building reservedCash back to cashReserve."""
    stage6_release_reserved_cash_kernel(state.bldg_cash_reserve, state.bldg_reserved_cash)
