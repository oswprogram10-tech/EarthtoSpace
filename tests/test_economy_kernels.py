"""Unit tests for Phase 2: game/economy Numba kernels and invariants."""

from __future__ import annotations

import numpy as np

from game.core.constants import (
    ESCROW_DELIVERED,
    ESCROW_IN_TRANSIT,
    ESCROW_LOST,
    GOOD_ID_BY_CODE,
    LAW_SLOT_TRADE,
    LOCAL_ELECTRICITY,
    LOCAL_THERMAL,
    OWNER_COUNTRY,
    OWNER_POP,
    PROF_ENGINEER,
    PROF_MACHINIST,
    STOCKPILE_OFFSET,
    TIER_INDUSTRY,
    TIER_LIFE_SUPPORT,
    TIER_POWER,
    TIER_RADIATOR,
    TRADE_LAW_FREE_TRADE,
    TRADE_LAW_ISOLATIONISM,
    TRADE_LAW_MERCANTILISM,
    encode_owner_entity_id,
)
from game.core.state import SimState
from game.economy.accounting import stage7_accounting_and_dividends, verify_invariants
from game.economy.escrow import dispatch_escrow_cargo, stage1_clear_escrows, stage6_release_reserved_cash
from game.economy.infrastructure import stage2_tiered_infrastructure
from game.economy.market import (
    compute_clearing_price,
    compute_phase_penalty,
    stage4_clear_markets_and_trade,
)
from game.economy.orders import stage3_aggregate_orders
from game.economy.production import stage5_finalize_production


def test_stage1_escrow_delivery_and_loss_conservation():
    st = SimState.allocate(1, 0, 1, 2, 0, 0, 1)
    st.country_treasury[0] = 10000.0
    st.region_owner_country_id[:] = 0
    st.edge_from_region[0] = 0
    st.edge_to_region[0] = 1
    st.edge_capacity_max[0] = 1000.0

    gid = GOOD_ID_BY_CODE["goods.water_ice"]
    sp_idx = gid - STOCKPILE_OFFSET
    st.region_stockpile[0, sp_idx] = 500.0
    st.region_stockpile_max[1, sp_idx] = 1000.0

    buyer_eid = encode_owner_entity_id(OWNER_COUNTRY, 0)
    seller_eid = encode_owner_entity_id(OWNER_COUNTRY, 0)

    # Dispatch 100 units arriving week 2
    st.country_treasury[0] -= 5000.0
    st.region_stockpile[0, sp_idx] -= 100.0
    slot = dispatch_escrow_cargo(st, 0, 0, 1, buyer_eid, seller_eid, 5000.0, gid, 100.0, eta_week=2)
    assert slot == 0
    assert abs(st.total_system_money() - 10000.0) < 1e-9

    # Week 1: still in transit
    st.current_week = 1
    stage1_clear_escrows(st)
    assert st.escrow_status[0] == ESCROW_IN_TRANSIT

    # Week 2: arrives
    st.current_week = 2
    g_start = st.snapshot_all_goods()
    m_start = st.total_system_money()
    stage1_clear_escrows(st)
    assert st.escrow_status[0] == ESCROW_DELIVERED
    assert abs(st.region_stockpile[1, sp_idx] - 100.0) < 1e-9
    assert abs(st.country_treasury[0] - 10000.0) < 1e-9
    verify_invariants(st, g_start, m_start)

    # Lost cargo case (blocked edge)
    st.edge_capacity_max[0] = 0.0
    st.country_treasury[0] -= 2000.0
    st.region_stockpile[0, sp_idx] -= 40.0
    slot2 = dispatch_escrow_cargo(st, 0, 0, 1, buyer_eid, seller_eid, 2000.0, gid, 40.0, eta_week=3)
    st.current_week = 3
    g_start2 = st.snapshot_all_goods()
    m_start2 = st.total_system_money()
    stage1_clear_escrows(st)
    assert st.escrow_status[slot2] == ESCROW_LOST
    assert abs(st.country_loss_account[0] - 2000.0) < 1e-9
    assert abs(st.country_treasury[0] - 10000.0) < 1e-9
    verify_invariants(st, g_start2, m_start2)


def test_stage2_four_tier_power_and_battery():
    st = SimState.allocate(1, 0, 1, 1, 4, 1, 0)
    st.region_has_atmosphere[0] = 0
    st.region_solar_flux[0] = 1.0
    st.region_base_power_load[0] = 15.0
    st.region_base_heat_load[0] = 25.0
    st.region_emergency_power_reserve[0] = 20.0
    st.region_max_battery_cap[0] = 20.0
    st.region_prev_residual_power[0] = 160.0

    # 0: Radiator Lv2 (req 10 MW, cap 100 MWth)
    st.bldg_tier[0] = TIER_RADIATOR
    st.bldg_power_req_per_lvl[0] = 10.0
    st.bldg_thermal_cap_per_lvl[0] = 100.0
    # 1: Solar Lv4 (cap 160 MW)
    st.bldg_tier[1] = TIER_POWER
    st.bldg_power_cap_per_lvl[1] = 160.0
    # 2: Life Support (req 60 MW)
    st.bldg_tier[2] = TIER_LIFE_SUPPORT
    st.bldg_power_req_per_lvl[2] = 60.0
    # 3: Shipyard (req 40 MW, heat 30 MWth)
    st.bldg_tier[3] = TIER_INDUSTRY
    st.bldg_power_req_per_lvl[3] = 40.0
    st.bldg_heat_gen_per_lvl[3] = 30.0

    # Full power: all 1.0
    stage2_tiered_infrastructure(st)
    assert np.allclose(st.bldg_efficiency, [1.0, 1.0, 1.0, 1.0])

    # Mild drop (110 MW < 125 MW total): Tier 0~2 == 1.0, Tier 3 < 1.0
    st.region_power_override[0] = 110.0
    stage2_tiered_infrastructure(st)
    assert st.bldg_efficiency[0] == 1.0
    assert st.bldg_efficiency[2] == 1.0
    assert st.bldg_efficiency[3] < 1.0

    # Severe drop (56 MW): Tier 3 == 0.0, Tier 2 < 1.0
    st.region_power_override[0] = 56.0
    stage2_tiered_infrastructure(st)
    assert st.bldg_efficiency[3] == 0.0
    assert st.bldg_efficiency[2] < 1.0
    assert st.region_local_goods[0, LOCAL_ELECTRICITY, 3] > 0.0


def test_stage3_cash_reservation_and_stage5_production():
    st = SimState.allocate(1, 0, 1, 1, 2, 0, 0)
    st.region_has_atmosphere[0] = 1

    # Building 0: iron producer (no input)
    iron_id = GOOD_ID_BY_CODE["goods.iron"]
    steel_id = GOOD_ID_BY_CODE["goods.steel"]
    st.bldg_tier[0] = TIER_INDUSTRY
    st.bldg_out_good_ids[0, 0] = iron_id
    st.bldg_out_qty_per_lvl[0, 0] = 60.0
    st.bldg_prev_tick_actual_output[0, 0] = 60.0
    st.bldg_cash_reserve[0] = 5000.0

    # Building 1: steel mill requiring 60 iron -> constrained cashReserve
    st.bldg_tier[1] = TIER_INDUSTRY
    st.bldg_in_good_ids[1, 0] = iron_id
    st.bldg_in_qty_per_lvl[1, 0] = 60.0
    st.bldg_out_good_ids[1, 0] = steel_id
    st.bldg_out_qty_per_lvl[1, 0] = 40.0
    st.bldg_prev_tick_actual_output[1, 0] = 40.0
    st.bldg_employed_by_prof[1, PROF_MACHINIST] = 100
    st.bldg_wage_rate[1] = 10.0  # expected wages = 1000
    st.bldg_cash_reserve[1] = 2200.0  # spendable = 1200 -> buys 30 iron at $40 = 0.50 ratio

    g_start = st.snapshot_all_goods()
    m_start = st.total_system_money()
    stage2_tiered_infrastructure(st)
    stage3_aggregate_orders(st)
    assert abs(st.bldg_reserved_cash[1] - 1200.0) < 1e-6
    assert abs(st.bldg_cash_reserve[1] - 1000.0) < 1e-6

    stage4_clear_markets_and_trade(st)
    stage5_finalize_production(st)
    stage6_release_reserved_cash(st)
    assert abs(st.bldg_min_input_ratio[1] - 0.5) < 1e-4
    assert abs(st.bldg_prev_tick_actual_output[1, 0] - 20.0) < 1e-4
    stage7_accounting_and_dividends(st)
    verify_invariants(st, g_start, m_start)


def test_stage4_traderoute_bootstrap_tariff_and_isolationism():
    st = SimState.allocate(2, 0, 2, 2, 0, 0, 1, max_routes=16)
    st.country_treasury[:] = 100_000.0
    st.country_bureaucracy[:] = 100.0
    st.country_laws[0, LAW_SLOT_TRADE] = TRADE_LAW_MERCANTILISM
    st.country_laws[1, LAW_SLOT_TRADE] = TRADE_LAW_FREE_TRADE

    st.market_owner_country_id[0] = 0
    st.market_owner_country_id[1] = 1
    st.region_owner_country_id[0] = 0
    st.region_owner_country_id[1] = 1
    st.region_market_id[0] = 0
    st.region_market_id[1] = 1

    st.edge_from_region[0] = 0
    st.edge_to_region[0] = 1
    st.edge_delta_v[0] = 0.5
    st.edge_transit_weeks[0] = 1
    st.edge_synodic_weeks[0] = 1
    st.edge_capacity_max[0] = 500.0

    gid = GOOD_ID_BY_CODE["goods.water_ice"]
    sp_idx = gid - STOCKPILE_OFFSET
    st.region_stockpile[0, sp_idx] = 500.0
    st.region_stockpile_max[0, sp_idx] = 1000.0
    st.region_stockpile[1, sp_idx] = 0.0
    st.region_stockpile_max[1, sp_idx] = 1000.0
    # Create scarcity price in market 1 via pop order or manual price seed
    st.market_current_price[0, gid] = 20.0
    st.market_current_price[1, gid] = 87.5
    # Add dummy pop demand in market 1 so clearing price stays high
    st2 = SimState.allocate(2, 0, 2, 2, 0, 1, 1, max_routes=16)
    st2.country_treasury[:] = 100_000.0
    st2.country_bureaucracy[:] = 100.0
    st2.country_laws[0, LAW_SLOT_TRADE] = TRADE_LAW_MERCANTILISM
    st2.country_laws[1, LAW_SLOT_TRADE] = TRADE_LAW_FREE_TRADE
    st2.market_owner_country_id[0] = 0
    st2.market_owner_country_id[1] = 1
    st2.region_owner_country_id[0] = 0
    st2.region_owner_country_id[1] = 1
    st2.region_market_id[0] = 0
    st2.region_market_id[1] = 1
    st2.edge_from_region[0] = 0
    st2.edge_to_region[0] = 1
    st2.edge_delta_v[0] = 0.5
    st2.edge_transit_weeks[0] = 1
    st2.edge_synodic_weeks[0] = 1
    st2.edge_capacity_max[0] = 500.0
    st2.region_stockpile[0, sp_idx] = 500.0
    st2.region_stockpile_max[0, sp_idx] = 1000.0
    st2.region_stockpile[1, sp_idx] = 0.0
    st2.region_stockpile_max[1, sp_idx] = 1000.0
    st2.pop_region_id[0] = 1
    st2.pop_size[0] = 1000
    st2.pop_cash[0] = 10000.0
    st2.pop_order_good_qty[0, gid] = 50.0  # pushes market 1 clearing price to 1.75 * 50 = 87.5

    m_start = st2.total_system_money()
    g_start = st2.snapshot_all_goods()
    stage4_clear_markets_and_trade(st2)
    assert st2.route_active[0] == 1
    assert st2.route_volume[0] >= 1.0
    # Export tariff collected into country 0 treasury
    assert st2.country_treasury[0] > 100_000.0
    verify_invariants(st2, g_start, m_start)

    # Isolationism shuts route down
    st2.country_laws[0, LAW_SLOT_TRADE] = TRADE_LAW_ISOLATIONISM
    stage4_clear_markets_and_trade(st2)
    assert st2.route_active[0] == 0
    assert st2.route_volume[0] == 0.0


def test_stage7_pop_owner_withholding_30pct_to_investment_pool():
    st = SimState.allocate(1, 0, 1, 1, 1, 1, 0)
    st.country_treasury[0] = 0.0
    st.country_investment_pool[0] = 0.0
    st.pop_region_id[0] = 0
    st.pop_profession[0] = PROF_ENGINEER
    st.pop_size[0] = 100
    st.pop_cash[0] = 0.0

    st.bldg_region_id[0] = 0
    st.bldg_owner_entity_id[0] = encode_owner_entity_id(OWNER_POP, 0)
    st.bldg_cash_reserve[0] = 50_000.0
    st.bldg_max_reserve[0] = 50_000.0  # already at cap -> 100% net profit paid as dividend
    st.bldg_revenue[0] = 1000.0
    st.bldg_input_cost[0] = 0.0
    st.bldg_wage_rate[0] = 0.0

    # Account for buyer's 1000.0 payment prior to Stage 7
    m_start = st.total_system_money() + 1000.0
    stage7_accounting_and_dividends(st)
    # tax = 100, net_profit = 900, 30% of 900 = 270 -> investment_pool, 630 -> pop_cash
    assert abs(st.country_treasury[0] - 100.0) < 1e-6
    assert abs(st.country_investment_pool[0] - 270.0) < 1e-6
    assert abs(st.pop_cash[0] - 630.0) < 1e-6
    assert abs(st.total_system_money() - m_start) < 1e-6


def test_clearing_price_and_phase_penalty_bounds():
    assert abs(compute_phase_penalty(0, 0, 67) - 0.0) < 1e-12
    assert abs(compute_phase_penalty(33, 0, 67) - 1.0) < 0.005
    assert abs(compute_clearing_price(40.0, 100.0, 0.0) - 10.0) < 1e-9
    assert abs(compute_clearing_price(40.0, 0.0, 100.0) - 70.0) < 1e-9
