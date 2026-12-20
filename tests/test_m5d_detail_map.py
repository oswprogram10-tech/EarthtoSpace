"""M5-D detail map builder: geometry, drainage and the independent validator (synthetic terrain only).

The real states need the local DEM cache and the local model kit (never committed); the last test checks a
built scene only when local_data/m5d_detail_scenes exists."""

from __future__ import annotations

import json
import math

import numpy as np
import pytest

from tools import m5d_detail_map as dm


def test_house_footprint_door_side_faces_the_road():
    # door direction (sin yaw, cos yaw); a yaw of 0 puts the door edge on +y
    c = dm.obb_corners(10.0, 10.0, 0.0, 3.0, 2.0, 2.5)
    front_mid = (c[2] + c[3]) / 2
    assert np.allclose(front_mid, [10.0, 12.5])
    c90 = dm.obb_corners(0.0, 0.0, math.pi / 2, 3.0, 2.0, 2.5)
    assert np.allclose((c90[2] + c90[3]) / 2, [2.5, 0.0], atol=1e-9)


def test_overlap_and_gap():
    a = dm.obb_corners(0, 0, 0.0, 2, 2, 2)
    b = dm.obb_corners(5, 0, 0.0, 2, 2, 2)  # 1 m wall gap
    assert not dm.polys_overlap(a, b, 0.0)
    assert dm.polys_overlap(a, b, 1.5)  # a 1.5 m minimum gap is broken
    rot = dm.obb_corners(3.6, 0, math.pi / 4, 2, 2, 2)
    assert dm.polys_overlap(a, rot, 0.0)


def test_point_in_poly_and_segment_distance():
    sq = np.array([[0, 0], [4, 0], [4, 4], [0, 4]], dtype=float)
    assert dm.point_in_poly(np.array([2.0, 5.0]), np.array([2.0, 2.0]), sq).tolist() == [True, False]
    d = dm.seg_dist(np.array([2.0, 5.0]), np.array([3.0, 0.0]), 0.0, 0.0, 4.0, 0.0)
    assert np.allclose(d, [3.0, 1.0])


def test_priority_flood_drains_a_pit_and_streams_follow_the_valley():
    n = 64
    y, x = np.mgrid[0:n, 0:n].astype(float)
    dem = 0.5 * np.abs(x - n / 2) + 0.05 * (n - y)  # V valley draining to the south edge
    dem[20, 32] -= 3.0  # a pit on the valley floor
    filled = dm.priority_flood(dem, np.zeros_like(dem, dtype=bool))
    assert filled[20, 32] >= filled[19, 32] - 1e-9 or filled[20, 32] > dem[20, 32]
    lines = dm.drainage(dem, np.zeros_like(dem, dtype=bool), 10.0, 0.05)
    cols = np.flatnonzero(lines[n - 2])
    assert cols.size and np.all(np.abs(cols - n / 2) <= 1)


def test_box_smooth_keeps_a_plane():
    y, x = np.mgrid[0:20, 0:20].astype(float)
    p = 2.0 * x + 3.0 * y
    s = dm.box_smooth(p, 5)
    assert np.allclose(s[3:-3, 3:-3], p[3:-3, 3:-3])


def test_fill_voids_uses_neighbours():
    d = np.full((5, 5), 10.0)
    d[2, 2] = -32768.0
    f, n = dm.fill_voids(d, -100.0)
    assert n == 1 and f[2, 2] == pytest.approx(10.0)


def test_chaikin_and_resample_keep_ends():
    p = np.array([[0.0, 0.0], [10.0, 0.0], [10.0, 10.0]])
    q = dm.resample(dm.chaikin(p, 2), 1.0)
    assert np.allclose(q[0], p[0]) and np.allclose(q[-1], p[-1])
    assert np.all(np.hypot(*np.diff(q, axis=0).T) <= 1.0 + 1e-9)


def test_state_config_is_complete_and_never_copies_the_baseline():
    cfg = dm.load_states()
    base = cfg["baseline"]
    ids = [s["id"] for s in cfg["states"]]
    assert len(ids) == len(set(ids)) >= 3
    settings = {s["setting"] for s in cfg["states"]}
    assert "coast" in settings and any(x.startswith("inland") for x in settings)
    for s in cfg["states"]:
        assert s["state"].startswith("hist1836.JOS_") and s["state"] != base["state"]
        assert len(s["tiles_sha256"]) == 9
        assert s["blocked_assets"], "every state names the regional assets it lacks"
        # counts come from density x buildable land, never a copied number
        assert "house_density_per_ha" in s and "houses" not in s
    cat = json.loads(dm.CATALOG_FILE.read_text(encoding="utf-8"))
    from tools import m5d_nature_preview as nat

    entries = nat.validate_catalog(cat)
    assert all(e["group"] in ("sea", "stream", "land") for e in entries)


def test_state_map_reads_the_1836_layer():
    sm = dm.StateMap()
    cfg = dm.load_states()
    for s in cfg["states"]:
        assert sm.states(np.array([s["lat"]]), np.array([s["lon"]])) == [s["state"]]
    # Tongyeong (baseline) is Gyeongsang; open sea is no state
    assert sm.states(np.array([34.838]), np.array([128.433])) == ["hist1836.JOS_GYEONGSANG"]
    assert sm.states(np.array([35.0]), np.array([125.0])) == [None]


def _built():
    d = dm.DEFAULT_OUT
    if not (d / "summary.json").is_file():
        pytest.skip("no local detail scenes (needs the local DEM cache and model kit)")
    return d


def test_local_scenes_validate_clean():
    d = _built()
    s = json.loads((d / "summary.json").read_text(encoding="utf-8"))
    assert len(s["states"]) >= 3
    for sid, v in s["states"].items():
        assert sum(v["validation"].values()) == 0, (sid, v["validation"])
        for grp in v["nature_tool_violations"].values():
            assert sum(grp.values()) == 0
        assert v["world_layer_states_in_window"], sid
        sc = json.loads((d / f"{sid}.json").read_text(encoding="utf-8"))
        assert all(h["door_path_m"] <= 7.0 for h in sc["houses"])
        assert len(sc["houses"]) == v["house_target"]["target"] or sc["rejects"]


class _FlatTerrain:
    W = 400.0

    def latlon(self, x, y):
        return np.asarray(x, float) * 0 + 35.0, np.asarray(y, float) * 0 + 127.0

    def height(self, x, y):
        return np.zeros(np.shape(x))

    def field(self, name, x, y):
        z = np.zeros(np.shape(x))
        return {"water": z.astype(bool), "slope": z, "sea_m": z + np.inf, "stream_m": z + np.inf,
                "stream": z.astype(bool), "wet_m": z + np.inf}[name]


class _OneState:
    def __init__(self, code):
        self.code = code

    def states(self, lat, lon):
        return [self.code] * np.size(lat)


def _scene_with_one_house():
    cfg = dm.load_states()
    T = _FlatTerrain()
    kit = {"models": {"house_tile": {}, "grass_sward_a": {}}}
    main = dm.make_road("main", "main", np.array([[0.0, 100.0], [400.0, 100.0]]), T, cfg["roads"], smooth=False)
    c = dm.obb_corners(100.0, 100.0 + 1.8 + 4.0 + 4.0, math.pi, 5.0, 4.0, 4.0)  # door 4 m from the road edge
    door = (c[2] + c[3]) / 2
    house = {"id": "h000", "model": "house_tile", "role": "dwelling", "x": 100.0, "y": 109.8, "z": 0.0,
             "yaw_deg": 180.0, "scale": 1.0, "footprint": c.tolist(), "door": [door[0], door[1], 0.0],
             "road": "main", "road_point": [100.0, 101.8], "door_path_m": float(np.hypot(*(door - [100.0, 101.8])))}
    dpath = dm.make_road("door", "door_h000", np.array([door, [100.0, 101.8]]), T, cfg["roads"], smooth=False)
    scene = {"state": "X", "roads": [main, dpath], "houses": [house], "fields": [], "nature": [],
             "nature_models": {"sward": "grass_sward_a"}}
    return cfg, T, kit, scene


def test_validator_passes_a_clean_lot_and_catches_injected_faults():
    cfg, T, kit, scene = _scene_with_one_house()
    S = _OneState("X")
    assert sum(dm.validate(scene, T, S, kit, cfg).values()) == 0
    # a second house on top of the first, a nature object inside it, a field off every road
    import copy

    bad = copy.deepcopy(scene)
    h2 = copy.deepcopy(scene["houses"][0])
    h2.update(id="h001", x=102.0)
    h2["footprint"] = (np.array(h2["footprint"]) + [2.0, 0.0]).tolist()
    bad["houses"].append(h2)
    bad["nature"].append({"e": "sward", "x": 100.0, "y": 110.0, "z": 0.0, "s": 1.0, "yaw": 0.0})
    far = dm.obb_corners(300.0, 300.0, 0.0, 10.0, 10.0, 10.0)
    bad["fields"].append({"id": "f000", "type": "dry", "polygon": far.tolist(), "z": 0.0})
    v = dm.validate(bad, T, S, kit, cfg)
    assert v["house_overlaps"] == 1
    assert v["door_missing_road"] >= 1  # h001 has no door path of its own
    assert v["door_path_blocked"] >= 1  # h000's door path runs through h001
    assert v["nature_on_house"] == 2
    assert v["fields_without_access"] == 1
    # outside the state
    assert dm.validate(scene, T, _OneState("Y"), kit, cfg)["houses_outside_state"] == 1
