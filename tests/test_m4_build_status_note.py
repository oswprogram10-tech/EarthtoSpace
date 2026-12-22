"""ETS-M4-MARKET-BUILD-STATUS-UI-R1: the building tab says how far a waiting expansion is and why it stands still.

Display only. Nothing here accepts, refuses, cancels or refunds an order: the same orders give the same game.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from game.core.commands import BuildModuleCommand
from game.core.construction_status import construction_note, projects_waiting_for_capacity
from game.core.engine import SimulationCore
from game.core.state_diff import build_state_diff

ROOT = Path(__file__).resolve().parents[1]
S1836 = str(ROOT / "data" / "scenario_1836.json")
FAB, FARM = "building.earth_hitech_fab", "building.earth_farm"
STUCK = "증설 공사 0% — 멈춤: '우주 합금' 재화 부족"


def _order(core, region, key, country=0):
    core.enqueue_commands([BuildModuleCommand(country_id=country, site_id=region, module_type_id=key)])


def _at(st, region):
    return {st.bldg_idx_to_key[i]: i for i in range(st.bldg_id.shape[0]) if int(st.bldg_region_id[i]) == region}


def _note(diff, bldg_id):
    return next(b for r in diff.regions for b in r.buildings if b.bldg_id == bldg_id).build_note


def test_note_says_progress_and_shortage_of_the_players_own_orders():
    core = SimulationCore.load_scenario(S1836, seed=42)
    st, at4 = core.state, _at(core.state, 4)
    assert int(st.region_owner_country_id[4]) == 0
    assert all(b.build_note == "" for r in build_state_diff(core, player_country_id=0).regions for b in r.buildings)
    _order(core, 4, FARM)
    core.step_week()
    assert re.fullmatch(r"증설 공사 \d+%", _note(build_state_diff(core, player_country_id=0), at4[FARM]))
    _order(core, 4, FAB)
    core.step_week()
    before = core.get_state_hash()
    diff = build_state_diff(core, player_country_id=0)
    assert core.get_state_hash() == before  # looking changes nothing
    assert _note(diff, at4[FAB]) == STUCK and _note(diff, at4[FARM]) == ""
    # what it does not say: a ban, an era, or a refund
    assert not re.search("Era|시대|환불|취소", _note(diff, at4[FAB]))
    assert _note(build_state_diff(core, player_country_id=1), at4[FAB]) == ""  # another country's order is not shown


def test_note_tells_waiting_for_a_turn_from_a_real_shortage():
    core = SimulationCore.load_scenario(S1836, seed=42)
    st = core.state
    mine = [r for r in range(st.region_id.shape[0]) if int(st.region_owner_country_id[r]) == 0 and FARM in _at(st, r)][:10]
    _order(core, 4, FAB)
    for r in mine:
        _order(core, r, FARM)
    core.step_week()
    waiting = projects_waiting_for_capacity(st.construction_queue, 0, float(st.country_construction_capacity[0]), False)
    open_ids = {q["queue_id"] for q in st.construction_queue if q["points_done"] < q["required_points"]}
    assert waiting and waiting == open_ids - set(core._prepare_construction_orders()[-1])  # the engine's own hand-out
    diff = build_state_diff(core, player_country_id=0)
    for q in st.construction_queue:
        note = _note(diff, q["building_id"])
        assert ("앞선 공사가 건설 능력을 모두 쓰는 중" in note) == (q["queue_id"] in waiting)
        assert "철강" not in note  # steel is plentiful: the engine's record of these is only that nothing was bought
    assert projects_waiting_for_capacity(st.construction_queue, 0, 1e9, False) == set()
    assert projects_waiting_for_capacity(st.construction_queue, 0, 0.0, True) == set()


def test_every_recorded_reason_has_korean_words():
    q = {"queue_id": 1, "points_done": 1.0, "required_points": 4.0}
    for why, text in (("", "증설 공사 25%"), ("PAUSED", "증설 공사 25% — 멈춤: 건설 일시 중지"),
                      ("INSUFFICIENT_ESCROW", "증설 공사 25% — 멈춤: 공사비 부족"),
                      ("NO_MATERIALS", "증설 공사 25% — 멈춤: 자재 부족"),
                      ("MISSING_goods.steel", "증설 공사 25% — 멈춤: '철강' 재화 부족")):
        assert construction_note([{**q, "stalled_reason": why}]) == text
    assert construction_note([]) == ""
    assert construction_note([q, {**q, "queue_id": 2}], {2}).splitlines() == [
        "증설 공사 25%", "증설 공사 25% — 멈춤: 앞선 공사가 건설 능력을 모두 쓰는 중"]


def test_region_panel_shows_the_note_of_the_selected_building():
    pytest.importorskip("PySide6")
    from PySide6.QtWidgets import QApplication

    from game.ui.panels.region_inspector import RegionInspectorPanel

    app = QApplication.instance() or QApplication([])
    core = SimulationCore.load_scenario(S1836, seed=42)
    _order(core, 4, FAB)
    core.step_week()
    panel = RegionInspectorPanel()
    panel.update_state(build_state_diff(core, player_country_id=0))
    panel.set_selected_region(4)
    table, label = panel._bldg_table, panel._build_note_lbl
    keys = [table.item(r, 0).data(256).key for r in range(table.rowCount())]
    table.selectRow(keys.index(FAB))
    assert not label.isHidden() and label.text().endswith(STUCK)
    table.selectRow(keys.index(FARM))
    assert label.isHidden() and label.text() == ""
    panel.deleteLater()
    app.processEvents()
