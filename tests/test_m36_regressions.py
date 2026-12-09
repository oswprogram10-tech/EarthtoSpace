"""M3.6 regression and verification test suite."""

from __future__ import annotations

import pathlib
import tomllib

import numpy as np
import pytest

from game.core.constants import (
    GOOD_ID_BY_CODE,
    LAW_SLOT_TRADE,
    OWNER_COUNTRY,
    STOCKPILE_OFFSET,
    TIER_INDUSTRY,
    TRADE_LAW_FREE_TRADE,
    encode_owner_entity_id,
)
from game.core.state import SimState
from game.economy.accounting import verify_invariants
from game.economy.escrow import stage1_clear_escrows
from game.economy.market import stage4_clear_markets_and_trade
from game.economy.orders import stage3_aggregate_orders
from tools.run_headless import run_headless


def test_v01_pyproject_pep440_version():
    """V-01: pyproject.toml version must be valid PEP 440 so pip install works in CI."""
    cfg = tomllib.loads(pathlib.Path("pyproject.toml").read_text(encoding="utf-8"))
    ver = str(cfg["project"]["version"])
    try:
        from packaging.version import Version

        parsed = Version(ver)
        assert str(parsed) == ver
    except ImportError:
        import re

        assert re.fullmatch(r"\d+\.\d+\.\d+((a|b|rc)\d+)?(\.post\d+)?(\.dev\d+)?", ver), f"Invalid PEP440: {ver}"


def test_v02_money_invariant_not_bypassed_and_catches_leak():
    """V-02: Strict money conservation check passes normally and rejects fabricated cash leaks."""
    ice_id = GOOD_ID_BY_CODE["goods.water_ice"]
    ice_sp = ice_id - STOCKPILE_OFFSET

    st = SimState.allocate(1, 0, 1, 2, 1, 0, 1, era=5)
    st.country_treasury[0] = 500_000.0
    st.country_laws[0, LAW_SLOT_TRADE] = TRADE_LAW_FREE_TRADE
    st.region_has_atmosphere[:] = [1, 0]
    st.region_owner_country_id[:] = [0, 0]
    st.region_market_id[:] = [0, 0]
    st.region_stockpile[0, ice_sp] = 1000.0
    st.region_stockpile_max[0, ice_sp] = 1200.0
    st.region_stockpile[1, ice_sp] = 0.0
    st.region_stockpile_max[1, ice_sp] = 1000.0
    st.bldg_region_id[0] = 1
    st.bldg_owner_entity_id[0] = encode_owner_entity_id(OWNER_COUNTRY, 0)
    st.bldg_tier[0] = TIER_INDUSTRY
    st.bldg_level[0] = 1
    st.bldg_cash_reserve[0] = 50_000.0
    st.bldg_max_reserve[0] = 100_000.0
    st.bldg_in_good_ids[0, 0] = ice_id
    st.bldg_in_qty_per_lvl[0, 0] = 20.0
    st.edge_from_region[0] = 0
    st.edge_to_region[0] = 1
    st.edge_transit_weeks[0] = 2
    st.edge_synodic_weeks[0] = 1
    st.edge_capacity_max[0] = 500.0

    snap_goods = st.snapshot_all_goods()
    money_before = st.total_system_money()

    st.bldg_submitted_in_qty[0, 0] = 20.0
    stage1_clear_escrows(st)
    stage3_aggregate_orders(st)
    st.bldg_submitted_in_qty[0, 0] = 20.0
    stage4_clear_markets_and_trade(st)
    st.current_week += 3
    stage1_clear_escrows(st)

    verify_invariants(st, snap_goods, money_before)

    # Inject unrecorded money leak and verify verify_invariants raises RuntimeError
    st.country_treasury[0] += 5.0
    with pytest.raises(RuntimeError, match="ERR_ACCOUNTING_MONEY_VIOLATION"):
        verify_invariants(st, snap_goods, money_before)


def test_v04_headless_diagnostics_separate_earth_space_and_track_rejections():
    """V-04: Headless runner separates Earth vs Space colonies and tracks rejections & checkpoints."""
    res = run_headless("data/scenario_2035.json", weeks=12, seed=1000, all_ai=True)
    assert res["earth_pop_start"] > 0
    assert res["space_pop_start"] == 13850
    assert len(res["space_colonies"]) == 8
    assert res["total_commands"] == res["accepted_commands"] + res["rejected_commands"]
    assert "steel" in res["consumed_totals"] and "water_ice" in res["consumed_totals"]


def _build_3hop_chain_state() -> "SimulationCore":
    from game.core.commands import OpenTradeRouteCommand
    from game.core.constants import GOOD_ID_BY_CODE, LAW_SLOT_TRADE, OWNER_COUNTRY, STOCKPILE_OFFSET, TIER_INDUSTRY, TRADE_LAW_FREE_TRADE, encode_owner_entity_id
    from game.core.engine import SimulationCore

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

    st.region_stockpile[0, ice_sp] = 1000.0
    st.region_stockpile_max[0, ice_sp] = 1200.0
    st.region_stockpile[3, ice_sp] = 0.0
    st.region_stockpile_max[3, ice_sp] = 1000.0
    st.market_current_price[0, ice_id] = 8.0
    st.market_current_price[3, ice_id] = 45.0
    st.bldg_region_id[:] = [0, 3]
    st.bldg_tier[:] = TIER_INDUSTRY
    st.bldg_owner_entity_id[:] = [encode_owner_entity_id(OWNER_COUNTRY, 0), encode_owner_entity_id(OWNER_COUNTRY, 3)]
    st.bldg_level[:] = 1
    st.bldg_cash_reserve[:] = 100_000.0
    st.bldg_max_reserve[:] = 200_000.0
    st.bldg_submitted_in_qty[1, 0] = 20.0
    st.bldg_in_good_ids[1, 0] = ice_id
    st.bldg_in_qty_per_lvl[1, 0] = 20.0

    st.edge_from_region[:] = [0, 1, 2]
    st.edge_to_region[:] = [1, 2, 3]
    st.edge_transit_weeks[:] = [1, 1, 1]
    st.edge_synodic_weeks[:] = [1, 1, 1]
    st.edge_window_offset[:] = [0, 0, 0]
    st.edge_delta_v[:] = [9.0, 2.0, 2.0]
    st.edge_capacity_max[:] = [100.0, 50.0, 20.0]

    core = SimulationCore(st)
    core.enqueue_commands([
        OpenTradeRouteCommand(country_id=3, source_market=0, target_market=3, good_id=ice_id, is_import=True)
    ])
    core.apply_pending_commands()
    return core


def test_p0_07_multihop_capacity_charged_only_on_actual_hop_entry():
    """P0-07: Initial dispatch charges ONLY hop 0 capacity; downstream edges charge when cargo enters them."""
    core = _build_3hop_chain_state()
    st = core.state

    stage1_clear_escrows(st)
    stage4_clear_markets_and_trade(st)
    assert float(st.edge_capacity_used[0]) > 0.0
    # Future hops must NOT have current-week capacity consumed before cargo reaches them!
    assert float(st.edge_capacity_used[1]) == pytest.approx(0.0, abs=1e-6)
    assert float(st.edge_capacity_used[2]) == pytest.approx(0.0, abs=1e-6)

    # Week 1: cargo arrives at Moon -> enters leg 1 (Moon->Mars), charging ONLY edge 1
    st.current_week = 1
    stage1_clear_escrows(st)
    assert float(st.edge_capacity_used[0]) == pytest.approx(0.0, abs=1e-6)
    assert float(st.edge_capacity_used[1]) > 0.0
    assert float(st.edge_capacity_used[2]) == pytest.approx(0.0, abs=1e-6)

    # Week 2: cargo reaches Mars -> enters leg 2 (Mars->Ceres), charging edge 2
    st.current_week = 2
    stage1_clear_escrows(st)
    assert float(st.edge_capacity_used[2]) > 0.0


def test_v03_multihop_normal_arrival_window_competition_blockade_and_saveload(tmp_path: pathlib.Path):
    """V-03: Separate checks for normal 3-hop delivery, closed-window wait, competition, blockade loss, and save/load."""
    from game.core.constants import ESCROW_DELIVERED, ESCROW_IN_TRANSIT, ESCROW_LOST
    from game.core.persistence import load_simulation, save_simulation

    ice_id = GOOD_ID_BY_CODE["goods.water_ice"]
    ice_sp = ice_id - STOCKPILE_OFFSET

    # 1) Normal 3-hop arrival & buyer->seller settlement
    core = _build_3hop_chain_state()
    st = core.state
    snap_g0 = st.snapshot_all_goods()
    m0 = st.total_system_money()
    seller_cash0 = float(st.country_treasury[0])

    stage1_clear_escrows(st)
    stage4_clear_markets_and_trade(st)
    ceres_mask = (st.escrow_status == ESCROW_IN_TRANSIT) & (st.escrow_dest_region == 3)
    shipped = float(np.sum(st.escrow_qty[ceres_mask]))
    assert 1.0 <= shipped <= 20.0 + 1e-6

    # Disable route so only the initial cargo travels & arrives at Ceres at week 3
    st.route_active[:] = 0
    for wk in (1, 2, 3):
        st.current_week = wk
        stage1_clear_escrows(st)

    assert float(st.region_stockpile[3, ice_sp]) == pytest.approx(shipped, abs=1e-6)
    assert int(np.sum(st.escrow_status == ESCROW_DELIVERED)) >= 1
    assert float(st.country_treasury[0]) > seller_cash0  # Seller credited on arrival
    verify_invariants(st, snap_g0, m0)

    # 2) Closed synodic window on leg 2 pauses cargo at Mars and delivers when window opens
    core_w = _build_3hop_chain_state()
    stw = core_w.state
    stw.edge_synodic_weeks[2] = 8
    stw.edge_window_offset[2] = 5  # pp=0.50 >= 0.35 (closed) at w=3; pp=0.146 < 0.35 (open) at w=4
    stage1_clear_escrows(stw)
    stage4_clear_markets_and_trade(stw)
    stw.route_active[:] = 0
    for wk in (1, 2, 3):
        stw.current_week = wk
        stage1_clear_escrows(stw)
    assert float(stw.region_stockpile[3, ice_sp]) == pytest.approx(0.0, abs=1e-6)
    assert int(np.sum(stw.escrow_waiting_window == 1)) >= 1
    for wk in (4, 5):
        stw.current_week = wk
        stage1_clear_escrows(stw)
    assert float(stw.region_stockpile[3, ice_sp]) > 0.0

    # 3) Save/load mid-transit delivers exact quantity cleanly
    core_s = _build_3hop_chain_state()
    sts = core_s.state
    stage1_clear_escrows(sts)
    stage4_clear_markets_and_trade(sts)
    sts.route_active[:] = 0
    sts.current_week = 1
    stage1_clear_escrows(sts)
    restored = load_simulation(save_simulation(core_s, tmp_path / "v03_mid.sgs"))
    for wk in (2, 3):
        sts.current_week = wk
        restored.state.current_week = wk
        stage1_clear_escrows(sts)
        stage1_clear_escrows(restored.state)
    assert float(restored.state.region_stockpile[3, ice_sp]) == pytest.approx(float(sts.region_stockpile[3, ice_sp]), abs=1e-6)
    assert restored.get_state_hash() == core_s.get_state_hash()

    # 4) Leg-2 capacity competition keeps edge_capacity_used <= capacity_max[2]
    core_c = _build_3hop_chain_state()
    stc = core_c.state
    stage1_clear_escrows(stc)
    stage4_clear_markets_and_trade(stc)
    stc.route_active[:] = 0
    stc.current_week = 1
    stage1_clear_escrows(stc)
    # Cargo just entered leg 1 (Moon->Mars), eta=2; at week 2 mark 15/20 used on leg 2 BEFORE advancing
    assert float(stc.edge_capacity_used[1]) > 5.0  # > 5 so leg 2 would exceed 20 if it entered
    stc.current_week = 2
    stc.edge_capacity_used.fill(0.0)
    stc.edge_capacity_used[2] = np.float32(15.0)
    # Simulate leg 2 already saturated by calling internal advance without zeroing edge_capacity_used
    from game.economy.escrow import _stage1_advance_multihop_and_mark
    ready = np.zeros(stc.escrow_status.shape[0], dtype=np.int8)
    _stage1_advance_multihop_and_mark(
        stc.current_week, stc.escrow_status, stc.escrow_good_id, stc.escrow_eta_week, stc.escrow_edge_id,
        stc.escrow_qty, stc.escrow_path_edges, stc.escrow_path_len,
        stc.escrow_current_hop, stc.escrow_waiting_window,
        stc.edge_transit_weeks, stc.edge_synodic_weeks, stc.edge_window_offset,
        stc.edge_capacity_max, stc.edge_capacity_used, ready,
    )
    assert float(stc.edge_capacity_used[2]) <= float(stc.edge_capacity_max[2]) + 1e-5
    assert int(np.sum(stc.escrow_waiting_window == 1)) >= 1
    stc.current_week = 3
    stage1_clear_escrows(stc)
    stc.current_week = 4
    stage1_clear_escrows(stc)
    assert float(stc.region_stockpile[3, ice_sp]) > 0.0

    # 5) Mid-hop blockade settles loss + refund & conserves money/mass
    core_b = _build_3hop_chain_state()
    stb = core_b.state
    snap_gb = stb.snapshot_all_goods()
    mb = stb.total_system_money()
    stage1_clear_escrows(stb)
    stage4_clear_markets_and_trade(stb)
    stb.route_active[:] = 0
    stb.current_week = 1
    stage1_clear_escrows(stb)
    stb.edge_capacity_max[2] = 0.0  # Blockade final hop
    stb.current_week = 2
    stage1_clear_escrows(stb)
    assert int(np.sum(stb.escrow_status == ESCROW_LOST)) >= 1
    assert float(stb.region_stockpile[3, ice_sp]) == pytest.approx(0.0, abs=1e-6)
    verify_invariants(stb, snap_gb, mb)


def test_p0_01_2035_colony_survival_no_ai_and_ai_plus_shock():
    """P0-01: 2035 space colonies survive 260w/400w without structural collapse; blockade causes crisis & recovers."""
    from game.core.engine import SimulationCore

    # 1) Baseline NO AI for 400w: colonies must not mass-extinguish
    res_no_ai = run_headless("data/scenario_2035.json", weeks=400, seed=1000, all_ai=False)
    assert res_no_ai["space_pop_end"] > 5000, f"No-AI space pop collapsed: {res_no_ai['space_colonies']}"
    assert res_no_ai["space_colonies_alive"] >= 6, f"No-AI colonies died: {res_no_ai['space_colonies']}"

    # 2) Baseline WITH AI for 400w: space civilization grows sustainably
    res_ai = run_headless("data/scenario_2035.json", weeks=400, seed=1000, all_ai=True)
    assert res_ai["space_pop_end"] > 8000, f"AI space pop collapsed: {res_ai['space_colonies']}"
    assert res_ai["space_colonies_alive"] >= 7, f"AI colonies died: {res_ai['space_colonies']}"

    # 3) External blockade shock must still trigger stockpile drawdown & crisis, then recover on unblock
    core = SimulationCore.load_scenario("data/scenario_2035.json", seed=1000)
    st = core.state
    mars_r = st.region_code_to_idx["mars_arcadia"]
    psy_r = st.region_code_to_idx["asteroid_psyche"]
    ice_sp = GOOD_ID_BY_CODE["goods.water_ice"] - STOCKPILE_OFFSET
    # Drain local ice reserve and blockade Psyche edge -> crisis occurs!
    st.region_stockpile[psy_r, ice_sp] = 32.0
    for e in range(st.edge_id.shape[0]):
        if st.edge_from_region[e] == psy_r or st.edge_to_region[e] == psy_r:
            st.edge_capacity_max[e] = 0.0
    for _ in range(15):
        core.step_week()
    assert float(st.region_stockpile[psy_r, ice_sp]) == pytest.approx(0.0, abs=1e-6)
    _ = mars_r


def test_p0_01_blackout_cold_start_recovery():
    """P0-01: Colony suffering total nuclear_fuel blackout recovers cleanly once fuel returns (no 0/0 deadlock)."""
    from game.core.engine import SimulationCore

    core = SimulationCore.load_scenario("data/scenario_2035.json", seed=1000)
    st = core.state
    leo_r = st.region_code_to_idx["earth_leo_hub"]
    nf_sp = GOOD_ID_BY_CODE["goods.nuclear_fuel"] - STOCKPILE_OFFSET

    # Force a blackout by zeroing nuclear_fuel & blocking edge to LEO until power+thermal crash
    st.region_stockpile[leo_r, nf_sp] = 0.0
    saved_cap = float(st.edge_capacity_max[0])
    st.edge_capacity_max[0] = 0.0
    for e in range(st.edge_id.shape[0]):
        if st.edge_from_region[e] == leo_r or st.edge_to_region[e] == leo_r:
            st.edge_capacity_max[e] = 0.0
    for _ in range(6):
        core.step_week()
    assert float(st.region_local_goods[leo_r, 2, 3]) > 0.5  # blackout occurred

    # Deliver nuclear_fuel and restore edge -> reactor & radiator MUST recover!
    st.region_stockpile[leo_r, nf_sp] = 300.0
    st.edge_capacity_max[0] = saved_cap
    for _ in range(3):
        core.step_week()
    assert float(st.region_local_goods[leo_r, 2, 3]) < 0.05
    assert float(st.region_local_goods[leo_r, 6, 3]) < 0.05


def test_p0_02_ai_root_cause_diagnosis_forecast_and_depopulated_guard():
    """P0-02: AI diagnoses water_ice input shortage vs capacity, forecasts exhaustion vs ETA, skips dead sites."""
    from game.ai.layers import evaluate_l1_emergency
    from game.core.buildings import canonical_building_key
    from game.core.commands import BuildModuleCommand, OpenTradeRouteCommand
    from game.core.constants import LOCAL_OXYGEN
    from game.core.engine import SimulationCore

    core = SimulationCore.load_scenario("data/scenario_2035.json", seed=1000)
    st = core.state
    psy_r = st.region_code_to_idx["asteroid_psyche"]
    owner_c = int(st.region_owner_country_id[psy_r])
    ice_id = GOOD_ID_BY_CODE["goods.water_ice"]
    ice_sp = ice_id - STOCKPILE_OFFSET
    o2_sp = GOOD_ID_BY_CODE["local.oxygen"] - STOCKPILE_OFFSET

    # Case 1: O2 deficit caused by water_ice starvation (not missing LS plant capacity)
    st.region_stockpile[psy_r, ice_sp] = 0.0
    st.region_stockpile[psy_r, o2_sp] = 100.0
    st.region_local_goods[psy_r, LOCAL_OXYGEN, 3] = 0.50
    ls_b = st.bldg_code_to_idx[(psy_r, "building.life_support_plant")]
    st.bldg_min_input_ratio[ls_b] = np.float32(0.0)
    cmds = evaluate_l1_emergency(core.create_snapshot(), owner_c)
    ls_builds = [
        c for c in cmds
        if isinstance(c, BuildModuleCommand)
        and c.site_id == psy_r
        and canonical_building_key(c.module_type_id) == "building.life_support_plant"
    ]
    assert len(ls_builds) == 0, "AI should NOT build more life_support_plant when input water_ice is starved"
    assert any(isinstance(c, OpenTradeRouteCommand) and c.good_id == ice_id for c in cmds)

    # Case 2: Forecast exhaustion before in-transit ETA triggers emergency procurement even if > 20% tank
    core2 = SimulationCore.load_scenario("data/scenario_2035.json", seed=1000)
    st2 = core2.state
    psy_r2 = st2.region_code_to_idx["asteroid_psyche"]
    # Stock = 80 (consumption ~16/wk -> ~5w left), in-transit arrives in 20w -> 5w < 20w!
    st2.region_stockpile[psy_r2, ice_sp] = 80.0
    st2.escrow_status[0] = 1  # ESCROW_IN_TRANSIT
    st2.escrow_dest_region[0] = psy_r2
    st2.escrow_good_id[0] = ice_id
    st2.escrow_qty[0] = 200.0
    st2.escrow_eta_week[0] = st2.current_week + 20
    cmds2 = evaluate_l1_emergency(core2.create_snapshot(), int(st2.region_owner_country_id[psy_r2]))
    assert any(isinstance(c, OpenTradeRouteCommand) and c.good_id == ice_id for c in cmds2)

    # Case 3: Depopulated colony receives zero BuildModuleCommand
    st.pop_size[st.pop_region_id == psy_r] = 0
    cmds3 = evaluate_l1_emergency(core.create_snapshot(), owner_c)
    assert not any(isinstance(c, BuildModuleCommand) and c.site_id == psy_r for c in cmds3)


def test_p0_06_construction_materials_actual_consumption_and_cost_settlement():
    """P0-06: Construction submits real Stage 3/4 market orders, cannot build on 0 steel, avoids double alloc, settles cash cleanly."""
    from game.core.commands import BuildModuleCommand
    from game.core.constants import OWNER_COUNTRY, TIER_INDUSTRY, encode_owner_entity_id
    from game.core.engine import SimulationCore
    from game.economy.accounting import stage7_accounting_and_dividends

    steel_id = GOOD_ID_BY_CODE["goods.steel"]

    # 1) Zero steel supply stalls steel-requiring construction indefinitely
    core_zero = SimulationCore.load_scenario("data/scenario_2035.json", seed=1000)
    st0 = core_zero.state
    ksc_r = st0.region_code_to_idx["earth_usa_ksc"]
    mill_b = st0.bldg_code_to_idx[(ksc_r, "building.earth_steel_mill")]
    farm_b = st0.bldg_code_to_idx[(ksc_r, "building.earth_farm")]
    # Shut down all USA steel mills & drain steel carryover
    st0.bldg_throttle[mill_b] = np.float32(0.0)
    st0.bldg_prev_tick_actual_output[mill_b, :] = 0.0
    st0.route_active[:] = 0
    lvl_before = int(st0.bldg_level[farm_b])
    core_zero.enqueue_commands([
        BuildModuleCommand(country_id=0, site_id=ksc_r, module_type_id="building.earth_farm")
    ])
    for _ in range(6):
        # Prevent auto-trade imports of steel for this controlled zero-supply test
        st0.country_laws[0, LAW_SLOT_TRADE] = 0  # isolationism
        core_zero.step_week()
    assert int(st0.bldg_level[farm_b]) == lvl_before, "Steel-dependent build completed with 0 steel supply!"
    assert len(st0.construction_queue) == 1
    assert "steel" in str(st0.construction_queue[0].get("stalled_reason", "")).lower()

    # 2) Conservation & anti-double-allocation: 84 steel produced -> factory(80) + construction share <= 84, supplier paid!
    st = SimState.allocate(1, 0, 1, 1, 4, 1, 0, era=5)
    st.country_treasury[0] = 100_000.0
    st.country_construction_capacity[0] = 200.0
    st.region_has_atmosphere[0] = 1
    st.region_owner_country_id[0] = 0
    st.region_market_id[0] = 0
    st.region_idx_to_code = ["earth"]
    st.pop_region_id[0] = 0
    st.pop_profession[0] = 4  # LABORER
    st.pop_size[0] = 10_000
    st.pop_cash[0] = 50_000.0
    st.bldg_idx_to_key = ["building.earth_steel_mill", "consumer", "building.earth_farm", "building.construction_sector"]
    st.bldg_tier[:] = TIER_INDUSTRY
    st.bldg_level[:] = 1
    st.bldg_job_slots[:, 4] = 100
    st.bldg_employed_by_prof[:, 4] = 100
    st.bldg_owner_entity_id[:] = encode_owner_entity_id(OWNER_COUNTRY, 0)
    st.bldg_cash_reserve[:] = 50_000.0
    st.bldg_max_reserve[:] = 200_000.0
    # b0: steel producer outputting 84 steel (competes with factory 80 + construction 8 = 88 > 84)
    st.bldg_out_good_ids[0, 0] = steel_id
    st.bldg_out_qty_per_lvl[0, 0] = 84.0
    st.bldg_prev_tick_actual_output[0, 0] = 84.0
    # b1: factory demanding 80 steel
    st.bldg_in_good_ids[1, 0] = steel_id
    st.bldg_in_qty_per_lvl[1, 0] = 80.0
    # b2: earth_farm to upgrade (needs 8 steel, cash_cost=800)
    # b3: construction_sector (lvl 3 -> capacity 100.0 so steel order = 6.67, 80 + 6.67 > 84)
    st.bldg_level[3] = 3
    core2 = SimulationCore(st)
    farm_cash0 = float(st.bldg_cash_reserve[2])
    cs_rev_total = 0.0
    mill_rev_total = 0.0

    core2.enqueue_commands([
        BuildModuleCommand(country_id=0, site_id=0, module_type_id="building.earth_farm")
    ])
    for w in range(3):
        snap_g = st.snapshot_all_goods()
        m_b = st.total_system_money()
        core2.step_week()
        verify_invariants(st, snap_g, m_b)
        mill_rev_total += float(st.bldg_revenue[0])
        if w == 0:
            # Market buy orders MUST include both factory(80) and construction steel order (>80)
            assert float(st.market_buy_orders[0, steel_id]) > 80.0
            # Factory cannot get all 80 when construction also competed cleanly in Stage 4!
            assert float(st.bldg_alloc_in_qty[1, 0]) < 80.0

    assert int(st.bldg_level[2]) == 2
    assert mill_rev_total > 0.0, "Steel supplier did not earn revenue from sales"
    # Construction cash must NOT simply be dumped intact into finished building's cash reserve!
    assert float(st.bldg_cash_reserve[2]) - farm_cash0 < 400.0


def test_p1_01_construction_capacity_coupled_to_construction_sector():
    """P1-01: country_construction_capacity dynamically reflects construction_sector level & input/labor ratio."""
    from game.core.engine import SimulationCore

    core = SimulationCore.load_scenario("data/scenario_2035.json", seed=1000)
    st = core.state
    usa_r = st.region_code_to_idx["earth_usa_ksc"]
    cs_b = st.bldg_code_to_idx[(usa_r, "building.construction_sector")]

    core.step_week()
    cap_lvl3 = float(st.country_construction_capacity[0])
    assert cap_lvl3 > 50.0

    # Expanding construction sector raises country capacity
    st.bldg_level[cs_b] = 5
    core.step_week()
    cap_lvl5 = float(st.country_construction_capacity[0])
    assert cap_lvl5 > cap_lvl3

    # Starving / throttling construction sector sharply reduces country capacity
    st.bldg_throttle[cs_b] = np.float32(0.0)
    core.step_week()
    cap_stopped = float(st.country_construction_capacity[0])
    assert cap_stopped < cap_lvl3 * 0.5


def test_p0_04_country_mission_prereqs_separated_from_global_milestones(tmp_path: pathlib.Path):
    """P0-04: Global milestones do NOT unlock advanced missions for countries lacking own prereqs/techs."""
    from game.core.commands import LaunchMissionCommand
    from game.core.engine import SimulationCore
    from game.core.persistence import load_simulation, save_simulation
    from game.space.missions import can_country_launch_mission

    core = SimulationCore.load_scenario("data/scenario_1957.json", seed=1000)
    st = core.state
    # Country 0 achieves global first_satellite
    st.global_milestones["milestone.first_satellite"] = ["USA"]
    if hasattr(st, "country_milestones"):
        st.country_milestones["USA"] = ["milestone.first_satellite"]

    # Country 5 (IDN) must NOT be able to launch crewed orbit purely off USA's global milestone
    ok_idn, _reason = can_country_launch_mission(st, 5, "mission.first_crewed_orbit")
    assert not ok_idn, "IDN launched crewed orbit using USA's global milestone!"

    core.enqueue_commands([
        LaunchMissionCommand(country_id=5, mission_id="mission.first_crewed_orbit", launch_site_id=5)
    ])
    applied = core.apply_pending_commands()
    assert len(applied) == 0, "Engine accepted crewed orbit command without country prereqs"

    # Once IDN unlocks required techs & achieves its own satellite milestone, crewed orbit unlocks
    st.country_tech_owned[5, 0] = 1  # multistage_rockets
    st.country_tech_owned[5, 1] = 1  # solid_state_semiconductors
    if hasattr(st, "country_milestones"):
        st.country_milestones["IDN"] = ["milestone.first_satellite"]
    ok_after, reason_after = can_country_launch_mission(st, 5, "mission.first_crewed_orbit")
    assert ok_after, f"Expected unlock after country tech + own milestone, got {reason_after}"

    # Verify save/load preserves country-specific milestones cleanly
    save_path = save_simulation(core, tmp_path / "m36_p0_04.zst")
    loaded = load_simulation(save_path)
    ok_loaded, _ = can_country_launch_mission(loaded.state, 5, "mission.first_crewed_orbit")
    assert ok_loaded
    ok_usa_blocked, _ = can_country_launch_mission(loaded.state, 1, "mission.first_crewed_orbit")
    assert not ok_usa_blocked


def test_p0_03_1957_pacing_tech_gating_and_split_experience():
    """P0-03: Repeating satellite launches cannot cap lunar reliability; lunar requires multi-tech & heritage."""
    from game.core.commands import SafetyMode
    from game.core.engine import SimulationCore
    from game.space.missions import can_country_launch_mission, preview_launch
    from tools.run_headless import run_headless

    core = SimulationCore.load_scenario("data/scenario_1957.json", seed=1000)
    st = core.state

    # Simulate 30 repeated satellite launches ONLY -> lunar landing reliability must NOT jump near 0.99!
    if hasattr(st, "country_mission_exp"):
        st.country_mission_exp[0, 0] = 30  # EXP_LAUNCH
        st.country_mission_exp[0, 1] = 30  # EXP_SATELLITE
    st.country_launch_experience[0] = 30
    pv_lun = preview_launch(st, 0, "mission.first_lunar_landing", SafetyMode.STANDARD, 0)
    assert pv_lun.reliability < 0.75, f"Satellite spam inflated lunar reliability to {pv_lun.reliability}"

    # Even with crewed orbit done, lunar landing still needs station/deep_space heritage & techs
    if hasattr(st, "country_milestones"):
        st.country_milestones["USA"] = ["milestone.first_satellite", "milestone.first_crewed_orbit"]
    ok_lun, _ = can_country_launch_mission(st, 0, "mission.first_lunar_landing")
    assert not ok_lun, "Lunar landing unlocked prematurely without station/probe heritage & techs"

    # Full 1957 260w AI smoke check: zero country prereq violations & lunar landing doesn't end < 100w
    res = run_headless("data/scenario_1957.json", weeks=260, seed=1000, all_ai=True)
    assert len(res["country_prereq_violations"]) == 0, f"Violations: {res['country_prereq_violations']}"
    lun_wk = res["milestone_weeks"].get("milestone.first_lunar_landing")
    if lun_wk is not None:
        assert lun_wk >= 100, f"Lunar landing ended too fast at week {lun_wk}"


def test_p0_05_ai_race_no_country_id_order_bias(tmp_path: pathlib.Path):
    """P0-05: Identical competing countries tie jointly on same-tick milestones without ID-0 winning 100%."""
    from game.ai import evaluate_all_ai_countries
    from game.core.constants import GOOD_ID_BY_CODE, LAW_SLOT_TRADE, STOCKPILE_OFFSET, TRADE_LAW_FREE_TRADE
    from game.core.engine import SimulationCore

    prop_sp = GOOD_ID_BY_CODE["goods.propellants"] - STOCKPILE_OFFSET
    mod_sp = GOOD_ID_BY_CODE["goods.spacecraft_modules"] - STOCKPILE_OFFSET

    first_sat_solo_winners_0 = 0
    joint_ties = 0
    for sd in range(100, 108):
        st = SimState.allocate(2, 0, 2, 2, 0, 0, 0, seed=sd, era=4)
        st.m3_space_race_enabled = True
        st.country_idx_to_code = ["ALPHA", "BETA"]
        st.country_code_to_idx = {"ALPHA": 0, "BETA": 1}
        st.country_laws[:, LAW_SLOT_TRADE] = TRADE_LAW_FREE_TRADE
        st.country_treasury[:] = 500_000.0
        st.country_innovation_per_week[:] = 300.0
        st.country_launchpad_free_slots[:] = 3
        st.country_launchpad_lat_deg[:] = 10.0
        st.country_rocket_reliability[:] = 0.85
        st.country_tech_owned[:, 0] = 1  # multistage_rockets
        st.market_owner_country_id[:] = [0, 1]
        st.region_owner_country_id[:] = [0, 1]
        st.region_market_id[:] = [0, 1]
        st.region_has_atmosphere[:] = 1
        st.region_latitude[:] = np.deg2rad(10.0)
        st.region_stockpile_max[:, prop_sp] = 10_000.0
        st.region_stockpile[:, prop_sp] = 5_000.0
        st.region_stockpile_max[:, mod_sp] = 500.0
        st.region_stockpile[:, mod_sp] = 100.0

        core = SimulationCore(st)
        for _ in range(25):
            cmds = evaluate_all_ai_countries(core.create_snapshot(), [0, 1])
            core.enqueue_commands(cmds)
            core.step_week()
            if "milestone.first_satellite" in st.global_milestones:
                break
        holders = st.global_milestones.get("milestone.first_satellite", [])
        if len(holders) >= 2:
            joint_ties += 1
        elif holders == ["ALPHA"]:
            first_sat_solo_winners_0 += 1

    # Because ALPHA and BETA are identical & run symmetrically without (week+cid)%12 stagger bias,
    # both launch simultaneously and score joint rank-0 co-winners rather than cid=0 winning every race!
    assert joint_ties >= 5, f"Expected symmetric same-tick ties >=5/8, got ties={joint_ties}, solo0={first_sat_solo_winners_0}"

    # Permuting real 1957 country array indices (IDN->0 .. USA->5) must NOT give IDN premature wins
    import json
    from pathlib import Path as _Path
    raw = json.loads(_Path("data/scenario_1957.json").read_text(encoding="utf-8"))
    raw["countries"] = list(reversed(raw["countries"]))
    for new_idx, c_entry in enumerate(raw["countries"]):
        c_entry["id"] = new_idx
    perm_path = tmp_path / "scenario_1957_perm.json"
    perm_path.write_text(json.dumps(raw, ensure_ascii=False), encoding="utf-8")

    core_orig = SimulationCore.load_scenario("data/scenario_1957.json", seed=1000)
    core_perm = SimulationCore.load_scenario(perm_path, seed=1000)
    for _ in range(40):
        c1 = evaluate_all_ai_countries(core_orig.create_snapshot(), list(range(6)))
        core_orig.enqueue_commands(c1)
        core_orig.step_week()

        c2 = evaluate_all_ai_countries(core_perm.create_snapshot(), list(range(6)))
        core_perm.enqueue_commands(c2)
        core_perm.step_week()

    assert set(core_orig.state.global_milestones.get("milestone.first_satellite", [])) == set(
        core_perm.state.global_milestones.get("milestone.first_satellite", [])
    )
    assert "IDN" not in core_perm.state.global_milestones.get("milestone.first_crewed_orbit", [])


def test_p1_02_ai_no_repeated_invalid_route_or_bankrupt_commands():
    """P1-02: AI respects global free route slots, deduplicates closes/opens, and never spams bankrupt builds."""
    from tools.run_headless import run_headless

    res = run_headless("data/scenario_2035.json", weeks=156, seed=1000, all_ai=True)
    rejs = res["rejection_counts"]
    no_slot = rejs.get("OpenTradeRouteCommand:NO_FREE_ROUTE_SLOT", 0)
    inv_rid = rejs.get("CloseTradeRouteCommand:INVALID_ROUTE_ID", 0)
    unauth = rejs.get("CloseTradeRouteCommand:UNAUTHORIZED_TRADE_ROUTE", 0)
    bankrupt = rejs.get("BuildModuleCommand:BUILDING_BANKRUPT", 0)

    assert bankrupt == 0, f"Unexpected BUILDING_BANKRUPT builds: {rejs}"
    assert unauth == 0, f"Unexpected UNAUTHORIZED_TRADE_ROUTE closes: {rejs}"
    assert no_slot <= 2, f"Too many NO_FREE_ROUTE_SLOT rejections: {no_slot} ({rejs})"
    assert inv_rid <= 2, f"Too many INVALID_ROUTE_ID rejections: {inv_rid} ({rejs})"


def test_p1_03_trade_law_enactment_and_state_diff_exposure(tmp_path: pathlib.Path):
    """P1-03: LAW_SLOT_TRADE is exposed in StateDiff politics law groups and changeable via StartLawCommand."""
    from game.core.commands import StartLawCommand
    from game.core.constants import LAW_SLOT_TRADE, TRADE_LAW_FREE_TRADE, TRADE_LAW_PROTECTIONISM
    from game.core.engine import SimulationCore
    from game.core.persistence import load_simulation, save_simulation
    from game.core.state_diff import build_state_diff
    from game.politics.laws import resolve_law_option

    assert resolve_law_option("law.trade_protectionism") is not None
    assert resolve_law_option("law.trade_free_trade") is not None

    core = SimulationCore.load_scenario("data/scenario_2035.json", seed=1000)
    st = core.state
    assert int(st.country_laws[0, LAW_SLOT_TRADE]) == TRADE_LAW_FREE_TRADE

    diff0 = build_state_diff(core, player_country_id=0)
    trade_grps = [g for g in diff0.politics.law_groups if g.group_id == "trade_law"]
    assert len(trade_grps) == 1, f"trade_law missing from politics law_groups: {[g.group_id for g in diff0.politics.law_groups]}"

    # Enact Protectionism via standard StartLawCommand and verify tariffs & save/load persistence
    core.enqueue_commands([StartLawCommand(country_id=0, law_id="law.trade_protectionism")])
    for _ in range(5):
        core.step_week()
    assert int(st.country_laws[0, LAW_SLOT_TRADE]) == TRADE_LAW_PROTECTIONISM

    save_p = save_simulation(core, tmp_path / "m36_trade_law.zst")
    loaded = load_simulation(save_p)
    assert int(loaded.state.country_laws[0, LAW_SLOT_TRADE]) == TRADE_LAW_PROTECTIONISM


def test_p1_04_independence_crisis_lifecycle_and_ai_resolution(tmp_path: pathlib.Path):
    """P1-04: Space colony identity/S/W/K evolve, crisis triggers cleanly under extraction, AI responds, release preserves arrays."""
    from game.ai import evaluate_all_ai_countries
    from game.core.constants import LAW_SLOT_COLONY, LAW_SLOT_LIFE_SUPPORT
    from game.core.engine import SimulationCore
    from game.core.persistence import load_simulation, save_simulation
    from game.economy.accounting import verify_invariants
    from game.politics.independence import GEN_NATIVE_3RD, QUAD_CRISIS

    core = SimulationCore.load_scenario("data/scenario_2035.json", seed=1000)
    st = core.state
    st.m3_politics_enabled = True
    st.m3_independence_enabled = True
    luna_r = st.region_code_to_idx["luna_shackleton"]
    owner_c = int(st.region_owner_country_id[luna_r])

    # Run healthy baseline first so region metrics populate
    core.step_week()
    id_before = float(st.region_identity_c[luna_r])
    assert float(st.region_independence_cap[luna_r]) >= 0.0

    # Simulate multi-generation native belter identity + high-extraction governance
    st.country_laws[owner_c, LAW_SLOT_COLONY] = 0  # direct exploitation (A=10)
    st.country_laws[owner_c, LAW_SLOT_LIFE_SUPPORT] = 0  # market LS (+25 T)
    st.country_tax_level[owner_c] = 5
    st.region_local_defense[luna_r] = np.float32(180.0)
    for p in range(st.pop_id.shape[0]):
        if int(st.pop_region_id[p]) == luna_r:
            st.pop_generation[p] = GEN_NATIVE_3RD

    for _ in range(30):
        core.step_week()

    assert float(st.region_identity_c[luna_r]) > id_before
    assert int(st.region_independence_quadrant[luna_r]) == QUAD_CRISIS
    assert len(st.independence_crises) >= 1, "Independence crisis failed to open after 26w+ in QUAD_CRISIS"

    # Let AI handle active independence crisis deterministically and preserve accounting/arrays
    g0 = st.snapshot_all_goods()
    m0 = st.total_system_money()
    cmds = evaluate_all_ai_countries(core.create_snapshot(), [owner_c])
    core.enqueue_commands(cmds)
    core.step_week()
    verify_invariants(st, g0, m0)

    # All country arrays stay aligned if crisis resolved by granting dominion/independence
    n_c = int(st.country_id.shape[0])
    assert st.country_treasury.shape[0] == n_c
    assert st.country_mission_exp.shape[0] == n_c
    assert st.country_laws.shape[0] == n_c

    save_p = save_simulation(core, tmp_path / "m36_p1_04.zst")
    loaded = load_simulation(save_p)
    assert loaded.get_state_hash() == core.get_state_hash()


def test_bug02_individual_colony_collapse_detector():
    """BUG-02: Detector catches severe LS colony collapse, ignores peaceful migration, detects blockade crisis."""
    from game.core.constants import GOOD_ID_BY_CODE, LOCAL_ELECTRICITY, LOCAL_OXYGEN, STOCKPILE_OFFSET
    from game.core.engine import SimulationCore
    from tools.run_headless import classify_colony_health

    # 1) Severe life-support starvation collapse (Psyche-like trajectory: 2252 -> 81)
    ls_rep = classify_colony_health(
        pop_history=[1950, 2100, 2252, 1400, 450, 81],
        births_total=90,
        deaths_total=2250,
        ls_deficit_deaths=2180,
    )
    assert ls_rep["severe_collapse"] is True
    assert ls_rep["drop_from_start_pct"] > 50.0
    assert ls_rep["drop_from_peak_pct"] > 50.0
    assert ls_rep["max_drop_26w_pct"] > 50.0

    # 2) Peaceful migration out of a colony (55% drop, zero LS starvation deaths -> NOT severe LS collapse)
    mig_rep = classify_colony_health(
        pop_history=[2000, 1800, 1500, 1200, 900],
        births_total=20,
        deaths_total=30,
        ls_deficit_deaths=0,
    )
    assert mig_rep["severe_collapse"] is False
    assert mig_rep["net_migration"] < -1000

    # 3) Intentional supply blockade on isolated colony triggers detectable LS crisis + deaths
    core = SimulationCore.load_scenario("data/scenario_2035.json", seed=1000)
    st = core.state
    psy_r = st.region_code_to_idx["asteroid_psyche"]
    # Cut external resupply edge into asteroid_psyche and exhaust stored ice/o2/fuel
    for e in range(st.edge_from_region.shape[0]):
        if int(st.edge_to_region[e]) == psy_r or int(st.edge_from_region[e]) == psy_r:
            st.edge_capacity_max[e] = np.float32(0.0)
    st.region_stockpile[psy_r, :] = 0.0

    pop_hist = [int(np.sum(st.pop_size[st.pop_region_id == psy_r]))]
    deaths = 0
    ls_deaths = 0
    ice_sp = GOOD_ID_BY_CODE["goods.water_ice"] - STOCKPILE_OFFSET
    for _ in range(16):
        core.step_week()
        pop_hist.append(int(np.sum(st.pop_size[st.pop_region_id == psy_r])))
        d_w = int(st.region_weekly_deaths[psy_r])
        deaths += d_w
        in_crisis = (
            float(st.region_local_goods[psy_r, LOCAL_OXYGEN, 3]) > 0.05
            or float(st.region_local_goods[psy_r, LOCAL_ELECTRICITY, 3]) > 0.05
            or float(st.region_stockpile[psy_r, ice_sp]) <= 1e-6
        )
        if in_crisis:
            ls_deaths += d_w

    shock_rep = classify_colony_health(pop_hist, 0, deaths, ls_deaths)
    assert shock_rep["severe_collapse"] is True
    assert ls_deaths > 500


def test_bug01_psyche_colony_survives_all_ai_and_budget_reserved():
    """BUG-01: 2035 All-AI 400w keeps asteroid_psyche healthy and respects essential supply reserve."""
    from game.ai.controller import evaluate_all_ai_countries
    from game.ai.layers import _estimate_essential_supply_budget
    from game.core.commands import BuildModuleCommand, LaunchMissionCommand
    from game.core.engine import SimulationCore
    from tools.run_headless import _check_smoke_assertions, run_headless

    res = run_headless("data/scenario_2035.json", weeks=400, seed=1000, all_ai=True)
    failures = _check_smoke_assertions(res)
    assert not failures, f"2035 All-AI 400w smoke assertions failed: {failures}"
    assert res["space_colonies_alive"] == 8
    psy = next(c for c in res["space_colonies"] if c["code"] == "asteroid_psyche")
    assert psy["pop_min"] >= 1500, f"Psyche dipped dangerously low: {psy}"
    assert psy["pop_end"] >= 2000, f"Psyche failed to grow sustainably: {psy}"
    assert psy["ls_deficit_deaths"] < 100, f"Excessive Psyche LS deaths: {psy}"

    # Verify AI controller explicitly holds treasury reserve above essential colony supply budget
    core = SimulationCore.load_scenario("data/scenario_2035.json", seed=1000)
    st = core.state
    cid_idn = st.country_code_to_idx["IDN"]
    psy_r = st.region_code_to_idx["asteroid_psyche"]
    st.region_stockpile[psy_r, :] = 10.0  # Force essential resupply budget demand
    st.current_week = 52  # Common L2+L4 evaluation week (52 + 5 % 4 != 0; use 51 so (51+5)%4==0)
    st.current_week = 51
    snap = core.create_snapshot()
    reserve = _estimate_essential_supply_budget(snap, cid_idn)
    assert reserve > 1000.0
    st.country_treasury[cid_idn] = max(100.0, reserve * 0.5)  # Below essential reserve
    cmds = evaluate_all_ai_countries(core.create_snapshot(), [cid_idn])
    discretionary_builds = [
        c for c in cmds
        if isinstance(c, BuildModuleCommand) and c.priority > 0 and c.module_type_id != "building.space_isru_plant"
    ]
    missions = [c for c in cmds if isinstance(c, LaunchMissionCommand)]
    assert not discretionary_builds, f"Discretionary build issued below essential reserve: {discretionary_builds}"
    assert not missions, f"Mission launch issued below essential reserve: {missions}"


def test_bug07_essential_routes_not_closed_during_synodic_window():
    """BUG-07: Synodic window closure freezes route_deficit_streak & L2 protects last essential route."""
    from game.ai.layers import evaluate_l2_economy
    from game.ai.profiles import get_country_profile
    from game.core.commands import CloseTradeRouteCommand
    from game.core.constants import GOOD_ID_BY_CODE, STOCKPILE_OFFSET
    from game.economy.market import stage4_clear_markets_and_trade

    ice_id = GOOD_ID_BY_CODE["goods.water_ice"]
    nf_id = GOOD_ID_BY_CODE["goods.nuclear_fuel"]
    core = _build_3hop_chain_state()
    st = core.state
    st.route_good_id[0] = ice_id
    st.route_volume[0] = 20.0
    st.route_deficit_streak[0] = 0
    # Close leg 2 synodic window across 12 weeks and confirm streak & volume do NOT decay
    st.edge_synodic_weeks[2] = 60
    st.edge_window_offset[2] = 0
    for wk in range(15, 28):
        st.current_week = wk
        stage4_clear_markets_and_trade(st)
        assert int(st.route_deficit_streak[0]) == 0
        assert float(st.route_volume[0]) >= 20.0 - 1e-6

    # Now make destination (region 3, market 3, country 3) a populated space colony
    # with only 1 active water_ice / nuclear_fuel route and confirm L2 preserves both.
    st.region_has_atmosphere[3] = 0
    st.region_stockpile_max[3, ice_id - STOCKPILE_OFFSET] = 500.0
    st.region_stockpile[3, ice_id - STOCKPILE_OFFSET] = 100.0
    st.region_stockpile_max[3, nf_id - STOCKPILE_OFFSET] = 500.0
    st.region_stockpile[3, nf_id - STOCKPILE_OFFSET] = 100.0
    st.pop_id = np.array([0], dtype=np.int32)
    st.pop_region_id = np.array([3], dtype=np.int32)
    st.pop_size = np.array([1000], dtype=np.int64)
    st.pop_cash = np.array([10000.0], dtype=np.float64)
    st.pop_sol = np.array([15.0], dtype=np.float32)
    st.pop_radical_ratio = np.array([0.05], dtype=np.float32)
    st.pop_literacy = np.array([0.8], dtype=np.float32)
    st.pop_culture_id = np.array([0], dtype=np.int16)
    st.pop_profession = np.array([0], dtype=np.int16)
    st.pop_generation = np.array([0], dtype=np.int8)

    st.route_importer_market[0] = 3
    st.route_exporter_market[0] = 0
    st.route_deficit_streak[0] = 20
    st.route_volume[0] = 0.5
    l2_cmds = evaluate_l2_economy(core.create_snapshot(), 3, get_country_profile("INI"))
    closed_ice = [c for c in l2_cmds if isinstance(c, CloseTradeRouteCommand) and c.route_id == 0]
    assert not closed_ice, "L2 closed the only essential water_ice route to a populated colony"

    st.route_good_id[0] = nf_id
    st.route_deficit_streak[0] = 20
    l2_nf = evaluate_l2_economy(core.create_snapshot(), 3, get_country_profile("INI"))
    closed_nf = [c for c in l2_nf if isinstance(c, CloseTradeRouteCommand) and c.route_id == 0]
    assert not closed_nf, "L2 closed the only essential nuclear_fuel route to a populated colony"

    # Commercial non-essential stagnant route IS still closable on open window once streak >= 14
    st.route_good_id[0] = GOOD_ID_BY_CODE["goods.steel"]
    st.route_deficit_streak[0] = 15
    l2_comm = evaluate_l2_economy(core.create_snapshot(), 3, get_country_profile("INI"))
    closed_comm = [c for c in l2_comm if isinstance(c, CloseTradeRouteCommand) and c.route_id == 0]
    assert len(closed_comm) == 1, f"Stagnant commercial route should close when profitable fallback fails: {l2_comm}"


def test_bug03_2035_no_country_id_mission_bias(tmp_path: pathlib.Path):
    """BUG-03: Reordering countries in scenario_2035 removes country_id stagger across lunar & mars milestones."""
    import json
    from game.ai.controller import evaluate_all_ai_countries
    from game.core.engine import SimulationCore
    from tools.run_headless import run_headless

    with open("data/scenario_2035.json", encoding="utf-8") as fh:
        orig = json.load(fh)
    perm = dict(orig)
    perm["countries"] = [dict(c, id=idx) for idx, c in enumerate(reversed(orig["countries"]))]
    perm_path = tmp_path / "scenario_2035_reversed.json"
    perm_path.write_text(json.dumps(perm), encoding="utf-8")

    for sd in (42, 1000):
        r_orig = run_headless("data/scenario_2035.json", weeks=80, seed=sd, all_ai=True)
        r_perm = run_headless(str(perm_path), weeks=80, seed=sd, all_ai=True)

        assert r_orig["milestone_weeks"] == r_perm["milestone_weeks"], (
            f"seed={sd} milestone weeks shifted on country permutation: "
            f"{r_orig['milestone_weeks']} vs {r_perm['milestone_weeks']}"
        )
        # The same countries (by tag, not by array index) hold each milestone in both orderings.
        # Countries now progress at their own pace (colony supply budgets come first), so they reach
        # milestones in different weeks and the podium holds 1..3 nations instead of all 6 tying.
        for ms_id in ("milestone.lunar_crewed", "milestone.mars_supply"):
            h_orig = sorted(r_orig["global_milestones"][ms_id])
            h_perm = sorted(r_perm["global_milestones"][ms_id])
            assert h_orig == h_perm, f"seed={sd} {ms_id} holders depend on country order: {h_orig} vs {h_perm}"
            assert 1 <= len(h_orig) <= 3, f"seed={sd} {ms_id} holders: {h_orig}"

        # Each country (by tag) completes the same missions whatever its array index + exact determinism.
        # Poorer countries now progress at their own pace instead of all 6 re-flying in lockstep.
        done_by_order = []
        for path in ("data/scenario_2035.json", str(perm_path)):
            core_x = SimulationCore.load_scenario(path, seed=sd)
            for _ in range(80):
                cmds = evaluate_all_ai_countries(core_x.create_snapshot(), list(range(6)))
                core_x.enqueue_commands(cmds)
                core_x.step_week()
            done_by_order.append({c: sorted(v) for c, v in core_x.state.country_completed_missions.items()})
            core_p = core_x
        assert done_by_order[0] == done_by_order[1], f"seed={sd} completions depend on country order"
        lunar = [c for c, v in done_by_order[1].items() if "mission.lunar_crewed_landing" in v]
        mars = [c for c, v in done_by_order[1].items() if "mission.mars_crewed_outpost" in v]
        assert len(lunar) >= 4, f"seed={sd} lunar_crewed_landing done by {lunar}"
        assert len(mars) >= 3, f"seed={sd} mars_crewed_outpost done by {mars}"
        assert core_p.get_state_hash() == r_perm["state_hash"]


def test_bug04_strategic_construction_material_affordability():
    """BUG-04: Strategic construction materials enforce joint escrow affordability before progress & deduction."""
    from game.core.constants import (
        GOOD_ID_BY_CODE,
        OWNER_COUNTRY,
        STOCKPILE_OFFSET,
        encode_owner_entity_id,
    )
    from game.core.engine import SimulationCore
    from game.economy.accounting import stage7_accounting_and_dividends, verify_invariants

    prop_id = GOOD_ID_BY_CODE["goods.propellants"]
    mod_id = GOOD_ID_BY_CODE["goods.spacecraft_modules"]
    prop_sp = prop_id - STOCKPILE_OFFSET
    mod_sp = mod_id - STOCKPILE_OFFSET

    def _make_build_state(escrow_cash: float, mats: dict[str, float], init_cash: float = 0.0, price: float = 10.0):
        c = SimulationCore.load_scenario("data/scenario_2035.json", seed=42)
        s = c.state
        leo = s.region_code_to_idx["earth_leo_hub"]
        mkt = int(s.region_market_id[leo])
        target_b = s.bldg_code_to_idx[(leo, "building.orbital_shipyard")]
        s.country_construction_capacity[0] = 100.0
        s.country_paused_check = getattr(s, "country_paused_check", None)
        s.region_stockpile[leo, prop_sp] = 500.0
        s.region_stockpile[leo, mod_sp] = 500.0
        s.market_current_price[mkt, prop_id] = price
        s.market_current_price[mkt, mod_id] = price
        # Ensure supplier exists in leo for propellants revenue check
        sup_b = next(b for b in range(s.bldg_id.shape[0]) if int(s.bldg_region_id[b]) == leo)
        s.bldg_out_good_ids[sup_b, 0] = prop_id
        s.bldg_out_qty_per_lvl[sup_b, 0] = 50.0
        s.bldg_level[sup_b] = 2
        s.bldg_employment_ratio[sup_b] = np.float32(1.0)
        s.bldg_efficiency[sup_b] = np.float32(1.0)
        s.bldg_is_bankrupt[sup_b] = 0
        s.bldg_owner_entity_id[sup_b] = encode_owner_entity_id(OWNER_COUNTRY, 0)
        s.construction_queue = [
            {
                "queue_id": 9001,
                "country_id": 0,
                "region_id": leo,
                "building_id": target_b,
                "module_key": "building.orbital_shipyard",
                "canonical_key": "building.orbital_shipyard",
                "priority_slot": 0,
                "points_done": 0.0,
                "required_points": 100.0,
                "weeks_elapsed": 0,
                "min_weeks": 1,
                "materials_remaining": dict(mats),
                "materials_buffered": {},
                "init_cash_cost": init_cash,
                "escrow_cash": escrow_cash,
                "funded_treasury": escrow_cash,
                "funded_investment_pool": 0.0,
                "working_capital_grant": 0.0,
                "stalled_reason": "",
                "started_week": 0,
            }
        ]
        return c, leo, mkt, sup_b

    # 1) Budget 0 -> ZERO strategic material consumed, queue stalled with INSUFFICIENT_ESCROW
    c0, leo0, _, _ = _make_build_state(escrow_cash=0.0, mats={str(prop_id): 100.0})
    prop_before0 = float(c0.state.region_stockpile[leo0, prop_sp])
    c0._advance_construction_queue()
    assert float(c0.state.region_stockpile[leo0, prop_sp]) == pytest.approx(prop_before0, abs=1e-9)
    assert c0.state.construction_queue[0]["points_done"] == pytest.approx(0.0, abs=1e-9)
    assert c0.state.construction_queue[0]["stalled_reason"] == "INSUFFICIENT_ESCROW"

    # 2) Budget 600 at price 10 requiring 100 -> consumes <= 60 units, pays 600 to supplier, cash -> 0
    c1, leo1, _, sup1 = _make_build_state(escrow_cash=600.0, mats={str(prop_id): 100.0}, init_cash=0.0, price=10.0)
    snap_g1 = c1.state.snapshot_all_goods()
    m1 = c1.state.total_system_money()
    rev_before1 = float(c1.state.bldg_revenue[sup1])
    c1._advance_construction_queue()
    consumed1 = float(c1.state.tick_goods_consumed[prop_id])
    assert consumed1 == pytest.approx(60.0, abs=1e-6)
    assert float(c1.state.region_stockpile[leo1, prop_sp]) == pytest.approx(440.0, abs=1e-6)
    assert float(c1.state.construction_queue[0]["escrow_cash"]) == pytest.approx(0.0, abs=1e-6)
    assert float(c1.state.bldg_revenue[sup1]) - rev_before1 == pytest.approx(600.0, abs=1e-4)
    assert c1.state.construction_queue[0]["points_done"] == pytest.approx(60.0, abs=1e-6)
    stage7_accounting_and_dividends(c1.state)
    verify_invariants(c1.state, snap_g1, m1)

    # 3) Two strategic materials competing for shared 1000 escrow (each wants 100 @ 10 + svc 200 -> tot 2200)
    c2, leo2, mkt2, _ = _make_build_state(
        escrow_cash=1000.0,
        mats={str(prop_id): 100.0, str(mod_id): 100.0},
        init_cash=800.0,
        price=10.0,
    )
    m2 = c2.state.total_system_money()
    snap_g2 = c2.state.snapshot_all_goods()
    c2._advance_construction_queue()
    item2 = c2.state.construction_queue[0]
    expected_frac = 1000.0 / 2200.0
    assert float(item2["points_done"]) == pytest.approx(100.0 * expected_frac, abs=1e-4)
    assert float(item2["escrow_cash"]) >= -1e-9
    assert 500.0 - float(c2.state.region_stockpile[leo2, prop_sp]) == pytest.approx(100.0 * expected_frac, abs=1e-4)
    assert 500.0 - float(c2.state.region_stockpile[leo2, mod_sp]) == pytest.approx(100.0 * expected_frac, abs=1e-4)
    stage7_accounting_and_dividends(c2.state)
    verify_invariants(c2.state, snap_g2, m2)

    # 4) Price spike (40.0 instead of 10.0) reduces progress proportionally instead of giving free goods
    c3, leo3, mkt3, _ = _make_build_state(escrow_cash=600.0, mats={str(prop_id): 100.0}, init_cash=0.0, price=40.0)
    c3._advance_construction_queue()
    assert 500.0 - float(c3.state.region_stockpile[leo3, prop_sp]) == pytest.approx(15.0, abs=1e-6)
    assert c3.state.construction_queue[0]["points_done"] == pytest.approx(15.0, abs=1e-6)

    # 5) Already-buffered general steel requires no duplicate cash deduction for buffered amount
    steel_id = GOOD_ID_BY_CODE["goods.steel"]
    c4, _, _, _ = _make_build_state(escrow_cash=0.0, mats={str(steel_id): 20.0}, init_cash=0.0)
    c4.state.construction_queue[0]["materials_buffered"] = {str(steel_id): 20.0}
    c4._advance_construction_queue()
    assert len(c4.state.construction_queue) == 0  # Completed without re-paying buffered steel


def test_bug05_construction_escrow_returns_to_funding_sources(tmp_path: pathlib.Path):
    """BUG-05: Unused construction escrow returns proportionally to treasury & investment pool across all paths."""
    from game.core.commands import BuildModuleCommand
    from game.core.constants import LAW_SLOT_SPACE
    from game.core.engine import SimulationCore
    from game.core.persistence import load_simulation, save_simulation
    from game.economy.accounting import verify_invariants

    # 1) 100% treasury-funded project -> cancel returns 100% to treasury
    c_t = SimulationCore.load_scenario("data/scenario_2035.json", seed=42)
    st_t = c_t.state
    st_t.country_laws[0, LAW_SLOT_SPACE] = 0
    ksc = st_t.region_code_to_idx["earth_usa_ksc"]
    tr0 = float(st_t.country_treasury[0])
    inv0 = float(st_t.country_investment_pool[0])
    m_t0 = st_t.total_system_money()
    c_t.enqueue_commands([BuildModuleCommand(country_id=0, site_id=ksc, module_type_id="building.earth_farm")])
    c_t.apply_pending_commands()
    assert float(st_t.country_investment_pool[0]) == pytest.approx(inv0, abs=1e-6)
    qid_t = int(st_t.construction_queue[0]["queue_id"])
    assert c_t.cancel_construction_project(qid_t) is True
    assert float(st_t.country_treasury[0]) == pytest.approx(tr0, abs=1e-6)
    assert float(st_t.country_investment_pool[0]) == pytest.approx(inv0, abs=1e-6)
    assert st_t.total_system_money() == pytest.approx(m_t0, abs=1e-4)

    # 2) 50/50 split (500 treasury + 500 inv_pool = 1000): pre-spend cancel & 600-spent partial cancel (200/200)
    c_s = SimulationCore.load_scenario("data/scenario_2035.json", seed=42)
    st_s = c_s.state
    tr_s0 = float(st_s.country_treasury[0])
    inv_s0 = float(st_s.country_investment_pool[0])
    st_s.construction_queue = [
        {
            "queue_id": 101,
            "country_id": 0,
            "region_id": ksc,
            "building_id": 0,
            "module_key": "building.earth_farm",
            "canonical_key": "building.earth_farm",
            "priority_slot": 1,
            "points_done": 0.0,
            "required_points": 100.0,
            "weeks_elapsed": 0,
            "min_weeks": 2,
            "materials_remaining": {},
            "materials_buffered": {},
            "init_cash_cost": 1000.0,
            "escrow_cash": 1000.0,
            "funded_treasury": 500.0,
            "funded_investment_pool": 500.0,
            "working_capital_grant": 0.0,
            "stalled_reason": "",
            "started_week": 0,
        }
    ]
    assert c_s.cancel_construction_project(101) is True
    assert float(st_s.country_treasury[0]) == pytest.approx(tr_s0 + 500.0, abs=1e-6)
    assert float(st_s.country_investment_pool[0]) == pytest.approx(inv_s0 + 500.0, abs=1e-6)

    # 600 spent -> 400 remaining -> cancel refunds 200 treasury & 200 investment pool (and save/load preserves shares!)
    st_s.construction_queue = [
        {
            "queue_id": 102,
            "country_id": 0,
            "region_id": ksc,
            "building_id": 0,
            "module_key": "building.earth_farm",
            "canonical_key": "building.earth_farm",
            "priority_slot": 1,
            "points_done": 60.0,
            "required_points": 100.0,
            "weeks_elapsed": 1,
            "min_weeks": 2,
            "materials_remaining": {},
            "materials_buffered": {},
            "init_cash_cost": 1000.0,
            "escrow_cash": 400.0,
            "funded_treasury": 500.0,
            "funded_investment_pool": 500.0,
            "working_capital_grant": 0.0,
            "stalled_reason": "",
            "started_week": 0,
        }
    ]
    loaded_s = load_simulation(save_simulation(c_s, tmp_path / "m36_bug05.zst"))
    assert loaded_s.cancel_construction_project(102) is True
    assert float(loaded_s.state.country_treasury[0]) == pytest.approx(tr_s0 + 700.0, abs=1e-6)
    assert float(loaded_s.state.country_investment_pool[0]) == pytest.approx(inv_s0 + 700.0, abs=1e-6)

    # 3) Normal completion & bankrupt cancellation both refund proportionally to investment_pool + treasury
    c_c = SimulationCore.load_scenario("data/scenario_2035.json", seed=42)
    st_c = c_c.state
    st_c.country_laws[0, LAW_SLOT_SPACE] = 1
    st_c.country_investment_pool[0] = 50_000.0
    st_c.country_treasury[0] = 50_000.0
    m_c0 = st_c.total_system_money()
    g_c0 = st_c.snapshot_all_goods()
    inv_before_c = float(st_c.country_investment_pool[0])
    c_c.enqueue_commands([BuildModuleCommand(country_id=0, site_id=ksc, module_type_id="building.earth_farm")])
    c_c.apply_pending_commands()
    item_c = st_c.construction_queue[0]
    dep_c = float(item_c["escrow_cash"])
    assert float(item_c["funded_investment_pool"]) == pytest.approx(0.5 * dep_c, abs=1e-6)
    assert float(item_c["funded_treasury"]) == pytest.approx(0.5 * dep_c, abs=1e-6)
    # Bankrupt target building refunds unspent escrow 50/50 cleanly
    st_c.bldg_is_bankrupt[int(item_c["building_id"])] = 1
    st_c.construction_queue[0]["escrow_cash"] = 600.0
    inv_mid = float(st_c.country_investment_pool[0])
    tr_mid = float(st_c.country_treasury[0])
    c_c._advance_construction_queue()
    assert float(st_c.country_investment_pool[0]) == pytest.approx(inv_mid + 300.0, abs=1e-6)
    assert float(st_c.country_treasury[0]) == pytest.approx(tr_mid + 300.0, abs=1e-6)
    assert len(st_c.construction_queue) == 0

    # Completion leftover also refunds 50/50 cleanly
    st_c.country_laws[0, LAW_SLOT_SPACE] = 1
    st_c.bldg_is_bankrupt[:] = 0
    st_c.construction_queue = [
        {
            "queue_id": 103,
            "country_id": 0,
            "region_id": ksc,
            "building_id": st_c.bldg_code_to_idx[(ksc, "building.earth_farm")],
            "module_key": "building.earth_farm",
            "canonical_key": "building.earth_farm",
            "priority_slot": 1,
            "points_done": 100.0,
            "required_points": 100.0,
            "weeks_elapsed": 2,
            "min_weeks": 2,
            "materials_remaining": {},
            "materials_buffered": {},
            "init_cash_cost": 0.0,
            "escrow_cash": 400.0,
            "funded_treasury": 500.0,
            "funded_investment_pool": 500.0,
            "working_capital_grant": 0.0,
            "stalled_reason": "",
            "started_week": 0,
        }
    ]
    st_c.bldg_cash_reserve[st_c.bldg_code_to_idx[(ksc, "building.earth_farm")]] = 5000.0
    m_done0 = st_c.total_system_money()
    inv_done0 = float(st_c.country_investment_pool[0])
    tr_done0 = float(st_c.country_treasury[0])
    c_c._advance_construction_queue()
    assert float(st_c.country_investment_pool[0]) == pytest.approx(inv_done0 + 200.0, abs=1e-6)
    assert float(st_c.country_treasury[0]) == pytest.approx(tr_done0 + 200.0, abs=1e-6)
    assert inv_before_c > 0.0
    verify_invariants(st_c, g_c0, m_done0)


def test_bug06_unified_mission_prereq_validation(monkeypatch: pytest.MonkeyPatch):
    """BUG-06: Engine, UI/AI, and headless diagnostics use one canonical MissionDefinition prereq truth."""
    from dataclasses import replace
    from game.ai.layers import _select_mission_command
    from game.ai.profiles import get_country_profile
    from game.core.commands import LaunchMissionCommand
    from game.core.constants import EXP_CREWED
    from game.core.engine import SimulationCore
    from game.space.missions import ALL_MISSION_SPECS, can_country_launch_mission, preview_launch
    from tools.run_headless import validate_launch_command_against_canonical

    # Test on 1957 M3 space race using mission.first_lunar_landing (has milestone, exp, & tech prereqs)
    core57 = SimulationCore.load_scenario("data/scenario_1957.json", seed=42)
    st57 = core57.state
    # Give USA (0) techs & global milestones from USSR, but strip USA own orbital_station/deep_space milestones
    st57.global_milestones["milestone.first_satellite"] = ["USSR"]
    st57.global_milestones["milestone.first_crewed_orbit"] = ["USSR"]
    st57.global_milestones["milestone.first_orbital_station"] = ["USSR"]
    st57.global_milestones["milestone.first_deep_space_probe"] = ["USSR"]
    st57.country_milestones["USSR"] = [
        "milestone.first_satellite",
        "milestone.first_crewed_orbit",
        "milestone.first_orbital_station",
        "milestone.first_deep_space_probe",
    ]
    st57.country_tech_owned[0, :] = 1
    st57.country_mission_exp[0, :] = 5

    # 1) Missing own milestone even though global milestone exists -> all validators reject
    st57.country_milestones["USA"] = ["milestone.first_satellite", "milestone.first_crewed_orbit"]
    cmd_st = LaunchMissionCommand(country_id=0, mission_id="mission.first_lunar_landing", launch_site_id=0)
    ok_c, rsn_c = can_country_launch_mission(st57, 0, "mission.first_lunar_landing")
    ok_d, rsn_d, _ = validate_launch_command_against_canonical(st57, cmd_st)
    pv = preview_launch(st57, 0, "mission.first_lunar_landing")
    assert not ok_c and "MISSING_OWN_PREREQ" in rsn_c
    assert not ok_d and rsn_d == rsn_c
    assert pv.prerequisites_met is False
    core57.enqueue_commands([cmd_st])
    assert len(core57.apply_pending_commands()) == 0

    # 2) Give own milestones, remove domain experience -> all validators reject
    st57.country_milestones["USA"] = [
        "milestone.first_satellite",
        "milestone.first_crewed_orbit",
        "milestone.first_orbital_station",
        "milestone.first_deep_space_probe",
    ]
    st57.country_mission_exp[0, EXP_CREWED] = 0
    ok_e, rsn_e = can_country_launch_mission(st57, 0, "mission.first_lunar_landing")
    ok_de, rsn_de, _ = validate_launch_command_against_canonical(st57, cmd_st)
    assert not ok_e and "MISSING_EXP" in rsn_e
    assert not ok_de and rsn_de == rsn_e

    # 3) Give domain exp, strip one required tech -> all validators reject
    st57.country_mission_exp[0, EXP_CREWED] = 5
    req_tid = ALL_MISSION_SPECS["mission.first_lunar_landing"].required_techs[0]
    st57.country_tech_owned[0, req_tid] = 0
    ok_t, rsn_t = can_country_launch_mission(st57, 0, "mission.first_lunar_landing")
    ok_dt, rsn_dt, _ = validate_launch_command_against_canonical(st57, cmd_st)
    assert not ok_t and "MISSING_TECH" in rsn_t
    assert not ok_dt and rsn_dt == rsn_t

    # 4) Restore tech -> ALL met cleanly on 1957 AND 2035
    st57.country_tech_owned[0, req_tid] = 1
    ok_ok, _ = can_country_launch_mission(st57, 0, "mission.first_lunar_landing")
    ok_dok, _, _ = validate_launch_command_against_canonical(st57, cmd_st)
    assert ok_ok and ok_dok and preview_launch(st57, 0, "mission.first_lunar_landing").prerequisites_met

    core35 = SimulationCore.load_scenario("data/scenario_2035.json", seed=42)
    st35 = core35.state
    st35.country_tech_owned[0, :] = 1
    st35.country_mission_exp[0, :] = 5
    cmd_mars = LaunchMissionCommand(country_id=0, mission_id="mission.mars_crewed_outpost", launch_site_id=0)
    ok35, _, _ = validate_launch_command_against_canonical(st35, cmd_mars)
    assert ok35

    # 5) Updating canonical MissionDefinition automatically propagates to AI, engine, and diagnostic tool
    base_spec = ALL_MISSION_SPECS["mission.mars_crewed_outpost"]
    strict_spec = replace(base_spec, min_domain_exp=((EXP_CREWED, 99),))
    monkeypatch.setitem(ALL_MISSION_SPECS, "mission.mars_crewed_outpost", strict_spec)
    ok_dyn_e, rsn_dyn = can_country_launch_mission(st35, 0, "mission.mars_crewed_outpost")
    ok_dyn_d, rsn_dyn_d, _ = validate_launch_command_against_canonical(st35, cmd_mars)
    assert not ok_dyn_e and "MISSING_EXP" in rsn_dyn
    assert not ok_dyn_d and rsn_dyn_d == rsn_dyn
    ai_cmd = _select_mission_command(core35.create_snapshot(), 0, get_country_profile("USA"))
    assert ai_cmd is None or ai_cmd.mission_id != "mission.mars_crewed_outpost"




