"""Exercise the H01/C2 boundary with real orders, routes, cargo and saves."""
import inspect
import os
import subprocess
import sys

import numpy as np
import pytest

from game.core.constants import (
    ESCROW_IN_TRANSIT, ESCROW_LOST, ESCROW_DELIVERED, LAW_SLOT_TRADE,
    OWNER_COUNTRY, STOCKPILE_OFFSET, TRADE_LAW_FREE_TRADE, encode_owner_entity_id,
)
from game.core.engine import SimulationCore
from game.core.persistence import SaveLoadError, load_simulation, save_simulation
from game.economy import market
from game.economy.accounting import verify_invariants
from game.economy.escrow import stage1_clear_escrows
from game.economy.logistics import compute_next_window_weeks
import test_engine_be03_c01 as essential
from test_h01 import _payload, _write


def scenario(mode):
    return SimulationCore.load_scenario("data/scenario_2035.json", seed=42, numeric_contract=mode)


def test_c2_weekly_control():
    """An independent checkout avoids importing the candidate as its own control."""
    root = os.getenv("C2_CHECKOUT")
    if not root:
        pytest.skip("set C2_CHECKOUT to the pinned C2 worktree for the external control")
    assert subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=root, text=True).strip() == (
        "28857a43a6dd8bc6ff1db9a519b0528e2d3dece1")
    script = """
from game.core.engine import SimulationCore
core = SimulationCore.load_scenario('data/scenario_2035.json', seed=42)
for week in range(10):
    core.step_week()
    print(core.state.compute_state_hash())
"""
    expected = subprocess.check_output([sys.executable, "-c", script], cwd=root,
                                       env=dict(os.environ, PYTHONPATH="."), text=True).splitlines()
    a, b = scenario(0), scenario(1)
    assert len(expected) == 10
    for week, control in enumerate(expected, 1):
        b.step_week()
        a.step_week()
        assert a.state.compute_state_hash() == control, (week, "state_hash")


@pytest.mark.parametrize("mode", [0, 1])
def test_kernel_binding(monkeypatch, mode):
    s = scenario(mode).state
    names = ["pop_cash", "pop_basket_target_cost", "pop_basket_spent"]
    for name, value in zip(names, (11., 23., 47.)):
        getattr(s, name).fill(value)
    sig = inspect.signature(market.stage4_clear_markets_and_trade_kernel)
    keys = list(sig.parameters)
    start = keys.index("pop_cash")
    assert keys[start:start+3] == names
    assert keys[-2:] == ["mg_in_idx", "numeric_contract"]
    calls = []

    def inspect_call(*args):
        bound = sig.bind(*args).arguments
        for name in names:
            assert bound[name] is getattr(s, name)
        calls.append(bound["numeric_contract"])
        return s.escrow_next_cargo_id

    monkeypatch.setattr(market, "stage4_clear_markets_and_trade_kernel", inspect_call)
    market.stage4_clear_markets_and_trade(s)
    assert calls == [mode]


def test_h01_phase_vectors_and_window_boundary():
    # Captured with H01 c74eb81, offset 7 and synodic period 93.
    for week, bits in [(86, "0x1.a8e8ea51e7050p-3"), (103, "0x1.4f61a63788f60p-7"),
                       (156, "0x1.cd0e6860ce640p-1"), (993, "0x1.cd0e6860ce64fp-1")]:
        p = market.compute_phase_penalty_c(week, 7, 93, 1)
        assert p.hex() == bits
        assert not compute_next_window_weeks(week, 7, 93, p, 1)[0]
        assert compute_next_window_weeks(week, 7, 93, np.nextafter(p, 1.), 1)[0]
    assert market.compute_phase_penalty_c(99, 0, 1, 1) == 0.


def fuel(mode, treasury=220000., full=False):
    """Country 1 owns markets 1 and 2. Region 2 and its POPs still belong to country 2."""
    core = scenario(mode)
    s = core.state
    sp = 52 - STOCKPILE_OFFSET
    s.region_stockpile.fill(0)
    s.region_stockpile[0, sp] = 10000
    s.region_stockpile_max[:, sp] = 10000
    s.region_stockpile_max[7, sp] = s.region_stockpile[7, sp] = 1
    s.market_owner_country_id[2] = 1
    s.edge_synodic_weeks.fill(1)
    s.edge_capacity_max[6] = 0  # no direct 0 -> 2 path
    s.country_laws[:, LAW_SLOT_TRADE] = TRADE_LAW_FREE_TRADE
    s.country_treasury.fill(treasury)
    s.route_active[0] = 1
    s.route_good_id[0] = 52
    s.route_exporter_market[0] = 0
    s.route_importer_market[0] = 2
    s.route_volume[0] = 50
    s.route_edge_id[0] = s.route_hop_edges[0, 0] = 0
    s.route_hop_count[0] = 1
    s.pop_cash.fill(0)
    s.pop_basket_target_cost.fill(0)
    s.pop_basket_target_cost[6] = 100
    s.pop_basket_target_cost[12] = 200
    if full:
        s.escrow_status.fill(ESCROW_IN_TRANSIT)
    market.stage4_clear_markets_and_trade(s)
    return core


@pytest.mark.parametrize("mode", [0, 1])
def test_real_fuel_guard_and_actual_hop_cost(mode):
    s = fuel(mode).state
    # Stage 4 contracts cost 103850. Only country 1's own POP gap contributes.
    protected = 103850 + 4 * 100 / .05
    assert s.country_treasury[1] == pytest.approx(protected)
    assert s.escrow_buyer_entity_id[0] == encode_owner_entity_id(OWNER_COUNTRY, 1)
    assert list(s.escrow_path_edges[0, :2]) == [0, 2]
    price = s.market_current_price[0, 52]
    for edge in (0, 2):
        r = s.edge_from_region[edge]
        price += (float(s.edge_delta_v[edge]) * s.market_current_price[0, 50] * .05
                  * market.compute_latitude_multiplier(float(s.region_latitude[r])))
    assert s.escrow_amount_money[0] == pytest.approx(4300.)
    assert s.escrow_qty[0] == pytest.approx(4300 / price)
    assert 0 < s.escrow_qty[0] < s.route_volume[0]
    for cash, full in [(210000., False), (220000., True)]:
        rejected = fuel(mode, cash, full).state
        assert rejected.escrow_next_cargo_id == 1
        assert rejected.country_treasury[1] == cash - 103850
        assert rejected.region_stockpile[0, 52 - STOCKPILE_OFFSET] == 10000


@pytest.mark.parametrize("loss", ["waiting", "next", "deliver"])
def test_in_flight_save_and_single_settlement(loss, tmp_path):
    core = fuel(1)
    s = core.state
    s.escrow_eta_week[0] = s.current_week
    s.edge_synodic_weeks[2] = 10
    s.edge_window_offset[2] = 5
    if loss == "next":
        s.edge_capacity_max[2] = 0
    else:
        stage1_clear_escrows(s)
        assert s.escrow_waiting_window[0] == 1
        assert s.escrow_status[0] == ESCROW_IN_TRANSIT
        back = load_simulation(save_simulation(core, tmp_path / "hub.sav"))
        assert back.state.compute_state_hash() == s.compute_state_hash()
        s = back.state
        if loss == "waiting":
            s.edge_capacity_max[2] = 0
        else:
            s.current_week = 5
            stage1_clear_escrows(s)
            assert s.escrow_waiting_window[0] == 0
            s.current_week = int(s.escrow_eta_week[0])
    before = s.country_treasury.copy()
    expected = before.copy()
    expected[int(loss != "deliver")] += 4300
    lost = s.tick_goods_lost[52]
    for _ in range(2):
        stage1_clear_escrows(s)
        np.testing.assert_array_equal(s.country_treasury, expected)
        assert s.escrow_status[0] == (ESCROW_DELIVERED if loss == "deliver" else ESCROW_LOST)
        assert s.tick_goods_lost[52] == lost + (0 if loss == "deliver" else s.escrow_qty[0])


@pytest.mark.parametrize("mode", [0, 1])
def test_reserve_and_weekly_conservation(mode):
    st = essential._state([essential.TIER_LIFE_SUPPORT], stock=150., cash=10000.)
    st.numeric_contract = mode
    assert essential._run_stage3_to_6(st)["bought"][0] == essential.ICE_PER_WEEK
    core = scenario(mode)
    s = core.state
    for week in range(12):
        goods, money = s.snapshot_all_goods(), s.total_system_money()
        core.step_week()
        verify_invariants(s, goods, money)


@pytest.mark.parametrize("damage", ["missing", "truncated", "bool", "seven"])
def test_rejected_payload_preserves_original(tmp_path, damage):
    core = scenario(1)
    original = save_simulation(core, tmp_path / "original.sav")
    raw = original.read_bytes()
    bad = tmp_path / "copy.sav"
    payload = _payload(original)
    if damage == "missing":
        del payload["country_treasury"]
    elif damage == "truncated":
        bad.write_bytes(raw[:20])
    else:
        payload["__save_format__"] = True if damage == "bool" else 7
    if damage != "truncated":
        _write(bad, payload)
    with pytest.raises(SaveLoadError):
        load_simulation(bad)
    with pytest.raises(FileExistsError):
        save_simulation(core, original)
    assert original.read_bytes() == raw
