"""ETS-M4-ECON-COVERAGE-R1: a construction order whose material belongs to a later era is refused up front.

Before: 1836 took the deposit for hi-tech and power levels (they need alloys, an Era 3 good nobody makes in 1836), kept
them in the queue for good, and the stuck projects held the country's construction capacity, so farms stopped too.
"""

from __future__ import annotations

import re
from collections import Counter
from pathlib import Path

import pytest

from game.ai.controller import evaluate_all_ai_countries
from game.core.buildings import (
    BUILDING_CONSTRUCTION_SPECS,
    MATERIAL_UNLOCK_ERA,
    build_reject_text,
    get_construction_spec,
    material_era_lock,
)
from game.core.commands import BuildModuleCommand
from game.core.constants import GOOD_CODE_BY_ID, GOOD_ID_BY_CODE
from game.core.engine import SimulationCore
from game.core.persistence import load_simulation, save_simulation

ROOT = Path(__file__).resolve().parents[1]
S1836, S1957, S2035 = (str(ROOT / "data" / f"scenario_{y}.json") for y in (1836, 1957, 2035))
ALLOYS = GOOD_ID_BY_CODE["goods.alloys"]
LOCK = "MATERIAL_ERA_LOCKED:goods.alloys:3"
FAB, POWER, FARM = "building.earth_hitech_fab", "building.earth_power_plant", "building.earth_farm"


def _order(core, region, key, country=0):
    core.enqueue_commands([BuildModuleCommand(country_id=country, site_id=region, module_type_id=key)])


def test_material_eras_are_the_master_design_table():
    text = (ROOT / "docs" / "design" / "master_design_v4.1.md").read_text(encoding="utf-8")
    table = {m[0].replace("\\", ""): m[1] for m in
             re.findall(r"^\|[^\n]*?\((goods\.[a-z0-9\\_]+)\)[^|\n]*\|\s*\d+\s*\|\s*Era ([0-9\\~]+)\s*\|", text, re.M)}
    assert len(table) == 57
    used = {g for s in BUILDING_CONSTRUCTION_SPECS.values() for g in s.materials}
    assert used == set(MATERIAL_UNLOCK_ERA)
    assert {GOOD_CODE_BY_ID[g]: str(e) for g, e in MATERIAL_UNLOCK_ERA.items()} == \
        {GOOD_CODE_BY_ID[g]: table[GOOD_CODE_BY_ID[g]] for g in used}


def test_only_1836_is_affected():
    locked = {era: {k for k, s in BUILDING_CONSTRUCTION_SPECS.items() if material_era_lock(s, era)} for era in range(1, 7)}
    steel_only = {k for k, s in BUILDING_CONSTRUCTION_SPECS.items() if ALLOYS not in s.materials}
    assert locked[1] == locked[2] == set(BUILDING_CONSTRUCTION_SPECS) - steel_only
    assert FAB in locked[1] and POWER in locked[1] and FARM not in locked[1]
    assert not locked[4] and not locked[5] and not locked[6]
    assert int(SimulationCore.load_scenario(S1957, seed=42).state.era) == 4
    assert int(SimulationCore.load_scenario(S2035, seed=42).state.era) == 5


@pytest.mark.parametrize("key", [FAB, POWER])
def test_1836_brazil_order_is_refused_before_money_moves(key):
    core, idle = (SimulationCore.load_scenario(S1836, seed=42) for _ in range(2))
    st = core.state
    assert st.country_idx_to_code[0] == "BRZ" and int(st.region_owner_country_id[4]) == 0
    _order(core, 4, key)
    core.step_week()
    idle.step_week()
    assert [why for _c, why in core.last_command_rejections] == [LOCK]
    assert not st.construction_queue
    assert core.get_state_hash() == idle.get_state_hash()  # no deposit, no queue number, nothing left behind
    assert build_reject_text(LOCK) == ("건설에 필요한 '우주 합금' 재화는 Era 3부터 나옵니다. "
                                       "지금 시대에는 증설할 수 없습니다")


def test_1836_farm_still_builds_in_two_weeks():
    core = SimulationCore.load_scenario(S1836, seed=42)
    st = core.state
    b = next(i for i in range(st.bldg_id.shape[0]) if int(st.bldg_region_id[i]) == 4 and st.bldg_idx_to_key[i] == FARM)
    before = int(st.bldg_level[b])
    _order(core, 4, FARM)
    core.step_week()
    assert not core.last_command_rejections and len(st.construction_queue) == 1
    core.step_week()
    assert int(st.bldg_level[b]) == before + 1 and not st.construction_queue


def test_1836_ai_builds_instead_of_waiting_for_alloys():
    core = SimulationCore.load_scenario(S1836, seed=42)
    st, n = core.state, int(core.state.country_id.shape[0])
    money, ordered, done = st.total_system_money(), Counter(), Counter()
    for _ in range(60):
        cmds = evaluate_all_ai_countries(core.create_snapshot(), list(range(n)))
        core.enqueue_commands(cmds)
        for c in cmds:
            if isinstance(c, BuildModuleCommand):
                assert material_era_lock(get_construction_spec(c.module_type_id), st.era) is None
                ordered[int(c.country_id)] += 1
        core.step_week()
        assert not [w for c, w in core.last_command_rejections if isinstance(c, BuildModuleCommand)]
        done.update(int(e["country_id"]) for e in core.last_week_events if e.get("type") == "CONSTRUCTION_COMPLETE")
    for c in range(n):  # every country, not the total: Brazil alone finished nothing before
        assert ordered[c] >= 10 and done[c] >= ordered[c] - 2, (st.country_idx_to_code[c], ordered[c], done[c])
    assert abs(st.total_system_money() - money) < 1e-3


def test_old_save_with_a_waiting_alloy_project_still_loads_and_runs_the_same(tmp_path, monkeypatch):
    core = SimulationCore.load_scenario(S1836, seed=42)
    _order(core, 4, FAB)
    with monkeypatch.context() as m:  # the order as the game before this rule took it
        m.setitem(MATERIAL_UNLOCK_ERA, ALLOYS, 1)
        core.step_week()
    assert len(core.state.construction_queue) == 1
    again = load_simulation(save_simulation(core, tmp_path / "old.sav"))
    for _ in range(6):
        core.step_week()
        again.step_week()
        assert core.get_state_hash() == again.get_state_hash()
    q = again.state.construction_queue[0]
    assert q["stalled_reason"] == "MISSING_goods.alloys" and q["points_done"] == 0.0 and q["escrow_cash"] > 0.0


def test_1957_alloy_building_still_completes():
    core = SimulationCore.load_scenario(S1957, seed=42)
    st = core.state
    r = int(st.bldg_region_id[next(i for i, k in enumerate(st.bldg_idx_to_key) if k == POWER)])
    _order(core, r, POWER, int(st.region_owner_country_id[r]))
    for _ in range(12):
        core.step_week()
        assert not core.last_command_rejections
    assert not st.construction_queue


def test_order_refusals_are_told_in_korean():
    from game.core.buildings import BUILD_REJECT_REASON_TEXT

    src = (ROOT / "game" / "core" / "engine.py").read_text(encoding="utf-8")
    branch = src.split("if isinstance(cmd, BuildModuleCommand):")[1].split("elif isinstance(cmd, ChangePMCommand):")[0]
    codes = set(re.findall(r'_reject\(cmd, "([A-Z_]+)"\)', branch))
    assert codes == set(BUILD_REJECT_REASON_TEXT)
    assert all(re.search("[가-힣]", build_reject_text(c)) for c in codes)


# ------------------------------------------------------------------------------------------- what the screen says
def _summary(diff, bldg_id):
    return next(b for r in diff.regions for b in r.buildings if b.bldg_id == bldg_id)


def test_building_note_says_era_limit_progress_and_shortage(monkeypatch):
    from game.core.state_diff import build_state_diff

    core = SimulationCore.load_scenario(S1836, seed=42)
    st = core.state
    at4 = {st.bldg_idx_to_key[i]: i for i in range(st.bldg_id.shape[0]) if int(st.bldg_region_id[i]) == 4}
    limit = build_reject_text(LOCK)
    d = build_state_diff(core, player_country_id=0)
    assert _summary(d, at4[FAB]).build_note == _summary(d, at4[POWER]).build_note == limit
    assert _summary(d, at4[FARM]).build_note == ""
    # another country's building carries no order note
    other = next(i for i in range(st.bldg_id.shape[0])
                 if int(st.region_owner_country_id[int(st.bldg_region_id[i])]) == 1 and st.bldg_idx_to_key[i] == FAB)
    assert _summary(d, other).build_note == ""

    _order(core, 4, FARM)
    core.step_week()
    note = _summary(build_state_diff(core, player_country_id=0), at4[FARM]).build_note
    assert re.fullmatch(r"증설 공사 \d+%", note)

    with monkeypatch.context() as m:  # an old game's waiting order
        m.setitem(MATERIAL_UNLOCK_ERA, ALLOYS, 1)
        _order(core, 4, FAB)
        core.step_week()
    note = _summary(build_state_diff(core, player_country_id=0), at4[FAB]).build_note
    assert note == f"증설 공사 0% — 멈춤: '우주 합금' 재화 부족\n이 공사는 끝날 수 없습니다. {limit}"


def test_building_note_tells_waiting_for_a_turn_from_a_real_shortage():
    from game.core.buildings import projects_waiting_for_capacity
    from game.core.state_diff import build_state_diff

    core = SimulationCore.load_scenario(S1836, seed=42)
    st = core.state
    farms = [i for i in range(st.bldg_id.shape[0]) if st.bldg_idx_to_key[i] == FARM
             and int(st.region_owner_country_id[int(st.bldg_region_id[i])]) == 0][:10]
    for b in farms:
        _order(core, int(st.bldg_region_id[b]), FARM)
    core.step_week()
    waiting = projects_waiting_for_capacity(st.construction_queue, 0, float(st.country_construction_capacity[0]), False)
    open_ids = {q["queue_id"] for q in st.construction_queue if q["points_done"] < q["required_points"]}
    assert waiting and waiting == open_ids - set(core._prepare_construction_orders()[-1])  # the engine's own hand-out
    diff = build_state_diff(core, player_country_id=0)
    for q in st.construction_queue:
        note = _summary(diff, q["building_id"]).build_note
        assert ("앞선 공사가 건설 능력을 모두 쓰는 중" in note) == (q["queue_id"] in waiting)
        assert "철강" not in note  # steel is plentiful: the engine's record of these is only that nothing was bought
    assert projects_waiting_for_capacity(st.construction_queue, 0, 1e9, False) == set()
    assert projects_waiting_for_capacity(st.construction_queue, 0, 0.0, True) == set()


def test_region_panel_shows_the_note_of_the_selected_building():
    pytest.importorskip("PySide6")
    from PySide6.QtWidgets import QApplication

    from game.core.state_diff import build_state_diff
    from game.ui.panels.region_inspector import RegionInspectorPanel

    app = QApplication.instance() or QApplication([])
    core = SimulationCore.load_scenario(S1836, seed=42)
    panel = RegionInspectorPanel()
    diff = build_state_diff(core, player_country_id=0)
    panel.update_state(diff)
    panel.set_selected_region(4)
    table, label = panel._bldg_table, panel._build_note_lbl
    keys = [table.item(r, 0).data(256).key for r in range(table.rowCount())]
    table.selectRow(keys.index(FAB))
    assert not label.isHidden() and "Era 3부터" in label.text()
    table.selectRow(keys.index(FARM))
    assert label.isHidden() and label.text() == ""
    panel.deleteLater()
    app.processEvents()


def test_coverage_tool_reports_the_real_connections():
    import importlib.util

    spec = importlib.util.spec_from_file_location("m4_cov", ROOT / "tools" / "m4_economy_construction_coverage.py")
    tool = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(tool)
    assert tool.order_answer("scenario_1836", FAB) == LOCK
    assert tool.order_answer("scenario_1836", FARM) == tool.order_answer("scenario_2035", FAB) == "ACCEPTED"
    assert tool.order_answer("scenario_1836", "building.earth_civic_services") == "BUILDING_NOT_FOUND"
    t = tool.techs()
    assert (t["design"], t["design_with_permanent_id"], t["runtime_slots"]) == (124, 0, 20)
    assert t["scenarios"]["scenario_1836"]["researchable_now"] == 0
