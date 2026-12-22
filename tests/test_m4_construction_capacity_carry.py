"""ETS-M4-CONSTRUCTION-CAPACITY-CARRY: in an old save, a project whose material exists nowhere gives its capacity on.

Before, the order stage set aside the points a project wished for, and nothing gave them back when no material came: in
1836 the expansions that wait for alloys took each country's whole capacity and the farms and mills behind them never
even ordered their steel. Only a country with such a project passes capacity on. A shortage that ends by itself (M1 waits
for propellants another region makes) is left alone, so every game without such a project stays the same week by week.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from game.core.commands import BuildModuleCommand
from game.core.constants import GOOD_ID_BY_CODE
from game.core.engine import SimulationCore
from game.core.persistence import load_simulation, save_simulation

ROOT = Path(__file__).resolve().parents[1]
ALLOYS, STEEL = GOOD_ID_BY_CODE["goods.alloys"], GOOD_ID_BY_CODE["goods.steel"]
FIXTURE = ROOT / "tests" / "fixtures" / "m4_stuck_1836"
FAB, FARM = "building.earth_hitech_fab", "building.earth_farm"


def _fix_capacity(core, capacity: float) -> None:
    """One fixed weekly capacity for every country instead of the construction sector's."""
    core._update_country_construction_capacity = lambda: core.state.country_construction_capacity.fill(capacity)
    core.state.country_construction_capacity.fill(capacity)


def _game(capacity: float = 0.0) -> tuple[SimulationCore, int]:
    core = SimulationCore.load_scenario(ROOT / "data/scenario_1836.json", seed=42)
    if capacity:
        _fix_capacity(core, capacity)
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


def _old_save(capacity: float = 0.0) -> tuple[SimulationCore, int, list[int], list[int]]:
    """A format 6 save of the game before new orders without a source were refused: Prussia's queue holds four
    manufactories (their alloys exist nowhere) and three farms behind them. A new game cannot make this queue."""
    core = load_simulation(FIXTURE / "prussia_w0.sav")
    if capacity:
        _fix_capacity(core, capacity)
    ids = [[i for i, q in sorted(_queue(core).items()) if q["module_key"] == key] for key in (FAB, FARM)]
    return core, core.state.country_code_to_idx["PRU"], ids[0], ids[1]


def _queue(core) -> dict[int, dict]:
    return {q["queue_id"]: q for q in core.state.construction_queue}


def test_the_old_save_is_the_one_described():
    core, _cid, fabs, farms = _old_save()
    told = json.loads((FIXTURE / "prussia_w0.json").read_text(encoding="utf-8"))
    assert core.get_state_hash() == told["state_hash"]
    assert [(q["queue_id"], q["module"]) for q in told["queue"]] == [(i, FAB) for i in fabs] + [(i, FARM) for i in farms]
    assert (len(fabs), len(farms)) == (4, 3)


def test_the_projects_behind_a_blocked_one_are_built_the_same_weeks():
    core, _cid, fabs, farms = _old_save(capacity=30.0)
    st = core.state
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
    assert waiting["points_done"] == 0.0
    assert float(waiting["materials_buffered"].get(str(STEEL), 0.0)) == 0.0


def test_blocked_projects_far_behind_do_not_pile_up_materials():
    core, _cid, fabs, (farm, *_later) = _old_save(capacity=30.0)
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
    core, _cid, fabs, (farm, *_later) = _old_save(capacity=30.0)
    core.step_week()
    assert _queue(core)[farm]["points_done"] > 0.0
    farm_made = _queue(core)[farm]["points_done"]
    item = _queue(core)[fabs[0]]
    item["materials_buffered"] = {g: float(q) for g, q in item["materials_remaining"].items()}
    core.step_week()
    assert item["points_done"] == pytest.approx(min(30.0, item["required_points"]))
    assert _queue(core)[farm]["points_done"] == pytest.approx(farm_made + max(0.0, 30.0 - item["points_done"]))


def test_money_is_conserved_and_a_save_goes_on_the_same(tmp_path):
    core, _cid, _fabs, _farms = _old_save()
    st = core.state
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


def test_an_empty_deposit_keeps_no_capacity_where_capacity_is_passed_on():
    """Brazil's #350: 190 of 200 points, no deposit money left, 10 points set aside every week and never made."""
    core, cid, fabs, (first, second, _third) = _old_save(capacity=30.0)
    item = _queue(core)[first]
    core.state.country_treasury[cid] += item["escrow_cash"]  # the money stays in the world
    item["escrow_cash"] = 0.0
    core.step_week()
    assert item["points_done"] == 0.0 and item["escrow_cash"] == 0.0  # it stays as it is: no refund, no top-up
    assert _queue(core)[second]["points_done"] == pytest.approx(30.0)
    assert all(_queue(core)[q]["points_done"] == 0.0 for q in fabs)


def test_an_empty_deposit_alone_changes_nothing():
    """Without a project whose material exists nowhere the queue is worked as before."""
    core, cid = _game(capacity=30.0)
    first, second = _order(core, cid, FARM, 2)
    item = _queue(core)[first]
    core.state.country_treasury[cid] += item["escrow_cash"]
    item["escrow_cash"] = 0.0
    core.step_week()
    assert item["points_done"] == 0.0 and float(item["required_points"]) >= 30.0
    assert _queue(core)[second]["points_done"] == 0.0
    assert _queue(core)[second]["stalled_reason"] == "MISSING_goods.steel"  # what main records for one it did not reach


def test_a_shortage_that_ends_by_itself_passes_nothing_on():
    core, cid = _game(capacity=30.0)
    ids = _order(core, cid, FARM, 2)
    st = core.state
    makers = st.bldg_out_good_ids == STEEL
    assert makers.any()
    st.bldg_prev_tick_actual_output[makers] = 0.0  # no steel this week, but there are works that make it
    core.step_week()
    assert core._passing_countries == set()
    first, second = (_queue(core)[q] for q in ids)
    assert first["points_done"] == 0.0 and first["stalled_reason"] == "MISSING_goods.steel"
    assert not any(second["materials_buffered"].values())
