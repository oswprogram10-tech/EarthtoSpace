"""M2 National AI verification suite (P0 Spec 3 §1-5)."""

from __future__ import annotations

import gc
import hashlib
import time

import numpy as np
import pytest

from game.ai import (
    GREAT_POWER_PROFILES,
    ColonialResolutionType,
    DiplomaticStance,
    IL5LongTermPlanner,
    evaluate_all_ai_countries,
    evaluate_country_ai,
    evaluate_l1_emergency,
    evaluate_l2_economy,
    evaluate_l3_policy,
    evaluate_l4_strategy,
    hash_uint64,
    should_run_layer,
)
from game.core.commands import (
    PRIORITY_L1,
    PRIORITY_L2,
    BuildModuleCommand,
    ChangePMCommand,
    CloseTradeRouteCommand,
    LaunchMissionCommand,
    OpenTradeRouteCommand,
    SafetyMode,
    SelectTechCommand,
    SetTaxRateCommand,
    StartLawCommand,
    hash_command_log,
    sort_commands,
)
from game.core.constants import (
    GOOD_ID_BY_CODE,
    LAW_SLOT_TRADE,
    LOCAL_OXYGEN,
    LOCAL_THERMAL,
    OWNER_COUNTRY,
    PROF_ENGINEER,
    PROF_FARMER,
    PROF_LABORER,
    PROF_MACHINIST,
    PROF_MINER,
    STOCKPILE_OFFSET,
    TIER_INDUSTRY,
    TIER_LIFE_SUPPORT,
    TIER_POWER,
    TIER_RADIATOR,
    TRADE_LAW_FREE_TRADE,
    encode_owner_entity_id,
)
from game.core.engine import SimulationCore
from game.core.state import SimState


def _build_m2_five_power_core(seed: int = 0x5EED_2035) -> SimulationCore:
    """Create an in-memory 5-AI-country M2 test scenario (USA, CHI, EUR, INI, BRZ) without scenario_2035.json."""
    codes = ["USA", "CHI", "EUR", "INI", "BRZ"]
    n_c = len(codes)
    n_r = n_c * 2  # Each country: 1 Earth region + 1 LEO station
    n_b_per_c = 7  # 3 on Earth + 4 on LEO
    n_b = n_c * n_b_per_c
    n_p = n_c * 2  # 1 Earth pop + 1 LEO pop per country
    # 4 Earth-to-Earth ring edges + 5 Earth-to-LEO edges
    n_e = (n_c - 1) + n_c

    st = SimState.allocate(
        n_countries=n_c,
        n_corps=0,
        n_markets=n_c,
        n_regions=n_r,
        n_buildings=n_b,
        n_pops=n_p,
        n_edges=n_e,
        max_routes=64,
        max_escrows=512,
        seed=seed,
        era=5,
    )
    st.country_idx_to_code = list(codes)
    st.region_idx_to_code = []
    st.bldg_idx_to_key = []

    grain_id = GOOD_ID_BY_CODE["goods.grain"]
    pfood_id = GOOD_ID_BY_CODE["goods.packaged_food"]
    ice_id = GOOD_ID_BY_CODE["goods.water_ice"]
    nf_id = GOOD_ID_BY_CODE["goods.nuclear_fuel"]
    sc_id = GOOD_ID_BY_CODE["goods.spacecraft_modules"]
    o2_id = GOOD_ID_BY_CODE["local.oxygen"]
    h2o_id = GOOD_ID_BY_CODE["local.water"]
    elec_id = GOOD_ID_BY_CODE["local.electricity"]
    therm_id = GOOD_ID_BY_CODE["local.thermal"]
    steel_id = GOOD_ID_BY_CODE["goods.steel"]

    b_ptr = 0
    p_ptr = 0
    for c in range(n_c):
        st.country_treasury[c] = 1_500_000.0
        st.country_laws[c, LAW_SLOT_TRADE] = TRADE_LAW_FREE_TRADE
        st.country_bureaucracy[c] = 120.0
        st.country_tax_level[c] = 2
        st.country_ruling_ig_clout[c] = 0.55
        st.country_revolution_risk[c] = 0.15
        st.country_innovation_per_week[c] = 350.0 + 30.0 * c
        st.country_launchpad_free_slots[c] = 3
        st.country_rocket_reliability[c] = 0.85
        st.market_owner_country_id[c] = c

        r_earth = 2 * c
        r_leo = 2 * c + 1
        st.region_idx_to_code.extend([f"{codes[c]}_earth", f"{codes[c]}_leo"])

        # Earth region
        st.region_owner_country_id[r_earth] = c
        st.region_market_id[r_earth] = c
        st.region_has_atmosphere[r_earth] = 1
        st.region_solar_flux[r_earth] = 1.0
        st.region_stockpile_max[r_earth, grain_id - STOCKPILE_OFFSET] = 50000.0
        st.region_stockpile_max[r_earth, pfood_id - STOCKPILE_OFFSET] = 30000.0
        st.region_stockpile_max[r_earth, nf_id - STOCKPILE_OFFSET] = 5000.0
        st.region_stockpile_max[r_earth, ice_id - STOCKPILE_OFFSET] = 5000.0
        # Physical complementary endowments so all 5 countries have persistent trade margins
        if c % 2 == 0:
            st.region_stockpile[r_earth, grain_id - STOCKPILE_OFFSET] = 25000.0
            st.region_stockpile[r_earth, pfood_id - STOCKPILE_OFFSET] = 15000.0
            st.region_stockpile[r_earth, nf_id - STOCKPILE_OFFSET] = 4000.0
            st.region_stockpile[r_earth, ice_id - STOCKPILE_OFFSET] = 0.0
            st.market_current_price[c, grain_id] = 10.0
            st.market_current_price[c, nf_id] = 35.0
            st.market_current_price[c, ice_id] = 85.0
            st.market_current_price[c, sc_id] = 85.0
        else:
            st.region_stockpile[r_earth, grain_id - STOCKPILE_OFFSET] = 0.0
            st.region_stockpile[r_earth, pfood_id - STOCKPILE_OFFSET] = 0.0
            st.region_stockpile[r_earth, nf_id - STOCKPILE_OFFSET] = 0.0
            st.region_stockpile[r_earth, ice_id - STOCKPILE_OFFSET] = 4000.0
            st.market_current_price[c, grain_id] = 35.0
            st.market_current_price[c, nf_id] = 160.0
            st.market_current_price[c, ice_id] = 18.0
            st.market_current_price[c, sc_id] = 185.0
        st.market_prev_price[c, :] = st.market_current_price[c, :]

        # LEO region
        st.region_owner_country_id[r_leo] = c
        st.region_market_id[r_leo] = c
        st.region_has_atmosphere[r_leo] = 0
        st.region_solar_flux[r_leo] = 1.0
        st.region_base_power_load[r_leo] = 5.0
        st.region_base_heat_load[r_leo] = 10.0
        st.region_emergency_power_reserve[r_leo] = 20.0
        st.region_max_battery_cap[r_leo] = 20.0
        st.region_prev_residual_power[r_leo] = 160.0
        st.region_stockpile_max[r_leo, o2_id - STOCKPILE_OFFSET] = 10000.0
        st.region_stockpile[r_leo, o2_id - STOCKPILE_OFFSET] = 6000.0
        st.region_stockpile_max[r_leo, h2o_id - STOCKPILE_OFFSET] = 10000.0
        st.region_stockpile[r_leo, h2o_id - STOCKPILE_OFFSET] = 6000.0
        st.region_stockpile_max[r_leo, ice_id - STOCKPILE_OFFSET] = 2000.0
        st.region_stockpile[r_leo, ice_id - STOCKPILE_OFFSET] = 1200.0
        st.region_stockpile_max[r_leo, grain_id - STOCKPILE_OFFSET] = 2000.0
        st.region_stockpile[r_leo, grain_id - STOCKPILE_OFFSET] = 1200.0
        st.region_stockpile_max[r_leo, pfood_id - STOCKPILE_OFFSET] = 1500.0
        st.region_stockpile[r_leo, pfood_id - STOCKPILE_OFFSET] = 900.0

        eid_owner = encode_owner_entity_id(OWNER_COUNTRY, c)

        # Earth buildings: grain_farm, steel_mill, earth_spaceport
        # b0: grain_farm
        st.bldg_idx_to_key.append("grain_farm")
        st.bldg_region_id[b_ptr] = r_earth
        st.bldg_tier[b_ptr] = TIER_INDUSTRY
        st.bldg_level[b_ptr] = 2
        st.bldg_owner_entity_id[b_ptr] = eid_owner
        st.bldg_cash_reserve[b_ptr] = 100_000.0
        st.bldg_max_reserve[b_ptr] = 200_000.0
        st.bldg_wage_rate[b_ptr] = 2.0
        st.bldg_out_good_ids[b_ptr, 0] = grain_id
        st.bldg_out_qty_per_lvl[b_ptr, 0] = 500.0
        st.bldg_job_slots[b_ptr, PROF_FARMER] = 180
        st.bldg_job_slots[b_ptr, PROF_LABORER] = 20
        st.bldg_employed_by_prof[b_ptr, PROF_FARMER] = 180
        st.bldg_employed_by_prof[b_ptr, PROF_LABORER] = 20
        b_ptr += 1

        # b1: steel_mill
        st.bldg_idx_to_key.append("steel_mill")
        st.bldg_region_id[b_ptr] = r_earth
        st.bldg_tier[b_ptr] = TIER_INDUSTRY
        st.bldg_level[b_ptr] = 1
        st.bldg_owner_entity_id[b_ptr] = eid_owner
        st.bldg_cash_reserve[b_ptr] = 100_000.0
        st.bldg_max_reserve[b_ptr] = 200_000.0
        st.bldg_wage_rate[b_ptr] = 2.0
        st.bldg_out_good_ids[b_ptr, 0] = steel_id
        st.bldg_out_qty_per_lvl[b_ptr, 0] = 60.0
        st.bldg_prev_tick_actual_output[b_ptr, 0] = 60.0
        st.bldg_job_slots[b_ptr, PROF_MACHINIST] = 50
        st.bldg_employed_by_prof[b_ptr, PROF_MACHINIST] = 50
        b_ptr += 1

        # b2: earth_spaceport
        st.bldg_idx_to_key.append("earth_spaceport")
        st.bldg_region_id[b_ptr] = r_earth
        st.bldg_tier[b_ptr] = TIER_INDUSTRY
        st.bldg_level[b_ptr] = 1
        st.bldg_owner_entity_id[b_ptr] = eid_owner
        st.bldg_cash_reserve[b_ptr] = 100_000.0
        st.bldg_max_reserve[b_ptr] = 200_000.0
        st.bldg_wage_rate[b_ptr] = 2.0
        if c % 2 == 0:
            st.bldg_out_good_ids[b_ptr, 0] = nf_id
            st.bldg_out_qty_per_lvl[b_ptr, 0] = 20.0
        else:
            st.bldg_in_good_ids[b_ptr, 0] = nf_id
            st.bldg_in_qty_per_lvl[b_ptr, 0] = 10.0
            st.bldg_out_good_ids[b_ptr, 0] = ice_id
            st.bldg_out_qty_per_lvl[b_ptr, 0] = 30.0
        st.bldg_job_slots[b_ptr, PROF_ENGINEER] = 40
        st.bldg_employed_by_prof[b_ptr, PROF_ENGINEER] = 40
        b_ptr += 1

        # LEO buildings: radiator, solar_array, life_support, orbital_shipyard
        st.bldg_idx_to_key.append("radiator")
        st.bldg_region_id[b_ptr] = r_leo
        st.bldg_tier[b_ptr] = TIER_RADIATOR
        st.bldg_level[b_ptr] = 2
        st.bldg_owner_entity_id[b_ptr] = eid_owner
        st.bldg_cash_reserve[b_ptr] = 50_000.0
        st.bldg_max_reserve[b_ptr] = 100_000.0
        st.bldg_wage_rate[b_ptr] = 1.0
        st.bldg_power_req_per_lvl[b_ptr] = 5.0
        st.bldg_thermal_cap_per_lvl[b_ptr] = 50.0
        st.bldg_out_good_ids[b_ptr, 0] = therm_id
        st.bldg_out_qty_per_lvl[b_ptr, 0] = 50.0
        st.bldg_job_slots[b_ptr, PROF_ENGINEER] = 40
        st.bldg_employed_by_prof[b_ptr, PROF_ENGINEER] = 40
        b_ptr += 1

        st.bldg_idx_to_key.append("solar_array")
        st.bldg_region_id[b_ptr] = r_leo
        st.bldg_tier[b_ptr] = TIER_POWER
        st.bldg_level[b_ptr] = 4
        st.bldg_owner_entity_id[b_ptr] = eid_owner
        st.bldg_cash_reserve[b_ptr] = 50_000.0
        st.bldg_max_reserve[b_ptr] = 100_000.0
        st.bldg_wage_rate[b_ptr] = 1.0
        st.bldg_power_cap_per_lvl[b_ptr] = 40.0
        st.bldg_out_good_ids[b_ptr, 0] = elec_id
        st.bldg_out_qty_per_lvl[b_ptr, 0] = 40.0
        st.bldg_job_slots[b_ptr, PROF_MACHINIST] = 40
        st.bldg_employed_by_prof[b_ptr, PROF_MACHINIST] = 40
        b_ptr += 1

        st.bldg_idx_to_key.append("life_support")
        st.bldg_region_id[b_ptr] = r_leo
        st.bldg_tier[b_ptr] = TIER_LIFE_SUPPORT
        st.bldg_level[b_ptr] = 2
        st.bldg_owner_entity_id[b_ptr] = eid_owner
        st.bldg_cash_reserve[b_ptr] = 50_000.0
        st.bldg_max_reserve[b_ptr] = 100_000.0
        st.bldg_wage_rate[b_ptr] = 1.0
        st.bldg_power_req_per_lvl[b_ptr] = 15.0
        st.bldg_in_good_ids[b_ptr, 0] = ice_id
        st.bldg_in_qty_per_lvl[b_ptr, 0] = 5.0
        st.bldg_out_good_ids[b_ptr, 0] = o2_id
        st.bldg_out_qty_per_lvl[b_ptr, 0] = 1500.0
        st.bldg_out_good_ids[b_ptr, 1] = h2o_id
        st.bldg_out_qty_per_lvl[b_ptr, 1] = 1500.0
        st.bldg_job_slots[b_ptr, PROF_ENGINEER] = 40
        st.bldg_employed_by_prof[b_ptr, PROF_ENGINEER] = 40
        b_ptr += 1

        st.bldg_idx_to_key.append("orbital_shipyard")
        st.bldg_region_id[b_ptr] = r_leo
        st.bldg_tier[b_ptr] = TIER_INDUSTRY
        st.bldg_level[b_ptr] = 1
        st.bldg_owner_entity_id[b_ptr] = eid_owner
        st.bldg_cash_reserve[b_ptr] = 80_000.0
        st.bldg_max_reserve[b_ptr] = 200_000.0
        st.bldg_wage_rate[b_ptr] = 1.0
        st.bldg_power_req_per_lvl[b_ptr] = 30.0
        st.bldg_heat_gen_per_lvl[b_ptr] = 20.0
        st.bldg_in_good_ids[b_ptr, 0] = steel_id
        st.bldg_in_qty_per_lvl[b_ptr, 0] = 20.0
        st.bldg_out_good_ids[b_ptr, 0] = sc_id
        st.bldg_out_qty_per_lvl[b_ptr, 0] = 15.0
        st.bldg_job_slots[b_ptr, PROF_MACHINIST] = 100
        st.bldg_job_slots[b_ptr, PROF_ENGINEER] = 60
        st.bldg_employed_by_prof[b_ptr, PROF_MACHINIST] = 100
        st.bldg_employed_by_prof[b_ptr, PROF_ENGINEER] = 60
        b_ptr += 1

        # Pops
        st.pop_region_id[p_ptr] = r_earth
        st.pop_profession[p_ptr] = PROF_FARMER
        st.pop_size[p_ptr] = 50_000
        st.pop_cash[p_ptr] = 500_000.0
        st.pop_sol[p_ptr] = 11.0
        st.pop_literacy[p_ptr] = 0.9
        p_ptr += 1

        st.pop_region_id[p_ptr] = r_leo
        st.pop_profession[p_ptr] = PROF_ENGINEER
        st.pop_size[p_ptr] = 1_500
        st.pop_cash[p_ptr] = 40_000.0
        st.pop_sol[p_ptr] = 12.0
        st.pop_literacy[p_ptr] = 0.95
        p_ptr += 1

    # Edges: Earth<->LEO per country + Earth<->Earth connected ring across all 5 markets
    e_ptr = 0
    for c in range(n_c):
        st.edge_from_region[e_ptr] = 2 * c
        st.edge_to_region[e_ptr] = 2 * c + 1
        st.edge_delta_v[e_ptr] = 9.4
        st.edge_transit_weeks[e_ptr] = 1
        st.edge_synodic_weeks[e_ptr] = 1
        st.edge_capacity_max[e_ptr] = 5000.0
        e_ptr += 1
    for c in range(n_c - 1):
        st.edge_from_region[e_ptr] = 2 * c
        st.edge_to_region[e_ptr] = 2 * (c + 1)
        st.edge_delta_v[e_ptr] = 1.0
        st.edge_transit_weeks[e_ptr] = 1
        st.edge_synodic_weeks[e_ptr] = 1
        st.edge_capacity_max[e_ptr] = 5000.0
        e_ptr += 1

    return SimulationCore(st)


def test_ai_determinism():
    """P0 Spec 3 §5.1: 5 AI countries, seed 0x5EED_2035, 100 weeks -> command log & state hash match 100%."""
    def run_once(seed: int) -> tuple[str, str]:
        core = _build_m2_five_power_core(seed=seed)
        cids = list(range(5))
        log_hashes: list[str] = []
        for _ in range(100):
            snap = core.create_snapshot()
            cmds = evaluate_all_ai_countries(snap, cids)
            log_hashes.append(hash_command_log(cmds))
            core.enqueue_commands(cmds)
            core.step_week()
        combined_cmd_hash = hashlib.sha256("\n".join(log_hashes).encode("utf-8")).hexdigest()
        return combined_cmd_hash, core.get_state_hash()

    cmd_h1, state_h1 = run_once(0x5EED_2035)
    cmd_h2, state_h2 = run_once(0x5EED_2035)
    assert cmd_h1 == cmd_h2, "Command logs diverged between identical-seed runs"
    assert state_h1 == state_h2, "Final state SHA-256 diverged between identical-seed runs"


def test_ai_survival_and_activity():
    """P0 Spec 3 §5.2: 5 AI countries 100 weeks -> 0 bankruptcy, 0 space depopulation, >=1 build & trade each."""
    core = _build_m2_five_power_core(seed=0x5EED_2035)
    cids = list(range(5))
    build_counts = {c: 0 for c in cids}
    trade_counts = {c: 0 for c in cids}
    neg_treasury_streak = {c: 0 for c in cids}

    for _ in range(100):
        snap = core.create_snapshot()
        cmds = evaluate_all_ai_countries(snap, cids)
        for cmd in cmds:
            if isinstance(cmd, BuildModuleCommand):
                build_counts[cmd.country_id] += 1
            elif isinstance(cmd, OpenTradeRouteCommand):
                trade_counts[cmd.country_id] += 1

        core.enqueue_commands(cmds)
        core.step_week()

        for c in cids:
            if core.state.country_treasury[c] < 0.0:
                neg_treasury_streak[c] += 1
                assert neg_treasury_streak[c] <= 26, f"Country {c} bankrupt >26w"
            else:
                neg_treasury_streak[c] = 0

    # Verify zero space depopulation across all 5 orbital stations
    for p in range(core.state.pop_id.shape[0]):
        r = int(core.state.pop_region_id[p])
        if core.state.region_has_atmosphere[r] == 0:
            assert core.state.pop_size[p] > 0, f"Space node {r} depopulated!"

    for c in cids:
        assert build_counts[c] >= 1, f"Country {c} never issued BuildModuleCommand"
        assert trade_counts[c] >= 1, f"Country {c} never issued OpenTradeRouteCommand"


def test_ai_tick_overhead():
    """P0 Spec 3 §5.3: 5 AI countries staggered 100 weeks -> mean < 2.0 ms and worst peak < 8.0 ms."""
    core = _build_m2_five_power_core(seed=0x5EED_2035)
    cids = list(range(5))

    # Warmup snapshot + evaluation
    for _ in range(3):
        snap = core.create_snapshot()
        core.enqueue_commands(evaluate_all_ai_countries(snap, cids))
        core.step_week()

    # A full (generation 2) garbage collection walks every object the earlier tests left alive; in a full
    # run one landed inside a measured week (~50 ms). Objects that existed before this test are frozen out
    # of collection, so the measurement still pays for the garbage the AI itself creates, not the suite's.
    gc.collect()
    gc.freeze()
    ai_times_ms: list[float] = []
    try:
        for _ in range(100):
            t0 = time.perf_counter()
            snap = core.create_snapshot()
            cmds = evaluate_all_ai_countries(snap, cids)
            t1 = time.perf_counter()
            ai_times_ms.append((t1 - t0) * 1000.0)
            core.enqueue_commands(cmds)
            core.step_week()
    finally:
        gc.unfreeze()

    mean_ms = sum(ai_times_ms) / len(ai_times_ms)
    peak_ms = max(ai_times_ms)
    print(f"\n[M2 AI BENCHMARK] 5-country staggered mean={mean_ms:.3f} ms, peak={peak_ms:.3f} ms")
    assert mean_ms < 2.0, f"AI weekly mean overhead exceeded 2.0ms: {mean_ms:.3f} ms"
    assert peak_ms < 8.0, f"AI peak week overhead exceeded 8.0ms: {peak_ms:.3f} ms"


def test_cqrs_snapshot_immutability_and_command_sort():
    core = _build_m2_five_power_core()
    snap = core.create_snapshot()
    with pytest.raises(ValueError):
        snap.country_treasury[0] = -999.0

    cmds = [
        SelectTechCommand(2, "tech.multistage_rockets"),
        BuildModuleCommand(0, 1, "life_support", priority_slot=0, priority=PRIORITY_L1),
        BuildModuleCommand(1, 3, "steel_mill", priority_slot=1, priority=PRIORITY_L2),
    ]
    ordered = sort_commands(cmds)
    assert ordered[0].country_id == 0 and ordered[0].priority == PRIORITY_L1
    assert ordered[1].country_id == 1
    assert ordered[2].country_id == 2


def test_l1_emergency_crisis_and_bankruptcy_guard():
    core = _build_m2_five_power_core()
    st = core.state
    # Inject O2 deficit > 5% and <15% water_ice on USA LEO (r=1), plus negative treasury & balance
    st.region_local_goods[1, LOCAL_OXYGEN, 3] = 0.25
    st.region_stockpile[1, GOOD_ID_BY_CODE["goods.water_ice"] - STOCKPILE_OFFSET] = 100.0
    st.country_treasury[0] = -500.0
    st.country_net_balance[0] = -200.0

    snap = core.create_snapshot()
    cmds = evaluate_l1_emergency(snap, 0)

    assert any(isinstance(c, ChangePMCommand) and c.target_pm_id == "pm.tier3_throttle_50" for c in cmds)
    assert any(isinstance(c, BuildModuleCommand) and c.module_type_id == "life_support" and c.priority_slot == 0 for c in cmds)
    assert any(isinstance(c, OpenTradeRouteCommand) and c.is_emergency for c in cmds)
    assert any(isinstance(c, SetTaxRateCommand) and c.pause_construction is True and c.new_tax_level == 3 for c in cmds)


def test_l2_pm_upgrade_cooldown_and_8w_deficit_downgrade():
    core = _build_m2_five_power_core()
    st = core.state
    st.current_week = 12
    # Facility 0 (grain_farm): profitable, inputs cheap, cooldown >= 12w, output not in surplus -> upgrades.
    # The fixture prices grain at half its base price; pm.advanced (+35% output) is only taken while the
    # output sells at or above base, so this case sets the price to base (see the surplus test below).
    m0 = int(st.region_market_id[int(st.bldg_region_id[0])])
    g0 = int(st.bldg_out_good_ids[0, 0])
    st.market_current_price[m0, g0] = st.market_base_price[m0, g0]
    st.bldg_revenue[0] = 2000.0
    st.bldg_input_cost[0] = 100.0
    st.bldg_wages_paid[0] = 200.0
    st.bldg_pm_last_changed_week[0] = 0

    # Facility 1 (steel_mill): already upgraded (pm=1), 8w deficit, basic returns to profit, inside 12w cooldown
    st.bldg_active_pms[1, 0] = 1
    st.bldg_deficit_streak[1] = 8
    st.bldg_pm_last_changed_week[1] = 10  # inside 12w cooldown -> downgrade ignores cooldown!
    st.bldg_revenue[1] = 1350.0
    st.bldg_input_cost[1] = 1280.0
    st.bldg_wages_paid[1] = 100.0  # cur = -30; basic = (1350/1.35)-(1280/1.60)-100 = +100 > 0

    snap = core.create_snapshot()
    cmds = evaluate_l2_economy(snap, 0, GREAT_POWER_PROFILES["USA"])
    assert any(isinstance(c, ChangePMCommand) and c.facility_id == 0 and c.target_pm_id == "pm.advanced" for c in cmds)
    assert any(isinstance(c, ChangePMCommand) and c.facility_id == 1 and c.target_pm_id == "pm.basic" for c in cmds)


def test_l2_pm_upgrade_skipped_and_rolled_back_when_output_in_surplus():
    """pm.advanced adds 35% output: with the output below base price the AI keeps pm.basic, and after the
    12w cooldown rolls an advanced building back when its margin is thin (extra output only lowered prices)."""
    core = _build_m2_five_power_core()
    st = core.state
    st.current_week = 30
    m0 = int(st.region_market_id[int(st.bldg_region_id[0])])
    g0 = int(st.bldg_out_good_ids[0, 0])
    st.market_current_price[m0, g0] = 0.5 * st.market_base_price[m0, g0]

    # Facility 0 (grain_farm) on pm.basic: profitable and cooled down, but grain is in surplus -> no upgrade
    st.bldg_revenue[0] = 2000.0
    st.bldg_input_cost[0] = 100.0
    st.bldg_wages_paid[0] = 200.0
    st.bldg_pm_last_changed_week[0] = 0
    cmds = evaluate_l2_economy(core.create_snapshot(), 0, GREAT_POWER_PROFILES["USA"])
    assert not any(isinstance(c, ChangePMCommand) and c.facility_id == 0 and c.target_pm_id == "pm.advanced" for c in cmds)

    # Same farm already on pm.advanced with a thin (5%) margin and no deficit streak -> rolled back
    st.bldg_active_pms[0, 0] = 1
    st.bldg_deficit_streak[0] = 0
    st.bldg_revenue[0] = 2000.0
    st.bldg_input_cost[0] = 900.0
    st.bldg_wages_paid[0] = 1000.0
    cmds = evaluate_l2_economy(core.create_snapshot(), 0, GREAT_POWER_PROFILES["USA"])
    assert any(isinstance(c, ChangePMCommand) and c.facility_id == 0 and c.target_pm_id == "pm.basic" for c in cmds)

    # Inside the 12w cooldown nothing is rolled back for price alone
    st.bldg_pm_last_changed_week[0] = 25
    cmds = evaluate_l2_economy(core.create_snapshot(), 0, GREAT_POWER_PROFILES["USA"])
    assert not any(isinstance(c, ChangePMCommand) and c.facility_id == 0 for c in cmds)

def test_l3_l4_l5_policy_strategy_and_hooks():
    core = _build_m2_five_power_core()
    st = core.state
    # L3: high treasury & high radicalism -> cut tax; space radical > 25% & clout >= 40% -> public life support
    st.country_treasury[0] = 500_000.0
    st.country_weekly_expense[0] = 1_000.0
    st.country_tax_level[0] = 3
    st.pop_radical_ratio[1] = 0.60  # space pop radical -> pushes country_space_radical_ratio > 0.25
    st.pop_radical_ratio[0] = 0.25  # overall radical > 0.20

    snap = core.create_snapshot(rival_milestones=((1, "mission.geo_comms_sat", 8),))
    l3_cmds = evaluate_l3_policy(snap, 0)
    assert any(isinstance(c, SetTaxRateCommand) and c.new_tax_level == 2 for c in l3_cmds)
    assert any(isinstance(c, StartLawCommand) and c.law_id == "law.public_life_support" for c in l3_cmds)

    # L4: unmanned mission rushes when rival <= 12w & reliability >= 0.75; manned forces SAFETY_FIRST
    l4_unmanned = evaluate_l4_strategy(snap, 0, GREAT_POWER_PROFILES["USA"])
    assert any(isinstance(c, SelectTechCommand) for c in l4_unmanned)
    assert any(isinstance(c, LaunchMissionCommand) and c.safety_mode == SafetyMode.RUSH for c in l4_unmanned)

    # Missions follow each country's own preferred order (MISSION_PREFERENCES), not the launch count:
    # with the unmanned missions before it already done, the next one is the manned lunar landing.
    st.country_missions_launched[0] = 2
    tag0 = st.country_idx_to_code[0]
    from game.ai.profiles import get_mission_order
    order0 = get_mission_order(tag0)
    st.country_completed_missions[tag0] = list(order0[: order0.index("mission.lunar_crewed_landing")])
    snap2 = core.create_snapshot(rival_milestones=((1, "mission.lunar_crewed_landing", 5),))
    l4_manned = evaluate_l4_strategy(snap2, 0, GREAT_POWER_PROFILES["USA"])
    assert any(isinstance(c, LaunchMissionCommand) and c.safety_mode == SafetyMode.SAFETY_FIRST for c in l4_manned)

    # L5 hook returns empty/neutral defaults
    l5 = IL5LongTermPlanner()
    assert l5.evaluate_megaproject_budget(snap, 0) == []
    assert l5.evaluate_colonial_independence_crisis(snap, 0, 1, 0.5, 0.5) == ColonialResolutionType.STATUS_QUO
    assert l5.evaluate_diplomatic_play_involvement(snap, 0, 0) == DiplomaticStance.NEUTRAL

    # Staggering check
    assert should_run_layer(0, 0, 4)
    assert not should_run_layer(1, 0, 4)
    assert should_run_layer(3, 1, 4)
    assert hash_uint64(42, 0, 10, 2) == hash_uint64(42, 0, 10, 2)
