"""Stage 2: 4-tier infrastructure & thermal allocation (Radiator -> Power -> LifeSupport -> Industry)."""

from __future__ import annotations

import numpy as np
from numba import njit, prange

from game.core.constants import (
    GOOD_BASE_PRICES,
    LOCAL_COMMS,
    LOCAL_ELECTRICITY,
    LOCAL_GOOD_OFFSET,
    LOCAL_HABITATION,
    LOCAL_SERVICES,
    LOCAL_SHIELDING,
    LOCAL_THERMAL,
    LOCAL_TRANSPORTATION,
    MARKET_GOOD_COUNT,
    TIER_INDUSTRY,
    TIER_LIFE_SUPPORT,
    TIER_POWER,
    TIER_RADIATOR,
)
from game.core.indexes import SpatialIndex
from game.core.state import SimState


@njit(fastmath=False, nogil=True, cache=True)
def _local_clearing_price(base_price: float, supply: float, demand: float) -> float:
    denom = max(supply, demand)
    if denom <= 0.0:
        return base_price
    p = base_price * (1.0 + 0.75 * (demand - supply) / denom)
    low = 0.25 * base_price
    high = 1.75 * base_price
    if p < low:
        return low
    if p > high:
        return high
    return p


@njit(fastmath=False, nogil=True, parallel=True, cache=True)
def stage2_tiered_infrastructure_kernel(
    n_regions: int,
    n_buildings: int,
    n_pops: int,
    region_has_atmosphere: np.ndarray,
    region_solar_flux: np.ndarray,
    region_base_power_load: np.ndarray,
    region_base_heat_load: np.ndarray,
    region_power_override: np.ndarray,
    region_emergency_power_reserve: np.ndarray,
    region_max_battery_cap: np.ndarray,
    region_prev_residual_power: np.ndarray,
    region_local_goods: np.ndarray,
    bldg_region_id: np.ndarray,
    bldg_tier: np.ndarray,
    bldg_level: np.ndarray,
    bldg_employment_ratio: np.ndarray,
    bldg_efficiency: np.ndarray,
    bldg_throttle: np.ndarray,
    bldg_power_req_per_lvl: np.ndarray,
    bldg_heat_gen_per_lvl: np.ndarray,
    bldg_power_cap_per_lvl: np.ndarray,
    bldg_thermal_cap_per_lvl: np.ndarray,
    bldg_out_good_ids: np.ndarray,
    bldg_out_qty_per_lvl: np.ndarray,
    bldg_is_bankrupt: np.ndarray,
    bldg_min_input_ratio: np.ndarray,
    bldg_in_good_ids: np.ndarray,
    pop_region_id: np.ndarray,
    pop_size: np.ndarray,
    base_prices: np.ndarray,
    reg_bldg_ptr: np.ndarray,
    reg_bldg_idx: np.ndarray,
    reg_pop_ptr: np.ndarray,
    reg_pop_idx: np.ndarray,
) -> None:
    """Compute Stage 2 per-region 4-tier power/thermal allocation in parallel across regions."""
    for r in prange(n_regions):
        has_atm = region_has_atmosphere[r] == 1
        solar_flux = float(region_solar_flux[r])
        base_p_load = region_base_power_load[r]
        base_h_load = region_base_heat_load[r]
        p_override = region_power_override[r]

        # Count region population for habitation / shielding demand
        total_pop = 0.0
        for _ix_p in range(reg_pop_ptr[r], reg_pop_ptr[r + 1]):  # M4-0 CSR: same members, same order
            p = reg_pop_idx[_ix_p]
            if pop_region_id[p] == r and pop_size[p] > 0:
                total_pop += float(pop_size[p])

        # Aggregate tier capacities/demands inside region r only
        rad_power_req = 0.0
        rad_cap_total = 0.0

        power_cap_total = 0.0
        power_heat_gen_total = 0.0

        ls_power_req = base_p_load
        ls_heat_gen = base_h_load

        ind_power_req = 0.0
        ind_heat_gen = 0.0

        hab_cap = 0.0
        shield_cap = 0.0
        trans_cap = 0.0
        svc_cap = 0.0
        comms_cap = 0.0

        for _ix_b in range(reg_bldg_ptr[r], reg_bldg_ptr[r + 1]):  # M4-0 CSR: same members, same order
            b = reg_bldg_idx[_ix_b]
            if bldg_region_id[b] != r or bldg_level[b] <= 0 or bldg_is_bankrupt[b] != 0 or float(bldg_throttle[b]) <= 1e-6:
                continue
            lvl = float(bldg_level[b])
            emp = float(bldg_employment_ratio[b])
            scale = lvl * emp
            tier = bldg_tier[b]

            # Tier 0/1/2 plants that declare market inputs (e.g., nuclear fuel) scale with input availability
            has_mkt_in = False
            for s_in in range(4):
                igid = int(bldg_in_good_ids[b, s_in])
                if 0 <= igid < MARKET_GOOD_COUNT:
                    has_mkt_in = True
                    break
            fuel_scale = max(0.0, min(1.0, float(bldg_min_input_ratio[b]))) if has_mkt_in else 1.0

            if tier == TIER_RADIATOR:
                rad_power_req += bldg_power_req_per_lvl[b] * scale * fuel_scale
                rad_cap_total += bldg_thermal_cap_per_lvl[b] * scale * fuel_scale
            elif tier == TIER_POWER:
                # Solar array scales by solar_flux if no thermal heat generation (or solar flag)
                p_cap = bldg_power_cap_per_lvl[b] * scale * fuel_scale
                if bldg_heat_gen_per_lvl[b] <= 0.0 and not has_atm:
                    p_cap *= solar_flux
                power_cap_total += p_cap
                power_heat_gen_total += bldg_heat_gen_per_lvl[b] * scale * fuel_scale
            elif tier == TIER_LIFE_SUPPORT:
                ls_power_req += bldg_power_req_per_lvl[b] * scale * fuel_scale
                ls_heat_gen += bldg_heat_gen_per_lvl[b] * scale * fuel_scale
            else:
                th_scale = scale * float(bldg_throttle[b])
                ind_power_req += bldg_power_req_per_lvl[b] * th_scale
                ind_heat_gen += bldg_heat_gen_per_lvl[b] * th_scale

        if p_override >= 0.0:
            power_cap_total = p_override

        # --- Tier 0: Radiator ---
        avail_for_rad = region_emergency_power_reserve[r] + region_prev_residual_power[r]
        boot_rad_power = 0.0
        if not has_atm and rad_power_req > 0.0 and avail_for_rad < rad_power_req and power_cap_total > 0.0:
            # Cold-start: fueled Tier 1 power plant can bootstrap its own radiator loop cleanly
            boot_rad_power = min(rad_power_req - avail_for_rad, power_cap_total * 0.25)
            avail_for_rad += boot_rad_power
        if rad_power_req > 0.0:
            rad_eff = min(1.0, avail_for_rad / rad_power_req)
        else:
            rad_eff = 1.0
        thermal_capacity = 1e12 if has_atm else (rad_cap_total * rad_eff)

        # --- Tier 1: Power Plant ---
        if has_atm or power_heat_gen_total <= 0.0:
            plant_heat_eff = 1.0
        else:
            plant_heat_eff = thermal_capacity / max(power_heat_gen_total, 1e-6)
            if plant_heat_eff > 1.0:
                plant_heat_eff = 1.0
            elif plant_heat_eff < 0.0:
                plant_heat_eff = 0.0

        electricity_supply = power_cap_total * plant_heat_eff
        rem_thermal = max(0.0, thermal_capacity - power_heat_gen_total * plant_heat_eff)

        # Deduct Tier 0 radiator power draw from current supply (or battery if insufficient)
        rad_power_used = rad_power_req * rad_eff
        if electricity_supply >= rad_power_used:
            electricity_supply -= rad_power_used
        else:
            shortfall = rad_power_used - electricity_supply
            electricity_supply = 0.0
            region_emergency_power_reserve[r] = max(0.0, region_emergency_power_reserve[r] - shortfall)

        # --- Tier 2: Life Support (5-system priority) ---
        ls_p_ratio = 1.0 if ls_power_req <= 0.0 else min(1.0, electricity_supply / ls_power_req)
        ls_h_ratio = 1.0 if (has_atm or ls_heat_gen <= 0.0) else min(1.0, rem_thermal / ls_heat_gen)
        ls_eff = min(ls_p_ratio, ls_h_ratio)
        if ls_eff < 0.0:
            ls_eff = 0.0

        electricity_supply = max(0.0, electricity_supply - ls_power_req * ls_eff)
        if not has_atm:
            rem_thermal = max(0.0, rem_thermal - ls_heat_gen * ls_eff)

        # --- Tier 3: General Industry ---
        ind_p_ratio = 1.0 if ind_power_req <= 0.0 else min(1.0, electricity_supply / ind_power_req)
        ind_h_ratio = 1.0 if (has_atm or ind_heat_gen <= 0.0) else min(1.0, rem_thermal / ind_heat_gen)
        ind_eff = min(ind_p_ratio, ind_h_ratio)
        if ind_eff < 0.0:
            ind_eff = 0.0

        surplus_power = max(0.0, electricity_supply - ind_power_req * ind_eff)
        region_emergency_power_reserve[r] = min(
            region_max_battery_cap[r],
            region_emergency_power_reserve[r] + surplus_power,
        )
        region_prev_residual_power[r] = power_cap_total * plant_heat_eff

        # Write efficiency to each building in region r & collect hab/shielding supply
        for _ix_b in range(reg_bldg_ptr[r], reg_bldg_ptr[r + 1]):  # M4-0 CSR: same members, same order
            b = reg_bldg_idx[_ix_b]
            if bldg_region_id[b] != r:
                continue
            if bldg_level[b] <= 0 or bldg_is_bankrupt[b] != 0 or float(bldg_throttle[b]) <= 1e-6:
                bldg_efficiency[b] = np.float32(0.0)
                continue
            tier = bldg_tier[b]
            if tier == TIER_RADIATOR:
                eff = rad_eff
            elif tier == TIER_POWER:
                eff = plant_heat_eff
            elif tier == TIER_LIFE_SUPPORT:
                eff = ls_eff
            else:
                eff = ind_eff * float(bldg_throttle[b])
            bldg_efficiency[b] = np.float32(eff)

            lvl = float(bldg_level[b])
            emp = float(bldg_employment_ratio[b])
            for slot in range(4):
                ogid = bldg_out_good_ids[b, slot]
                if ogid == LOCAL_GOOD_OFFSET + LOCAL_HABITATION:
                    hab_cap += bldg_out_qty_per_lvl[b, slot] * lvl * emp * eff
                elif ogid == LOCAL_GOOD_OFFSET + LOCAL_SHIELDING:
                    shield_cap += bldg_out_qty_per_lvl[b, slot] * lvl * emp * eff
                elif ogid == LOCAL_GOOD_OFFSET + LOCAL_TRANSPORTATION:
                    trans_cap += bldg_out_qty_per_lvl[b, slot] * lvl * emp * eff
                elif ogid == LOCAL_GOOD_OFFSET + LOCAL_SERVICES:
                    svc_cap += bldg_out_qty_per_lvl[b, slot] * lvl * emp * eff
                elif ogid == LOCAL_GOOD_OFFSET + LOCAL_COMMS:
                    comms_cap += bldg_out_qty_per_lvl[b, slot] * lvl * emp * eff

        # Update local goods pool summaries
        total_elec_supply = power_cap_total * plant_heat_eff
        total_elec_demand = rad_power_req + ls_power_req + ind_power_req
        region_local_goods[r, LOCAL_ELECTRICITY, 0] = total_elec_supply
        region_local_goods[r, LOCAL_ELECTRICITY, 1] = total_elec_demand
        region_local_goods[r, LOCAL_ELECTRICITY, 2] = _local_clearing_price(
            base_prices[LOCAL_GOOD_OFFSET + LOCAL_ELECTRICITY], total_elec_supply, total_elec_demand
        )
        region_local_goods[r, LOCAL_ELECTRICITY, 3] = (
            0.0 if total_elec_demand <= 0.0 else max(0.0, (total_elec_demand - total_elec_supply) / total_elec_demand)
        )

        total_heat_load = power_heat_gen_total + ls_heat_gen + ind_heat_gen
        therm_sup = total_heat_load if has_atm else thermal_capacity
        region_local_goods[r, LOCAL_THERMAL, 0] = therm_sup
        region_local_goods[r, LOCAL_THERMAL, 1] = total_heat_load
        region_local_goods[r, LOCAL_THERMAL, 2] = _local_clearing_price(
            base_prices[LOCAL_GOOD_OFFSET + LOCAL_THERMAL], therm_sup, total_heat_load
        )
        region_local_goods[r, LOCAL_THERMAL, 3] = (
            0.0 if total_heat_load <= 0.0 else max(0.0, (total_heat_load - therm_sup) / total_heat_load)
        )

        hab_sup = total_pop if has_atm else hab_cap
        region_local_goods[r, LOCAL_HABITATION, 0] = hab_sup
        region_local_goods[r, LOCAL_HABITATION, 1] = total_pop
        region_local_goods[r, LOCAL_HABITATION, 2] = _local_clearing_price(
            base_prices[LOCAL_GOOD_OFFSET + LOCAL_HABITATION], hab_sup, total_pop
        )
        region_local_goods[r, LOCAL_HABITATION, 3] = (
            0.0 if total_pop <= 0.0 else max(0.0, (total_pop - hab_sup) / total_pop)
        )

        shield_sup = total_pop if has_atm else shield_cap
        region_local_goods[r, LOCAL_SHIELDING, 0] = shield_sup
        region_local_goods[r, LOCAL_SHIELDING, 1] = total_pop
        region_local_goods[r, LOCAL_SHIELDING, 2] = _local_clearing_price(
            base_prices[LOCAL_GOOD_OFFSET + LOCAL_SHIELDING], shield_sup, total_pop
        )
        region_local_goods[r, LOCAL_SHIELDING, 3] = (
            0.0 if total_pop <= 0.0 else max(0.0, (total_pop - shield_sup) / total_pop)
        )

        # Transportation, Services, Comms local supply
        region_local_goods[r, LOCAL_TRANSPORTATION, 0] = trans_cap
        region_local_goods[r, LOCAL_TRANSPORTATION, 2] = base_prices[LOCAL_GOOD_OFFSET + LOCAL_TRANSPORTATION]
        region_local_goods[r, LOCAL_SERVICES, 0] = svc_cap
        region_local_goods[r, LOCAL_SERVICES, 2] = base_prices[LOCAL_GOOD_OFFSET + LOCAL_SERVICES]
        region_local_goods[r, LOCAL_COMMS, 0] = comms_cap
        region_local_goods[r, LOCAL_COMMS, 2] = base_prices[LOCAL_GOOD_OFFSET + LOCAL_COMMS]


def stage2_tiered_infrastructure(state: SimState) -> None:
    """Execute Stage 2 4-tier infrastructure & thermal allocation."""
    _six = SpatialIndex(state)
    stage2_tiered_infrastructure_kernel(
        state.region_id.shape[0],
        state.bldg_id.shape[0],
        state.pop_id.shape[0],
        state.region_has_atmosphere,
        state.region_solar_flux,
        state.region_base_power_load,
        state.region_base_heat_load,
        state.region_power_override,
        state.region_emergency_power_reserve,
        state.region_max_battery_cap,
        state.region_prev_residual_power,
        state.region_local_goods,
        state.bldg_region_id,
        state.bldg_tier,
        state.bldg_level,
        state.bldg_employment_ratio,
        state.bldg_efficiency,
        state.bldg_throttle,
        state.bldg_power_req_per_lvl,
        state.bldg_heat_gen_per_lvl,
        state.bldg_power_cap_per_lvl,
        state.bldg_thermal_cap_per_lvl,
        state.bldg_out_good_ids,
        state.bldg_out_qty_per_lvl,
        state.bldg_is_bankrupt,
        state.bldg_min_input_ratio,
        state.bldg_in_good_ids,
        state.pop_region_id,
        state.pop_size,
        GOOD_BASE_PRICES,
        _six.reg_bldg_ptr,
        _six.reg_bldg_idx,
        _six.reg_pop_ptr,
        _six.reg_pop_idx,
    )
