"""M3 Integration Tests: Synodic multi-hop logistics, 1957 Space Race, leases, 7 IGs, 5 laws, 2-axis independence."""

from __future__ import annotations

import os
from pathlib import Path

import numpy as np
import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from game.ai import evaluate_all_ai_countries
from game.core.commands import (
    LaunchMissionCommand,
    NegotiateLeaseCommand,
    OpenTradeRouteCommand,
    ReleaseRegionCommand,
    ResolveIndependenceCommand,
    SafetyMode,
    StartLawCommand,
)
from game.core.engine import SimulationCore
from game.core.persistence import load_simulation, save_simulation
from game.core.state_diff import build_state_diff
from game.economy.logistics import compute_multihop_path, compute_next_window_weeks
from game.politics.independence import QUAD_CRISIS, compute_region_independence_metrics
from game.space.missions import preview_launch
from game.ui.main_window import MainWindow


def test_scenario_1957_space_race_milestones_and_reliability():
    core = SimulationCore.load_scenario("data/scenario_1957.json")
    st = core.state
    assert st.start_year == 1957
    assert st.m3_space_race_enabled and st.m3_politics_enabled and st.m3_independence_enabled
    assert st.country_idx_to_code == ["USA", "SOV", "EUR", "CHI", "BRZ", "IDN"]

    # §8.1.1 reliability curve: 0.55..0.65 start + safety mode modifiers
    pv_rush = preview_launch(st, 0, "mission.first_satellite", SafetyMode.RUSH, 0)
    pv_std = preview_launch(st, 0, "mission.first_satellite", SafetyMode.STANDARD, 0)
    pv_safe = preview_launch(st, 0, "mission.first_satellite", SafetyMode.SAFETY_FIRST, 0)
    assert 0.55 <= pv_std.reliability <= 0.70
    assert pv_rush.reliability == pytest.approx(max(0.05, pv_std.reliability - 0.20), abs=1e-4)
    assert pv_safe.reliability == pytest.approx(min(0.99, pv_std.reliability + 0.15), abs=1e-4)
    assert pv_safe.duration_weeks > pv_std.duration_weeks > pv_rush.duration_weeks

    # Launch experience boosts future reliability
    st.country_launch_experience[0] = 6
    pv_exp = preview_launch(st, 0, "mission.first_satellite", SafetyMode.STANDARD, 0)
    assert pv_exp.reliability > pv_std.reliability

    # Run 100w AI Space Race + player satellite & probe launches
    core.enqueue_commands([
        LaunchMissionCommand(country_id=0, mission_id="mission.first_satellite", safety_mode=SafetyMode.SAFETY_FIRST),
        LaunchMissionCommand(country_id=1, mission_id="mission.first_deep_space_probe", safety_mode=SafetyMode.SAFETY_FIRST),
    ])
    for _ in range(40):
        snap = core.create_snapshot()
        core.enqueue_commands(evaluate_all_ai_countries(snap, [2, 3, 4, 5]))
        core.step_week()

    assert int(np.sum(st.bldg_is_bankrupt)) == 0
    assert int(st.country_launch_experience[0]) >= 1
    assert len(st.global_milestones) >= 1

    # Forced crewed mission failure penalty verification (§8.1.1: prestige drop, radical spike, budget cut 26w)
    st.active_missions.append({
        "country_id": 0,
        "country_tag": "USA",
        "mission_id": "mission.first_crewed_orbit",
        "mission_name": "최초 유인 궤도 비행",
        "safety_mode": SafetyMode.RUSH,
        "launch_site_id": 0,
        "target_region_id": st.region_code_to_idx["earth_leo_hub"],
        "reliability": -1.0,  # deterministic fail
        "remaining_weeks": 1,
        "total_weeks": 3,
        "prestige_reward": 60.0,
        "started_week": int(st.current_week),
    })
    st.country_launchpad_free_slots[0] = max(0, int(st.country_launchpad_free_slots[0]) - 1)
    prestige_before = float(st.country_prestige[0])
    core.step_week()
    assert int(st.country_budget_cut_weeks[0]) == 26
    assert float(st.country_prestige[0]) < prestige_before
    # Next launch cost includes +20% budget cut penalty
    pv_cut = preview_launch(st, 0, "mission.first_satellite", SafetyMode.STANDARD, 0)
    assert pv_cut.cash_cost > pv_std.cash_cost


def test_equatorial_lease_treaty_and_nationalization():
    core = SimulationCore.load_scenario("data/scenario_1957.json")
    st = core.state
    sov_id = st.country_code_to_idx["SOV"]
    brz_id = st.country_code_to_idx["BRZ"]
    alcantara_rid = st.region_code_to_idx["earth_brz_alcantara"]

    # Without lease: Baikonur 45.9 deg (mult ~ 1.138)
    pv_before = preview_launch(st, sov_id, "mission.first_satellite", SafetyMode.STANDARD, -1)
    assert pv_before.latitude_mult > 1.10

    # Sign lease with BRZ Alcântara (-2.3 deg, mult ~ 1.007)
    core.enqueue_commands([
        NegotiateLeaseCommand(country_id=sov_id, host_country_id=brz_id, host_region_id=alcantara_rid, weekly_fee=1500.0, action="SIGN")
    ])
    m0 = core.get_total_system_money()
    core.step_week()
    m1 = core.get_total_system_money()
    assert len(st.lease_treaties) == 1
    assert abs((m1 - m0) - (st.tick_money_minted - st.tick_money_burned)) < 1e-4

    pv_after = preview_launch(st, sov_id, "mission.first_satellite", SafetyMode.STANDARD, -1)
    assert pv_after.latitude_mult < pv_before.latitude_mult
    assert pv_after.cash_cost < pv_before.cash_cost

    # Host radicalism drives region_turmoil > 0.45 in Stage 8 -> triggers lease nationalization & revocation
    for p in range(st.pop_id.shape[0]):
        if int(st.pop_region_id[p]) == alcantara_rid:
            st.pop_radical_ratio[p] = np.float32(0.60)
    core.step_week()
    assert len(st.lease_treaties) == 0
    assert any(ev.get("type") == "LEASE_NATIONALIZATION" for ev in core.last_week_events)


def test_m3_seven_igs_and_five_space_laws():
    core = SimulationCore.load_scenario("data/scenario_1957.json")
    st = core.state

    # Enact M3 Colony Governance Law (slot 4) & Planetary Environment Law (slot 5)
    core.enqueue_commands([
        StartLawCommand(country_id=0, law_id="law.col_autonomy"),
    ])
    for _ in range(5):
        core.step_week()
    assert int(st.country_laws[0, 4]) == 2  # 식민지 자치제
    assert float(np.sum(st.country_ig_clout[0, :7])) == pytest.approx(1.0, abs=1e-4)

    core.enqueue_commands([
        StartLawCommand(country_id=0, law_id="law.env_conservation"),
    ])
    for _ in range(5):
        core.step_week()
    assert int(st.country_laws[0, 5]) == 2  # 행성 생태 보존

    diff = build_state_diff(core, player_country_id=0)
    assert len(diff.politics.igs) == 7
    assert len(diff.politics.law_groups) == 5


def test_generational_identity_and_two_axis_independence_26w(tmp_path: Path):
    core = SimulationCore.load_scenario("data/scenario_2035.json")
    st = core.state
    st.m3_politics_enabled = True
    st.m3_independence_enabled = True

    luna_rid = st.region_code_to_idx["luna_shackleton"]
    # High extraction (direct exploitation + max tax + oxygen tax) & 3rd gen space identity -> W >= 65, K >= 65
    st.country_laws[0, 4] = 0  # 본국 직할 착취령 (A=10)
    st.country_laws[0, 1] = 0  # 산소세 (ls_market, +25 T)
    st.country_tax_level[0] = 5  # T = 70 + 25 = 95
    st.region_local_defense[luna_rid] = np.float32(45.0)
    for p in range(st.pop_id.shape[0]):
        if int(st.pop_region_id[p]) == luna_rid:
            st.pop_generation[p] = 2  # NATIVE_3RD_GEN (base C=85)
            st.pop_residency_years[p] = np.float32(20.0)

    # First tick computes S=100, W>=65, K>=65 -> QUAD_CRISIS
    core.step_week()
    m_ind = compute_region_independence_metrics(st, luna_rid, advance_residency=False)
    assert m_ind.will_w >= 65.0
    assert m_ind.capability_k >= 65.0
    assert m_ind.quadrant == QUAD_CRISIS

    # Step 25 more weeks -> hits 26-week negotiation crisis!
    for _ in range(25):
        core.step_week()
    assert int(st.region_crisis_weeks[luna_rid]) >= 26
    assert any(int(c["region_id"]) == luna_rid for c in st.independence_crises)

    # Resolve crisis via GRANT_AUTONOMY
    core.enqueue_commands([
        ResolveIndependenceCommand(country_id=0, region_id=luna_rid, choice="GRANT_AUTONOMY")
    ])
    core.step_week()
    assert int(st.country_laws[0, 4]) == 2
    assert not any(int(c["region_id"]) == luna_rid for c in st.independence_crises)

    # Release Luna Shackleton as DOMINION with play_as=True and verify save/load roundtrip
    n_c_before = int(st.country_id.shape[0])
    core.enqueue_commands([
        ReleaseRegionCommand(country_id=0, region_ids=(luna_rid,), release_type="DOMINION", custom_name="달 자치령", play_as=True)
    ])
    core.step_week()
    assert int(st.country_id.shape[0]) == n_c_before + 1
    new_cid = n_c_before
    assert int(st.region_owner_country_id[luna_rid]) == new_cid
    assert int(st.country_subject_of[new_cid]) == 0
    assert int(st.country_subject_type[new_cid]) == 1

    # Save/load preserves dynamically released country
    s_path = save_simulation(core, tmp_path / "m3_released.sgs")
    restored = load_simulation(s_path)
    assert restored.get_state_hash() == core.get_state_hash()
    for _ in range(5):
        core.step_week()
        restored.step_week()
    assert restored.get_state_hash() == core.get_state_hash()


def test_multihop_logistics_and_synodic_window_ui():
    core = SimulationCore.load_scenario("data/scenario_2035.json")
    st = core.state
    st.m3_space_race_enabled = True
    st.m3_politics_enabled = True

    ksc = st.region_code_to_idx["earth_usa_ksc"]
    alcantara = st.region_code_to_idx["earth_brz_alcantara"]
    ceres = st.region_code_to_idx["asteroid_ceres"]
    path_eq = compute_multihop_path(st, alcantara, ceres, country_idx=0)
    assert path_eq is not None
    assert len(path_eq.hop_edges) == 3  # Alcantara -> LEO -> Mars -> Ceres
    assert path_eq.bottleneck_capacity == pytest.approx(1000.0)

    path_ksc = compute_multihop_path(st, ksc, ceres, country_idx=0)
    assert path_ksc is not None
    assert path_ksc.hop_regions[0] == ksc and path_ksc.hop_regions[-1] == ceres
    assert path_ksc.total_delta_v <= path_eq.total_delta_v + 0.5

    win_open, next_w = compute_next_window_weeks(current_week=40, window_offset=12, synodic_weeks=112)
    assert isinstance(win_open, bool)
    assert next_w >= 0

    # Multi-hop OpenTradeRouteCommand between Earth (market 0) and INI Ceres (market 3)
    core.enqueue_commands([
        OpenTradeRouteCommand(country_id=0, source_market=3, target_market=0, good_id=49, is_import=True)
    ])
    core.step_week()
    assert int(np.sum(st.route_active)) >= 1

    # Offscreen UI test with scenario_1957.json
    app = QApplication.instance() or QApplication([])
    win = MainWindow(scenario_path="data/scenario_1957.json", player_country_id=0, start_worker=False)
    try:
        diff = win.current_diff
        assert diff.tick.date_str.startswith("1957년")
        assert len(diff.politics.igs) == 7
        assert len(diff.politics.law_groups) == 5
        assert len(diff.markets.windows) > 0
        assert len(diff.markets.stockpiles) > 0
        assert Path("data/scenario_1957.json").is_file()
    finally:
        win.worker.stop()
        win.close()
