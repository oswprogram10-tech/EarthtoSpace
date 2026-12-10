"""M4-2b: 1836 ownership of the six m4_earth_subset countries on the earth map."""

from __future__ import annotations

import copy
import json
from collections import Counter
from pathlib import Path

import pytest

from game.core.constants import MAX_ROUTE_HOPS
from game.geo.history import HistoryDataError, resolve_ownership
from game.geo.schema import KIND_CODE, KIND_LAND, load_geo
from game.geo.transport import plan_transport

ROOT = Path(__file__).resolve().parents[1]
TABLE = json.loads((ROOT / "data" / "history" / "1836" / "owners.json").read_text(encoding="utf-8"))
ARCTIC = ("sea.arctic", "sea.barents", "sea.kara", "sea.east_siberian", "sea.beaufort")


@pytest.fixture(scope="module")
def world():
    geo, _ = load_geo(ROOT / "assets" / "maps" / "earth", check_pixels=False)
    return geo, resolve_ownership(geo, TABLE)


def _owner_of(geo, regions) -> dict[tuple[str, str], str]:
    out = {}
    for r in regions:
        for d in geo.dense_of(list(r.province_uids)).tolist():
            p = geo.raw["provinces"][d]
            out[(p["adm0"], p["name"])] = r.owner
    return out


def test_six_countries_each_with_one_capital_and_disjoint_land(world):
    geo, regions = world
    assert set(Counter(r.owner for r in regions)) == {"GBR", "FRA", "PRU", "USA", "BRZ", "DEI"}
    hubs = {r.owner: r.code for r in regions if r.hub}
    assert hubs == {"GBR": "hist1836.GBR_LONDON", "FRA": "hist1836.FRA_PARIS", "PRU": "hist1836.PRU_BRANDENBURG",
                    "USA": "hist1836.USA_MARYLAND", "BRZ": "hist1836.BRZ_RIO_DE_JANEIRO", "DEI": "hist1836.DEI_BATAVIA"}
    seen: set[int] = set()
    for r in regions:
        assert r.province_uids and not seen & set(r.province_uids)
        seen |= set(r.province_uids)
        d = geo.dense_of(list(r.province_uids))
        assert (geo.province_kind[d] == KIND_CODE[KIND_LAND]).all()
    assert len({r.code for r in regions}) == len(regions)


@pytest.mark.parametrize("adm0,name,owner", [
    ("USA", "Massachusetts", "USA"), ("USA", "Arkansas", "USA"), ("USA", "Texas", None), ("USA", "California", None),
    ("USA", "Oregon", None), ("FRA", "Bas-Rhin", "FRA"), ("FRA", "Savoie", None), ("FRA", "Alpes-Maritimes", None),
    ("FRA", "Mayotte", None), ("IND", "Puducherry", "FRA"), ("IND", "Punjab", None), ("IND", "Telangana", None),
    ("IND", "West Bengal", "GBR"), ("IRL", "Cork", "GBR"), ("CAN", "Ontario", "GBR"), ("CAN", "British Columbia", None),
    ("RUS", "Kaliningrad", "PRU"), ("DEU", "Bayern", None), ("DEU", "Nordrhein-Westfalen", "PRU"), ("POL", "Masovian", None),
    ("BRA", "Acre", None), ("BRA", "Amazonas", "BRZ"), ("IDN", "Aceh", None), ("IDN", "Bali", None),
    ("IDN", "Jawa Timur", "DEI"), ("DZA", "Constantine", None), ("DZA", "Alger", "FRA"), ("NZL", "Auckland", None),
])
def test_known_1836_owners(world, adm0, name, owner):
    geo, regions = world
    names = {(p["adm0"], p["name"]) for p in geo.raw["provinces"]}
    if (adm0, name) not in names:
        pytest.skip(f"{adm0} {name} is not an admin-1 name on this map")
    assert _owner_of(geo, regions).get((adm0, name)) == owner


def test_seeded_regions_follow_geography(world):
    geo, regions = world
    by = {r.code: {geo.raw["provinces"][d]["name"] for d in geo.dense_of(list(r.province_uids)).tolist()} for r in regions}
    assert "Paris" in by["hist1836.FRA_PARIS"] and {"Corse-du-Sud", "Haute-Corse"} == by["hist1836.FRA_CORSICA"]
    assert "Belfast" in by["hist1836.GBR_ULSTER"] and "Glasgow" in by["hist1836.GBR_SCOTTISH_LOWLANDS"]
    assert "Shetland Islands" in by["hist1836.GBR_SCOTTISH_HIGHLANDS"]  # island: nearest seed


def test_1836_transport_plan_is_within_the_hop_limit(world):
    geo, regions = world
    plan = plan_transport(geo, [r.spec() for r in regions], ice=ARCTIC)
    assert plan.max_hops <= MAX_ROUTE_HOPS and plan.unreachable_pairs == 0
    # Prussia in 1836: the Rhine province and Westphalia are cut off from the core and joined overland
    assert len([t for t in plan.territories if t.startswith("PRU#")]) == 2
    assert any(e["transport_kind"] == "internal" and {e["from"], e["to"]} == {"hist1836.PRU_BRANDENBURG", "hist1836.PRU_WESTPHALIA"}
               for e in plan.edges)


def test_resolution_is_deterministic(world):
    geo, regions = world
    assert resolve_ownership(geo, copy.deepcopy(TABLE)) == regions


def test_bad_tables_are_refused(world):
    geo, _ = world
    for edit in (
        lambda t: t["countries"]["PRU"]["parts"][0]["select"]["include"].append("Atlantis"),
        lambda t: t["countries"]["FRA"]["parts"][-1]["select"].update(include=["Delhi"]),  # Delhi already British
        lambda t: t["countries"]["USA"].update(hub="TEXAS"),
        lambda t: t["countries"]["BRZ"]["parts"][0]["groups"][0]["provinces"].append("Acre"),  # not selected
        lambda t: t.update(map_id="earth_ne10m_v1"),
    ):
        bad = copy.deepcopy(TABLE)
        edit(bad)
        with pytest.raises(HistoryDataError):
            resolve_ownership(geo, bad)
