"""The waiting-expansion note (M4 build status, R2) together with the never-cut columns (UI-ACC R3, PR #53), the default
save folder (PR #52) and the 1836 construction rules (PR #54: orders without a material source are refused, old stuck
queues pass their capacity on): one building tab, one state diff, one save.

Display only: no engine value is changed by any of them. The layout checks run again at 125 % and 150 % in processes of
their own (QT_SCALE_FACTOR must be set before Qt starts)."""

from __future__ import annotations

import os
import subprocess
import sys
import time
from pathlib import Path

import numpy as np
import pytest

pytest.importorskip("PySide6")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtGui import QFontMetrics  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from game import user_paths  # noqa: E402
from game.ai import evaluate_all_ai_countries  # noqa: E402
from game.core.commands import BuildModuleCommand, SetTaxRateCommand  # noqa: E402
from game.core.engine import SimulationCore  # noqa: E402
from game.core.persistence import load_simulation, save_simulation  # noqa: E402
from game.core.state_diff import build_state_diff, completed_tech_cost  # noqa: E402
from game.ui.panels.region_inspector import EFFICIENCY_COL_FLOOR, RegionInspectorPanel  # noqa: E402
from game.ui.panels.space_agency_panel import TECH_PROGRESS_COL_FLOOR, SpaceAgencyPanel  # noqa: E402
from test_m5b_arcadia_ui import game_font  # noqa: E402,F401

ROOT = Path(__file__).resolve().parents[1]
FARM, FAB, PARAIBA = "building.earth_farm", "building.earth_hitech_fab", 4
WAITING = "앞선 공사에 건설 능력이 먼저 배정됨"
PAUSED = "건설 일시 중지"


def _load(name):
    return SimulationCore.load_scenario(str(ROOT / "data" / f"{name}.json"), seed=1000)


def _pause(core, country, on):
    core.enqueue_commands([SetTaxRateCommand(country_id=country, new_tax_level=int(core.state.country_tax_level[country]),
                                             pause_construction=on)])


def _brazil(orders, resumed):
    """``orders`` farm expansions of one Brazilian farm ordered and paused in the same week; resumed the next week."""
    core = _load("scenario_1836")
    core.enqueue_commands([BuildModuleCommand(country_id=0, site_id=PARAIBA, module_type_id=FARM) for _ in range(orders)])
    _pause(core, 0, True)
    core.step_week()
    if resumed:
        _pause(core, 0, False)
        core.step_week()
    return core


def _starve(st, region):
    """No market input this week for the region's buildings: their efficiency cells have three lines (PR #53)."""
    for b in np.flatnonzero(st.bldg_region_id == region):
        if (st.bldg_in_qty_per_lvl[b] > 0).any():
            st.bldg_min_input_ratio[b], st.bldg_alloc_in_qty[b, :] = 0.0, 0.0
            st.bldg_efficiency[b] = 1.0


def _settle():
    for _ in range(3):
        QApplication.processEvents()


def _select(panel, key):
    t = panel._bldg_table
    t.selectRow([t.item(r, 0).data(256).key for r in range(t.rowCount())].index(key))
    _settle()


def _both_features_hold(panel, shown):
    """The efficiency column is whole (PR #53) and the note leaves the table three whole rows of their real height (R2)."""
    t, box, label = panel._bldg_table, panel._build_note_box, panel._build_note_lbl
    fm = QFontMetrics(t.font())
    texts = [t.item(r, 4).text() for r in range(t.rowCount())]
    assert t.columnWidth(4) >= max([EFFICIENCY_COL_FLOOR] + [fm.horizontalAdvance(x) + 20 for s in texts for x in s.split("\n")]), shown
    assert all(t.rowHeight(r) >= (s.count("\n") + 1) * fm.lineSpacing() for r, s in enumerate(texts)), shown
    bar = t.horizontalScrollBar()
    assert sum(t.columnWidth(c) for c in range(6)) <= t.viewport().width() or bar.maximum() > 0, shown
    tallest = sum(sorted((t.rowHeight(r) for r in range(t.rowCount())), reverse=True)[:3])
    assert t.viewport().height() >= tallest, (shown, t.viewport().height(), tallest)
    assert box.height() >= min(label.height(), 2 * label.fontMetrics().lineSpacing()), shown
    assert box.verticalScrollBar().maximum() == max(0, label.height() - box.viewport().height()), shown
    assert not box.horizontalScrollBar().isVisible(), shown
    page = panel._tabs.widget(1)
    layout = page.layout()  # each once, in this order, without overlap, the buttons whole inside the page
    assert [layout.indexOf(w) for w in (t, box)] == [0, 1] and layout.count() == 4, shown
    assert t.geometry().bottom() < box.geometry().top() and box.geometry().bottom() < panel._btn_upgrade.geometry().top(), shown
    assert panel._btn_upgrade.geometry().bottom() < page.height(), shown
    return texts


def _scale_is_real():
    if expected := os.environ.get("ETS_EXPECT_SCALE"):  # set only by the test that starts these again at another scale
        assert QApplication.instance().primaryScreen().devicePixelRatio() == float(expected)


@pytest.mark.parametrize("orders", [6, 12])
@pytest.mark.parametrize("resumed", [True, False])
def test_layout_brazil_pause_with_a_three_line_efficiency_cell(game_font, orders, resumed):  # noqa: F811
    _scale_is_real()
    core = _brazil(orders, resumed)
    _starve(core.state, PARAIBA)
    before = core.get_state_hash()
    panel = RegionInspectorPanel()
    panel.resize(380, 900)
    panel.show()
    panel.update_state(build_state_diff(core, player_country_id=0))
    panel.set_selected_region(PARAIBA)
    panel._tabs.setCurrentIndex(1)
    _select(panel, FARM)
    lines = panel._build_note_lbl.text().split(": ", 1)[1].splitlines()
    if resumed:  # 460 points: three farms, the fourth partly, the others wait and are not "paused"
        assert lines == ["증설 공사 100%"] * 3 + ["증설 공사 83%"] + [f"증설 공사 0% — 멈춤: {WAITING}"] * (orders - 4)
    else:
        assert lines == [f"증설 공사 0% — 멈춤: {PAUSED}"] * orders
    assert panel.minimumSizeHint().width() <= 300
    for width in (300, 340, 380):
        lowest = panel.layout().totalMinimumHeightForWidth(width)
        assert lowest < 700
        for height in (900, 700, lowest):
            panel.resize(width, height)
            _settle()
            assert panel.width() == width
            texts = _both_features_hold(panel, (width, height, orders, resumed))
            assert sum(s.startswith("설비 100%\n실가동 0%\n투입 부족") for s in texts) >= 3
    assert core.get_state_hash() == before
    panel.close()


def test_layout_ceres_with_twelve_waiting_expansions_in_the_smallest_window(game_font):  # noqa: F811
    """The space panel is the fullest: life-support bars, a three-line efficiency cell and a long note."""
    from game.ui.main_window import MainWindow

    _scale_is_real()
    core = _load("scenario_2035")
    st = core.state
    r = st.region_code_to_idx["asteroid_ceres"]
    owner = int(st.region_owner_country_id[r])
    b = next(int(x) for x in np.flatnonzero(st.bldg_region_id == r) if st.bldg_idx_to_key[x] == "building.space_isru_plant")
    _starve(st, r)
    st.construction_queue = [{"queue_id": i, "country_id": owner, "region_id": r, "building_id": b, "priority_slot": 1,
                              "points_done": 0.0, "required_points": 320.0, "escrow_cash": 10.0,
                              "stalled_reason": "PAUSED"} for i in range(12)]
    st.country_construction_paused[owner], st.country_construction_capacity[owner] = 0, 100.0
    w = MainWindow(str(ROOT / "data" / "scenario_2035.json"), player_country_id=owner, start_worker=False)
    try:
        panel = w.region_inspector
        w.show()
        panel.set_selected_region(r)
        panel._tabs.setCurrentIndex(1)
        _settle()
        least = w.minimumSizeHint().height()
        w.resize(1300, least)
        _settle()
        assert w.height() == least and panel._build_note_box.isHidden()
        strip = panel._space_strip.height()  # without a note, in the same smallest window
        panel.update_state(build_state_diff(core, player_country_id=owner))
        panel.set_selected_region(r)
        _select(panel, "building.space_isru_plant")
        assert w.height() == least
        assert panel._build_note_lbl.text().count(WAITING) == 12 and PAUSED not in panel._build_note_lbl.text()
        texts = _both_features_hold(panel, "ceres")
        assert "설비 100%\n실가동 0%\n투입 부족" in texts
        assert w.minimumSizeHint().height() == least and panel._space_strip.height() == strip  # nothing pushed out
        assert panel._btn_upgrade.isEnabled() and panel._bldg_reason_lbl.isHidden()
        # another country looks at the same place: PR #53's reason, and no word about the owner's projects
        other = next(c for c in range(len(st.country_id)) if c != owner)
        panel.update_state(build_state_diff(core, player_country_id=other))
        _select(panel, "building.space_isru_plant")
        assert panel._build_note_box.isHidden() and panel._bldg_table.minimumHeight() == 0
        assert not panel._btn_upgrade.isEnabled() and not panel._bldg_reason_lbl.isHidden()
    finally:
        w.close()


@pytest.mark.parametrize("scale", ["1.25", "1.5"])
def test_both_layouts_at_other_screen_scales(scale):
    env = dict(os.environ, QT_SCALE_FACTOR=scale, QT_QPA_PLATFORM="offscreen", ETS_EXPECT_SCALE=scale)
    res = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", str(Path(__file__)), "-k",
                          "test_layout_"], cwd=ROOT, env=env, capture_output=True, text=True, encoding="utf-8",
                         errors="replace", timeout=600)
    assert res.returncode == 0 and "5 passed" in res.stdout, res.stdout[-3000:] + res.stderr[-2000:]


def test_a_real_completion_cost_start_grants_and_a_lifted_pause_survive_one_save(game_font, tmp_path):  # noqa: F811
    """A real 1957 game until a country finishes the first frontier technology, with expansions left behind a pause."""
    core = _load("scenario_1957")
    st, tech = core.state, 1
    everyone = list(range(len(st.country_id)))
    who = None
    for _ in range(112):
        core.enqueue_commands(evaluate_all_ai_countries(core.create_snapshot(), everyone))
        core.step_week()
        who = next((c for c in everyone if st.country_tech_owned[c, tech]), None)
        if who is not None:
            break
    assert who is not None and completed_tech_cost(st, who, tech) == 36000.0
    earth = [r for r in range(len(st.region_id)) if int(st.region_owner_country_id[r]) == who
             and any(k == FARM and int(st.bldg_region_id[b]) == r for b, k in enumerate(st.bldg_idx_to_key))]
    st.construction_queue = [q for q in st.construction_queue if int(q["country_id"]) != who]
    st.country_treasury[who] = max(float(st.country_treasury[who]), 1e6)
    core.enqueue_commands([BuildModuleCommand(country_id=who, site_id=earth[0], module_type_id=FARM) for _ in range(40)])
    _pause(core, who, True)
    core.step_week()
    _pause(core, who, False)
    core.step_week()
    again = load_simulation(save_simulation(core, tmp_path / "both.sgs"))
    assert again.get_state_hash() == core.get_state_hash()
    one, two = (build_state_diff(c, player_country_id=who) for c in (core, again))
    assert one.space_agency.techs == two.space_agency.techs
    assert [r.buildings for r in one.regions] == [r.buildings for r in two.regions]  # efficiency fields and notes alike
    note = next(b.build_note for r in two.regions if r.region_id == earth[0] for b in r.buildings if b.key == FARM)
    assert WAITING in note and PAUSED not in note
    screen = SpaceAgencyPanel()
    screen.update_state(two)
    t = screen._tech_table
    texts = [t.item(i, 3).text() for i in range(t.rowCount())]
    assert "완료 · 당시 36,000" in texts and "완료 · 당시 비용 미기록" in texts
    assert t.columnWidth(3) >= TECH_PROGRESS_COL_FLOOR
    screen.close()


def test_the_save_button_keeps_the_note_in_the_default_folder(game_font, tmp_path, monkeypatch):  # noqa: F811
    """PR #52: the proposed folder is the user's, and the game saved and loaded through the buttons says the same."""
    from game.ui import main_window as mw

    monkeypatch.setenv(user_paths.ENV_USER_DATA, str(tmp_path / "ud"))
    monkeypatch.chdir(tmp_path)
    app, proposed, saved, loaded = QApplication.instance(), [], [], []
    monkeypatch.setattr(mw.QFileDialog, "getSaveFileName", staticmethod(lambda *a, **k: proposed.append(a[2]) or (a[2], "")))
    monkeypatch.setattr(mw.QFileDialog, "getOpenFileName", staticmethod(lambda *a, **k: (proposed[0], "")))
    win = mw.MainWindow(str(ROOT / "data" / "scenario_1836.json"), player_country_id=0, start_worker=True)

    def wait(what):
        end = time.time() + 90
        while not what:
            app.processEvents()
            time.sleep(0.01)
            assert time.time() < end, "timed out waiting for the worker"

    def notes():
        diff = build_state_diff(win.worker._core, player_country_id=0)
        return [b.build_note for r in diff.regions for b in r.buildings if b.build_note]

    try:
        win.worker.save_finished.connect(saved.append)
        win.worker.load_finished.connect(loaded.append)
        assert win.worker._paused  # the worker does not tick: the test steps the core
        core = win.worker._core
        core.enqueue_commands([BuildModuleCommand(country_id=0, site_id=PARAIBA, module_type_id=FARM) for _ in range(6)])
        _pause(core, 0, True)
        core.step_week()
        _pause(core, 0, False)
        core.step_week()
        told, state = notes(), core.get_state_hash()
        assert len(told) == 1 and told[0].count(WAITING) == 2
        win._on_save_clicked()
        wait(saved)
        target = tmp_path / "ud" / "saves" / "solaris_1836.sgs"
        assert Path(proposed[0]) == Path(saved[0]) == target and target.is_file() and not (tmp_path / "saves").exists()
        win._on_load_clicked()
        wait(loaded)
        assert win.worker._core is not core and win.worker._core.get_state_hash() == state and notes() == told
    finally:
        win.worker.stop()
        win.close()


def test_a_refused_order_is_said_on_the_status_line_and_never_as_a_waiting_project(game_font):  # noqa: F811
    """PR #54 and the note in one window: the manufactory is refused before any money moves, the farms are queued."""
    from PySide6.QtWidgets import QLabel, QScrollArea

    from game.ui.main_window import MainWindow

    w = MainWindow(str(ROOT / "data" / "scenario_1836.json"), player_country_id=0, start_worker=False)
    try:
        panel, core = w.region_inspector, w.worker._core
        st = core.state
        panel.set_selected_region(PARAIBA)
        assert len(w.findChildren(QLabel, "BuildNote")) == len(w.findChildren(QScrollArea, "BuildNoteScroll")) == 1

        def mine():
            return [q["queue_id"] for q in st.construction_queue if int(q["country_id"]) == 0]

        def week():
            w._on_state_diff(w.worker._execute_one_week(True, 1, 0))

        def note(key):
            _select(panel, key)
            return "" if panel._build_note_box.isHidden() else panel._build_note_lbl.text()

        _select(panel, FAB)
        panel._on_upgrade_building()
        week()
        assert "증설 거부" in w._lbl_status.text() and "우주 합금" in w._lbl_status.text()
        assert mine() == [] and note(FAB) == ""
        assert [r for c, r in core.last_command_rejections if int(c.country_id) == 0] == ["MATERIAL_NO_SOURCE:goods.alloys"]
        _select(panel, FARM)
        for _ in range(6):
            panel._on_upgrade_building()
        assert "거부" not in w._lbl_status.text()
        week()
        assert len(mine()) == 6 and "거부" not in w._lbl_status.text()
        # 460 points: a farm not reached in its first week has no recorded reason yet, and none is made up
        assert note(FARM).split(": ", 1)[1].splitlines() == ["증설 공사 100%"] * 3 + ["증설 공사 83%"] + ["증설 공사 0%"] * 2
        assert note(FAB) == ""
        # another country's farms in the same week: their own waiting projects are not told to this player
        other = build_state_diff(core, player_country_id=1)
        assert not any(b.build_note for r in other.regions for b in r.buildings if r.region_id == PARAIBA)
    finally:
        w.close()


def test_a_pause_lifted_in_an_old_stuck_save(game_font, tmp_path):  # noqa: F811
    """The rules of PR #54 and the pause text at once: Brazil's old queue (a manufactory without alloys ahead of eight
    farms) is paused and resumed. No farm is called paused or short of steel afterwards, and all of them get built."""
    core = load_simulation(ROOT / "tests" / "fixtures" / "m4_stuck_1836" / "brazil_w3.sav")
    st = core.state

    def notes(c):
        by_id = {b.bldg_id: b.build_note for r in build_state_diff(c, player_country_id=0).regions for b in r.buildings}
        return {q["queue_id"]: by_id[int(q["building_id"])] for q in c.state.construction_queue
                if int(q["country_id"]) == 0}

    _pause(core, 0, True)
    core.step_week()
    assert notes(core) and all(n.endswith(PAUSED) for n in notes(core).values())
    _pause(core, 0, False)
    core.step_week()
    told = notes(core)
    assert "'우주 합금' 재화 부족" in told[1] and any(n.endswith(WAITING) for n in told.values())
    assert not any(PAUSED in n or "철강" in n for n in told.values())
    again = load_simulation(save_simulation(core, tmp_path / "old.sgs"))
    assert notes(again) == told and again.get_state_hash() == core.get_state_hash()
    for _ in range(6):
        core.step_week()
    assert list(notes(core)) == [1]  # the capacity went on to the farms; only the one without alloys is left
