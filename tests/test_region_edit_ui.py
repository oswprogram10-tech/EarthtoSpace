"""M4-1-REGION-EDIT-01 (RE-B): split / rename dialogs, inspector buttons and map picking. Offscreen Qt.

The engine side (game.geo.region_edit) is implemented by another task; here split_support / rename_support /
normalize_region_name are monkeypatched, and commands are read from the SimWorker command queue.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

import numpy as np
import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = Path(__file__).resolve().parents[1]


def _app():
    pytest.importorskip("PySide6")
    from PySide6.QtWidgets import QApplication

    return QApplication.instance() or QApplication([])


@pytest.fixture()
def patched(monkeypatch):
    from game.geo import region_edit as re_

    ok = re_.Verdict(re_.OK)
    state = {"split": ok, "rename": ok}
    monkeypatch.setattr(re_, "split_support", lambda view, cid, uid: state["split"])
    monkeypatch.setattr(re_, "rename_support", lambda view, cid, uid: state["rename"])

    def norm(raw):
        clean = raw.strip()
        if not clean:
            return "", re_.Verdict(re_.BAD_NAME, "비어 있음")
        return clean, ok

    monkeypatch.setattr(re_, "normalize_region_name", norm)
    return state


def _window(scenario: str, player_code: str | None = None, player: int = 0):
    _app()
    from game.ui.main_window import MainWindow

    path = ROOT / "data" / scenario
    if player_code:
        codes = [c["code"] for c in json.loads(path.read_text(encoding="utf-8"))["countries"]]
        player = codes.index(player_code)
    return MainWindow(str(path), player_country_id=player, start_worker=False)


def _own_region_with_provinces(w, n_min=3):
    snap = w.worker.read_snapshot()
    player = w.current_diff.tick.player_country_id
    for r in w.current_diff.regions:
        if r.owner_country_id == player and not r.is_space and r.node_type == 0:
            if int((snap.province_region_id == r.region_id).sum()) >= n_min:
                return r, snap
    raise AssertionError("no suitable region")


def _commands(w):
    return w.worker._drain_commands()


@pytest.fixture()
def win1836(patched):
    w = _window("scenario_1836.json", "GBR")
    w.resize(1460, 900)
    yield w
    w.close()


def test_split_checklist_sends_exact_command(win1836):
    from game.core.commands import SplitRegionCommand

    w = win1836
    r, snap = _own_region_with_provinces(w)
    w.region_inspector.set_selected_region(r.region_id)
    assert w.region_inspector.split_enabled and w.region_inspector.rename_enabled
    dlg = w.region_inspector.open_split_dialog()
    assert dlg is not None
    idx = np.flatnonzero(snap.province_region_id == r.region_id)
    all_uids = tuple(int(snap.province_uids[i]) for i in idx)
    assert dlg.expected_province_uids == all_uids
    assert dlg.selected_uids() == () and not dlg.run_enabled  # nothing chosen yet
    dlg.toggle_province(all_uids[0])
    dlg.set_names("남쪽 잉글랜드", "북쪽 잉글랜드")
    assert dlg.run_enabled
    dlg._run.click()
    cmds = _commands(w)
    assert len(cmds) == 1 and isinstance(cmds[0], SplitRegionCommand)
    c = cmds[0]
    assert c.country_id == w.current_diff.tick.player_country_id
    assert c.region_uid == int(snap.region_uids[r.region_id])
    assert c.province_uids == (all_uids[0],)
    assert c.expected_province_uids == all_uids
    assert c.parent_region_name == "남쪽 잉글랜드" and c.new_region_name == "북쪽 잉글랜드"
    assert w.region_inspector.split_dialog is None  # closed after running


def test_split_zero_or_all_selected_disables_run(win1836):
    from game.geo import region_edit as re_

    w = win1836
    r, _ = _own_region_with_provinces(w)
    w.region_inspector.set_selected_region(r.region_id)
    dlg = w.region_inspector.open_split_dialog()
    assert not dlg.run_enabled and re_.REASON_TEXT_KO[re_.EMPTY_SELECTION] in dlg.message
    for u in dlg.expected_province_uids:
        dlg.toggle_province(u)
    assert not dlg.run_enabled and re_.REASON_TEXT_KO[re_.WHOLE_REGION] in dlg.message
    dlg._run.click()  # a disabled button sends nothing
    assert _commands(w) == []
    dlg.toggle_province(dlg.expected_province_uids[0])
    assert dlg.run_enabled
    dlg.reject()


def test_rename_sends_command(win1836):
    from game.core.commands import RenameRegionCommand

    w = win1836
    r, snap = _own_region_with_provinces(w, 1)
    w.region_inspector.set_selected_region(r.region_id)
    dlg = w.region_inspector.open_rename_dialog()
    assert dlg is not None and not dlg.run_enabled  # same name
    dlg.set_name("  새이름  ")
    assert dlg.run_enabled
    dlg._run.click()
    (c,) = _commands(w)
    assert isinstance(c, RenameRegionCommand)
    assert c.region_uid == int(snap.region_uids[r.region_id]) and c.expected_name == r.name
    assert c.country_id == w.current_diff.tick.player_country_id and c.new_name.strip() == "새이름"
    dlg2 = w.region_inspector.open_rename_dialog()
    dlg2.set_name("   ")
    assert not dlg2.run_enabled
    dlg2.reject()


def test_foreign_region_buttons_disabled(win1836):
    from game.geo import region_edit as re_

    w = win1836
    player = w.current_diff.tick.player_country_id
    other = next(r for r in w.current_diff.regions if r.owner_country_id != player and not r.is_space)
    w.region_inspector.set_selected_region(other.region_id)
    ins = w.region_inspector
    assert not ins.split_enabled and not ins.rename_enabled
    assert re_.REASON_TEXT_KO[re_.NOT_OWNER] in ins.edit_reason_text
    assert ins.open_split_dialog() is None and ins.open_rename_dialog() is None


def test_engine_reason_is_shown_when_support_refuses(win1836, patched):
    from game.geo import region_edit as re_

    w = win1836
    r, _ = _own_region_with_provinces(w)
    patched["split"] = re_.Verdict(re_.UNCERTAIN_STATE, "건물 승계 불확실")
    w.region_inspector._edit_key = None
    w.region_inspector.set_selected_region(r.region_id)
    ins = w.region_inspector
    assert not ins.split_enabled and ins.rename_enabled
    assert re_.REASON_TEXT_KO[re_.UNCERTAIN_STATE] in ins.edit_reason_text
    assert "건물 승계 불확실" in ins.split_tooltip


def test_map_picking_toggles_provinces(win1836):
    w = win1836
    r, snap = _own_region_with_provinces(w)
    w.region_inspector.set_selected_region(r.region_id)
    dlg = w.region_inspector.open_split_dialog()
    assert w.globe is not None
    # The dialog edits base provinces. Click their actual pieces on the displayed year layer.
    def displayed_piece(base_uid):
        index = w.globe.dense_of_base_uid(base_uid)
        assert index >= 0
        assert w.globe.base_uid_of_dense(index) == base_uid
        return index

    uid = dlg.expected_province_uids[0]
    dense = displayed_piece(uid)
    w.globe.province_clicked.emit(dense)  # the click lands on the province
    w.globe.region_selected.emit(r.region_id)  # ...followed by the globe's region signal
    assert dlg.selected_uids() == (uid,)
    w.globe.province_clicked.emit(dense)
    w.globe.region_selected.emit(r.region_id)
    assert dlg.selected_uids() == ()  # second click un-picks
    assert w.region_inspector.selected_region_id == r.region_id
    # a province of another region is not toggled, and the selected region does not change
    other = np.flatnonzero((snap.province_region_id != r.region_id) & (snap.province_region_id >= 0))[0]
    foreign = int(snap.province_uids[other])
    w.globe.province_clicked.emit(displayed_piece(foreign))
    w.globe.region_selected.emit(int(snap.province_region_id[other]))
    assert dlg.selected_uids() == ()
    assert w.region_inspector.selected_region_id == r.region_id
    # hover is not a pick: the province under the click wins over the last hovered one
    if len(dlg.expected_province_uids) >= 2:
        uid2 = dlg.expected_province_uids[1]
        w.globe.province_hovered.emit(displayed_piece(uid2))
        assert dlg.selected_uids() == ()
        w.globe.province_clicked.emit(dense)
        assert dlg.selected_uids() == (uid,)
        w.globe.province_clicked.emit(dense)
    dlg.reject()
    assert w.region_inspector.split_dialog is None
    # dialog closed: a click selects the region again
    w.globe.region_selected.emit(r.region_id)
    assert w._panel_stack.currentIndex() == 0


@pytest.mark.parametrize("scenario", ["scenario_1957.json", "scenario_2035.json"])
def test_no_geography_scenarios_split_disabled_rename_allowed(patched, scenario):
    from game.geo import region_edit as re_

    patched["split"] = re_.Verdict(re_.NO_GEOGRAPHY)
    w = _window(scenario, player=0)
    try:
        player = w.current_diff.tick.player_country_id
        r = next(x for x in w.current_diff.regions
                 if x.owner_country_id == player and not x.is_space and x.node_type == 0)
        w.region_inspector.set_selected_region(r.region_id)
        ins = w.region_inspector
        assert not ins.split_enabled and ins.rename_enabled
        text = re_.REASON_TEXT_KO[re_.NO_GEOGRAPHY]
        assert text in ins.edit_reason_text and text in ins.split_tooltip
        assert ins.open_split_dialog() is None
        assert ins.open_rename_dialog() is not None
        ins.rename_dialog.reject()
    finally:
        w.close()


def test_space_node_buttons_disabled(patched):
    w = _window("scenario_2035.json", player=0)
    try:
        player = w.current_diff.tick.player_country_id
        sp = next((x for x in w.current_diff.regions if x.is_space and x.owner_country_id == player), None)
        if sp is None:
            pytest.skip("player owns no space node")
        w.region_inspector.set_selected_region(sp.region_id)
        assert not w.region_inspector.split_enabled and not w.region_inspector.rename_enabled
    finally:
        w.close()


def test_rejection_reason_text_korean():
    from game.geo import region_edit as re_
    from game.ui.panels.region_edit_dialog import reason_text

    assert reason_text("REGION_EDIT_STALE_SELECTION") == re_.REASON_TEXT_KO[re_.STALE_SELECTION]
    assert reason_text(re_.BAD_NAME, "너무 김").endswith("(너무 김)")


def test_read_snapshot_waits_for_core_lock(patched):
    import threading

    w = _window("scenario_2035.json", player=0)
    try:
        assert w.worker.read_snapshot() is not None
        held, release, done = threading.Event(), threading.Event(), threading.Event()

        def hold():
            with w.worker._core_lock:  # stands for a running tick / a core swap
                held.set()
                release.wait(5)

        t = threading.Thread(target=hold)
        t.start()
        assert held.wait(5)
        got = []
        r = threading.Thread(target=lambda: (got.append(w.worker.read_snapshot()), done.set()))
        r.start()
        assert not done.wait(0.3)  # still waiting while the lock is held
        release.set()
        assert done.wait(5) and got[0] is not None
        t.join()
        r.join()
    finally:
        w.close()


def test_ui_does_not_touch_worker_core_directly():
    src = (ROOT / "game" / "ui" / "main_window.py").read_text(encoding="utf-8")
    assert "worker._core" not in src and "._core." not in src
