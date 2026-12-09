"""Stage 1 & Stage 6 EscrowLedger clearance, dispatch, and reserved cash release."""

from __future__ import annotations

import numpy as np
from numba import njit, prange

from game.core.constants import (
    ESCROW_DELIVERED,
    ESCROW_EMPTY,
    ESCROW_IN_TRANSIT,
    ESCROW_LOST,
    OWNER_CORP,
    OWNER_COUNTRY,
    OWNER_POP,
    STOCKPILE_OFFSET,
)
from game.core.state import SimState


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


@njit(fastmath=False, nogil=True, parallel=True, cache=True)
def _stage1_mark_ready_escrows(
    current_week: int,
    escrow_status: np.ndarray,
    escrow_eta_week: np.ndarray,
    escrow_edge_id: np.ndarray,
    edge_capacity_max: np.ndarray,
    ready_flags: np.ndarray,
) -> None:
    n_escrows = escrow_status.shape[0]
    for i in prange(n_escrows):
        ready_flags[i] = 0
        if escrow_status[i] == ESCROW_IN_TRANSIT and escrow_eta_week[i] <= current_week:
            eid = escrow_edge_id[i]
            if eid >= 0 and edge_capacity_max[eid] <= 0.0:
                ready_flags[i] = 2  # LOST due to blocked route
            else:
                ready_flags[i] = 1  # DELIVERED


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
    region_stockpile: np.ndarray,
    region_stockpile_max: np.ndarray,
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
) -> tuple[int, np.int64]:
    """Insert an IN_TRANSIT cargo into the fixed EscrowLedger pool."""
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
    """Run Stage 1: parallel inspection + deterministic RegionNode.id serial escrow clearance."""
    n_escrows = state.escrow_status.shape[0]
    ready_flags = np.zeros(n_escrows, dtype=np.int8)
    _stage1_mark_ready_escrows(
        state.current_week,
        state.escrow_status,
        state.escrow_eta_week,
        state.escrow_edge_id,
        state.edge_capacity_max,
        ready_flags,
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
        state.region_stockpile,
        state.region_stockpile_max,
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
) -> int:
    """Python wrapper to dispatch cargo into SimState.EscrowLedger."""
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
    )
    state.escrow_next_cargo_id = int(next_id)
    return slot


def stage6_release_reserved_cash(state: SimState) -> None:
    """Release any unspent building reservedCash back to cashReserve."""
    stage6_release_reserved_cash_kernel(state.bldg_cash_reserve, state.bldg_reserved_cash)
