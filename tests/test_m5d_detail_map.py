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


class _FakeDrawn(dm.Drawn):
    """A flat drawn surface (4 m grid over 400 m) with an optional stream along one column of grid points."""

    def __init__(self, stream_col: int | None = None):
        n = 101
        self.step = 4.0
        self.heights = np.zeros((n, n), np.float32)
        self.water = np.zeros((n, n), bool)
        self.stream = np.zeros((n, n), bool)
        if stream_col is not None:
            self.stream[:, stream_col] = True


class _FlatTerrain:
    W = 400.0

    def __init__(self, stream_col: int | None = None):
        self.drawn = _FakeDrawn(stream_col)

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


def test_validator_checks_the_drawn_stream_crossings_and_surface():
    cfg, _T, kit, scene = _scene_with_one_house()
    T = _FlatTerrain(stream_col=75)  # a drawn stream along x = 300 m
    kit = {"models": {"house_tile": {}, "grass_sward_a": {"footprint_r_m": 0.6}, "wet_reed_a": {"footprint_r_m": 1.2}}}
    S = _OneState("X")
    scene = dict(scene, nature_models={"sward": "grass_sward_a", "reed": "wet_reed_a"}, stream_ok_entries=["reed"])
    # the main road (y = 100, x 0..400) crosses the stream at x = 300: a declared ford is clean, a missing one is not
    scene["crossings"] = dm.stream_crossings(scene["roads"], T.drawn)
    assert [c["road"] for c in scene["crossings"]] == ["main"] and abs(scene["crossings"][0]["x"] - 300.0) < 4.5
    assert sum(dm.validate(scene, T, S, kit, cfg).values()) == 0
    import copy

    bad = copy.deepcopy(scene)
    bad["crossings"] = []
    assert dm.validate(bad, T, S, kit, cfg)["undeclared_stream_crossings"] == 1
    # ordinary grass in the stream is refused, a reed (declared emergent wetland plant) is allowed
    bad = copy.deepcopy(scene)
    bad["nature"] = [{"e": "sward", "x": 300.0, "y": 200.0, "z": 0.0, "s": 1.0, "yaw": 0.0},
                     {"e": "reed", "x": 300.0, "y": 250.0, "z": 0.0, "s": 1.0, "yaw": 0.0},
                     {"e": "sward", "x": 200.0, "y": 250.0, "z": 0.05, "s": 1.0, "yaw": 0.0}]  # 5 cm above the ground
    v = dm.validate(bad, T, S, kit, cfg)
    assert v["nature_on_drawn_stream"] == 1 and v["nature_off_drawn_surface"] == 1
    # a door path may never ford; a floating house is caught against the drawn surface
    bad = copy.deepcopy(scene)
    bad["roads"].append(dm.make_road("door", "door_x", np.array([[290.0, 300.0], [310.0, 300.0]]), T, cfg["roads"],
                                     smooth=False))
    bad["crossings"] = dm.stream_crossings(bad["roads"], T.drawn)
    v = dm.validate(bad, T, S, kit, cfg)
    assert v["door_paths_on_drawn_stream"] == 1 and v["ford_on_wrong_road_class"] == 1
    bad = copy.deepcopy(scene)
    bad["houses"][0]["z"] = 0.01
    assert dm.validate(bad, T, S, kit, cfg)["house_floating"] == 1


def test_drawn_surface_matches_the_renderer():
    from game.renderer.detail_map.scene import mesh_height

    D = _FakeDrawn()
    D.heights[10, 10] = 4.0  # one raised grid point: a pyramid of triangles
    assert D.z([40.0], [40.0])[0] == 4.0
    assert D.z([42.0], [42.0])[0] == mesh_height(D.heights, 4.0, [42.0], [42.0])[0]
    # inside a cell the drawn surface is planar per triangle (a, c, b) / (b, c, d), not bilinear
    assert abs(D.z([41.0], [41.0])[0] - 2.0) < 1e-9  # lower-right triangle of cell (10, 10): fx + fy = 0.5
    pts = D.poly_points(np.array([[38.0, 38.0], [46.0, 38.0], [46.0, 46.0], [38.0, 46.0]]))
    assert D.z(pts[:, 0], pts[:, 1]).max() == 4.0  # the grid vertex inside the footprint is sampled


def _coast(T):
    """Drawn water from grid row 80 (y = 320 m) south: shoreline (mask 0.5) at y = 318, visible from y = 316.4."""
    T.drawn.water[80:, :] = True
    return T


def test_landing_is_continued_to_the_drawn_water():
    """M5-D R3 (Codex): the landing stopped at the last dry DEM cell, 3.4-5.5 m short of the drawn sea."""
    cfg = dm.load_states()
    T = _coast(_FlatTerrain())
    r = dm.make_road("lane", "landing", np.array([[200.0, 150.0], [200.0, 250.0], [203.0, 309.0]]), T, cfg["roads"],
                     smooth=False)
    pts = dm.landing_to_drawn_water(r["points"], T)
    assert pts[:len(r["points"])] == r["points"]  # the routed road is kept, only continued
    end = np.array(pts[-1][:2])
    assert T.drawn.sea_value([end[0]], [end[1]])[0] >= dm.LANDING_END_SEA
    ext = np.array([p[:2] for p in pts[len(r["points"]) - 1:]])
    assert np.hypot(*(ext[-1] - ext[0])) <= dm.LANDING_MAX_EXTENSION_M
    d = np.diff(ext, axis=0)  # one straight run, points about 2 m apart
    assert np.allclose(d[0, 0] * d[:, 1] - d[0, 1] * d[:, 0], 0.0, atol=1e-6) and (np.hypot(*d.T) <= 2.0 + 1e-6).all()
    assert dm.landing_to_drawn_water(pts, T) == pts  # already in the water: unchanged
    # nothing to reach within the limit: refused, never a long invented pier
    far = dm.make_road("lane", "landing", np.array([[200.0, 100.0], [200.0, 200.0]]), T, cfg["roads"], smooth=False)
    with pytest.raises(ValueError):
        dm.landing_to_drawn_water(far["points"], T)


def test_validator_checks_the_drawn_water_and_the_landing():
    cfg, _T, kit, scene = _scene_with_one_house()
    T = _coast(_FlatTerrain())
    kit = {"models": {"house_tile": {}, "grass_sward_a": {"footprint_r_m": 0.6}, "dune_sedge": {"footprint_r_m": 0.8},
                      "marsh_grass_tussock": {"footprint_r_m": 0.8}}}
    S = _OneState("X")
    scene = dict(scene, nature_models={"sward": "grass_sward_a", "dune": "dune_sedge", "marsh": "marsh_grass_tussock"},
                 shore_ok_entries=["marsh"])
    landing = dm.make_road("lane", "landing", np.array([[200.0, 102.0], [200.0, 309.0]]), T, cfg["roads"], smooth=False)
    landing["points"] = dm.landing_to_drawn_water(landing["points"], T)
    scene["roads"] = scene["roads"] + [landing]
    assert sum(dm.validate(scene, T, S, kit, cfg).values()) == 0
    import copy

    # the routed road alone (short of the drawn water) is caught
    bad = copy.deepcopy(scene)
    bad["roads"][-1]["points"] = bad["roads"][-1]["points"][:-5]
    assert dm.validate(bad, T, S, kit, cfg)["landing_short_of_drawn_water"] == 1
    # dry-land plants keep off the visible water; a salt-marsh plant may stand in the wash on the land side only
    bad = copy.deepcopy(scene)
    bad["nature"] = [{"e": "dune", "x": 100.0, "y": 317.0, "z": 0.0, "s": 1.0, "yaw": 0.0},   # in the wash
                     {"e": "sward", "x": 120.0, "y": 330.0, "z": 0.0, "s": 1.0, "yaw": 0.0},  # in the water
                     {"e": "marsh", "x": 140.0, "y": 317.0, "z": 0.0, "s": 1.0, "yaw": 0.0},  # wash, land side: ok
                     {"e": "dune", "x": 160.0, "y": 312.0, "z": 0.0, "s": 1.0, "yaw": 0.0}]   # dry: ok
    v = dm.validate(bad, T, S, kit, cfg)
    assert v["nature_on_drawn_water"] == 2 and v["nature_centre_over_drawn_shoreline"] == 1
    bad["nature"][2]["y"] = 319.0  # the marsh plant past the shoreline
    assert dm.validate(bad, T, S, kit, cfg)["nature_centre_over_drawn_shoreline"] == 2
    # any other road on the water, a field on it
    bad = copy.deepcopy(scene)
    bad["roads"].append(dm.make_road("farm", "farm_x", np.array([[300.0, 300.0], [300.0, 340.0]]), T, cfg["roads"],
                                     smooth=False))
    bad["fields"].append({"id": "f9", "type": "dry", "polygon": dm.obb_corners(60.0, 318.0, 0.0, 6.0, 6.0, 6.0).tolist(),
                          "z": 0.0})
    v = dm.validate(bad, T, S, kit, cfg)
    assert v["roads_on_drawn_water"] == 1 and v["fields_on_drawn_water"] == 1
