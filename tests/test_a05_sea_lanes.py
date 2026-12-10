"""A05: natural straits and sea-node links on the earth map; canals stay separate and openable."""

from __future__ import annotations

import copy
import json
from pathlib import Path

import numpy as np
import pytest

from game.core.engine import SimulationCore
from game.economy import logistics as L
from game.geo import graph
from game.geo.fixtures import write_synthetic_geo
from game.geo.schema import UID_SEA_MIN, GeoDataError, load_geo, parse_geo
from game.geo.sea_lanes import reachable_seas, sea_lanes, sea_route

ROOT = Path(__file__).resolve().parents[1]
# Ice-bound waters for the detour checks (whether polar routes are open is a design decision, M4-2).
ARCTIC = ("sea.arctic", "sea.barents", "sea.kara", "sea.east_siberian", "sea.beaufort")


@pytest.fixture(scope="module")
def earth():
    geo, _ = load_geo(ROOT / "assets" / "maps" / "earth", check_pixels=False)
    return geo


def _seas(geo) -> set[str]:
    return {c for c, k in zip(geo.province_codes, geo.province_kind, strict=True) if k == 1}


def test_marmara_and_azov_are_sea_nodes_and_every_sea_but_the_caspian_reaches_the_ocean(earth):
    seas = _seas(earth)
    assert {"sea.marmara", "sea.azov", "sea.black_sea", "sea.red_sea", "sea.baltic"} <= seas
    assert seas - reachable_seas(earth, "sea.north_atlantic") == {"sea.caspian"}  # a lake in all but name


def test_straits_are_explicit_natural_links_and_pixel_contact_alone_is_not_a_lane(earth):
    data = json.loads((ROOT / "data" / "geo" / "sea_nodes.json").read_text(encoding="utf-8"))
    straits = {ln["code"]: ln for ln in earth.sea_links if ln["kind"] == "strait"}
    assert set(straits) == {s["code"] for s in data["straits"]} >= {
        "strait.bosporus", "strait.dardanelles", "strait.kerch", "strait.bab_el_mandeb", "strait.gibraltar", "strait.oresund"}
    # these passages are closed at 4096x2048 (no touching water pixels): only the strait record links them
    assert all(straits[c]["contact_px"] == 0 for c in ("strait.bosporus", "strait.dardanelles", "strait.kerch",
                                                       "strait.bab_el_mandeb", "strait.gibraltar", "strait.oresund"))
    for ln in earth.sea_links:
        if ln["kind"] == "open_sea":
            assert ln["contact_px"] >= data["open_sea_min_contact_px"]
    # canals are not natural links; Suez and Panama join seas that are otherwise apart
    kinds = {ln.kind for ln in sea_lanes(earth)}
    assert "canal" not in kinds
    assert {ln.code for ln in sea_lanes(earth, ["canal.suez", "canal.panama"]) if ln.kind == "canal"} == {"canal.suez", "canal.panama"}


def test_black_sea_and_red_sea_reach_open_water_through_their_straits(earth):
    nodes, lanes, _ = sea_route(earth, "sea.azov", "sea.north_atlantic")
    assert lanes == ["strait.kerch", "strait.bosporus", "strait.dardanelles", "strait.gibraltar"]
    nodes, lanes, _ = sea_route(earth, "sea.red_sea", "sea.arabian")
    assert lanes == ["strait.bab_el_mandeb"] and nodes == ["sea.red_sea", "sea.arabian"]
    assert sea_route(earth, "sea.baltic", "sea.north_sea")[1] == ["strait.oresund"]


def test_suez_closed_goes_round_africa_and_open_is_shorter(earth):
    closed = sea_route(earth, "sea.mediterranean_east", "sea.arabian", avoid=ARCTIC)
    opened = sea_route(earth, "sea.mediterranean_east", "sea.arabian", ["canal.suez"], avoid=ARCTIC)
    assert closed is not None and "sea.south_atlantic" in closed[0] and "canal.suez" not in closed[1]
    assert opened[1] == ["canal.suez", "strait.bab_el_mandeb"] and opened[2] < 0.3 * closed[2]
    eu_asia = sea_route(earth, "sea.north_sea", "sea.east_china_sea", avoid=ARCTIC)
    eu_asia_suez = sea_route(earth, "sea.north_sea", "sea.east_china_sea", ["canal.suez"], avoid=ARCTIC)
    assert "sea.south_atlantic" in eu_asia[0] and "canal.suez" in eu_asia_suez[1] and eu_asia_suez[2] < eu_asia[2]


def test_panama_open_and_closed(earth):
    closed = sea_route(earth, "sea.caribbean", "sea.pacific_east", avoid=ARCTIC)
    opened = sea_route(earth, "sea.caribbean", "sea.pacific_east", ["canal.panama"], avoid=ARCTIC)
    assert "sea.southern_atlantic" in closed[0]  # round Cape Horn
    assert opened[0] == ["sea.caribbean", "sea.pacific_east"] and opened[2] < 0.3 * closed[2]


def test_bad_sea_links_are_refused(tmp_path):
    from game.geo.fixtures import make_synthetic_geo

    for edit in (
        lambda g: g["sea_links"].append(dict(g["sea_links"][0])),  # twice
        lambda g: g["sea_links"][0].update(a=g["sea_links"][0]["b"], b=g["sea_links"][0]["a"]),  # order
        lambda g: g["sea_links"][0].update(kind="tunnel"),
        lambda g: g["sea_links"][0].update(a=1),  # land province
        lambda g: g["sea_links"][0].update(kind="strait"),  # strait without a code
        lambda g: g["sea_links"].append({"a": UID_SEA_MIN, "b": UID_SEA_MIN + 3, "kind": "open_sea"}),  # canal pair
    ):
        geo, _ = make_synthetic_geo()
        geo = copy.deepcopy(geo)
        edit(geo)
        with pytest.raises(GeoDataError):
            parse_geo(geo)


def _all_seas_scenario(tmp_path: Path) -> Path:
    """Synthetic map with every one of its 4 seas bound to a sea-node region."""
    import sys

    sys.path.insert(0, str(ROOT / "tools"))
    import bench_scale

    geo = write_synthetic_geo(tmp_path / "geo")
    sc = bench_scale.make_scenario(4, 2, True)
    land_codes = [r["code"] for r in sc["regions"]]
    tpl = copy.deepcopy(sc["regions"][0])
    tpl.update({"buildings": [], "pops": [], "stockpiles": {}, "node_type": "SEA_NODE"})
    for i in range(4):
        r = copy.deepcopy(tpl)
        r.update({"id": 4 + i, "code": f"sea_{i}", "name": f"Sea {i}"})
        sc["regions"].append(r)
    e_tpl = copy.deepcopy(sc["edges"][0])
    nid = max(int(e["id"]) for e in sc["edges"]) + 1
    for k, (a, b) in enumerate(((land_codes[0], "sea_0"), (land_codes[-1], "sea_3"))):
        sc["edges"].append(dict(e_tpl, id=nid + k, **{"from": a, "to": b, "route_type": "SEA_CONVOY"}))
    sc["geography"] = {"map_id": geo.map_id, "geo_dir": "geo",
                       "region_states": {code: [f"ST_{k}_W"] for k, code in enumerate(land_codes)},
                       "region_provinces": {f"sea_{i}": [UID_SEA_MIN + i] for i in range(4)}}
    p = tmp_path / "seas.json"
    p.write_text(json.dumps(sc), encoding="utf-8")
    return p


def test_sea_lane_edges_blockade_and_path_caches(tmp_path):
    core = SimulationCore.load_scenario(_all_seas_scenario(tmp_path), seed=42)
    st = core.state
    geo, _ = load_geo(tmp_path / "geo", check_pixels=False)
    s0, s1, s3 = (st.region_code_to_idx[f"sea_{i}"] for i in (0, 1, 3))
    _, length = L.build_region_path_tables(st)
    assert int(length[s0, s1]) != 1  # not linked yet (0 = unreachable)
    added = graph.add_sea_lane_edges(st, geo)
    assert len(added) == 3 and graph.add_sea_lane_edges(st, geo) == []  # idempotent
    _, length = L.build_region_path_tables(st)
    assert int(length[s0, s1]) == 1 and int(length[s0, s3]) == 3
    core.step_week()
    graph.set_edge_capacity(st, added[0], 0.0)  # blockade the sea_0 - sea_1 lane
    _, length = L.build_region_path_tables(st)
    assert int(length[s0, s1]) != 1
    e = graph.open_canal(st, geo.canals[0])  # the canal still works next to the lanes
    _, length = L.build_region_path_tables(st)
    assert int(length[s0, s3]) == 1
    graph.close_canal(st, geo.canals[0])
    graph.set_edge_capacity(st, added[0], graph.OPEN_SEA_CAPACITY)
    _, length = L.build_region_path_tables(st)
    assert int(length[s0, s1]) == 1 and int(length[s0, s3]) == 3
    assert e >= 0
    core.step_week()
    assert np.isfinite(core.state.country_treasury).all()
