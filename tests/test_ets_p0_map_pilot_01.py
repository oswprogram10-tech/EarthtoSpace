"""ETS-P0-MAP-PILOT-01: contract checks for the inactive 1836 era map pilot (R03 Rhineland-Palatinate)."""

from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest

from game.geo.era_map_pilot import MapPilotError, activation_verdict, load_map_pilot
from game.geo.schema import load_geo

ROOT = Path(__file__).resolve().parents[1]
PILOT = ROOT / "data" / "history" / "1836" / "map_pilot" / "ets_p0_map_pilot_01.json"


@pytest.fixture(scope="module")
def geo():
    return load_geo(ROOT / "assets" / "maps" / "earth", check_pixels=False)[0]


@pytest.fixture(scope="module")
def scenario():
    return json.loads((ROOT / "data" / "scenario_1836.json").read_text(encoding="utf-8"))


def _write(tmp_path, raw):
    p = tmp_path / "pilot.json"
    p.write_text(json.dumps(raw, ensure_ascii=False), encoding="utf-8")
    return p


def test_pilot_matches_real_map_and_1836_scenario(geo, scenario):
    pilot = load_map_pilot(PILOT, geo, scenario)
    assert pilot.status == "inactive"
    by_uid = {p.uid: p for p in pilot.provinces}
    assert by_uid[826].play_region_1836 == "hist1836.PRU_RHINELAND"
    assert by_uid[827].play_region_1836 == "hist1836.PRU_RHINELAND"
    assert by_uid[818].play_region_1836 == "hist1836.PRU_WESTPHALIA"
    assert by_uid[820].play_region_1836 is None  # Wetzlar host: not connected, and not connected by the pilot
    assert [u.id for u in pilot.units] == [f"A{i:02d}" for i in range(1, 18)]
    assert all(p.effective_control == "UNKNOWN" for p in pilot.provinces)


def test_pilot_cannot_be_activated(geo, scenario):
    ok, reasons = activation_verdict(load_map_pilot(PILOT, geo, scenario))
    assert not ok
    assert any("826" in r for r in reasons) and any(r.startswith("A17") for r in reasons)


@pytest.mark.parametrize("mutate, message", [
    (lambda r: r["provinces"][1].__setitem__("play_region_1836", "hist1836.PRU_WESTPHALIA"), "play region"),
    (lambda r: r["provinces"][1].__setitem__("legal_attribution", "PRU"), "legal_attribution"),
    (lambda r: r["provinces"][0].__setitem__("uid", 999999), "not on map"),
    (lambda r: r["r03_a_units"][0].__setitem__("lat", 51.2), "coordinates"),
    (lambda r: r["r03_a_units"][0].__setitem__("geometry", "POLYGON"), "geometry must be NONE"),
    (lambda r: r.__setitem__("status", "active"), "inactive"),
    (lambda r: r["policy"].__setitem__("new_uids", True), "new_uids"),
    (lambda r: r["entities"][0].__setitem__("evidence", ["NOPE"]), "evidence"),
])
def test_pilot_rejects_contract_breaks(tmp_path, geo, scenario, mutate, message):
    raw = copy.deepcopy(json.loads(PILOT.read_text(encoding="utf-8")))
    mutate(raw)
    with pytest.raises(MapPilotError, match=message):
        load_map_pilot(_write(tmp_path, raw), geo, scenario)


def test_pilot_rejects_other_scenarios(geo):
    for name in ("scenario_1957.json", "scenario_2035.json"):
        sc = json.loads((ROOT / "data" / name).read_text(encoding="utf-8"))
        with pytest.raises(MapPilotError):
            load_map_pilot(PILOT, geo, sc)


def test_pilot_is_not_wired_into_the_game():
    # ETS-M4-SPLIT-STATE-01: the UI may read the layer only through the candidate switch, which is off
    # unless ETS_SPLIT_STATE_CANDIDATE=1 (tests/test_ets_m4_split_state_01.py::test_candidate_is_off_by_default).
    allowed = {ROOT / "game" / "ui" / "split_state_candidate.py"}
    for rel in ("game/core", "game/ui", "game/ai", "game/economy", "build"):
        for f in (ROOT / rel).rglob("*.py"):
            if f not in allowed:
                assert "era_map_pilot" not in f.read_text(encoding="utf-8"), f
