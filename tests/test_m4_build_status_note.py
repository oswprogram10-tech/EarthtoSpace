"""ETS-M4-MARKET-BUILD-STATUS-UI-R1: the building tab says how far a waiting expansion is and why it stands still.

Display only. Nothing here accepts, refuses, cancels or refunds an order: the same orders give the same game.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from game.core.commands import BuildModuleCommand
from game.core.construction_status import construction_note, construction_stall_texts
from game.core.engine import SimulationCore
from game.core.persistence import load_simulation
from game.core.state_diff import build_state_diff

ROOT = Path(__file__).resolve().parents[1]
S1836 = str(ROOT / "data" / "scenario_1836.json")
FAB, FARM = "building.earth_hitech_fab", "building.earth_farm"
FIXTURE = ROOT / "tests" / "fixtures" / "m4_stuck_1836"
WAITING = "앞선 공사에 건설 능력이 먼저 배정됨"
BEHIND_ALLOYS = f"{WAITING} (그중 멈춘 공사 1건: '우주 합금' 재화 부족)"
STUCK = "증설 공사 0% — 멈춤: '우주 합금' 재화 부족"


def _order(core, region, key, country=0):
    core.enqueue_commands([BuildModuleCommand(country_id=country, site_id=region, module_type_id=key)])


def _at(st, region):
    return {st.bldg_idx_to_key[i]: i for i in range(st.bldg_id.shape[0]) if int(st.bldg_region_id[i]) == region}


def _note(diff, bldg_id):
    return next(b for r in diff.regions for b in r.buildings if b.bldg_id == bldg_id).build_note


def _stuck_save():
    """A format 6 save of the game before the refusal and the capacity fix: a manufactory that waits for alloys first in
    Brazil's queue and eight farms behind it. A new game cannot make this queue any more, but players have such saves."""
    return load_simulation(FIXTURE / "brazil_w3.sav")


def test_the_stuck_save_is_the_one_described():
    core, told = _stuck_save(), json.loads((FIXTURE / "brazil_w3.json").read_text(encoding="utf-8"))
    st = core.state
    assert core.get_state_hash() == told["state_hash"]
    assert [(q["queue_id"], st.region_idx_to_code[q["region_id"]], q["stalled_reason"]) for q in st.construction_queue] \
        == [(q["queue_id"], q["region"], q["reason"]) for q in told["queue"]]


def test_note_says_progress_of_a_new_order_and_nothing_for_a_refused_one():
    core = SimulationCore.load_scenario(S1836, seed=42)
    st, at4 = core.state, _at(core.state, 4)
    assert int(st.region_owner_country_id[4]) == 0
    assert all(b.build_note == "" for r in build_state_diff(core, player_country_id=0).regions for b in r.buildings)
    _order(core, 4, FARM)
    core.step_week()
    assert re.fullmatch(r"증설 공사 \d+%", _note(build_state_diff(core, player_country_id=0), at4[FARM]))
    _order(core, 4, FAB)
    core.step_week()
    assert [w for c, w in core.last_command_rejections if isinstance(c, BuildModuleCommand)] == [
        "MATERIAL_NO_SOURCE:goods.alloys"]  # a new order of it is refused, so there is no work to describe
    diff = build_state_diff(core, player_country_id=0)
    assert _note(diff, at4[FAB]) == "" and _note(diff, at4[FARM]) == ""


def test_note_of_an_old_stuck_order_says_its_real_shortage():
    core = _stuck_save()
    fab = _at(core.state, 4)[FAB]
    for _ in range(3):
        before = core.get_state_hash()
        diff = build_state_diff(core, player_country_id=0)
        assert core.get_state_hash() == before  # looking changes nothing
        assert _note(diff, fab) == STUCK
        # what it does not say: a ban, an era, or a refund
        assert not re.search("Era|시대|환불|취소", _note(diff, fab))
        assert _note(build_state_diff(core, player_country_id=1), fab) == ""  # another country's order is not shown
        core.step_week()


def test_note_tells_waiting_for_a_turn_from_a_real_shortage():
    core = _stuck_save()
    st = core.state
    # as saved: the older engine wrote "steel" on farms that only waited, and steel is for sale
    farms = [q for q in st.construction_queue if q["stalled_reason"] == "MISSING_goods.steel"]
    assert [q["queue_id"] for q in farms] == [5, 6, 7, 8, 9, 10, 11]
    diff = build_state_diff(core, player_country_id=0)
    assert all(_note(diff, q["building_id"]) == f"증설 공사 0% — 멈춤: {BEHIND_ALLOYS}" for q in farms)
    # played on: the engine itself records the wait, the note follows it, and the farms get their turn
    waited = 0
    for _ in range(6):
        core.step_week()
        diff = build_state_diff(core, player_country_id=0)
        for q in st.construction_queue:
            note = _note(diff, q["building_id"])
            assert (WAITING in note) == (q["stalled_reason"] == "WAITING_CAPACITY") and "철강" not in note
            waited += WAITING in note
    assert waited and [q["queue_id"] for q in st.construction_queue] == [1]  # only the one without alloys is left


def test_a_recorded_shortage_is_named_as_what_it_really_is():
    q = {"queue_id": 1, "country_id": 0, "region_id": 0, "points_done": 0.0, "required_points": 100.0,
         "escrow_cash": 50.0, "stalled_reason": "MISSING_goods.alloys"}
    behind = {**q, "queue_id": 2, "stalled_reason": "MISSING_goods.steel"}
    dry = {**behind, "queue_id": 3, "escrow_cash": 0.0}

    def steel(_r, code):
        return code == "goods.steel"

    alloys, no_steel = "'우주 합금' 재화 부족", "'철강' 재화 부족"
    assert construction_stall_texts([q, behind], 0, 100.0, False, steel) == {1: alloys, 2: BEHIND_ALLOYS}
    assert construction_stall_texts([q, behind], 0, 100.0, False, lambda *_a: False) == {1: alloys, 2: no_steel}
    # no deposit money: neither "no steel" nor "the projects ahead use the capacity", and it is named to those behind it
    assert construction_stall_texts([q, dry], 0, 100.0, False, steel) == {1: alloys, 3: "공사비 부족"}
    assert construction_stall_texts([dry, {**behind, "queue_id": 4}], 0, 100.0, False, steel) == {
        3: "공사비 부족", 4: f"{WAITING} (그중 멈춘 공사 1건: 공사비 부족)"}
    assert construction_stall_texts([q, behind], 1, 100.0, False, steel) == {}  # another country's queue
    # where the engine recorded the wait itself, projects that stand still hold no capacity: they are not named
    told = {**behind, "stalled_reason": "WAITING_CAPACITY"}
    assert construction_stall_texts([q, told], 0, 100.0, False, steel) == {1: alloys, 2: WAITING}


def test_every_recorded_reason_has_korean_words():
    q = {"queue_id": 1, "country_id": 0, "region_id": 0, "points_done": 1.0, "required_points": 4.0, "stalled_reason": ""}

    def _note_of(queue):
        return construction_note(queue, construction_stall_texts(queue, 0, 100.0, False, lambda *_a: False))

    for why, text in (("", "증설 공사 25%"), ("PAUSED", "증설 공사 25% — 멈춤: 건설 일시 중지"),
                      ("INSUFFICIENT_ESCROW", "증설 공사 25% — 멈춤: 공사비 부족"),
                      ("NO_MATERIALS", "증설 공사 25% — 멈춤: 자재 부족"),
                      ("WAITING_CAPACITY", f"증설 공사 25% — 멈춤: {WAITING}"),
                      ("MISSING_goods.steel", "증설 공사 25% — 멈춤: '철강' 재화 부족")):
        assert _note_of([{**q, "stalled_reason": why}]) == text
    assert construction_note([], {}) == ""
    assert _note_of([q, {**q, "queue_id": 2, "stalled_reason": "WAITING_CAPACITY"}]).splitlines() == [
        "증설 공사 25%", f"증설 공사 25% — 멈춤: {WAITING}"]


def test_region_panel_shows_the_note_of_the_selected_building():
    pytest.importorskip("PySide6")
    from PySide6.QtWidgets import QApplication

    from game.ui.panels.region_inspector import RegionInspectorPanel

    app = QApplication.instance() or QApplication([])
    core = _stuck_save()
    panel = RegionInspectorPanel()
    panel.update_state(build_state_diff(core, player_country_id=0))
    panel.set_selected_region(4)
    table, label = panel._bldg_table, panel._build_note_lbl
    keys = [table.item(r, 0).data(256).key for r in range(table.rowCount())]
    table.selectRow(keys.index(FAB))
    assert not label.isHidden() and label.text().endswith(STUCK)
    table.selectRow(keys.index(FARM))
    assert not label.isHidden() and label.text().endswith(BEHIND_ALLOYS)
    core.step_week()
    core.step_week()
    core.step_week()
    panel.update_state(build_state_diff(core, player_country_id=0))  # the farm behind it is finished, the first is not
    table.selectRow(keys.index(FARM))
    assert label.isHidden() and label.text() == ""
    table.selectRow(keys.index(FAB))
    assert label.text().endswith(STUCK)
    panel.deleteLater()
    app.processEvents()
