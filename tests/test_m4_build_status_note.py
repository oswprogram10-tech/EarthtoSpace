"""ETS-M4-BUILD-STATUS-TEXT-R1: the building tab says how far a waiting expansion is and why it stands still.

Display only. Nothing here accepts, refuses, cancels or refunds an order: the same orders give the same game.
"""

from __future__ import annotations

import copy
import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

from game.core.commands import BuildModuleCommand, SetTaxRateCommand
from game.core.construction_status import construction_note, construction_stall_texts
from game.core.engine import SimulationCore
from game.core.persistence import load_simulation, save_simulation
from game.core.state_diff import build_state_diff
from test_m5b_arcadia_ui import game_font  # noqa: F401

ROOT = Path(__file__).resolve().parents[1]
S1836 = str(ROOT / "data" / "scenario_1836.json")
FAB, FARM = "building.earth_hitech_fab", "building.earth_farm"
PAUSED = "건설 일시 중지"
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


def test_the_same_game_with_and_without_looking():
    core, blind = (SimulationCore.load_scenario(S1836, seed=42) for _ in range(2))
    for key in (FARM, FAB):  # one is taken, the other refused
        for c in (core, blind):
            _order(c, 4, key)
            c.step_week()
        build_state_diff(core, player_country_id=0)
        assert core.get_state_hash() == blind.get_state_hash()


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


def _pause(core, on):
    level = int(core.state.country_tax_level[0])
    core.enqueue_commands([SetTaxRateCommand(country_id=0, new_tax_level=level, pause_construction=on)])


def test_a_lifted_pause_is_not_named_on_projects_that_wait_for_their_turn(tmp_path):
    """Six farms ordered and paused in the same week. After the pause is lifted the first four use all 460 points, and
    the queue still says "paused" on the last two, whose turn did not come."""
    core, blind = (SimulationCore.load_scenario(S1836, seed=42) for _ in range(2))
    st = core.state
    regions = [r for r in range(st.region_id.shape[0]) if int(st.region_owner_country_id[r]) == 0][:6]

    def notes(c):
        diff = build_state_diff(c, player_country_id=0)
        return [_note(diff, q["building_id"]) for q in c.state.construction_queue]

    for c in (core, blind):
        for r in regions:
            _order(c, r, FARM)
        _pause(c, True)
        c.step_week()
    assert notes(core) == [f"증설 공사 0% — 멈춤: {PAUSED}"] * 6
    for c in (core, blind):
        _pause(c, False)
        c.step_week()
    assert float(st.country_construction_capacity[0]) == 460.0
    assert [q["points_done"] for q in st.construction_queue] == [120.0, 120.0, 120.0, 100.0, 0.0, 0.0]
    assert [q["stalled_reason"] for q in st.construction_queue] == [""] * 4 + ["PAUSED"] * 2  # the record is not touched
    told = ["증설 공사 100%"] * 3 + ["증설 공사 83%"] + [f"증설 공사 0% — 멈춤: {WAITING}"] * 2
    assert notes(core) == told
    assert core.get_state_hash() == blind.get_state_hash()
    # the same after saving and loading, and the next week they are built
    save_simulation(core, tmp_path / "resumed.sav")
    loaded = load_simulation(tmp_path / "resumed.sav")
    assert loaded.get_state_hash() == core.get_state_hash() and notes(loaded) == told
    for c in (core, loaded):
        c.step_week()
        assert notes(c)[-2:] == ["증설 공사 100%"] * 2
    # paused again: the pause is the reason once more
    _pause(core, True)
    core.step_week()
    assert notes(core) and all(n.endswith(PAUSED) for n in notes(core))


def test_a_recorded_pause_is_read_against_the_pause_of_today():
    q = {"queue_id": 1, "country_id": 0, "region_id": 0, "points_done": 0.0, "required_points": 100.0,
         "escrow_cash": 50.0, "stalled_reason": "PAUSED"}
    alloys = {**q, "queue_id": 0, "stalled_reason": "MISSING_goods.alloys"}

    def texts(queue, capacity, paused):
        return construction_stall_texts(queue, 0, capacity, paused, lambda *_a: False)

    assert texts([q], 100.0, True) == {1: PAUSED}
    assert texts([q], 0.0, True) == {1: PAUSED}
    assert texts([q], 100.0, False) == {1: WAITING}
    assert texts([q], 0.0, False) == {1: ""}  # no capacity at all: no turn to wait for, and no pause either
    # its turn did not come because the capacity was really used up, never because of a project that stands still
    assert texts([alloys, q], 100.0, False) == {0: "'우주 합금' 재화 부족", 1: WAITING}


def test_note_of_an_empty_deposit():
    """No money left in the deposit is the reason, not the material the queue names."""
    core = _stuck_save()
    st = core.state
    farm = next(q for q in st.construction_queue if q["stalled_reason"] == "MISSING_goods.steel")
    farm["escrow_cash"] = 0.0
    assert _note(build_state_diff(core, player_country_id=0), farm["building_id"]) == "증설 공사 0% — 멈춤: 공사비 부족"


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
        paused = any(x["stalled_reason"] == "PAUSED" for x in queue)
        return construction_note(queue, construction_stall_texts(queue, 0, 100.0, paused, lambda *_a: False))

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
    table, label, box = panel._bldg_table, panel._build_note_lbl, panel._build_note_box
    keys = [table.item(r, 0).data(256).key for r in range(table.rowCount())]
    table.selectRow(keys.index(FAB))
    assert not box.isHidden() and label.text().endswith(STUCK)
    table.selectRow(keys.index(FARM))
    assert not box.isHidden() and label.text().endswith(BEHIND_ALLOYS)
    panel.update_state(build_state_diff(core, player_country_id=1))  # another country's view: nothing to show
    panel.set_selected_region(4)
    table.selectRow(keys.index(FARM))
    assert box.isHidden() and label.text() == ""
    panel.deleteLater()
    app.processEvents()


def _long_queue():
    """Twelve expansions of one manufactory wait for alloys: the save's own one and eleven more like it. (New orders of
    it are refused before any money moves, so only an old save has such a queue.)"""
    core = _stuck_save()
    st = core.state
    first = next(q for q in st.construction_queue if q["stalled_reason"] == "MISSING_goods.alloys")
    st.construction_queue = [first]
    for n in range(11):  # what the older engine left: the second had a turn too, the others hold and spent nothing
        more = {**copy.deepcopy(first), "queue_id": int(st.construction_next_queue_id)}
        if n:
            more.update(stalled_reason="MISSING_goods.steel", escrow_cash=2304.0, materials_buffered={})
        st.construction_queue.append(more)
        st.construction_next_queue_id += 1
    return core


def test_a_long_queue_leaves_the_building_table_its_rows(game_font):  # noqa: F811
    """The panel at 380 px and in low windows: the text scrolls by itself down to its last line."""
    from PySide6.QtWidgets import QApplication

    from game.ui.panels.region_inspector import RegionInspectorPanel

    app = QApplication.instance()
    if expected := os.environ.get("ETS_EXPECT_SCALE"):  # set only by the test below, for its own process
        assert app.primaryScreen().devicePixelRatio() == float(expected)
    core = _long_queue()
    diff = build_state_diff(core, player_country_id=0)
    panel = RegionInspectorPanel()
    table, label, box, bar = (panel._bldg_table, panel._build_note_lbl, panel._build_note_box,
                              panel._build_note_box.verticalScrollBar())

    def settle():
        for _ in range(3):
            app.processEvents()

    def select(key):
        keys = [table.item(r, 0).data(256).key for r in range(table.rowCount())]
        table.selectRow(keys.index(key))
        settle()

    panel.resize(380, 900)
    panel.show()
    panel.update_state(diff)
    panel.set_selected_region(4)
    panel._tabs.setCurrentIndex(1)
    select(FAB)
    assert label.text().count("증설 공사") == 12
    row = table.rowHeight(0)
    lowest = panel.layout().totalMinimumHeightForWidth(380)  # what the panel needs at this width
    assert lowest < 560
    for height in (900, 700, 560, 480, 420, lowest):
        if height < lowest:
            continue
        panel.resize(380, height)
        settle()
        shown = (height, panel.height(), table.height(), table.viewport().height(), box.height(), label.height())
        assert panel.width() == 380, shown
        assert table.viewport().height() >= 3 * row, shown  # three whole rows below the header
        assert box.height() >= label.fontMetrics().lineSpacing() * 2, shown
        assert label.height() >= label.heightForWidth(label.width()) and label.width() <= box.viewport().width(), shown
        assert bar.isVisible() and bar.maximum() == label.height() - box.viewport().height() > 0, shown
        assert not box.horizontalScrollBar().isVisible(), shown
        # nothing overlaps and the buttons stay whole inside the tab
        assert table.geometry().bottom() < box.geometry().top(), shown
        assert box.geometry().bottom() < panel._btn_upgrade.geometry().top(), shown
        assert panel._btn_upgrade.geometry().bottom() < panel._tabs.widget(1).height(), shown
        assert panel._btn_upgrade.height() >= panel._btn_upgrade.minimumSizeHint().height(), shown

    # a weekly update keeps the place read; another building starts at its first line and takes only the room it needs
    bar.setValue(bar.maximum())
    core.step_week()
    panel.update_state(build_state_diff(core, player_country_id=0))
    settle()
    assert bar.value() == bar.maximum() > 0
    _order(core, 4, FARM)
    core.step_week()
    panel.resize(380, 700)
    panel.update_state(build_state_diff(core, player_country_id=0))
    select(FARM)
    assert label.text().count("증설 공사") == 1
    assert bar.value() == 0 and not bar.isVisible() and box.height() == label.height() < table.height()
    select(FAB)
    assert bar.value() == 0 and bar.isVisible()
    panel.set_selected_region(5)
    settle()
    assert box.isHidden() and table.minimumHeight() == 0  # no order: the table is as before
    panel.deleteLater()
    app.processEvents()


@pytest.mark.parametrize("scale", ["1.25", "1.5"])
def test_a_long_queue_at_other_screen_scales(scale):
    """QT_SCALE_FACTOR must be set before Qt starts: the same check in a process of its own."""
    pytest.importorskip("PySide6")
    env = dict(os.environ, QT_SCALE_FACTOR=scale, QT_QPA_PLATFORM="offscreen", ETS_EXPECT_SCALE=scale)
    res = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", str(Path(__file__)), "-k",
                          "test_a_long_queue_leaves_the_building_table_its_rows"], cwd=ROOT, env=env,
                         capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=600)
    assert res.returncode == 0 and "1 passed" in res.stdout, res.stdout[-3000:] + res.stderr[-2000:]
