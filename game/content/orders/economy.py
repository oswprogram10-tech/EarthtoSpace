"""Orders about buildings, production methods, trade routes, relief and delivery contracts."""

from __future__ import annotations

import numpy as np

from game.content.orders.sheet import WeekOrders
from game.core.buildings import (
    candidate_building_keys,
    canonical_building_key,
    estimate_construction_deposit,
    get_construction_spec,
    good_has_source,
    material_reject_code,
    material_without_source,
)
from game.core.commands import (
    BuildModuleCommand,
    CancelReliefOrderCommand,
    ChangePMCommand,
    CloseTradeRouteCommand,
    DeliveryContractCommand,
    OpenTradeRouteCommand,
    PlaceReliefOrderCommand,
)
from game.core.constants import ESCROW_IN_TRANSIT, LAW_SLOT_SPACE, MARKET_GOOD_COUNT, MAX_ROUTE_HOPS
from game.economy import delivery_settlement as _delivery
from game.economy import farm_pilot as _farm
from game.economy import relief_pilot as _relief
from game.economy.logistics import find_market_connecting_path
from game.politics.permissions import (
    PERM_IMPORT_EXPORT,
    PERM_NEW_CONSTRUCTION,
    PERM_PRIVATE_INVESTMENT_FUNDS,
    PERM_PRIVATE_PRODUCTION_METHOD,
    PERM_PRODUCTION_TARGETS,
    PERM_PUBLIC_INVESTMENT,
    building_action,
    decide,
)


def build_module(sheet: WeekOrders, cmd: BuildModuleCommand) -> None:
    st, cid = sheet.st, int(cmd.country_id)
    r = int(cmd.site_id)
    if not (0 <= r < st.region_id.shape[0]):
        sheet.reject(cmd, "INVALID_REGION_ID")
        return
    if int(st.region_owner_country_id[r]) != cid:
        sheet.reject(cmd, "UNAUTHORIZED_REGION")
        return
    if st.country_construction_paused[cid] == 1 and cmd.priority_slot > 0:
        sheet.reject(cmd, "CONSTRUCTION_PAUSED")
        return

    canon_key = canonical_building_key(cmd.module_type_id)
    spec = get_construction_spec(canon_key)
    if spec is None:
        sheet.reject(cmd, "UNKNOWN_BUILDING_TYPE")
        return
    is_space = st.region_has_atmosphere[r] == 0
    if spec.space_only and not is_space:
        sheet.reject(cmd, "SPACE_ONLY_MODULE")
        return
    if spec.earth_only and is_space:
        sheet.reject(cmd, "EARTH_ONLY_MODULE")
        return
    if (st.m2_space_enabled or st.m3_space_race_enabled) and spec.required_tech_idx >= 0:
        if st.country_tech_owned[cid, spec.required_tech_idx] == 0:
            sheet.reject(cmd, "TECH_LOCKED")
            return

    target_b = -1
    cand_keys = candidate_building_keys(cmd.module_type_id)
    # M4-0: only this region's buildings, ascending (same first match as the full scan)
    region_bldgs = np.flatnonzero(st.bldg_region_id == r).tolist()
    for cand_key in cand_keys:
        for b in region_bldgs:
            if b < len(st.bldg_idx_to_key) and st.bldg_idx_to_key[b] == cand_key:
                target_b = b
                break
        if target_b >= 0:
            break
    if target_b < 0:
        sheet.reject(cmd, "BUILDING_NOT_FOUND")
        return
    if st.bldg_is_bankrupt[target_b] != 0:
        sheet.reject(cmd, "BUILDING_BANKRUPT")
        return
    if sheet.forbidden(cmd, building_action(st, cid, target_b, PERM_NEW_CONSTRUCTION)):
        return
    no_source = material_without_source(spec, lambda g: good_has_source(
        g, st.bldg_out_good_ids, st.region_stockpile,
        st.escrow_good_id[(st.escrow_status == ESCROW_IN_TRANSIT) & (st.escrow_qty > 0.0)].tolist()))
    if no_source is not None:  # nothing to buy anywhere: refused before any deposit is taken
        sheet.reject(cmd, material_reject_code(no_source))
        return
    funds_perm = decide(st, cid, PERM_PRIVATE_INVESTMENT_FUNDS)
    mkt_b = int(st.region_market_id[r])
    n_mkts_b = int(st.market_id.shape[0])
    m_prices = st.market_current_price[mkt_b] if 0 <= mkt_b < n_mkts_b else None
    deposit_cash = estimate_construction_deposit(spec, m_prices)

    inv_avail = (
        float(st.country_investment_pool[cid])
        if (
            st.country_laws.shape[1] > LAW_SLOT_SPACE
            and int(st.country_laws[cid, LAW_SLOT_SPACE]) != 0
            and (funds_perm is None or funds_perm.allowed)  # 8.3.15 #02: no state use of private funds
        )
        else 0.0
    )
    inv_share = min(inv_avail, 0.5 * deposit_cash)
    treas_share = deposit_cash - inv_share
    if float(st.country_treasury[cid]) < treas_share:
        sheet.reject(cmd, "INSUFFICIENT_TREASURY")
        return

    # Deduct upfront cash deposit (treasury + private investment pool share) into closed-loop escrow
    st.country_treasury[cid] -= treas_share
    if inv_share > 0.0:
        st.country_investment_pool[cid] -= inv_share
    qid = int(st.construction_next_queue_id)
    st.construction_next_queue_id = qid + 1
    st.construction_queue.append(
        {
            "queue_id": qid,
            "country_id": cid,
            "region_id": r,
            "building_id": target_b,
            "module_key": str(st.bldg_idx_to_key[target_b]),
            "canonical_key": canon_key,
            "priority_slot": int(cmd.priority_slot),
            "points_done": 0.0,
            "required_points": float(spec.required_points),
            "weeks_elapsed": 0,
            "min_weeks": int(spec.min_weeks),
            "materials_remaining": {str(gid): float(qty) for gid, qty in spec.materials.items()},
            "materials_buffered": {},
            "init_cash_cost": float(spec.cash_cost),
            "escrow_cash": float(deposit_cash),
            "funded_treasury": float(treas_share),
            "funded_investment_pool": float(inv_share),
            "working_capital_grant": 0.0,
            "stalled_reason": "",
            "started_week": int(st.current_week),
        }
    )
    sheet.done(cmd)


def change_method(sheet: WeekOrders, cmd: ChangePMCommand) -> None:
    st, cid = sheet.st, int(cmd.country_id)
    fid = int(cmd.facility_id)
    if not (0 <= fid < st.bldg_id.shape[0]):
        sheet.reject(cmd, "INVALID_FACILITY_ID")
        return
    b_reg = int(st.bldg_region_id[fid])
    if not (0 <= b_reg < st.region_id.shape[0]) or int(st.region_owner_country_id[b_reg]) != cid:
        sheet.reject(cmd, "UNAUTHORIZED_FACILITY")
        return
    if st.bldg_is_bankrupt[fid] != 0:
        sheet.reject(cmd, "BUILDING_BANKRUPT")
        return
    if st.m43_farm and cmd.target_pm_id in _farm.PM_IDS:
        # ETS-M43-C pilot farm method, chosen by the player per farm (OFF: INVALID_PM_ID below)
        why = _farm.pm_block(st, cid, fid, cmd.target_pm_id, sheet.player)
        if why is not None:
            sheet.reject(cmd, why)
            return
        if sheet.forbidden(cmd, building_action(st, cid, fid, PERM_PRIVATE_PRODUCTION_METHOD)):
            return
        sheet.events.append(_farm.apply_pm(st, fid, cmd.target_pm_id))
        sheet.done(cmd)
        return
    if cmd.target_pm_id not in ("pm.tier3_throttle_50", "pm.tier3_normal_100", "pm.advanced", "pm.basic"):
        sheet.reject(cmd, "INVALID_PM_ID")
        return
    if st.m43_farm and cmd.target_pm_id in ("pm.advanced", "pm.basic") and _farm.is_intensive(st, fid):
        sheet.reject(cmd, "M43C_PILOT_PM_ACTIVE")  # never stack on (or undo) the pilot's recorded recipe
        return
    if cmd.target_pm_id == "pm.advanced" and (st.m2_space_enabled or st.m3_space_race_enabled):
        if st.country_tech_owned[cid, 1] == 0:
            sheet.reject(cmd, "TECH_LOCKED_PM")
            return
    pm_perm = PERM_PRODUCTION_TARGETS if cmd.target_pm_id.startswith("pm.tier3_") else PERM_PRIVATE_PRODUCTION_METHOD
    if sheet.forbidden(cmd, building_action(st, cid, fid, pm_perm)):
        return

    if cmd.target_pm_id == "pm.tier3_throttle_50":
        st.bldg_throttle[fid] = np.float32(0.5)
    elif cmd.target_pm_id == "pm.tier3_normal_100":
        st.bldg_throttle[fid] = np.float32(1.0)
    elif cmd.target_pm_id == "pm.advanced" and st.bldg_active_pms[fid, 0] == 0:
        st.bldg_active_pms[fid, 0] = 1
        st.bldg_out_qty_per_lvl[fid, :] *= 1.35
        st.bldg_in_qty_per_lvl[fid, :] *= 1.60
        st.bldg_pm_last_changed_week[fid] = st.current_week
    elif cmd.target_pm_id == "pm.basic" and st.bldg_active_pms[fid, 0] == 1:
        st.bldg_active_pms[fid, 0] = 0
        st.bldg_out_qty_per_lvl[fid, :] /= 1.35
        st.bldg_in_qty_per_lvl[fid, :] /= 1.60
        st.bldg_pm_last_changed_week[fid] = st.current_week
    sheet.done(cmd)


def open_trade_route(sheet: WeekOrders, cmd: OpenTradeRouteCommand) -> None:
    st, cid = sheet.st, int(cmd.country_id)
    src_m = int(cmd.source_market)
    dst_m = int(cmd.target_market)
    gid = int(cmd.good_id)
    n_mkts = int(st.market_id.shape[0])
    if not (0 <= src_m < n_mkts and 0 <= dst_m < n_mkts) or src_m == dst_m or not (0 <= gid < MARKET_GOOD_COUNT):
        sheet.reject(cmd, "INVALID_TRADE_ROUTE_PARAMS")
        return
    if int(st.market_owner_country_id[src_m]) != cid and int(st.market_owner_country_id[dst_m]) != cid:
        sheet.reject(cmd, "UNAUTHORIZED_TRADE_MARKET")
        return
    if sheet.forbidden(cmd, decide(st, cid, PERM_IMPORT_EXPORT)):
        return
    if cmd.is_emergency:
        st.country_emergency_supply_flag[cid] = 1
    dup = False
    free_slot = -1
    for tr in range(st.route_active.shape[0]):
        if st.route_active[tr] == 1:
            if (
                int(st.route_exporter_market[tr]) == src_m
                and int(st.route_importer_market[tr]) == dst_m
                and int(st.route_good_id[tr]) == gid
            ):
                dup = True
                break
        elif free_slot == -1:
            free_slot = tr
    if dup:
        sheet.reject(cmd, "DUPLICATE_TRADE_ROUTE")
        return
    if free_slot < 0:
        sheet.reject(cmd, "NO_FREE_ROUTE_SLOT")
        return

    path_info = find_market_connecting_path(st, src_m, dst_m)
    if path_info is None:
        sheet.reject(cmd, "NO_LOGISTICS_PATH")
        return
    orig_r, dest_r, hop_edges = path_info
    hlen = min(MAX_ROUTE_HOPS, len(hop_edges))
    st.route_active[free_slot] = 1
    st.route_exporter_market[free_slot] = src_m
    st.route_importer_market[free_slot] = dst_m
    st.route_edge_id[free_slot] = hop_edges[0]
    st.route_origin_region[free_slot] = orig_r
    st.route_dest_region[free_slot] = dest_r
    st.route_hop_count[free_slot] = np.int8(hlen)
    st.route_hop_edges[free_slot, :] = -1
    for hk in range(hlen):
        st.route_hop_edges[free_slot, hk] = np.int32(hop_edges[hk])
    st.route_good_id[free_slot] = np.int16(gid)
    st.route_volume[free_slot] = 20.0 if cmd.is_emergency else 8.0
    st.route_deficit_streak[free_slot] = 0
    sheet.done(cmd)


def close_trade_route(sheet: WeekOrders, cmd: CloseTradeRouteCommand) -> None:
    st, cid = sheet.st, int(cmd.country_id)
    rid = int(cmd.route_id)
    if not (0 <= rid < st.route_active.shape[0] and st.route_active[rid] == 1):
        sheet.reject(cmd, "INVALID_ROUTE_ID")
        return
    exp_m = int(st.route_exporter_market[rid])
    imp_m = int(st.route_importer_market[rid])
    if int(st.market_owner_country_id[exp_m]) != cid and int(st.market_owner_country_id[imp_m]) != cid:
        sheet.reject(cmd, "UNAUTHORIZED_TRADE_ROUTE")
        return
    if sheet.forbidden(cmd, decide(st, cid, PERM_IMPORT_EXPORT)):
        return
    st.route_active[rid] = 0
    st.route_volume[rid] = 0.0
    st.route_deficit_streak[rid] = 0
    st.route_hop_count[rid] = 0
    st.route_hop_edges[rid, :] = -1
    sheet.done(cmd)


def place_relief_order(sheet: WeekOrders, cmd: PlaceReliefOrderCommand) -> None:
    """ETS-M45-CIVIL-SLICE (isolated 1836 test setting, OFF: refused with M45_OFF, nothing changes). The player's own orders
    only; one rule (game.economy.relief_pilot.place_block / cancel_block) that the UI also shows."""
    code, evs = _relief.place(sheet.st, int(cmd.country_id), sheet.player, int(cmd.region_id), float(cmd.qty), float(cmd.capacity))
    sheet.answer(cmd, code, _relief.OK, evs)


def cancel_relief_order(sheet: WeekOrders, cmd: CancelReliefOrderCommand) -> None:
    code, evs = _relief.cancel(sheet.st, int(cmd.country_id), sheet.player, int(cmd.order_id))
    sheet.answer(cmd, code, _relief.OK, evs)


def delivery_contract(sheet: WeekOrders, cmd: DeliveryContractCommand) -> None:
    """ETS-M5C-D04-SETTLEMENT-A (OFF: refused with M5C_OFF, nothing changes). One rule, which the screen shows."""
    cid = int(cmd.country_id)
    if sheet.forbidden(cmd, decide(sheet.st, cid, PERM_PUBLIC_INVESTMENT)):
        return
    code, evs = _delivery.apply_command(sheet.st, cid, cmd)
    sheet.answer(cmd, code, _delivery.OK, evs)
