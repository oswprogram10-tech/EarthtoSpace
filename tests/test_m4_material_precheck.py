"""ETS-M4-UNAVAILABLE-MATERIAL-PRECHECK-R1: an order whose material exists nowhere in the game is refused up front.

Before: 1836 took the deposit for hi-tech and power levels (they need alloys; no building makes them, no stock, no
cargo), kept the orders in the queue, and those held the country's construction capacity, so farms stopped too.
The rule reads this week's facts only: no era table, no list of forbidden buildings, no cancel and no refund.
"""

from __future__ import annotations

import re
from collections import Counter
from pathlib import Path

import numpy as np
import pytest

from game.ai.controller import evaluate_all_ai_countries
from game.core.buildings import (
    BUILD_REJECT_REASON_TEXT,
    BUILDING_CONSTRUCTION_SPECS,
    build_reject_text,
    get_construction_spec,
    good_has_source,
    material_without_source,
)
from game.core.commands import BuildModuleCommand
from game.core.constants import ESCROW_IN_TRANSIT, GOOD_CODE_BY_ID, GOOD_ID_BY_CODE, STOCKPILE_OFFSET
from game.core.engine import SimulationCore
from game.core.persistence import load_simulation, save_simulation

ROOT = Path(__file__).resolve().parents[1]
ALLOYS, STEEL = GOOD_ID_BY_CODE["goods.alloys"], GOOD_ID_BY_CODE["goods.steel"]
PROPELLANTS = GOOD_ID_BY_CODE["goods.propellants"]
REFUSED = "MATERIAL_NO_SOURCE:goods.alloys"
FAB, POWER, FARM = "building.earth_hitech_fab", "building.earth_power_plant", "building.earth_farm"


def _core(name="scenario_1836"):
    return SimulationCore.load_scenario(str(ROOT / "data" / f"{name}.json"), seed=42)


def _order(core, region, key, country=0):
    core.enqueue_commands([BuildModuleCommand(country_id=country, site_id=region, module_type_id=key)])


def _source(st):
    moving = st.escrow_good_id[(st.escrow_status == ESCROW_IN_TRANSIT) & (st.escrow_qty > 0.0)].tolist()
    return lambda g: good_has_source(g, st.bldg_out_good_ids, st.region_stockpile, moving)


def _without_source(st):
    return {k for k, s in BUILDING_CONSTRUCTION_SPECS.items() if material_without_source(s, _source(st)) is not None}


def _old_save_with_waiting_fab(monkeypatch):
    core = _core()
    _order(core, 4, FAB)
    with monkeypatch.context() as m:  # the order as the game before this rule took it
        m.setattr("game.content.orders.economy.material_without_source", lambda *_a: None)
        core.step_week()
    assert len(core.state.construction_queue) == 1
    return core


def test_only_1836_lacks_a_source():
    assert _without_source(_core().state) == {k for k, s in BUILDING_CONSTRUCTION_SPECS.items() if set(s.materials) != {STEEL}}
    for name in ("m1_scenario", "scenario_1957", "scenario_2035"):
        assert _without_source(_core(name).state) == set(), name


@pytest.mark.parametrize("key", [FAB, POWER])
def test_1836_brazil_order_is_refused_before_money_moves(key):
    core, idle = _core(), _core()
    st = core.state
    assert st.country_idx_to_code[0] == "BRZ" and int(st.region_owner_country_id[4]) == 0
    _order(core, 4, key)
    core.step_week()
    idle.step_week()
    assert [why for _c, why in core.last_command_rejections] == [REFUSED]
    assert not st.construction_queue
    assert core.get_state_hash() == idle.get_state_hash()  # no deposit, no queue number, nothing left behind


def test_the_same_order_is_taken_as_soon_as_a_source_exists():
    core = _core()
    st = core.state
    iron_works = next(b for b in range(st.bldg_id.shape[0]) if STEEL in st.bldg_out_good_ids[b])
    slot = int(np.flatnonzero(st.bldg_out_good_ids[iron_works] == -1)[0])
    st.bldg_out_good_ids[iron_works, slot] = ALLOYS  # some building's method lists alloys now
    _order(core, 4, FAB)
    core.step_week()
    assert not core.last_command_rejections and len(core.state.construction_queue) == 1


def test_stock_or_cargo_counts_as_a_source():
    st = _core().state
    outs, stock = st.bldg_out_good_ids, st.region_stockpile.copy()
    assert not good_has_source(PROPELLANTS, outs, stock, []) and good_has_source(PROPELLANTS, outs, stock, [PROPELLANTS])
    stock[7, PROPELLANTS - STOCKPILE_OFFSET] = 0.5
    assert good_has_source(PROPELLANTS, outs, stock, []) and not good_has_source(ALLOYS, outs, stock, [])
    assert good_has_source(STEEL, outs, stock, [])


def test_1836_farm_still_builds_in_two_weeks():
    core = _core()
    st = core.state
    b = next(i for i in range(st.bldg_id.shape[0]) if int(st.bldg_region_id[i]) == 4 and st.bldg_idx_to_key[i] == FARM)
    before = int(st.bldg_level[b])
    _order(core, 4, FARM)
    core.step_week()
    assert not core.last_command_rejections and len(st.construction_queue) == 1
    core.step_week()
    assert int(st.bldg_level[b]) == before + 1 and not st.construction_queue


def test_1836_ai_builds_instead_of_waiting_for_alloys():
    core = _core()
    st, n = core.state, int(core.state.country_id.shape[0])
    money, ordered, done = st.total_system_money(), Counter(), Counter()
    for _ in range(60):
        cmds = evaluate_all_ai_countries(core.create_snapshot(), list(range(n)))
        core.enqueue_commands(cmds)
        for c in cmds:
            if isinstance(c, BuildModuleCommand):
                assert material_without_source(get_construction_spec(c.module_type_id), _source(st)) is None
                ordered[int(c.country_id)] += 1
        core.step_week()
        assert not [w for c, w in core.last_command_rejections if isinstance(c, BuildModuleCommand)]
        done.update(int(e["country_id"]) for e in core.last_week_events if e.get("type") == "CONSTRUCTION_COMPLETE")
    for c in range(n):  # every country, not the total: Brazil alone finished nothing before
        assert ordered[c] >= 10 and done[c] >= ordered[c] - 2, (st.country_idx_to_code[c], ordered[c], done[c])
    assert abs(st.total_system_money() - money) < 1e-3


def test_waiting_projects_of_an_old_save_are_neither_cancelled_nor_refunded(tmp_path, monkeypatch):
    core = _old_save_with_waiting_fab(monkeypatch)
    paid = dict(core.state.construction_queue[0])
    again = load_simulation(save_simulation(core, tmp_path / "old.sav"))
    for _ in range(6):
        core.step_week()
        again.step_week()
        assert core.get_state_hash() == again.get_state_hash()
    q, = again.state.construction_queue
    assert (q["queue_id"], q["escrow_cash"], q["points_done"]) == (paid["queue_id"], paid["escrow_cash"], 0.0)
    assert q["stalled_reason"] == "MISSING_goods.alloys"


def test_1957_alloy_building_still_completes():
    core = _core("scenario_1957")
    st = core.state
    r = int(st.bldg_region_id[next(i for i, k in enumerate(st.bldg_idx_to_key) if k == POWER)])
    _order(core, r, POWER, int(st.region_owner_country_id[r]))
    for _ in range(12):
        core.step_week()
        assert not core.last_command_rejections
    assert not st.construction_queue


def test_order_refusals_are_told_in_korean():
    src = (ROOT / "game" / "content" / "orders" / "economy.py").read_text(encoding="utf-8")
    branch = src.split("def build_module(sheet: WeekOrders, cmd: BuildModuleCommand)")[1].split("\ndef change_method(")[0]
    codes = set(re.findall(r'sheet\.reject\(cmd, "([A-Z_]+)"\)', branch))
    assert codes == set(BUILD_REJECT_REASON_TEXT)
    assert all(re.search("[가-힣]", build_reject_text(c)) for c in codes)
    text = build_reject_text(REFUSED)
    assert text == ("지금 '우주 합금' 구할 곳 없음"
                    "(만드는 시설·재고·운송 중인 물량이 모두 없음). 공사비는 나가지 않았습니다")
    assert GOOD_CODE_BY_ID[ALLOYS] in REFUSED
