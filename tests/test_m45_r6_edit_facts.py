"""ETS-M45-R6-UI: the region edit windows open from the completed screen (StateDiff), never waiting for a running week.

- RegionSummary carries the region's permanent uid and its provinces' permanent uids; StateDiff.edit_facts carries what
  the edit checks read. Both equal what a StateSnapshot of the same state holds, and split_support / rename_support
  give the same verdict on them (every region, its owner and another country; 1836 / 1957 / 2035; after a split too).
- The inspector selects a region and opens 이름 변경 / 주 분할 while the simulation lock is held (a running week),
  without reading a snapshot; the commands carry the completed screen's uid, name and provinces.
- A screen without the new fields still works through the snapshot reader (the earlier path).
"""
from __future__ import annotations

import dataclasses
import json
import os
import threading
import time
from pathlib import Path

import numpy as np
import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = Path(__file__).resolve().parents[1]


def _core(scenario: str):
    from game.core.engine import SimulationCore

    return SimulationCore.load_scenario(str(ROOT / "data" / scenario))


def _same_facts(diff, snap) -> None:
    f = diff.edit_facts
    assert f is not None
    for name in ("region_uids", "region_owner_country_id", "region_layers", "region_node_types", "province_uids",
                 "province_region_id"):
        a, b = getattr(f, name), getattr(snap, name)
        assert a.dtype == b.dtype and np.array_equal(a, b), name
        assert not a.flags.writeable
    assert f.region_display_names == snap.region_display_names and f.region_codes == snap.region_codes
    for r in diff.regions:
        assert r.region_uid == int(snap.region_uids[r.region_id])
        pidx = np.flatnonzero(np.asarray(snap.province_region_id) == r.region_id)
        assert r.province_uids == tuple(int(snap.province_uids[i]) for i in pidx)


def _same_verdicts(diff, snap) -> int:
    from game.geo import region_edit as re_

    n = 0
    n_c = int(np.asarray(snap.region_owner_country_id).max()) + 1
    for r in diff.regions:
        owner = int(r.owner_country_id)
        for c in sorted({owner, (owner + 1) % max(n_c, 1)}):
            if c < 0:
                continue
            for fn in (re_.split_support, re_.rename_support):
                a, b = fn(diff.edit_facts, c, r.region_uid), fn(snap, c, r.region_uid)
                assert (a.code, a.detail) == (b.code, b.detail), (fn.__name__, r.region_id, c)
                n += 1
    return n


@pytest.mark.parametrize("scenario", ["scenario_1836.json", "scenario_1957.json", "scenario_2035.json"])
def test_edit_facts_equal_snapshot_and_same_verdicts(scenario):
    from game.core.state_diff import build_state_diff

    core = _core(scenario)
    diff = build_state_diff(core, player_country_id=0)
    snap = core.create_snapshot()
    _same_facts(diff, snap)
    assert _same_verdicts(diff, snap) > 0


def test_edit_facts_follow_a_split_and_a_rename():
    from game.core.commands import RenameRegionCommand, SplitRegionCommand
    from game.core.state_diff import build_state_diff
    from game.geo import region_edit as re_

    core = _core("scenario_1836.json")
    snap = core.create_snapshot()
    player = list(snap.country_codes).index("GBR")
    core.set_player_country(player)
    diff = build_state_diff(core, player_country_id=player)
    r = next(x for x in diff.regions if x.owner_country_id == player and len(x.province_uids) >= 3
             and re_.split_support(diff.edit_facts, player, x.region_uid).ok)
    core.enqueue_commands([
        SplitRegionCommand(country_id=player, region_uid=r.region_uid, province_uids=(r.province_uids[0],),
                           expected_province_uids=r.province_uids),
        RenameRegionCommand(country_id=player, region_uid=r.region_uid, new_name="R6 시험 주", expected_name=r.name),
    ])
    core.step_week()
    diff2 = build_state_diff(core, player_country_id=player)
    snap2 = core.create_snapshot()
    assert len(diff2.regions) == len(diff.regions) + 1
    _same_facts(diff2, snap2)
    _same_verdicts(diff2, snap2)
    after = next(x for x in diff2.regions if x.region_uid == r.region_uid)
    assert after.name == "R6 시험 주" and after.province_uids == r.province_uids[1:]


def _window(scenario: str, player_code: str):
    pytest.importorskip("PySide6")
    from PySide6.QtWidgets import QApplication

    QApplication.instance() or QApplication([])
    from game.ui.main_window import MainWindow

    path = ROOT / "data" / scenario
    codes = [c["code"] for c in json.loads(path.read_text(encoding="utf-8"))["countries"]]
    return MainWindow(str(path), player_country_id=codes.index(player_code), start_worker=False)


def _dispose(w) -> None:
    from PySide6.QtWidgets import QApplication

    w.close()
    w.deleteLater()
    QApplication.processEvents()


def test_windows_open_while_a_week_runs_without_reading_state():
    w = _window("scenario_1836.json", "GBR")
    try:
        ins = w.region_inspector
        reads = []
        plain = w.worker.read_snapshot
        w.region_inspector.set_edit_context(lambda: (reads.append(1), plain())[1], w._province_name_of_uid)
        diff = w.current_diff
        player = diff.tick.player_country_id
        own = [x for x in diff.regions if x.owner_country_id == player and not x.is_space and x.node_type == 0
               and len(x.province_uids) >= 2]
        snap = plain()
        held, release = threading.Event(), threading.Event()

        def hold():
            with w.worker._core_lock:  # stands for a running week
                held.set()
                release.wait(10)

        t = threading.Thread(target=hold)
        t.start()
        try:
            assert held.wait(5)
            reads.clear()
            t0 = time.perf_counter()
            ins.set_selected_region(own[0].region_id)
            ins.set_selected_region(own[1].region_id)
            assert ins.rename_enabled and ins.split_enabled
            dlg = ins.open_rename_dialog()
            sent = []
            ins.command_emitted.connect(sent.append)
            dlg.set_name("R6 이름")
            dlg._on_run()
            sdlg = ins.open_split_dialog()
            sdlg.toggle_province(own[1].province_uids[0])
            sdlg._on_run()
            elapsed = time.perf_counter() - t0
            assert reads == [] and elapsed < 2.0
        finally:
            release.set()
            t.join()
        ren, spl = sent
        assert ren.region_uid == int(snap.region_uids[own[1].region_id]) and ren.expected_name == own[1].name
        pidx = np.flatnonzero(np.asarray(snap.province_region_id) == own[1].region_id)
        assert spl.region_uid == ren.region_uid
        assert spl.expected_province_uids == tuple(int(snap.province_uids[i]) for i in pidx)
        assert spl.province_uids == (own[1].province_uids[0],)
    finally:
        _dispose(w)


def test_screen_without_new_fields_uses_the_snapshot_reader():
    w = _window("scenario_1836.json", "GBR")
    try:
        ins = w.region_inspector
        reads = []
        plain = w.worker.read_snapshot
        ins.set_edit_context(lambda: (reads.append(1), plain())[1], w._province_name_of_uid)
        diff = w.current_diff
        player = diff.tick.player_country_id
        old = dataclasses.replace(diff, edit_facts=None, regions=tuple(
            dataclasses.replace(x, region_uid=-1, province_uids=()) for x in diff.regions))
        ins.update_state(old)
        r = next(x for x in diff.regions if x.owner_country_id == player and len(x.province_uids) >= 2
                 and x.node_type == 0 and not x.is_space)
        ins.set_selected_region(r.region_id)
        assert ins.rename_enabled and ins.split_enabled and reads
        dlg = ins.open_split_dialog()
        assert dlg.expected_province_uids == r.province_uids and dlg.region_uid == r.region_uid
        dlg.reject()
        rdlg = ins.open_rename_dialog()
        assert rdlg is not None
        rdlg.reject()
    finally:
        _dispose(w)
