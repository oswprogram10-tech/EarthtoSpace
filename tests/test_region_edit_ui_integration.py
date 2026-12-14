"""M4-1-REGION-EDIT-01: UI + real region_edit rules + real tick, no monkeypatching. Offscreen Qt."""

from __future__ import annotations

import json
import os
from pathlib import Path

import numpy as np
import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = Path(__file__).resolve().parents[1]


def _window(scenario: str, player_code: str | None = None, player: int = 0):
    pytest.importorskip("PySide6")
    from PySide6.QtWidgets import QApplication

    QApplication.instance() or QApplication([])
    from game.ui.main_window import MainWindow

    path = ROOT / "data" / scenario
    if player_code:
        codes = [c["code"] for c in json.loads(path.read_text(encoding="utf-8"))["countries"]]
        player = codes.index(player_code)
    return MainWindow(str(path), player_country_id=player, start_worker=False)


def _tick(w):
    """One real worker week, then the same state_diff flow the running game uses."""
    diff = w.worker._execute_one_week(paused=False, speed=1, p_cid=w.worker.player_country_id)
    w._on_state_diff(diff)
    return diff


def _own_land_regions(w):
    p = w.current_diff.tick.player_country_id
    return [r for r in w.current_diff.regions if r.owner_country_id == p and not r.is_space and r.node_type == 0]


def _find_split(w, want_ok: bool, banned=("OK",)):
    """Deterministic search: own regions in index order, one-province subsets in sorted uid order, via the
    real split_support / check_split. Returns (region summary, uid tuple, verdict)."""
    from game.core.commands import SplitRegionCommand
    from game.geo import region_edit as re_

    core = w.worker._core
    st = core.state
    p = int(w.current_diff.tick.player_country_id)
    for r in _own_land_regions(w):
        uid = int(st.region_uid[r.region_id])
        if not re_.split_support(st, p, uid).ok:
            continue
        members = sorted(int(u) for u in st.province_uid[st.province_region_id == r.region_id])
        if len(members) < 2:
            continue
        for u in members:
            cmd = SplitRegionCommand(country_id=p, region_uid=uid, province_uids=(u,),
                                     expected_province_uids=tuple(members))
            v = re_.check_split(st, cmd, p)
            if want_ok and v.ok:
                return r, (u,), v
            if not want_ok and v.code in ("DISCONNECTED", "CONNECTION_LOSS"):
                return r, (u,), v
    return None


@pytest.fixture()
def win1836():
    w = _window("scenario_1836.json", "GBR")
    yield w
    w.close()


def test_real_split_then_tick(win1836):
    w = win1836
    found = _find_split(w, True)
    assert found is not None, "no splittable GBR region in 1836"
    r, moved, _ = found
    core = w.worker._core
    n_before = len(w.current_diff.regions)
    w.region_inspector.set_selected_region(r.region_id)
    ins = w.region_inspector
    assert ins.split_enabled
    dlg = ins.open_split_dialog()
    assert dlg is not None
    for u in moved:
        assert dlg.toggle_province(u)
    dlg.set_names("남쪽 테스트주", "북쪽 테스트주")
    assert dlg.run_enabled
    dlg._run.click()
    _tick(w)
    assert core.last_command_rejections == []
    snap = w.worker.read_snapshot()
    assert len(snap.region_uids) == n_before + 1
    names = list(snap.region_display_names)
    assert "남쪽 테스트주" in names and "북쪽 테스트주" in names
    assert len(w.current_diff.regions) == n_before + 1
    shown = [w.region_inspector._region_combo.itemText(i) for i in range(w.region_inspector._region_combo.count())]
    assert any("북쪽 테스트주" in s for s in shown) and any("남쪽 테스트주" in s for s in shown)


def test_real_refusal_is_shown_in_korean(win1836):
    from game.geo import region_edit as re_

    w = win1836
    found = _find_split(w, False)
    if found is None:
        pytest.skip("no disconnecting selection found")
    r, moved, verdict = found
    n_before = len(w.current_diff.regions)
    msgs: list[str] = []
    w.worker.status_message.connect(msgs.append)
    w.region_inspector.set_selected_region(r.region_id)
    dlg = w.region_inspector.open_split_dialog()
    for u in moved:
        dlg.toggle_province(u)
    assert dlg.run_enabled  # the engine, not the dialog, refuses this one
    dlg._run.click()
    _tick(w)
    assert len(w.current_diff.regions) == n_before
    text = re_.REASON_TEXT_KO[verdict.code]
    assert any(text in m for m in msgs), msgs


@pytest.mark.parametrize("scenario", ["scenario_1957.json", "scenario_2035.json"])
def test_no_geography_rename_works(scenario):
    from game.geo import region_edit as re_

    w = _window(scenario, player=0)
    try:
        r = _own_land_regions(w)[0]
        ins = w.region_inspector
        ins.set_selected_region(r.region_id)
        assert not ins.split_enabled and ins.rename_enabled
        assert re_.REASON_TEXT_KO[re_.NO_GEOGRAPHY] in ins.edit_reason_text
        dlg = ins.open_rename_dialog()
        dlg.set_name("테스트 기지")
        assert dlg.run_enabled
        dlg._run.click()
        _tick(w)
        assert w.worker._core.last_command_rejections == []
        assert "테스트 기지" in w.worker.read_snapshot().region_display_names
        assert next(x for x in w.current_diff.regions if x.region_id == r.region_id).name == "테스트 기지"
    finally:
        w.close()


def test_foreign_region_buttons_disabled_real(win1836):
    w = win1836
    p = w.current_diff.tick.player_country_id
    other = next(r for r in w.current_diff.regions if r.owner_country_id != p and not r.is_space)
    w.region_inspector.set_selected_region(other.region_id)
    assert not w.region_inspector.split_enabled and not w.region_inspector.rename_enabled


def test_control_character_name_disables_run():
    w = _window("scenario_2035.json", player=0)
    try:
        r = _own_land_regions(w)[0]
        w.region_inspector.set_selected_region(r.region_id)
        dlg = w.region_inspector.open_rename_dialog()
        dlg.set_name("나쁜\x07이름")
        assert not dlg.run_enabled and dlg.message
        dlg.set_name("좋은 이름")
        assert dlg.run_enabled
        dlg.reject()
    finally:
        w.close()
