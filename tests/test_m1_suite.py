"""Full M1 DoD pytest verification suite (P0 Spec 2 §1-2)."""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np

from build.sol_drift import capture_sol, sol_drift
from game.core.constants import (
    LOCAL_ELECTRICITY,
    LOCAL_OXYGEN,
    LOCAL_THERMAL,
    LOCAL_WATER,
    PROF_NAME_BY_ID,
    PhasePenalty,
)
from game.core.engine import SimulationCore

SCENARIO_PATH = Path("data/m1_scenario.json")


def test_m1_scenario_initial_balances():
    """Verify 3-node initial power/thermal/oxygen surplus balances and profession ratios match P0 Spec 2 §1."""
    raw = json.loads(SCENARIO_PATH.read_text(encoding="utf-8"))
    regions = {r["code"]: r for r in raw["regions"]}
    assert set(regions.keys()) == {"earth_home", "leo_station_alpha", "neo_asteroid_1"}

    # Check leo_station_alpha §1.2.1 balances: power 160 vs 145 (+15), thermal 100 vs 55 (+45), O2/H2O 6000 vs 5000 (+1000)
    leo = regions["leo_station_alpha"]
    leo_bldgs = {b["key"]: b for b in leo["buildings"]}
    leo_power_gen = sum(b.get("power_cap_per_lvl", 0.0) * b["level"] for b in leo["buildings"])
    leo_power_req = leo["base_power_load"] + sum(b.get("power_req_per_lvl", 0.0) * b["level"] for b in leo["buildings"])
    leo_heat_cap = sum(b.get("thermal_cap_per_lvl", 0.0) * b["level"] for b in leo["buildings"])
    leo_heat_gen = leo["base_heat_load"] + sum(b.get("heat_gen_per_lvl", 0.0) * b["level"] for b in leo["buildings"])
    assert leo_power_gen == 160.0
    assert leo_power_req == 145.0
    assert leo_heat_cap == 100.0
    assert leo_heat_gen == 55.0
    assert leo["stockpiles"]["local.oxygen"]["amount"] == 20000.0
    assert leo["stockpiles"]["local.water"]["amount"] == 20000.0
    assert leo_bldgs["life_support"]["outputs"]["local.oxygen"] * leo_bldgs["life_support"]["level"] == 6000.0

    # Check neo_asteroid_1 §1.2.2 balances: power 120 vs 90 (+30), thermal 100 vs 55 (+45), O2/H2O 3000 vs 2000 (+1000)
    neo = regions["neo_asteroid_1"]
    neo_bldgs = {b["key"]: b for b in neo["buildings"]}
    neo_power_gen = sum(b.get("power_cap_per_lvl", 0.0) * b["level"] for b in neo["buildings"])
    neo_power_req = neo["base_power_load"] + sum(b.get("power_req_per_lvl", 0.0) * b["level"] for b in neo["buildings"])
    neo_heat_cap = sum(b.get("thermal_cap_per_lvl", 0.0) * b["level"] for b in neo["buildings"])
    neo_heat_gen = neo["base_heat_load"] + sum(b.get("heat_gen_per_lvl", 0.0) * b["level"] for b in neo["buildings"])
    assert neo_power_gen == 120.0
    assert neo_power_req == 90.0
    assert neo_heat_cap == 100.0
    assert neo_heat_gen == 55.0
    assert neo["stockpiles"]["local.oxygen"]["amount"] == 8000.0
    assert neo["stockpiles"]["local.water"]["amount"] == 8000.0
    assert neo_bldgs["life_support"]["outputs"]["local.oxygen"] * neo_bldgs["life_support"]["level"] == 3000.0

    # Check §1.3 profession ratios on every building
    expected_ratios = {
        "grain_farm": {"FARMER": 0.90, "LABORER": 0.10},
        "earth_mine": {"MINER": 0.85, "MACHINIST": 0.15},
        "steel_mill": {"MACHINIST": 0.35, "ENGINEER": 0.15, "CLERK": 0.05, "LABORER": 0.45},
        "alloy_semiconductor_fab": {"MACHINIST": 0.35, "ENGINEER": 0.15, "CLERK": 0.05, "LABORER": 0.45},
        "earth_power_plant": {"MACHINIST": 0.40, "ENGINEER": 0.40, "CLERK": 0.20},
        "earth_spaceport": {"MACHINIST": 0.40, "ENGINEER": 0.40, "CLERK": 0.20},
        "space_hab_module": {"MACHINIST": 0.40, "ENGINEER": 0.40, "LABORER": 0.20},
        "life_support": {"MACHINIST": 0.40, "ENGINEER": 0.40, "LABORER": 0.20},
        "solar_array": {"MACHINIST": 0.40, "ENGINEER": 0.40, "LABORER": 0.20},
        "space_reactor": {"MACHINIST": 0.40, "ENGINEER": 0.40, "LABORER": 0.20},
        "radiator": {"MACHINIST": 0.40, "ENGINEER": 0.40, "LABORER": 0.20},
        "radiation_shield_dome": {"MACHINIST": 0.40, "ENGINEER": 0.40, "LABORER": 0.20},
        "space_isru_plant": {"MINER": 0.60, "MACHINIST": 0.15, "ENGINEER": 0.25},
        "asteroid_metal_mine": {"MINER": 0.60, "ENGINEER": 0.25, "MACHINIST": 0.15},
        "orbital_shipyard": {"MACHINIST": 0.50, "ENGINEER": 0.30, "CLERK": 0.05, "LABORER": 0.15},
    }
    core = SimulationCore.load_scenario(SCENARIO_PATH)
    for b_idx in range(core.state.bldg_id.shape[0]):
        key = core.state.bldg_idx_to_key[b_idx]
        if key not in expected_ratios:
            continue
        slots = core.state.bldg_job_slots[b_idx]
        tot = int(np.sum(slots))
        for prof_name, frac in expected_ratios[key].items():
            pid = PROF_NAME_BY_ID.index(prof_name)
            assert abs((slots[pid] / tot) - frac) < 1e-6, f"{key} {prof_name} ratio mismatch"


def test_m1_steady_state_100w():
    """3-node 100-week run: 0% bankruptcy, SoL within ±15%, market prices in 25%..175%."""
    core = SimulationCore.load_scenario(SCENARIO_PATH)
    initial_sol = capture_sol(core.state)  # B2-FIX-04 B203-ID02: per permanent pop UID, not the external id
    base_prices = {good: core.market.get_base_price(good) for good in core.registered_goods}

    for _ in range(100):
        core.step_week()

    for building in core.buildings:
        assert not building.is_bankrupt, f"Building bankrupt: {building.key} (id={building.id}) at week {core.current_week}"
        assert building.cash_reserve > 0.0, f"Cash reserve depleted: {building.key} (id={building.id})"

    drift = sol_drift(initial_sol, core.state)
    assert drift.complete, f"pops retired during the run (check lifecycle / survival): {drift.retired_uids}"
    assert drift.compared == len(initial_sol)
    for uid, delta_sol in drift.by_uid.items():
        assert delta_sol <= 0.15, f"SoL drift exceeded +-15%: Pop uid {uid}, drift {delta_sol:.4f}"

    for good in core.registered_goods:
        price = core.market.get_current_price(good)
        p_base = base_prices[good]
        assert 0.25 * p_base <= price <= 1.75 * p_base, f"Price out of bounds: {good}={price} (base={p_base})"


def test_m1_stockpile_and_window_cycle():
    """Verify off-window stockpile drawdown, launch-window reorder dispatch, 8-week delivery, and escrow settlement."""
    core = SimulationCore.load_scenario(SCENARIO_PATH)
    leo_node = core.get_node("leo_station_alpha")
    neo_node = core.get_node("neo_asteroid_1")

    initial_leo_ice = leo_node.get_stockpile("goods.water_ice")
    initial_neo_nf = neo_node.get_stockpile("goods.nuclear_fuel")

    non_window_seen = False
    window_order_placed = False
    order_week = -1
    leo_ice_before_arrival = 0.0
    neo_nf_before_arrival = 0.0
    delivery_verified = False

    # Baseline = stock when the window closes. Reorders use the whole-path lead time, so the base
    # tops up during the open window and may sit above its scenario start when the window closes;
    # what must hold is that nothing arrives while it is closed (stock only draws down from there).
    off_start_leo_ice = initial_leo_ice
    off_start_neo_nf = initial_neo_nf

    for _ in range(75):
        penalty = core.orbit_graph.get_phase_penalty("leo_station_alpha", "neo_asteroid_1")
        if penalty >= PhasePenalty.WINDOW_THRESHOLD and not non_window_seen:
            off_start_leo_ice = leo_node.get_stockpile("goods.water_ice")
            off_start_neo_nf = neo_node.get_stockpile("goods.nuclear_fuel")
        core.step_week()
        cur_leo_ice = leo_node.get_stockpile("goods.water_ice")
        cur_neo_nf = neo_node.get_stockpile("goods.nuclear_fuel")

        if penalty >= PhasePenalty.WINDOW_THRESHOLD:
            non_window_seen = True
            assert cur_leo_ice < off_start_leo_ice, "LEO water_ice must draw down from local stockpile during off-window"
            assert cur_neo_nf < off_start_neo_nf, "NEO nuclear_fuel must draw down from local stockpile during off-window"
        elif penalty < PhasePenalty.WINDOW_THRESHOLD and non_window_seen and not window_order_placed:
            in_transit_neo = [c for c in core.logistics.in_transit_cargos if c.destination == "neo_asteroid_1"]
            in_transit_leo = [c for c in core.logistics.in_transit_cargos if c.destination == "leo_station_alpha" and c.origin == "neo_asteroid_1"]
            assert len(in_transit_neo) > 0, "Launch window must trigger escrow replenishment to neo_asteroid_1"
            assert len(in_transit_leo) > 0, "Launch window must trigger escrow water_ice shipment to leo_station_alpha"
            window_order_placed = True
            order_week = core.current_week
            leo_ice_before_arrival = cur_leo_ice
            neo_nf_before_arrival = cur_neo_nf

        if window_order_placed and core.current_week == order_week + 8:
            assert leo_node.get_stockpile("goods.water_ice") > leo_ice_before_arrival, "8-week flight must deliver water_ice to LEO"
            assert neo_node.get_stockpile("goods.nuclear_fuel") > neo_nf_before_arrival, "8-week flight must deliver nuclear_fuel to NEO"
            assert core.ledger.verify_escrow_settled(leo_node.id)
            assert core.ledger.verify_escrow_settled(neo_node.id)
            delivery_verified = True
            break

    assert window_order_placed, "Synodic launch window did not reopen within 75 weeks"
    assert delivery_verified, "8-week orbital transfer arrival was not verified"


def test_fault_3a_mild_power_drop():
    """Mild power drop (-20%): Tier 3 shipyard reduced, Tier 0~2 maintained at 1.0, 0 deaths."""
    core = SimulationCore.load_scenario(SCENARIO_PATH)
    station = core.get_node("leo_station_alpha")
    station.override_power_generation(128.0)  # 160 -> 128 MW

    core.step_week()

    assert station.get_building("orbital_shipyard").throughput < 1.0
    assert station.get_building("life_support").throughput == 1.0
    assert station.get_building("radiator").throughput == 1.0
    assert station.weekly_deaths == 0


def test_fault_3b_severe_power_drop():
    """Severe power drop (-65%): shipyard stopped (0.0), life support degraded (<1.0), O2 stockpile drawn, 0 deaths."""
    core = SimulationCore.load_scenario(SCENARIO_PATH)
    station = core.get_node("leo_station_alpha")
    initial_o2_stock = station.get_stockpile("local.oxygen")
    station.override_power_generation(56.0)  # 160 -> 56 MW

    core.step_week()

    assert station.get_building("orbital_shipyard").throughput == 0.0
    assert station.get_building("life_support").throughput < 1.0
    assert station.get_stockpile("local.oxygen") < initial_o2_stock
    assert station.weekly_deaths == 0


def test_fault_3c_oxygen_depletion():
    """Oxygen tank depleted under power drop: deficitRatio > 0, deaths > 0, radicals spike."""
    core = SimulationCore.load_scenario(SCENARIO_PATH)
    station = core.get_node("leo_station_alpha")
    station.override_power_generation(56.0)
    station.set_stockpile("local.oxygen", 0.0)

    initial_radicals = station.total_radicals
    core.step_week()

    assert station.get_deficit_ratio("local.oxygen") > 0.0
    assert station.weekly_deaths > 0
    assert station.total_radicals > initial_radicals


def test_fault_3d_power_recovery():
    """100% power recovery: life_support returns to 1.0, deficit disappears, O2 stockpile refills."""
    core = SimulationCore.load_scenario(SCENARIO_PATH)
    station = core.get_node("leo_station_alpha")
    station.override_power_generation(56.0)
    station.set_stockpile("local.oxygen", 5000.0)
    core.step_week()

    station.override_power_generation(160.0)
    current_o2 = station.get_stockpile("local.oxygen")
    core.step_week()

    assert station.get_building("life_support").throughput == 1.0
    assert station.get_deficit_ratio("local.oxygen") == 0.0
    assert station.get_stockpile("local.oxygen") > current_o2


def test_goods_conservation_invariant():
    """Verify exact mass/quantity conservation across all 66 goods (< 1e-6) for 20 weeks."""
    core = SimulationCore.load_scenario(SCENARIO_PATH)
    for _ in range(20):
        snap_start = core.snapshot_all_goods()
        prod, cons, lost = core.step_week_with_metrics()
        snap_end = core.snapshot_all_goods()

        for g in core.registered_goods:
            expected = snap_start[g] + prod[g] - cons[g] - lost[g]
            assert abs(snap_end[g] - expected) < 1e-6, f"Goods conservation violation for {g}: diff={abs(snap_end[g] - expected)}"


def test_money_accounting_invariant():
    """Verify closed-loop currency accounting across all entities & escrows (< 1e-4) for 20 weeks."""
    core = SimulationCore.load_scenario(SCENARIO_PATH)
    for _ in range(20):
        m_start = core.get_total_system_money()
        minted, burned = core.step_week_money_metrics()
        m_end = core.get_total_system_money()

        expected_money = m_start + minted - burned
        assert abs(m_end - expected_money) < 1e-4, f"Money conservation violation: diff={abs(m_end - expected_money)}"


def test_determinism_and_benchmark(benchmark):
    """Verify 100% deterministic SHA-256 state hash across runs & mean tick < 10ms after warmup."""
    def run_simulation(seed: int) -> str:
        c = SimulationCore.load_scenario(SCENARIO_PATH, seed=seed)
        for _ in range(100):
            c.step_week()
        return c.get_state_hash()

    hash1 = run_simulation(seed=42)
    hash2 = run_simulation(seed=42)
    assert hash1 == hash2, "Determinism failure: identical seed produced different state hashes"

    core = SimulationCore.load_scenario(SCENARIO_PATH, seed=42)
    for _ in range(5):
        core.step_week()  # Numba JIT warmup

    def tick_step() -> None:
        core.step_week()

    benchmark(tick_step)
    mean_sec = float(benchmark.stats["mean"])
    print(f"\n[M1 BENCHMARK] Numba post-warmup mean weekly tick = {mean_sec * 1000.0:.3f} ms")
    assert mean_sec < 0.010, f"Weekly tick exceeded 10ms target: {mean_sec * 1000.0:.3f} ms"


def test_m1_construction_queue_with_ai_260_weeks_is_the_recorded_one():
    """M1 with the AI on, seed 42: the values are main 5f31c86's. From week 131 on a mine (#34) waits for propellants that
    another region makes; the projects behind it wait too, and nothing may give them its capacity. Repairs of old 1836
    queues must not reach here (integration R1 did: #33 went on to 90.79 points and 140 building levels).

    The even staffing of growing colonies (test_bennu_long_staffing.py) moved two of them, region 1's people (378 -> 371)
    and the treasury (155184623.703778 -> 155191419.940256); the queue and the building levels are still 5f31c86's."""
    from game.ai import evaluate_all_ai_countries

    core = SimulationCore.load_scenario(SCENARIO_PATH, seed=42)
    st = core.state

    def points():
        return {int(q["queue_id"]): round(float(q["points_done"]), 5) for q in st.construction_queue}

    for week in range(1, 261):
        cmds = evaluate_all_ai_countries(core.create_snapshot(), list(range(st.country_id.shape[0])))
        if cmds:
            core.enqueue_commands(cmds)
        core.step_week()
        if week == 130:
            assert points() == {30: 259.99999, 31: 359.93208, 32: 284.1498, 33: 28.86555}
        if week == 131:
            assert points() == {34: 0.0, 30: 259.99999, 31: 359.93208, 32: 284.1498, 33: 28.86555}
    assert points() == {34: 0.0, 30: 259.99999, 31: 359.93208, 32: 284.1498, 33: 28.86555, 35: 0.0, 36: 0.0}
    assert int(st.bldg_level.sum()) == 107
    assert [int(st.pop_size[st.pop_region_id == r].sum()) for r in range(3)] == [5357982, 371, 2147]
    assert abs(float(st.country_treasury[0]) - 155191419.940256) < 1.0
