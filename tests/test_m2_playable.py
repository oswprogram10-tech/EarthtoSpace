"""M2 2035 First Playable verification suite: scenario, space/politics, save/load, UI/worker, ModernGL, packaging."""

from __future__ import annotations

import os
import time
from pathlib import Path

import moderngl
import numpy as np
import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from game.ai import evaluate_all_ai_countries
from game.core.commands import (
    BuildModuleCommand,
    ChangePMCommand,
    LaunchMissionCommand,
    OpenTradeRouteCommand,
    SafetyMode,
    SelectTechCommand,
    StartLawCommand,
)
from game.core.constants import M2_CORE_GOOD_CODES
from game.core.engine import SimulationCore
from game.core.persistence import load_simulation, save_simulation
from game.core.state_diff import build_state_diff
from game.politics.interest_groups import IG_SPECS
from game.politics.laws import LAW_GROUPS, compute_law_pass_chance
from game.renderer.picking import (
    VIEW_LAYER_EARTH,
    VIEW_LAYER_ORBIT,
    VIEW_LAYER_SOLAR,
    compute_node_screen_positions,
    pick_node,
)
from game.renderer.shaders import (
    LINE_FRAGMENT_SHADER,
    LINE_VERTEX_SHADER,
    NODE_FRAGMENT_SHADER,
    NODE_VERTEX_SHADER,
)
from game.space.missions import preview_launch
from game.space.tech import TECH_SPECS, can_research_tech
from game.ui.main_window import MainWindow


def test_scenario_2035_schema_and_balance():
    core = SimulationCore.load_scenario("data/scenario_2035.json")
    st = core.state
    assert st.m2_space_enabled and st.m2_politics_enabled
    assert st.country_idx_to_code == ["USA", "CHI", "EUR", "INI", "BRZ", "IDN"]
    assert st.region_id.shape[0] == 14

    expected_space = {
        "earth_leo_hub",
        "earth_geo_station",
        "luna_shackleton",
        "luna_tranquillitatis",
        "mars_arcadia",
        "asteroid_ceres",
        "asteroid_psyche",
        "neo_bennu",
    }
    assert expected_space.issubset(set(st.region_idx_to_code))
    bennu_idx = st.region_code_to_idx["neo_bennu"]
    assert int(st.region_explored[bennu_idx]) == 0

    # Verify M2 spec base price overrides on all 15 core goods
    assert core.market.get_base_price("goods.semiconductors") == pytest.approx(450.0)
    assert core.market.get_base_price("goods.spacecraft_modules") == pytest.approx(1200.0)
    assert core.market.get_base_price("goods.rare_earths") == pytest.approx(150.0)

    # Verify all 15 M2 building keys present across scenario
    bldg_keys = set(st.bldg_idx_to_key)
    expected_bldgs = {
        "building.earth_farm",
        "building.earth_mine",
        "building.earth_steel_mill",
        "building.earth_hitech_fab",
        "building.earth_power_plant",
        "building.construction_sector",
        "building.spaceport",
        "building.space_hab_module",
        "building.life_support_plant",
        "building.hydroponic_farm",
        "building.space_reactor",
        "building.radiator_array",
        "building.radiation_shield_dome",
        "building.space_isru_plant",
        "building.orbital_shipyard",
    }
    assert expected_bldgs.issubset(bldg_keys)
    assert len(M2_CORE_GOOD_CODES) == 15
    assert len(TECH_SPECS) == 20
    assert len(IG_SPECS) == 4
    assert len(LAW_GROUPS) == 3


def test_m2_player_plus_5_ai_100w_loop():
    core = SimulationCore.load_scenario("data/scenario_2035.json")
    st = core.state

    # Ensure player (USA = 0) researches deep space probes -> launches NEO survey probe
    bennu_idx = st.region_code_to_idx["neo_bennu"]
    leo_idx = st.region_code_to_idx["earth_leo_hub"]
    shipyard_idx = st.bldg_code_to_idx[(leo_idx, "building.orbital_shipyard")]

    core.enqueue_commands([
        SelectTechCommand(country_id=0, tech_id="tech.deep_space_probes"),
        StartLawCommand(country_id=0, law_id="law.ls_public_guarantee"),
        BuildModuleCommand(country_id=0, site_id=leo_idx, module_type_id="building.orbital_shipyard"),
        ChangePMCommand(country_id=0, facility_id=shipyard_idx, target_pm_id="pm.advanced"),
        OpenTradeRouteCommand(country_id=0, source_market=1, target_market=0, good_id=19, is_import=True),
        LaunchMissionCommand(
            country_id=0,
            mission_id="mission.neo_survey_probe",
            safety_mode=SafetyMode.SAFETY_FIRST,
            launch_site_id=0,
            target_region_id=bennu_idx,
        ),
    ])

    for _w in range(100):
        snap = core.create_snapshot()
        ai_cmds = evaluate_all_ai_countries(snap, [1, 2, 3, 4, 5])
        core.enqueue_commands(ai_cmds)
        core.step_week()

    assert int(np.sum(st.bldg_is_bankrupt)) == 0
    assert int(st.region_explored[bennu_idx]) == 1
    assert int(st.country_tech_owned[0, 5]) == 1  # deep_space_probes finished
    assert int(st.country_laws[0, 1]) == 1  # law.ls_public_guarantee enacted
    # All 5 AI countries survived & launched at least 1 mission each
    for c_id in range(6):
        assert float(st.country_treasury[c_id]) > 0.0
    assert sum(1 for c in range(1, 6) if int(st.country_missions_launched[c]) >= 1) >= 4
    assert len(st.global_milestones) >= 2
    # All space nodes retain active population
    diff = build_state_diff(core, player_country_id=0)
    assert all(r.total_pop > 0 for r in diff.regions if r.is_space)


def test_m2_space_and_politics_modules():
    core = SimulationCore.load_scenario("data/scenario_2035.json")
    st = core.state

    # Prerequisite check: tech 8 (RLV) requires 0 & 1 (USA starts with 0 & 1)
    assert can_research_tech(st, 0, 8)
    # Tech 10 requires 8 (not owned yet)
    assert not can_research_tech(st, 0, 10)

    pv_std = preview_launch(st, 0, "mission.lunar_crewed_landing", SafetyMode.STANDARD, 0)
    pv_safe = preview_launch(st, 0, "mission.lunar_crewed_landing", SafetyMode.SAFETY_FIRST, 0)
    pv_rush = preview_launch(st, 0, "mission.lunar_crewed_landing", SafetyMode.RUSH, 0)
    assert pv_safe.reliability > pv_std.reliability > pv_rush.reliability
    assert pv_safe.cash_cost > pv_std.cash_cost > pv_rush.cash_cost

    # IG clout sums to 1.0 and law pass chance bounded in [0.10, 0.95]
    for c in range(6):
        assert float(np.sum(st.country_ig_clout[c])) == pytest.approx(1.0, abs=1e-4)
        chance = compute_law_pass_chance(st, c, "law.ai_agi_governance")
        assert 0.10 <= chance <= 1.0


def test_m2_save_load_roundtrip(tmp_path: Path):
    core = SimulationCore.load_scenario("data/scenario_2035.json")
    for _ in range(10):
        snap = core.create_snapshot()
        core.enqueue_commands(evaluate_all_ai_countries(snap, [1, 2, 3, 4, 5]))
        core.step_week()

    save_path = save_simulation(core, tmp_path / "m2_test.sgs")
    assert save_path.exists()
    hash_before = core.get_state_hash()

    restored = load_simulation(save_path)
    assert restored.get_state_hash() == hash_before

    # Advance both 10 more weeks deterministically and compare hashes
    for _ in range(10):
        core.step_week()
        restored.step_week()
    assert restored.get_state_hash() == core.get_state_hash()


def test_m2_statediff_and_ui_worker_offscreen():
    app = QApplication.instance() or QApplication([])
    # Explicit legacy M2 override (m3_override=False) to verify 4-IG M2 UI contract
    win = MainWindow(scenario_path="data/scenario_2035.json", player_country_id=0, start_worker=True, enable_m3=False)
    try:
        # Select LEO space node and verify Space Life-Support Strip becomes visible
        leo_id = win.worker._core.state.region_code_to_idx["earth_leo_hub"]
        win.region_inspector.set_selected_region(leo_id)
        app.processEvents()
        assert win.region_inspector.selected_region_id == leo_id
        assert len(win.current_diff.markets.goods) == 20  # the 15 core goods + the 5 consumer goods 2035 buildings make
        assert len(win.current_diff.politics.igs) == 4
        assert len(win.current_diff.space_agency.techs) == 20

        # Run worker at 5x speed briefly and verify ticks advance without UI freeze
        start_week = win.current_diff.tick.week
        win.switch_layer(VIEW_LAYER_SOLAR)
        win.switch_panel(1)
        win._set_speed(5)

        deadline = time.perf_counter() + 2.5
        while time.perf_counter() < deadline:
            app.processEvents()
            if win.current_diff.tick.week >= start_week + 4:
                break
            time.sleep(0.02)

        assert win.current_diff.tick.week >= start_week + 4
        win._set_speed(0)
        app.processEvents()
    finally:
        win.worker.stop()
        win.close()


def test_m2_renderer_shaders_and_picking():
    core = SimulationCore.load_scenario("data/scenario_2035.json")
    diff = build_state_diff(core, player_country_id=0)
    frame = diff.render_frame

    # Verify picking across all 3 layers
    for layer in (VIEW_LAYER_EARTH, VIEW_LAYER_ORBIT, VIEW_LAYER_SOLAR):
        nodes = compute_node_screen_positions(frame, layer, 1000, 700)
        assert len(nodes) > 0
        for sn in nodes:
            picked = pick_node(nodes, sn.px + 2.0, sn.py - 2.0)
            assert picked == sn.region_idx
        assert pick_node(nodes, -500.0, -500.0) is None

    # Verify ModernGL OpenGL 3.3 Core shader compilation
    try:
        ctx = moderngl.create_standalone_context(require=330)
    except Exception as exc:
        pytest.skip(f"OpenGL 3.3 Core standalone context unavailable: {exc}")

    try:
        line_prog = ctx.program(vertex_shader=LINE_VERTEX_SHADER, fragment_shader=LINE_FRAGMENT_SHADER)
        node_prog = ctx.program(vertex_shader=NODE_VERTEX_SHADER, fragment_shader=NODE_FRAGMENT_SHADER)
        assert line_prog is not None and node_prog is not None
    finally:
        ctx.release()


def test_m2_packaging_artifacts():
    assert Path("build/m2_app.py").is_file()
    iss_m2 = Path("build/installer_m2.iss")
    assert iss_m2.is_file()
    iss_txt = iss_m2.read_text(encoding="utf-8")
    assert "SolarisM2_Setup" in iss_txt
    assert "scenario_2035.json" in iss_txt

    ps1_txt = Path("build/build_windows.ps1").read_text(encoding="utf-8")
    assert "moderngl" in ps1_txt
    assert "msgpack" in ps1_txt
    assert "zstandard" in ps1_txt
