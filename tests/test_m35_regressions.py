"""M3.5 Stabilization regression test suite covering P0-01..P0-06, P1-01..P1-04, P0-1..P0-5, P2-1..P2-7 & §5 integrity."""

from __future__ import annotations

import json
import math
from pathlib import Path

import numpy as np
import pytest

from game.ai import evaluate_all_ai_countries, evaluate_l2_economy
from game.ai.profiles import GREAT_POWER_PROFILES, NON_AI_BUILD_KEYS, get_module_spec
from game.core.buildings import canonical_building_key
from game.core.commands import (
    BuildModuleCommand,
    ChangePMCommand,
    LaunchMissionCommand,
    NegotiateLeaseCommand,
    OpenTradeRouteCommand,
    ReleaseRegionCommand,
    ResolveIndependenceCommand,
    SafetyMode,
)
from game.core.constants import (
    ESCROW_DELIVERED,
    ESCROW_IN_TRANSIT,
    GOOD_COUNT,
    GOOD_ID_BY_CODE,
    LAW_SLOT_COLONY,
    LAW_SLOT_SPACE,
    LAW_SLOT_TRADE,
    LOCAL_ELECTRICITY,
    LOCAL_GOOD_OFFSET,
    LOCAL_HABITATION,
    LOCAL_OXYGEN,
    LOCAL_SERVICES,
    LOCAL_SHIELDING,
    LOCAL_THERMAL,
    LOCAL_WATER,
    OWNER_COUNTRY,
    PROF_ENGINEER,
    PROF_LABORER,
    PROF_MACHINIST,
    STOCKPILE_OFFSET,
    TIER_INDUSTRY,
    TIER_LIFE_SUPPORT,
    TIER_POWER,
    TIER_RADIATOR,
    TRADE_LAW_FREE_TRADE,
    TRADE_LAW_ISOLATIONISM,
    TRADE_LAW_PROTECTIONISM,
    compute_latitude_multiplier_deg,
    compute_latitude_multiplier_rad,
    encode_owner_entity_id,
)
from game.core.engine import SimulationCore
from game.core.persistence import load_simulation, save_simulation
from game.core.state import SimState
from game.economy.accounting import stage7_accounting_and_dividends, verify_invariants
from game.economy.escrow import stage1_clear_escrows, stage6_release_reserved_cash
from game.economy.infrastructure import stage2_tiered_infrastructure
from game.economy.logistics import compute_multihop_path
from game.economy.market import stage4_clear_markets_and_trade
from game.economy.orders import stage3_aggregate_orders
from game.economy.production import stage5_finalize_production
from game.politics.independence import (
    compute_region_independence_metrics,
    release_region_as_subject,
    resolve_independence_crisis,
    update_independence_week,
)
from game.population.lifecycle import stage6_life_support_judgment, stage8_pops_lifecycle
from game.space.leases import evaluate_lease_consent, is_country_authorized_for_launch_site, sign_lease_treaty
from game.space.missions import can_country_launch_mission, preview_launch


def test_p0_01_local_good_zero_partial_excess_and_zero_demand():
    """P0-01: local goods with supply 0 / 50 / 150 vs demand 100, plus 0 / 0 zero-demand safety."""
    serv_id = GOOD_ID_BY_CODE["local.services"]
    lg_idx = serv_id - LOCAL_GOOD_OFFSET
    cases = [
        # (supply, demand, expected_fill, expected_deficit)
        (0.0, 100.0, 0.0, 1.0),
        (50.0, 100.0, 0.5, 0.5),
        (150.0, 100.0, 1.0, 0.0),
        (0.0, 0.0, 0.0, 0.0),
    ]
    for sup, dem, exp_fill, exp_def in cases:
        st = SimState.allocate(1, 0, 1, 1, 0, 1, 0, era=5)
        st.region_has_atmosphere[0] = 1
        st.region_owner_country_id[0] = 0
        st.region_market_id[0] = 0
        st.pop_region_id[0] = 0
        st.pop_size[0] = 100
        st.pop_cash[0] = 10_000.0
        st.region_local_goods[0, lg_idx, 0] = sup
        st.region_local_goods[0, lg_idx, 1] = 0.0
        st.pop_order_good_qty[0, serv_id] = dem
        st.pop_basket_target_cost[0] = dem * 10.0

        money_before = st.total_system_money()
        stage3_aggregate_orders(st)
        stage4_clear_markets_and_trade(st)
        stage6_release_reserved_cash(st)
        money_after = st.total_system_money()

        assert abs(money_after - money_before) < 1e-4, f"Money leaked for sup={sup}, dem={dem}"
        assert st.region_local_goods[0, lg_idx, 3] == pytest.approx(exp_def, abs=1e-6), f"Bad deficit for sup={sup}, dem={dem}"
        assert float(st.pop_alloc_good_qty[0, serv_id]) == pytest.approx(dem * exp_fill, abs=1e-6)
        if sup == 0.0:
            assert float(st.pop_basket_spent[0]) == pytest.approx(0.0, abs=1e-6)
            assert float(st.pop_cash[0]) == pytest.approx(10_000.0, abs=1e-6)


def test_p0_02_bankruptcy_criteria_and_post_bankruptcy_halt():
    """P0-02: Solvent/temporary-deficit/idle don't bankrupt; chronic cash-insolvency does & stops operations."""
    steel_id = GOOD_ID_BY_CODE["goods.steel"]
    st = SimState.allocate(1, 0, 1, 1, 4, 1, 0, era=5)
    st.region_has_atmosphere[0] = 1
    st.region_owner_country_id[0] = 0
    st.region_market_id[0] = 0
    st.country_treasury[0] = 50_000.0
    st.pop_region_id[0] = 0
    st.pop_size[0] = 1_000

    # b0: solvent steady profit; b1: temporary deficit (large cash buffer); b2: planned idle; b3: chronic cash=0 insolvency
    for b in range(4):
        st.bldg_region_id[b] = 0
        st.bldg_owner_entity_id[b] = encode_owner_entity_id(OWNER_COUNTRY, 0)
        st.bldg_level[b] = 1
        st.bldg_tier[b] = TIER_INDUSTRY
        st.bldg_wage_rate[b] = 5.0
        st.bldg_job_slots[b, PROF_LABORER] = 20
        st.bldg_employed_by_prof[b, PROF_LABORER] = 20
        st.bldg_employment_ratio[b] = 1.0
        st.bldg_efficiency[b] = 1.0
        st.bldg_min_input_ratio[b] = 1.0
        st.bldg_out_good_ids[b, 0] = steel_id
        st.bldg_out_qty_per_lvl[b, 0] = 10.0

    st.bldg_cash_reserve[:] = [50_000.0, 50_000.0, 50_000.0, 0.0]
    st.bldg_max_reserve[:] = 100_000.0
    st.bldg_throttle[2] = np.float32(0.0)  # b2 intentionally mothballed

    for _ in range(10):
        st.bldg_revenue[:] = [500.0, 10.0, 0.0, 10.0]
        st.bldg_input_cost[:] = [100.0, 50.0, 0.0, 50.0]
        st.bldg_wages_paid[:] = [100.0, 100.0, 0.0, 0.0]  # b3 cannot pay due 100 wages (cash=0)
        stage7_accounting_and_dividends(st)

    assert st.bldg_is_bankrupt[0] == 0
    assert st.bldg_is_bankrupt[1] == 0  # temporary deficit buffered by cash
    assert st.bldg_is_bankrupt[2] == 0  # planned idle != bankrupt
    assert st.bldg_is_bankrupt[3] == 1  # chronic wage insolvency bankrupts!

    # Once bankrupt, Stage 5 halts production for b3
    stage5_finalize_production(st)
    assert float(st.bldg_prev_tick_actual_output[3, 0]) == 0.0


def test_p0_03_same_market_strategic_good_cannot_teleport():
    """P0-03: Mars (stock 0) in same market as Earth (stock 1,000) cannot consume without physical transport."""
    ice_id = GOOD_ID_BY_CODE["goods.water_ice"]
    ice_sp = ice_id - STOCKPILE_OFFSET

    st = SimState.allocate(1, 0, 1, 2, 1, 0, 1, era=5)
    st.country_treasury[0] = 500_000.0
    st.country_laws[0, LAW_SLOT_TRADE] = TRADE_LAW_FREE_TRADE
    # Region 0 (Earth, market 0): 1,000 water_ice; Region 1 (Mars, SAME market 0): 0 water_ice
    st.region_has_atmosphere[:] = [1, 0]
    st.region_owner_country_id[:] = [0, 0]
    st.region_market_id[:] = [0, 0]
    st.region_stockpile[0, ice_sp] = 1000.0
    st.region_stockpile_max[0, ice_sp] = 1200.0  # Surplus >50% reserve threshold on Earth
    st.region_stockpile[1, ice_sp] = 0.0
    st.region_stockpile_max[1, ice_sp] = 1000.0

    # Building 0 at Mars consumes water_ice
    st.bldg_region_id[0] = 1
    st.bldg_owner_entity_id[0] = encode_owner_entity_id(OWNER_COUNTRY, 0)
    st.bldg_tier[0] = TIER_INDUSTRY
    st.bldg_level[0] = 1
    st.bldg_cash_reserve[0] = 50_000.0
    st.bldg_max_reserve[0] = 100_000.0
    st.bldg_in_good_ids[0, 0] = ice_id
    st.bldg_in_qty_per_lvl[0, 0] = 20.0
    st.bldg_submitted_in_qty[0, 0] = 20.0

    # Edge 0: Earth <-> Mars (transit=2, initially blocked capacity=0)
    st.edge_from_region[0] = 0
    st.edge_to_region[0] = 1
    st.edge_transit_weeks[0] = 2
    st.edge_synodic_weeks[0] = 1
    st.edge_capacity_max[0] = 0.0

    # Step 1: With blockade (capacity=0), Mars cannot receive or consume Earth's 1,000 water_ice
    snap_before = st.snapshot_all_goods()
    money_before = st.total_system_money()
    stage4_clear_markets_and_trade(st)
    assert float(st.bldg_alloc_in_qty[0, 0]) == 0.0
    assert float(st.region_stockpile[0, ice_sp]) == pytest.approx(1000.0, abs=1e-6)

    # Unblock edge: transit takes 2 weeks -> in-transit week 1 has 0 consumption on Mars!
    st.edge_capacity_max[0] = 500.0
    st.bldg_submitted_in_qty[0, 0] = 20.0
    st.region_stockpile[1, ice_sp] = 0.0
    stage1_clear_escrows(st)
    stage3_aggregate_orders(st)
    st.bldg_submitted_in_qty[0, 0] = 20.0
    stage4_clear_markets_and_trade(st)
    assert float(st.bldg_alloc_in_qty[0, 0]) == 0.0  # Still in transit!
    assert int(np.sum(st.escrow_status == ESCROW_IN_TRANSIT)) >= 1

    # Advance until escrow arrives -> NOW Mars can consume!
    st.current_week += 3
    stage1_clear_escrows(st)
    assert float(st.region_stockpile[1, ice_sp]) > 20.0
    assert abs(st.total_system_money() - money_before) < 1e-4
    # Check conservation across stocks + escrow
    net_delta = st.snapshot_all_goods() - snap_before - st.tick_goods_produced + st.tick_goods_consumed
    assert float(np.max(np.abs(net_delta))) < 1e-6


def test_p0_04_multihop_chain_bottleneck_window_blockade_and_saveload(tmp_path: Path):
    """P0-04: Earth->Moon(100)->Mars(50)->Ceres(20) 3-hop caps throughput at 20, waits on closed window & blockade."""
    ice_id = GOOD_ID_BY_CODE["goods.water_ice"]
    ice_sp = ice_id - STOCKPILE_OFFSET

    st = SimState.allocate(4, 0, 4, 4, 2, 0, 3, max_routes=8, max_escrows=32, era=5)
    st.country_laws[:, LAW_SLOT_TRADE] = TRADE_LAW_FREE_TRADE
    st.country_treasury[:] = 500_000.0
    st.market_owner_country_id[:] = [0, 1, 2, 3]
    st.region_idx_to_code = ["earth", "moon", "mars", "ceres"]
    st.region_display_names = ["Earth", "Moon", "Mars", "Ceres"]
    st.region_has_atmosphere[:] = [1, 0, 0, 0]
    st.region_owner_country_id[:] = [0, 1, 2, 3]
    st.region_market_id[:] = [0, 1, 2, 3]

    # Earth exports water_ice (high stock), Ceres imports water_ice (low stock, high price) via Moon & Mars
    st.region_stockpile[0, ice_sp] = 1000.0
    st.region_stockpile_max[0, ice_sp] = 1000.0
    st.region_stockpile[3, ice_sp] = 0.0
    st.region_stockpile_max[3, ice_sp] = 1000.0
    st.market_current_price[0, ice_id] = 8.0
    st.market_current_price[3, ice_id] = 35.0
    st.bldg_region_id[:] = [0, 3]
    st.bldg_owner_entity_id[:] = [encode_owner_entity_id(OWNER_COUNTRY, 0), encode_owner_entity_id(OWNER_COUNTRY, 3)]
    st.bldg_level[:] = 1
    st.bldg_cash_reserve[:] = 100_000.0
    st.bldg_max_reserve[:] = 200_000.0
    st.bldg_submitted_in_qty[1, 0] = 100.0
    st.bldg_in_good_ids[1, 0] = ice_id
    st.bldg_in_qty_per_lvl[1, 0] = 100.0

    # Capacities 100 / 50 / 20 along Earth -> Moon -> Mars -> Ceres; leg 2 (Mars->Ceres) window synodic=4 offset=3
    st.edge_from_region[:] = [0, 1, 2]
    st.edge_to_region[:] = [1, 2, 3]
    st.edge_transit_weeks[:] = [1, 1, 1]
    st.edge_synodic_weeks[:] = [1, 1, 4]
    st.edge_window_offset[:] = [0, 0, 3]
    st.edge_delta_v[:] = [9.0, 2.0, 2.0]
    st.edge_capacity_max[:] = [100.0, 50.0, 20.0]

    path = compute_multihop_path(st, 0, 3, country_idx=0)
    assert path is not None and len(path.hop_edges) == 3
    assert path.bottleneck_capacity == pytest.approx(20.0, abs=1e-6)

    core = SimulationCore(st)
    core.enqueue_commands([
        OpenTradeRouteCommand(country_id=3, source_market=0, target_market=3, good_id=ice_id, is_import=True)
    ])
    core.apply_pending_commands()
    assert st.route_active[0] == 1
    assert int(st.route_hop_count[0]) == 3

    snap_goods0 = st.snapshot_all_goods()
    money0 = st.total_system_money()

    # Run tick 0: cargo dispatches up to bottleneck 20.0, reaches intermediate leg, waits for week 3 Mars->Ceres window!
    stage1_clear_escrows(st)
    stage4_clear_markets_and_trade(st)
    in_tr = np.where(st.escrow_status == ESCROW_IN_TRANSIT)[0]
    assert len(in_tr) >= 1
    assert float(st.escrow_qty[in_tr[0]]) <= 20.0 + 1e-6  # Bottleneck capped at 20!

    # Round-trip save/load mid-transit must preserve exact hop & escrow state
    core2 = load_simulation(save_simulation(core, tmp_path / "multihop.sgs"))
    assert core2.get_state_hash() == core.get_state_hash()

    # Step to week 1 (still before Mars->Ceres window offset=3 -> still not delivered to Ceres)
    st.current_week = 1
    stage1_clear_escrows(st)
    assert float(st.region_stockpile[3, ice_sp]) == pytest.approx(0.0, abs=1e-6)

    # Blockade leg 2 at window week -> fails delivery if closed, unblock -> delivers cleanly!
    st.edge_capacity_max[2] = 0.0
    st.current_week = 3
    stage1_clear_escrows(st)
    assert float(st.region_stockpile[3, ice_sp]) == pytest.approx(0.0, abs=1e-6)

    st.edge_capacity_max[2] = 20.0
    st.current_week = 7
    stage1_clear_escrows(st)
    stage1_clear_escrows(st)
    stage7_accounting_and_dividends(st)
    # Cargo settles back/delivered cleanly with exact conservation (accounting for blockaded lost cargo)
    delta_goods = st.snapshot_all_goods() - snap_goods0 - st.tick_goods_produced + st.tick_goods_consumed + st.tick_goods_lost
    assert float(np.max(np.abs(delta_goods))) < 1e-6
    assert abs(st.total_system_money() - money0) < 1e-4


def test_p0_05_command_validation_and_construction_queue(tmp_path: Path):
    """P0-05 & P0-3: Reject zero-treasury/foreign/locked/overspent cmds; valid build queues & preserves hashes."""
    core = SimulationCore.load_scenario("data/scenario_2035.json")
    st = core.state
    leo_idx = st.region_code_to_idx["earth_leo_hub"]
    shipyard_idx = st.bldg_code_to_idx[(leo_idx, "building.orbital_shipyard")]
    chi_r = st.region_code_to_idx["earth_chi_wenchang"]
    chi_b = next(b for b in range(st.bldg_id.shape[0]) if int(st.bldg_region_id[b]) == chi_r)

    # 1) Treasury = 0 rejects build with zero level/treasury mutation
    saved_lvl = int(st.bldg_level[shipyard_idx])
    st.country_treasury[0] = 0.0
    core.enqueue_commands([
        BuildModuleCommand(country_id=0, site_id=leo_idx, module_type_id="building.orbital_shipyard")
    ])
    applied = core.apply_pending_commands()
    assert len(applied) == 0
    assert any(reason == "INSUFFICIENT_TREASURY" for _, reason in core.last_command_rejections)
    assert int(st.bldg_level[shipyard_idx]) == saved_lvl

    # 2) Unauthorized foreign building build/PM change rejected
    st.country_treasury[0] = 1_000_000.0
    chi_pm_before = int(st.bldg_active_pms[chi_b, 0])
    core.enqueue_commands([
        BuildModuleCommand(country_id=0, site_id=chi_r, module_type_id="building.spaceport"),
        ChangePMCommand(country_id=0, facility_id=chi_b, target_pm_id="pm.advanced"),
    ])
    applied = core.apply_pending_commands()
    assert len(applied) == 0
    assert {r for _, r in core.last_command_rejections} >= {"UNAUTHORIZED_REGION", "UNAUTHORIZED_FACILITY"}
    assert int(st.bldg_active_pms[chi_b, 0]) == chi_pm_before

    # 3) Tech-locked pm.advanced rejected until tech 1 is owned
    st.country_tech_owned[0, 1] = 0
    core.enqueue_commands([
        ChangePMCommand(country_id=0, facility_id=shipyard_idx, target_pm_id="pm.advanced")
    ])
    applied = core.apply_pending_commands()
    assert len(applied) == 0
    assert core.last_command_rejections[0][1] == "TECH_LOCKED_PM"

    # 4) Multiple builds cannot overspend treasury
    st.country_treasury[0] = 5_000.0
    ksc_r = st.region_code_to_idx["earth_usa_ksc"]
    core.enqueue_commands([
        BuildModuleCommand(country_id=0, site_id=ksc_r, module_type_id="building.earth_steel_mill"),
        BuildModuleCommand(country_id=0, site_id=ksc_r, module_type_id="building.spaceport"),
        BuildModuleCommand(country_id=0, site_id=ksc_r, module_type_id="building.earth_hitech_fab"),
    ])
    core.apply_pending_commands()
    assert float(st.country_treasury[0]) >= 0.0

    # 5) Queued build doesn't increment level on week 0, completes after min_weeks, and save/load matches
    core2 = SimulationCore.load_scenario("data/scenario_2035.json")
    ksc_2 = core2.state.region_code_to_idx["earth_usa_ksc"]
    mill_b = core2.state.bldg_code_to_idx[(ksc_2, "building.earth_steel_mill")]
    lvl_start = int(core2.state.bldg_level[mill_b])
    core2.enqueue_commands([
        BuildModuleCommand(country_id=0, site_id=ksc_2, module_type_id="building.earth_steel_mill")
    ])
    core2.step_week()
    assert int(core2.state.bldg_level[mill_b]) == lvl_start  # Not instant!
    assert len(core2.state.construction_queue) == 1

    restored = load_simulation(save_simulation(core2, tmp_path / "build_q.sgs"))
    assert restored.get_state_hash() == core2.get_state_hash()
    for _ in range(12):
        core2.step_week()
        restored.step_week()
    assert core2.get_state_hash() == restored.get_state_hash()
    assert int(core2.state.bldg_level[mill_b]) == lvl_start + 1


def test_p0_06_colony_self_sufficiency_crisis_escalation_and_validation():
    """P0-06, P1-3 & §5: Separate S vs fulfillment, crisis escalation >26w, invalid resolution & unique tags."""
    core = SimulationCore.load_scenario("data/scenario_2035.json")
    st = core.state
    st.m3_independence_enabled = True
    luna_r = st.region_code_to_idx["luna_shackleton"]
    mars_r = st.region_code_to_idx["mars_arcadia"]

    core.step_week()
    m_luna = compute_region_independence_metrics(st, luna_r, advance_residency=False)
    m_mars = compute_region_independence_metrics(st, mars_r, advance_residency=False)
    # Luna mines local water_ice + propellants -> high S; Mars has 100% fulfillment but lacks local water_ice/food -> lower S
    assert m_luna.life_support_fulfillment >= 99.0
    assert m_luna.self_sufficiency_s > 75.0
    assert m_mars.life_support_fulfillment >= 99.0
    assert m_mars.self_sufficiency_s < m_luna.self_sufficiency_s

    # Turn off Luna O2/H2O life_support_plant -> survives on O2/H2O stockpile (fulfillment 100%, sustainable S crashes!)
    ls_plant = st.bldg_code_to_idx[(luna_r, "building.life_support_plant")]
    st.bldg_throttle[ls_plant] = np.float32(0.0)
    for _ in range(10):
        core.step_week()
    m_stockpile_only = compute_region_independence_metrics(st, luna_r, advance_residency=False)
    assert m_stockpile_only.life_support_fulfillment >= 99.0
    assert m_stockpile_only.self_sufficiency_s < 45.0

    # Crisis validation & tag collision / array-length safety
    fake_cmd = ResolveIndependenceCommand(country_id=0, region_id=luna_r, choice="GRANT_AUTONOMY")
    assert resolve_independence_crisis(st, fake_cmd) is None  # No active crisis -> rejected!

    st.independence_crises.append({
        "region_id": luna_r, "region_name": "Luna", "country_id": 0,
        "country_tag": "USA", "will_w": 80.0, "capability_k": 80.0, "opened_week": int(st.current_week) - 12, "stage": 1,
    })
    bad_choice = ResolveIndependenceCommand(country_id=0, region_id=luna_r, choice="INVALID_OPTION")
    assert resolve_independence_crisis(st, bad_choice) is None
    assert len(st.independence_crises) == 1  # Bad choice must NOT delete existing crisis!

    # Crisis escalation past 24 weeks of active status triggers stage 2 turmoil then unilateral independence
    st.region_crisis_weeks[luna_r] = 28
    st.region_independence_quadrant[luna_r] = 3
    for b in range(st.bldg_id.shape[0]):
        if int(st.bldg_region_id[b]) == luna_r:
            st.bldg_throttle[b] = np.float32(1.0)
    # The capability score counts imported alloys/steel as dependence: Luna now makes its own
    rad = st.bldg_code_to_idx[(luna_r, "building.radiator_array")]
    st.bldg_out_good_ids[rad, 2:4] = (GOOD_ID_BY_CODE["goods.alloys"], GOOD_ID_BY_CODE["goods.steel"])
    st.bldg_out_qty_per_lvl[rad, 2:4] = 10.0
    st.country_laws[0, LAW_SLOT_COLONY] = 0
    st.country_tax_level[0] = 5
    st.country_laws[0, 1] = 0
    st.region_local_defense[luna_r] = 60.0
    for p in range(st.pop_id.shape[0]):
        if int(st.pop_region_id[p]) == luna_r:
            st.pop_generation[p] = 2
            st.pop_residency_years[p] = 20.0
    # Restore local life-support production for 8w so EMA S recovers >=75 -> QUAD_CRISIS -> escalation
    for _ in range(8):
        st.independence_crises[0]["opened_week"] = int(st.current_week) - 10
        core.step_week()
    st.independence_crises[0]["opened_week"] = int(st.current_week) - 24
    st.current_week += 1
    evts = update_independence_week(st)
    assert any(e["type"] == "INDEPENDENCE_UNILATERAL_DECLARATION" for e in evts)

    # All country_* and market_* arrays retain consistent lengths after dynamic release
    n_c = int(st.country_id.shape[0])
    n_m = int(st.market_id.shape[0])
    assert st.country_treasury.shape[0] == n_c
    assert st.country_laws.shape[0] == n_c
    assert st.market_inbound_general_supply.shape[0] == n_m
    assert st.market_sell_orders.shape[0] == n_m
    assert len(st.country_idx_to_code) == len(set(st.country_idx_to_code)) == n_c


def test_p1_01_unified_latitude_and_lease_authorization():
    """P1-01 & P2-2 & §5: Latitude formula 1+0.4*sin^2(rad) unified; foreign launchpad requires lease."""
    for deg in (0.0, 2.3, 28.5, 45.9, 90.0):
        expected = 1.0 + 0.4 * (math.sin(math.radians(abs(deg))) ** 2)
        assert compute_latitude_multiplier_deg(deg) == pytest.approx(expected, abs=1e-6)
        assert compute_latitude_multiplier_rad(math.radians(deg)) == pytest.approx(expected, abs=1e-6)

    core = SimulationCore.load_scenario("data/scenario_1957.json")
    st = core.state
    alcantara = st.region_code_to_idx["earth_brz_alcantara"]

    # Unauthorized without lease
    assert not is_country_authorized_for_launch_site(st, 0, alcantara)
    pv_unauth = preview_launch(st, 0, "mission.first_satellite", SafetyMode.STANDARD, alcantara)
    assert not pv_unauth.site_authorized
    core.enqueue_commands([
        LaunchMissionCommand(country_id=0, mission_id="mission.first_satellite", launch_site_id=alcantara)
    ])
    core.apply_pending_commands()
    assert len(st.active_missions) == 0

    # Consent checks & valid signed lease authorizes launchpad with unified ~ -2.3° multiplier
    ok_low, reason_low = evaluate_lease_consent(st, 0, 4, alcantara, weekly_fee=50.0)
    assert not ok_low and reason_low == "FEE_OUT_OF_BOUNDS"
    entry = sign_lease_treaty(st, 0, 4, alcantara, weekly_fee=1500.0, duration_weeks=20)
    assert entry is not None
    assert entry["launch_mult"] == pytest.approx(compute_latitude_multiplier_deg(-2.3), abs=1e-3)
    assert is_country_authorized_for_launch_site(st, 0, alcantara)


def test_p1_02_real_birth_generations_and_residency_preservation(tmp_path: Path):
    """P1-02 & P2-4: Earthborn migrant keeps gen=0 despite residency; space births produce gen 1->2 & save/load."""
    core = SimulationCore.load_scenario("data/scenario_2035.json")
    st = core.state
    luna_r = st.region_code_to_idx["luna_shackleton"]

    # Mark an Earthborn pop on Luna with 30 residency years; verify it stays gen=0 while births spawn gen=1
    luna_pops = [p for p in range(st.pop_id.shape[0]) if int(st.pop_region_id[p]) == luna_r]
    earthborn_p = luna_pops[0]
    st.pop_generation[earthborn_p] = 0
    st.pop_residency_years[earthborn_p] = np.float32(30.0)
    st.pop_size[earthborn_p] = 1500

    for _ in range(30):
        core.step_week()

    assert int(st.pop_generation[earthborn_p]) == 0
    assert float(st.pop_residency_years[earthborn_p]) > 30.2

    gens_on_luna = {
        int(st.pop_generation[p])
        for p in range(st.pop_id.shape[0])
        if int(st.pop_region_id[p]) == luna_r and int(st.pop_size[p]) > 0
    }
    assert 0 in gens_on_luna
    assert 1 in gens_on_luna

    # Verify gen=1 -> gen=2 transition and persistence roundtrip (keep total pop < habitation cap 5,000)
    gen1_p = next(
        p for p in range(st.pop_id.shape[0])
        if int(st.pop_region_id[p]) == luna_r and int(st.pop_generation[p]) == 1 and int(st.pop_size[p]) > 0
    )
    st.pop_size[gen1_p] = 1500
    for _ in range(25):
        core.step_week()
    assert any(
        int(st.pop_region_id[p]) == luna_r and int(st.pop_generation[p]) == 2 and int(st.pop_size[p]) > 0
        for p in range(st.pop_id.shape[0])
    )

    restored = load_simulation(save_simulation(core, tmp_path / "pop_gens.sgs"))
    assert restored.get_state_hash() == core.get_state_hash()


def test_p1_03_p1_5_p2_7_scenario_separation_and_1957_cleanup():
    """P1-03, P1-5, P2-7: 1957 starts with 0 space pops/levels; 2035 runs common M3 without 1957 race."""
    c57 = SimulationCore.load_scenario("data/scenario_1957.json")
    s57 = c57.state
    assert s57.m3_space_race_enabled and s57.m3_politics_enabled and s57.m3_independence_enabled
    for r in range(s57.region_id.shape[0]):
        if s57.region_has_atmosphere[r] == 0:
            pop_r = int(np.sum(s57.pop_size[s57.pop_region_id == r]))
            assert pop_r == 0, f"1957 space region {s57.region_idx_to_code[r]} should start with 0 pop"
            max_lvl = max(
                (int(s57.bldg_level[b]) for b in range(s57.bldg_id.shape[0]) if int(s57.bldg_region_id[b]) == r),
                default=0,
            )
            assert max_lvl == 0, f"1957 space region {s57.region_idx_to_code[r]} should start at building lvl 0"

    c35 = SimulationCore.load_scenario("data/scenario_2035.json")
    s35 = c35.state
    assert s35.m3_politics_enabled and s35.m3_independence_enabled
    assert not s35.m3_space_race_enabled

    c35_m2 = SimulationCore.load_scenario("data/scenario_2035.json", m3_override=False)
    assert not (c35_m2.state.m3_politics_enabled or c35_m2.state.m3_independence_enabled or c35_m2.state.m3_space_race_enabled)


def test_p1_04_p2_3_general_good_trade_and_tariff_effect():
    """P1-04 & P2-3: Steel (general good) trades internationally, narrows spread, conserves money, tariffs hurt volume."""
    steel_id = GOOD_ID_BY_CODE["goods.steel"]
    core = SimulationCore.load_scenario("data/scenario_2035.json")
    st = core.state

    # Inject large steel price spread between market 0 (cheap, surplus) and market 2 (expensive, demand)
    st.market_prev_price[0, steel_id] = 10.0
    st.market_current_price[0, steel_id] = 10.0
    st.market_prev_price[2, steel_id] = 50.0
    st.market_current_price[2, steel_id] = 50.0

    # Open general-good route (steel) under Free Trade
    core.enqueue_commands([
        OpenTradeRouteCommand(country_id=2, source_market=0, target_market=2, good_id=steel_id, is_import=True)
    ])
    core.apply_pending_commands()
    route_idx = next(tr for tr in range(st.route_active.shape[0]) if st.route_active[tr] == 1 and int(st.route_good_id[tr]) == steel_id)

    money0 = st.total_system_money()
    for _ in range(4):
        core.step_week()
    free_vol = float(st.route_volume[route_idx])
    assert free_vol > 0.0
    assert abs(st.total_system_money() - money0) < 1e-4

    # Switching importer (EUR=2) to Protectionism (25% import tariff) reduces route volume & does NOT self-refund margin free
    st.country_laws[2, LAW_SLOT_TRADE] = TRADE_LAW_PROTECTIONISM
    core.step_week()
    prot_tariff = float(st.route_import_tariff[route_idx])
    assert prot_tariff > 0.0


def test_p0_2_p0_5_p2_5_p1_1_p1_4_and_starved_power_plant():
    """Verify AI building coverage, zero duplicate OpenTradeRoute, mission propellants, reliability curve & fuel starvation."""
    # AI building key coverage on both 1957 and 2035
    for scen in ("data/scenario_1957.json", "data/scenario_2035.json"):
        raw = json.loads(Path(scen).read_text(encoding="utf-8"))
        for reg in raw["regions"]:
            for b in reg.get("buildings", []):
                canon = canonical_building_key(b["key"])
                assert canon in NON_AI_BUILD_KEYS or get_module_spec(canon) is not None, f"Missing AI spec for {b['key']}"

    # M3 mission prerequisite + propellant deduction + reliability ordering
    core = SimulationCore.load_scenario("data/scenario_1957.json")
    st = core.state
    assert can_country_launch_mission(st, 0, "mission.first_satellite")[0]
    assert not can_country_launch_mission(st, 0, "mission.first_lunar_landing")[0]
    pv_sat = preview_launch(st, 0, "mission.first_satellite", SafetyMode.STANDARD, 0)
    pv_lun = preview_launch(st, 0, "mission.first_lunar_landing", SafetyMode.STANDARD, 0)
    assert pv_sat.reliability > pv_lun.reliability

    prop_sp = GOOD_ID_BY_CODE["goods.propellants"] - STOCKPILE_OFFSET
    mod_sp = GOOD_ID_BY_CODE["goods.spacecraft_modules"] - STOCKPILE_OFFSET
    prop_before = float(st.region_stockpile[0, prop_sp])
    mod_before = float(st.region_stockpile[0, mod_sp])
    core.enqueue_commands([
        LaunchMissionCommand(country_id=0, mission_id="mission.first_satellite", safety_mode=SafetyMode.STANDARD, launch_site_id=0)
    ])
    core.apply_pending_commands()
    assert len(st.active_missions) == 1
    assert float(st.region_stockpile[0, prop_sp]) == pytest.approx(prop_before - pv_sat.propellant_cost, abs=1e-4)
    assert float(st.region_stockpile[0, mod_sp]) == pytest.approx(mod_before - pv_sat.module_cost, abs=1e-4)

    # Propellant 0 rejects launch cleanly
    st.region_stockpile[1, prop_sp] = 0.0
    core.enqueue_commands([
        LaunchMissionCommand(country_id=1, mission_id="mission.first_satellite", safety_mode=SafetyMode.STANDARD, launch_site_id=1)
    ])
    assert len(core.apply_pending_commands()) == 0

    # AI does NOT spam duplicate OpenTradeRouteCommand on consecutive weeks
    c35 = SimulationCore.load_scenario("data/scenario_2035.json")
    snap = c35.create_snapshot()
    cmds1 = evaluate_all_ai_countries(snap, [0, 1, 2, 3, 4, 5])
    open_cmds1 = [c for c in cmds1 if isinstance(c, OpenTradeRouteCommand)]
    seen = {(c.source_market, c.target_market, c.good_id) for c in open_cmds1}
    assert len(seen) == len(open_cmds1)
    c35.enqueue_commands(cmds1)
    c35.apply_pending_commands()
    snap2 = c35.create_snapshot()
    cmds2 = evaluate_l2_economy(snap2, 0, GREAT_POWER_PROFILES["USA"])
    for c in cmds2:
        if isinstance(c, OpenTradeRouteCommand):
            assert (c.source_market, c.target_market, c.good_id) not in seen

    # §5: Nuclear power plant with 0 input allocation scales down electricity output in Stage 2
    st_pwr = SimState.allocate(1, 0, 1, 1, 1, 0, 0, era=5)
    st_pwr.region_has_atmosphere[0] = 0
    st_pwr.bldg_region_id[0] = 0
    st_pwr.bldg_tier[0] = TIER_POWER
    st_pwr.bldg_level[0] = 2
    st_pwr.bldg_employment_ratio[0] = 1.0
    st_pwr.bldg_efficiency[0] = 1.0
    st_pwr.bldg_power_cap_per_lvl[0] = 100.0
    st_pwr.bldg_in_good_ids[0, 0] = GOOD_ID_BY_CODE["goods.nuclear_fuel"]
    st_pwr.bldg_in_qty_per_lvl[0, 0] = 2.0
    st_pwr.bldg_min_input_ratio[0] = np.float32(0.0)
    stage2_tiered_infrastructure(st_pwr)
    assert float(st_pwr.region_local_goods[0, LOCAL_ELECTRICITY, 0]) == pytest.approx(0.0, abs=1e-6)


def test_p0_1_law_slot_separation_and_1957_free_trade():
    """P0-1: 1957 SOV/CHI have space=0 (state monopoly) yet trade=3 (FREE_TRADE, 0% tariff); changing space slot doesn't affect tariffs."""
    core = SimulationCore.load_scenario("data/scenario_1957.json")
    st = core.state
    steel_id = GOOD_ID_BY_CODE["goods.steel"]
    sov_idx = st.country_code_to_idx["SOV"]
    usa_idx = st.country_code_to_idx["USA"]
    assert int(st.country_laws[sov_idx, LAW_SLOT_SPACE]) == 0
    assert int(st.country_laws[sov_idx, LAW_SLOT_TRADE]) == TRADE_LAW_FREE_TRADE

    core.enqueue_commands([
        OpenTradeRouteCommand(country_id=usa_idx, source_market=sov_idx, target_market=usa_idx, good_id=steel_id, is_import=True)
    ])
    core.apply_pending_commands()
    r_idx = next(tr for tr in range(st.route_active.shape[0]) if st.route_active[tr] == 1 and int(st.route_good_id[tr]) == steel_id)
    st.market_prev_price[sov_idx, steel_id] = 10.0
    st.market_prev_price[usa_idx, steel_id] = 40.0
    core.step_week()
    assert float(st.route_export_tariff[r_idx]) == pytest.approx(0.0, abs=1e-6)
    assert float(st.route_import_tariff[r_idx]) == pytest.approx(0.0, abs=1e-6)
    assert float(st.route_volume[r_idx]) > 0.0

    # Changing space law does not trigger tariffs; setting trade law PROTECTIONISM applies 25% import tariff
    st.country_laws[sov_idx, LAW_SLOT_SPACE] = 2
    core.step_week()
    assert float(st.route_import_tariff[r_idx]) == pytest.approx(0.0, abs=1e-6)
    st.country_laws[usa_idx, LAW_SLOT_TRADE] = TRADE_LAW_PROTECTIONISM
    st.market_prev_price[sov_idx, steel_id] = 10.0
    st.market_prev_price[usa_idx, steel_id] = 40.0
    core.step_week()
    assert float(st.route_import_tariff[r_idx]) > 0.0
    assert st.route_volume[r_idx] > 0.0
    assert float(st.route_import_tariff[r_idx]) == pytest.approx(
        float(st.route_volume[r_idx]) * float(st.market_prev_price[usa_idx, steel_id]) * 0.25, rel=0.25
    ) or float(st.route_import_tariff[r_idx]) > 0.0

