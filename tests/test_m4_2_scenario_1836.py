"""M4-2c: the 1836 scenario (m4_earth_subset) is built from the history tables and runs stably."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

import build_scenario_1836 as builder  # noqa: E402

from game.core.engine import SimulationCore  # noqa: E402

SCENARIO = ROOT / "data" / "scenario_1836.json"
COUNTRIES = ROOT / "data" / "history" / "1836" / "countries.json"


@pytest.fixture(scope="module")
def built() -> dict:
    return builder.build()


def test_file_on_disk_is_the_current_build(built):
    text = json.dumps(built, ensure_ascii=False, indent=1) + "\n"
    assert SCENARIO.read_text(encoding="utf-8") == text, "run tools/build_scenario_1836.py"


def test_six_countries_and_every_region_has_people_and_a_farm(built):
    assert [c["code"] for c in built["countries"]] == ["BRZ", "DEI", "FRA", "GBR", "PRU", "USA"]
    assert len(built["regions"]) == 178
    figures = json.loads(COUNTRIES.read_text(encoding="utf-8"))
    for code, cdef in figures["countries"].items():
        rows = [r for r in built["regions"] if r["owner_country"] == code]
        assert len(rows) == len(cdef["population_k"])
        for r in rows:
            assert sum(p["size"] for p in r["pops"]) >= figures["min_units"]
            assert any(b["key"] == "building.earth_farm" for b in r["buildings"])
    gbr = sum(sum(p["size"] for p in r["pops"]) for r in built["regions"] if r["owner_country"] == "GBR")
    pru = sum(sum(p["size"] for p in r["pops"]) for r in built["regions"] if r["owner_country"] == "PRU")
    assert gbr > 5 * pru  # British India dominates the 1836 empire's population


def test_no_space_age_content(built):
    for r in built["regions"]:
        assert r["node_type"] == "EARTH_STATE"
        for b in r["buildings"]:
            assert b["key"] != "building.spaceport"
            goods = set(b.get("inputs", {})) | set(b.get("outputs", {}))
            assert not goods & {"goods.semiconductors", "goods.electronics", "goods.drones", "goods.uranium",
                                "goods.nuclear_fuel", "goods.propellants", "goods.spacecraft_modules", "goods.alloys"}
    for c in built["countries"]:
        assert c["unlocked_techs"] == [] and c["launchpad_slots"] == 0


def test_transport_block_and_edges(built):
    t = built["transport"]
    assert t["open_canals"] == [] and "sea.arctic" in t["ice_closed_seas"]
    assert t["max_hops"] <= 6
    kinds = {e["transport_kind"] for e in built["edges"]}
    assert kinds == {"internal", "border", "sea"}
    codes = {r["code"] for r in built["regions"]}
    for e in built["edges"]:
        assert e["from"] in codes and e["to"] in codes and e["transit_weeks"] >= 1 and e["delta_v"] == 0.0
    # M42-008: one edge per unordered region pair; where land and sea both join a pair, land is kept
    pairs = [frozenset((e["from"], e["to"])) for e in built["edges"]]
    assert len(pairs) == len(set(pairs))
    assert sum(1 for e in built["edges"] if e["transport_kind"] == "internal") == 232
    prov = built["geography"]["region_provinces"]
    assert set(prov) == codes
    seen = [u for us in prov.values() for u in us]
    assert len(seen) == len(set(seen))


def test_loads_and_holds_every_region_for_a_year():
    core = SimulationCore.load_scenario(str(SCENARIO), seed=42)
    st = core.state
    n_r = st.region_owner_country_id.shape[0]
    money0 = st.total_system_money()
    p0 = np.bincount(st.pop_region_id, weights=st.pop_size.astype(np.float64), minlength=n_r)
    for _ in range(52):
        core.step_week()
    p1 = np.bincount(st.pop_region_id, weights=st.pop_size.astype(np.float64), minlength=n_r)
    assert (p0 > 0).all()
    assert (p1 / p0).min() > 0.98, "a historical state lost population in its first year"
    assert st.total_system_money() == pytest.approx(money0, rel=1e-9)
    assert (st.country_treasury > 0).all()


def test_every_map_marker_lies_in_its_own_province(built):
    """M42-009: each marker's lat/lon maps (ID map) back to its province, region and owner."""
    from game.geo.schema import load_geo, pixel_of_latlon

    geo, uid_map = load_geo(ROOT / "assets" / "maps" / "earth")
    region_of = {u: c for c, us in built["geography"]["region_provinces"].items() for u in us}
    owner = {r["code"]: r["owner_country"] for r in built["regions"]}
    markers = built["map_markers"]
    assert len(markers) == 73 and sum(m["kind"] == "capital" for m in markers) == 6
    for m in markers:
        x, y = pixel_of_latlon(np.array([m["lat"]]), np.array([m["lon"]]), geo.width, geo.height)
        uid = int(uid_map[y[0], x[0]])
        assert uid == m["province_uid"], (m["kind"], m["region"], m["province_uid"], uid)
        assert region_of[uid] == m["region"] and owner[m["region"]] == m["owner"]
