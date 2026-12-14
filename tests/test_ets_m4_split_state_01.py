"""ETS-M4-SPLIT-STATE-01 self-checks: upper geographic state (StateRegion) with split states of several
countries, on the isolated synthetic fixture, on the real 1836 Rhineland-Palatinate pilot, and in the UI
path behind ETS_SPLIT_STATE_CANDIDATE=1. Independent review and test tooling: Codex."""

from __future__ import annotations

import copy
import json
import sys
from pathlib import Path

import numpy as np
import pytest

from game.core.engine import SimulationCore
from game.core.persistence import load_simulation, save_simulation
from game.geo import state_regions as SR
from game.geo.era_map_pilot import MapPilotError, inspect_layer, load_map_pilot
from game.geo.schema import load_geo

ROOT = Path(__file__).resolve().parents[1]
FIX = ROOT / "data" / "candidates" / "ets_m4_split_state_01"
PILOT = ROOT / "data" / "history" / "1836" / "map_pilot" / "ets_p0_map_pilot_01.json"
S1836 = ROOT / "data" / "scenario_1836.json"


def _fixture():
    scenario = json.loads((FIX / "scenario.json").read_text(encoding="utf-8"))
    geo = load_geo(FIX / "geo", check_pixels=False)[0]
    return scenario, geo, inspect_layer(FIX / "layer.json", geo, scenario)


@pytest.fixture(scope="module")
def fixture_snap():
    _sc, _geo, layer = _fixture()
    return SimulationCore.load_scenario(FIX / "scenario.json", seed=42).create_snapshot(), layer


@pytest.fixture(scope="module")
def real_1836():
    scenario = json.loads(S1836.read_text(encoding="utf-8"))
    geo = load_geo(ROOT / "assets" / "maps" / "earth", check_pixels=False)[0]
    snap = SimulationCore.load_scenario(S1836, seed=42).create_snapshot()
    return snap, load_map_pilot(PILOT, geo, scenario)


def _status(view, uid):
    return next(e for e in view.provinces if e.uid == uid)


def test_two_countries_share_one_state_region(fixture_snap):
    snap, layer = fixture_snap
    v = SR.state_region_view(snap, "ST_0_W", layer)
    assert v.is_multi_country and v.countries == ("C000", "C001")
    by_owner = {sp.owner: sp.province_uids for sp in v.split_states}
    assert by_owner == {"C000": (1, 2), "C001": (3,)}
    assert _status(v, 4).status == SR.DISPUTED and _status(v, 4).region_id == -1
    assert SR.multi_country_state_regions(snap) == ["ST_0_W"]
    # the StateRegion id is the map's state code; the play regions keep their own uids
    assert len({sp.region_uid for sp in v.split_states}) == 2 and v.state_code == "ST_0_W"


def test_single_country_state_with_confirmed_mixed_and_conflict(fixture_snap):
    snap, layer = fixture_snap
    v = SR.state_region_view(snap, "ST_1_W", layer)
    assert v.countries == ("C000",) and len(v.split_states) == 1
    assert [_status(v, u).status for u in (9, 10, 11, 12)] == [
        SR.CONFIRMED, SR.MIXED_NEEDS_SPLIT, SR.CONFLICT, SR.SCENARIO_ONLY]
    assert any("C001" in i and "11" in i for i in v.issues)


def test_duplicate_and_mismatch_are_reported_not_applied(fixture_snap):
    snap, layer = fixture_snap
    codes = sorted(i.code for i in layer.issues)
    assert codes == ["DUPLICATE_RECORD", "PLAY_REGION_MISMATCH"]
    v = SR.state_region_view(snap, "ST_0_E", layer)
    assert len(v.issues) == 2 and v.countries == ("C001",)
    scenario, geo, _ = _fixture()
    with pytest.raises(MapPilotError, match="listed twice"):  # the strict loader refuses the same file
        load_map_pilot(FIX / "layer.json", geo, scenario)


def test_missing_state_region_is_not_terra_nullius(fixture_snap):
    snap, layer = fixture_snap
    v = SR.state_region_view(snap, "ST_2_W", layer)
    assert v.countries == () and {e.status for e in v.provinces} == {SR.UNASSIGNED}
    assert "미배정(자료 없음)" in SR.format_view_ko(v)


def test_layer_never_gives_a_mixed_shape_to_one_country(tmp_path):
    scenario, geo, _ = _fixture()
    raw = json.loads((FIX / "layer.json").read_text(encoding="utf-8"))
    bad = copy.deepcopy(raw)
    row = next(r for r in bad["provinces"] if r["uid"] == 10)
    row.update(legal_attribution="COUNTRY", attributed_country="C000", attribution_evidence=["SYN_FIXTURE"],
               shape_matches_boundary=True)
    (tmp_path / "l.json").write_text(json.dumps(bad), encoding="utf-8")
    with pytest.raises(MapPilotError, match="several present entities"):
        inspect_layer(tmp_path / "l.json", geo, scenario)
    bad = copy.deepcopy(raw)
    next(r for r in bad["provinces"] if r["uid"] == 9)["shape_matches_boundary"] = False
    (tmp_path / "l.json").write_text(json.dumps(bad), encoding="utf-8")
    with pytest.raises(MapPilotError, match="shape_matches_boundary"):
        inspect_layer(tmp_path / "l.json", geo, scenario)


def test_fixture_and_real_layers_cannot_be_swapped(tmp_path):
    scenario, geo, _ = _fixture()
    raw = json.loads((FIX / "layer.json").read_text(encoding="utf-8"))
    raw["status"] = "inactive"
    (tmp_path / "l.json").write_text(json.dumps(raw), encoding="utf-8")
    with pytest.raises(MapPilotError, match="fixture"):
        inspect_layer(tmp_path / "l.json", geo, scenario)
    real = json.loads(PILOT.read_text(encoding="utf-8"))
    real["status"] = "fixture"
    (tmp_path / "r.json").write_text(json.dumps(real), encoding="utf-8")
    real_geo = load_geo(ROOT / "assets" / "maps" / "earth", check_pixels=False)[0]
    with pytest.raises(MapPilotError, match="synthetic"):
        inspect_layer(tmp_path / "r.json", real_geo, json.loads(S1836.read_text(encoding="utf-8")))


def test_real_rhineland_has_no_confirmed_connection(real_1836):
    snap, layer = real_1836
    rhein = SR.state_region_view(snap, "DEU_BAYERN", layer)
    assert rhein.countries == ("PRU",) and not rhein.is_multi_country
    assert {e.uid: e.status for e in rhein.provinces if e.uid in (826, 827)} == {
        826: SR.MIXED_NEEDS_SPLIT, 827: SR.MIXED_NEEDS_SPLIT}
    assert _status(rhein, 820).status == SR.UNKNOWN and _status(rhein, 820).region_id == -1
    west = SR.state_region_view(snap, "DEU_NIEDERSACHSEN", layer)
    assert _status(west, 818).status == SR.UNKNOWN
    every = [e for s in snap.state_codes for e in SR.state_region_view(snap, s, layer).provinces]
    assert not any(e.status in (SR.CONFIRMED, SR.CONFLICT) for e in every)
    assert not layer.issues


def test_view_survives_ticks_and_save_restore(tmp_path):
    _sc, _geo, layer = _fixture()
    core = SimulationCore.load_scenario(FIX / "scenario.json", seed=42)
    before = SR.state_region_view(core.create_snapshot(), "ST_0_W", layer)
    for _ in range(3):
        core.step_week()
    save_simulation(core, tmp_path / "s.sav")
    after = SR.state_region_view(load_simulation(tmp_path / "s.sav").create_snapshot(), "ST_0_W", layer)
    assert after == before


def test_fixture_is_reproducible(tmp_path):
    sys.path.insert(0, str(ROOT / "tools"))
    import ets_m4_split_state_01_fixture as F

    out = F.build(tmp_path / "fx")
    for rel in ("scenario.json", "layer.json", "geo/earth_geo.json", "geo/earth_provinces.png"):
        assert (out / rel).read_bytes() == (FIX / rel).read_bytes(), rel


def test_candidate_is_off_by_default(monkeypatch):
    from game.ui import split_state_candidate as C

    monkeypatch.delenv(C.ENV_VAR, raising=False)
    assert not C.enabled()
    from game.ui.map_identity import identify_state, registered_maps

    ident = identify_state(SimulationCore.load_scenario(S1836, seed=1).state)
    assert C.load_layer_for_identity(ident) == (None, "")
    assert [k for k, _ in registered_maps()] == ["official"]  # the fixture map is not registered when off


def test_ui_entry_path_shows_the_state_region(monkeypatch):
    pytest.importorskip("PySide6")
    from PySide6.QtWidgets import QApplication

    from game.ui import split_state_candidate as C
    from game.ui.country_select import CountrySelectDialog
    from game.ui.main_window import MainWindow

    app = QApplication.instance() or QApplication([])
    assert app is not None
    monkeypatch.delenv(C.ENV_VAR, raising=False)
    off = CountrySelectDialog(scenario_path=str(ROOT / "data" / "scenario_2035.json"))
    assert not any(off._scen_combo.itemText(i) == C.FIXTURE_LABEL for i in range(off._scen_combo.count()))
    monkeypatch.setenv(C.ENV_VAR, "1")
    dlg = CountrySelectDialog(scenario_path=str(ROOT / "data" / "scenario_2035.json"))
    idx = next(i for i in range(dlg._scen_combo.count()) if dlg._scen_combo.itemText(i) == C.FIXTURE_LABEL)
    dlg._scen_combo.setCurrentIndex(idx)
    w = MainWindow(scenario_path=dlg.selected_scenario_path, player_country_id=0, start_worker=False)
    try:
        codes = list(w.worker.read_snapshot().region_codes)
        w.region_inspector.set_selected_region(codes.index("state_00000"))
        text = w.region_inspector.state_view_text
        assert "여러 국가 분할 주 공존" in text and "C001" in text and "[분쟁]" in text
        w.region_inspector.set_selected_region(codes.index("state_00001"))
        assert "[충돌]" in w.region_inspector.state_view_text
    finally:
        w.close()
        w.deleteLater()
