"""ETS-M4-CONSTRUCTION-CAPACITY-CARRY-R1: capacity a project cannot use this week passes to the projects behind it.

Before, the order stage set aside the points a project wished for, and nothing gave them back when no material came: in
1836 the expansions that wait for alloys took each country's whole capacity and the farms and mills behind them never
even ordered their steel.
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

from game.core.commands import BuildModuleCommand
from game.core.constants import GENERAL_GOOD_END, GOOD_ID_BY_CODE
from game.core.engine import STALL_WAITING_CAPACITY, SimulationCore
from game.core.persistence import load_simulation, save_simulation

ROOT = Path(__file__).resolve().parents[1]
ALLOYS, STEEL = GOOD_ID_BY_CODE["goods.alloys"], GOOD_ID_BY_CODE["goods.steel"]
FAB, FARM = "building.earth_hitech_fab", "building.earth_farm"


def _game(capacity: float = 0.0) -> tuple[SimulationCore, int]:
    core = SimulationCore.load_scenario(ROOT / "data/scenario_1836.json", seed=42)
    if capacity:  # one fixed weekly capacity for every country instead of the construction sector's
        core._update_country_construction_capacity = lambda: core.state.country_construction_capacity.fill(capacity)
        core.state.country_construction_capacity.fill(capacity)
    return core, core.state.country_code_to_idx["PRU"]


def _order(core, cid: int, key: str, n: int) -> list[int]:
    st = core.state
    sites = [r for r in range(st.region_id.shape[0])
             if int(st.region_owner_country_id[r]) == cid and (r, key) in st.bldg_code_to_idx][:n]
    assert len(sites) == n
    st.country_treasury[cid] += 1e7
    core.enqueue_commands([BuildModuleCommand(country_id=cid, site_id=r, module_type_id=key) for r in sites])
    before = {q["queue_id"] for q in st.construction_queue}
    core.apply_pending_commands()
    assert not core.last_command_rejections
    return [q["queue_id"] for q in st.construction_queue if q["queue_id"] not in before]


def _old_fabs(core, cid: int, n: int) -> list[int]:
    """Manufactory orders as a save of an older version holds them. A new one is refused (its alloys exist nowhere),
    so only the taking of the order is played as the game did it before; every week after that is the present game."""
    with pytest.MonkeyPatch.context() as m:
        m.setattr("game.core.engine.material_without_source", lambda *_a: None)
        return _order(core, cid, FAB, n)


def _queue(core) -> dict[int, dict]:
    return {q["queue_id"]: q for q in core.state.construction_queue}


def test_the_projects_behind_a_blocked_one_are_built_the_same_weeks():
    core, cid = _game(capacity=30.0)
    st = core.state
    fabs = _old_fabs(core, cid, 2)
    farms = _order(core, cid, FARM, 1)
    farm = _queue(core)[farms[0]]
    escrow = {q: _queue(core)[q]["escrow_cash"] for q in fabs}
    level = int(st.bldg_level[farm["building_id"]])
    need = float(farm["required_points"])
    core.step_week()
    assert float(farm["points_done"]) == pytest.approx(min(30.0, need), rel=1e-6)  # its steel was ordered and came in week 1
    for _ in range(8):
        core.step_week()
    assert int(st.bldg_level[farm["building_id"]]) == level + 1 and farms[0] not in _queue(core)
    for q in fabs:  # the blocked orders stay as they are: not cancelled, not refunded, not built, nothing given to them
        item = _queue(core)[q]
        assert item["points_done"] == 0.0 and item["stalled_reason"] == "MISSING_goods.alloys"
        assert float(item["materials_buffered"].get(str(ALLOYS), 0.0)) == 0.0
        assert 0.0 < item["escrow_cash"] <= escrow[q]


def test_capacity_is_never_spent_twice_and_goes_by_queue_order():
    core, cid = _game(capacity=30.0)
    ids = _order(core, cid, FARM, 6)
    done = {q: 0.0 for q in ids}
    for _ in range(4):
        core.step_week()
        now = {q: float(_queue(core)[q]["points_done"]) if q in _queue(core) else None for q in ids}
        made = sum((v if v is not None else done[q]) - done[q] for q, v in now.items())
        assert made <= 30.0 + 1e-9
        done = {q: v if v is not None else done[q] for q, v in now.items()}
        live = [done[q] for q in ids if now[q] is not None]
        assert live == sorted(live, reverse=True)  # an earlier order is never behind a later one
    waiting = _queue(core)[ids[-1]]
    assert waiting["points_done"] == 0.0 and waiting["stalled_reason"] == STALL_WAITING_CAPACITY  # not "no steel"
    assert float(waiting["materials_buffered"].get(str(STEEL), 0.0)) == 0.0


def test_blocked_projects_far_behind_do_not_pile_up_materials():
    core, cid = _game(capacity=30.0)
    fabs = _old_fabs(core, cid, 4)
    farm = _order(core, cid, FARM, 1)[0]
    item = _queue(core)[farm]
    core.step_week()
    assert float(item["points_done"]) == pytest.approx(min(30.0, float(item["required_points"])))
    core.step_week()
    core.step_week()
    queue = _queue(core)
    # The first one takes the whole wish of the country as before; the others never had a turn and must not buy steel
    for q in fabs[1:]:
        assert queue[q]["stalled_reason"] == "MISSING_goods.alloys" and not any(queue[q]["materials_buffered"].values())


def test_a_blocked_project_goes_first_again_once_its_material_is_there():
    core, cid = _game(capacity=30.0)
    fab = _old_fabs(core, cid, 1)[0]
    farm = _order(core, cid, FARM, 1)[0]
    item = _queue(core)[fab]
    item["materials_buffered"] = {g: float(q) for g, q in item["materials_remaining"].items()}
    core.step_week()
    assert item["points_done"] == pytest.approx(min(30.0, item["required_points"]))
    assert _queue(core)[farm]["points_done"] == pytest.approx(max(0.0, 30.0 - item["points_done"]))


def test_the_supply_it_reads_is_the_supply_the_market_sells(monkeypatch):
    core, cid = _game()
    st = core.state
    _old_fabs(core, cid, 1)  # never finishes, so the queue is read every week
    core.step_week()
    seen = {}
    real = core.general_supply_this_week

    def spy():
        seen["supply"] = real()
        return seen["supply"]

    monkeypatch.setattr(core, "general_supply_this_week", spy)
    for _ in range(3):
        seen.clear()
        core.step_week()
        assert np.allclose(st.market_sell_orders[:, :GENERAL_GOOD_END], seen["supply"], rtol=1e-12, atol=1e-9)


def test_money_is_conserved_and_a_save_goes_on_the_same(tmp_path):
    core, cid = _game()
    st = core.state
    _old_fabs(core, cid, 3)
    _order(core, cid, FARM, 3)
    for _ in range(6):
        before = core.get_total_system_money()
        core.step_week()
        change = core.get_total_system_money() - before - (st.tick_money_minted - st.tick_money_burned)
        assert abs(change) < 1e-9 * before
    again = load_simulation(save_simulation(core, tmp_path / "q.sav"))
    for _ in range(4):
        core.step_week()
        again.step_week()
    assert core.state.compute_state_hash() == again.state.compute_state_hash()


def test_a_project_without_deposit_money_keeps_its_capacity_as_before():
    """Only materials nobody can sell pass capacity on; an empty deposit is a separate open question."""
    core, cid = _game(capacity=30.0)
    first, second = _order(core, cid, FARM, 2)
    item = _queue(core)[first]
    core.state.country_treasury[cid] += item["escrow_cash"]  # the money stays in the world
    item["escrow_cash"] = 0.0
    core.step_week()
    left = max(0.0, 30.0 - float(item["required_points"]))
    assert item["points_done"] == 0.0
    assert _queue(core)[second]["points_done"] == pytest.approx(left)
    if left == 0.0:
        assert _queue(core)[second]["stalled_reason"] == STALL_WAITING_CAPACITY
