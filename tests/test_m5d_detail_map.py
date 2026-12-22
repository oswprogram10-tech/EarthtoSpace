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
    # R2-QA: the door is the model's real one (house_tile: steps at local X 0.15, scale 1), not the front middle
    door = dm.door_point(c, cfg["house_rules"]["door_local_x_m"]["house_tile"])
    rp, join = [float(door[0]), 101.8], [float(door[0]), 100.0]
    house = {"id": "h000", "model": "house_tile", "role": "dwelling", "x": 100.0, "y": 109.8, "z": 0.0,
             "yaw_deg": 180.0, "scale": 1.0, "footprint": c.tolist(), "door": [door[0], door[1], 0.0],
             "road": "main", "road_point": rp, "door_path_m": float(np.hypot(*(door - rp))),
             "road_join": join}
    # P1: the door path runs through the road edge point on to the road's centre line
    dpath = dm.make_road("door", "door_h000", np.array([door, join]), T, cfg["roads"], smooth=False)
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


def test_validator_checks_the_road_network_door_joins_and_field_rows():
    """P1: every road reaches the main road, door paths end on their road's centre line, fields keep off door
    paths and facilities, and a field's kind matches its ground."""
    import copy

    cfg, T, kit, scene = _scene_with_one_house()
    S = _OneState("X")
    lane = dm.make_road("lane", "lane_0", np.array([[200.0, 100.0], [200.0, 200.0]]), T, cfg["roads"], smooth=False)
    farm = dm.make_road("farm", "farm_0", np.array([[200.0, 200.0], [300.0, 200.0]]), T, cfg["roads"], smooth=False)
    scene["roads"] += [lane, farm]
    row = dm.obb_corners(250.0, 200.0 + 0.8 + 1.2 + 8.0, 0.0, 8.0, 12.0, 12.0)  # beside the farm track
    scene["fields"] = [{"id": "f000", "type": "paddy", "polygon": row.tolist(), "z": 0.0}]
    scene["facilities"] = []
    g = dm.road_graph(scene["roads"])
    assert g["disconnected"] == [] and g["joins"] == 3  # door-main, lane-main, farm-lane
    assert sum(dm.validate(scene, T, S, kit, cfg).values()) == 0
    # a farm track that starts nowhere
    bad = copy.deepcopy(scene)
    bad["roads"].append(dm.make_road("farm", "farm_1", np.array([[50.0, 300.0], [150.0, 300.0]]), T, cfg["roads"], smooth=False))
    assert dm.road_graph(bad["roads"])["disconnected"] == ["farm_1"]
    assert dm.validate(bad, T, S, kit, cfg)["roads_disconnected"] == 1
    # an R4-style door path that stops at the road edge: on the road, but not joined to its centre line
    bad = copy.deepcopy(scene)
    d = next(r for r in bad["roads"] if r["id"] == "door_h000")
    d["points"][-1][:2] = [100.0, 101.8]
    v = dm.validate(bad, T, S, kit, cfg)
    assert v["door_path_not_joined"] == 1 and v["door_missing_road"] == 0
    # a field over the door path, a field on a facility
    bad = copy.deepcopy(scene)
    bad["fields"].append({"id": "f001", "type": "dry", "polygon": dm.obb_corners(100.0, 103.5, 0.0, 3.0, 1.0, 1.0).tolist(), "z": 0.0})
    bad["facilities"] = [{"id": "market_square", "type": "market_square", "polygon": row.tolist()}]
    v = dm.validate(bad, T, S, kit, cfg)
    assert v["fields_on_door_paths"] == 1 and v["field_facility_overlaps"] == 1


def test_field_kind_and_lane_gradients_are_rechecked():
    import copy

    cfg, T, kit, scene = _scene_with_one_house()
    S = _OneState("X")

    class Sloped(_FlatTerrain):
        def field(self, name, x, y):
            if name == "slope":
                return np.full(np.shape(x), 5.0)  # too steep for a paddy (3 deg), fine for a dry field (10 deg)
            return super().field(name, x, y)

    T2 = Sloped()
    poly = dm.obb_corners(100.0, 60.0, 0.0, 8.0, 12.0, 12.0)
    scene["fields"] = [{"id": "f000", "type": "dry", "polygon": poly.tolist(), "z": 0.0}]
    assert dm.validate(scene, T2, S, kit, cfg)["fields_too_steep"] == 0
    bad = copy.deepcopy(scene)
    bad["fields"][0]["type"] = "paddy"
    assert dm.validate(bad, T2, S, kit, cfg)["fields_too_steep"] == 1
    lane = dm.make_road("lane", "lane_0", np.array([[200.0, 100.0], [200.0, 140.0]]), T, cfg["roads"], smooth=False)
    lane["points"][-1][2] = 40.0  # 40 m up over the last 4 m
    bad = copy.deepcopy(scene)
    bad["roads"].append(lane)
    assert dm.validate(bad, T, S, kit, cfg)["lane_farm_steep_segments"] == 1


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


def test_dry_field_furrows_stay_inside_the_field():
    """P1: the furrows of a dry field whose second edge is the long one started from the wrong corner and ran
    outside the plot (seen in the Jeongseon near view). They are clipped to the field now."""
    from game.renderer.detail_map.scene import DRY, DRY_EDGE, clip_segment_to_convex, ground_overlay

    n = 101
    water = np.zeros((n, n), bool)
    for yaw in (0.0, math.pi / 2, 0.7):
        poly = dm.obb_corners(200.0, 200.0, yaw, 6.0, 15.0, 15.0)  # 12 m x 30 m, either edge first
        raw = {"fields": [{"id": "f0", "type": "dry", "polygon": poly.tolist()}], "roads": [], "facilities": []}
        img = ground_overlay(raw, water, water, 400.0, size=800)
        ys, xs = np.nonzero(img[..., 3] > 0)
        k = 800 / 400.0
        inside = dm.point_in_poly((xs + 0.5) / k, (ys + 0.5) / k, dm.obb_corners(200.0, 200.0, yaw, 6.6, 15.6, 15.6))
        assert inside.all(), f"yaw {yaw}: {int((~inside).sum())} texels drawn outside the field"
        furrow = (np.abs(img[..., :3].astype(int) - DRY_EDGE[:3]).sum(-1) < 6) & (img[..., 3] > 0)
        assert furrow.sum() > 200  # the furrows are still drawn
        assert (np.abs(img[..., :3].astype(int) - DRY[:3]).sum(-1) < 6).sum() > 200
    # a plot that is not a parallelogram (a trapezoid) takes the clipping path
    trap = np.array([[180.0, 190.0], [220.0, 190.0], [212.0, 204.0], [188.0, 204.0]])
    img = ground_overlay({"fields": [{"id": "t", "type": "dry", "polygon": trap.tolist()}], "roads": [], "facilities": []},
                         water, water, 400.0, size=800)
    ys, xs = np.nonzero(img[..., 3] > 0)
    px, py = (xs + 0.5) / 2.0, (ys + 0.5) / 2.0
    edge = np.min([dm.seg_dist(px, py, *trap[i], *trap[(i + 1) % 4]) for i in range(4)], axis=0)
    assert (dm.point_in_poly(px, py, trap) | (edge <= 0.8)).all()  # inside, or on its outline
    seg = clip_segment_to_convex((-5.0, 2.0), (15.0, 2.0), np.array([[0, 0], [10, 0], [10, 5], [0, 5]], float))
    assert np.allclose(seg, ((0.0, 2.0), (10.0, 2.0)))


def test_local_scenes_lay_fields_along_roads_and_name_missing_assets_honestly():
    """P1: fields stand in rows beside the roads (every field records its road and row), doors join their road,
    every road reaches the main road, ground-only features never take the name of a missing model, and each scene
    lists what it could not place."""
    d = _built()
    ids = sorted(json.loads((d / "summary.json").read_text(encoding="utf-8"))["states"])
    assert len(ids) >= 3
    # (the world regions of tools/m5d_detail_world.py share the folder; tests/test_m5d_detail_world.py checks them)
    for p in (d / f"{sid}.json" for sid in ids):
        sc = json.loads(p.read_text(encoding="utf-8"))
        assert sc["fields"] and all(f.get("road") and f.get("tier") in (1, 2, 3) for f in sc["fields"]), p.name
        roads = {r["id"] for r in sc["roads"]}
        assert all(f["road"] in roads for f in sc["fields"])
        first = [f for f in sc["fields"] if f["tier"] == 1]
        assert len(first) >= len(sc["fields"]) / 3
        assert dm.road_graph(sc["roads"])["disconnected"] == []
        assert all("road_join" in h for h in sc["houses"])
        for fac in sc["facilities"]:
            assert "지면 표현만" in fac["label"] and "없음" in fac["label"], fac["label"]
        ra = sc["regional_assets"]
        assert ra["houses"] and "재사용" in ra["houses"] and "아님" in ra["houses"]
        assert any("작물" in x for x in ra["not_placed"]) and any("선창" in x or "너와집" in x or "장옥" in x
                                                                     for x in ra["not_placed"])
        assert sc["crop_layer"]["status"] == "not_placed"
        assert {f["type"] for f in sc["fields"]} <= {"paddy", "dry"}  # ground layer only, no crop objects


# ----------------------------------------------------------------------------- R2-QA: real doors, levelled sites
class _SlopeDrawn(dm.Drawn):
    """A plane rising 0.08 m per metre to the south (about 4.6 degrees), 4 m grid over 400 m."""

    def __init__(self):
        n = 101
        self.step = 4.0
        self.heights = (np.arange(n, dtype=np.float32)[:, None] * 4.0 * 0.08 + np.zeros((1, n), np.float32))
        self.water = np.zeros((n, n), bool)
        self.stream = np.zeros((n, n), bool)


class _SlopeTerrain(_FlatTerrain):
    def __init__(self):
        self.drawn = _SlopeDrawn()

    def height(self, x, y):
        return np.asarray(y, float) * 0.08

    def field(self, name, x, y):
        z = np.zeros(np.shape(x))
        return {"water": z.astype(bool), "slope": z + 4.57, "sea_m": z + np.inf, "stream_m": z + np.inf,
                "stream": z.astype(bool), "wet_m": z + np.inf}[name]


def _slope_layout(**grading):
    cfg = dm.load_states()
    cfg = json.loads(json.dumps(cfg))
    cfg["site_grading"].update(grading)
    T = _SlopeTerrain()
    kit = {"models": {"house_tile": {"half_width_m": 5.0, "half_depth_back_m": 3.5, "half_depth_front_m": 4.0,
                                     "porch_m": 1.0, "approach_h_m": 0.3, "kind": "house"}}}
    L = dm.Layout({"state": "X", "id": "slope"}, cfg, T, _OneState("X"), kit, 1)
    L.roads.append(dm.make_road("main", "main", np.array([[0.0, 200.0], [400.0, 200.0]]), T, cfg["roads"], smooth=False))
    assert L.try_house("house_tile", "dwelling", L.roads[0], 50, 1, 3.0)
    return cfg, T, kit, L


def _scene_of(L):
    return {"state": "X", "roads": L.roads, "houses": L.houses, "fields": L.fields, "facilities": L.facilities,
            "nature": [], "nature_models": {}}


def test_door_path_starts_at_the_models_real_door():
    """R2-QA (review): the long straw house's door is at local X +1.26 (model metres), the tile houses' steps at
    +0.15; the door path starts there and runs straight to the road's centre line."""
    cfg, T, kit, L = _slope_layout()
    dx = cfg["house_rules"]["door_local_x_m"]
    assert dx["house_straw_long"] == 1.26 and dx["house_tile"] == 0.15 and dx["house_straw_small"] == 0.0
    h = L.houses[0]
    fp = np.array(h["footprint"])
    want = dm.door_point(fp, 0.15 * h["scale"])
    assert np.hypot(*(want - h["door"][:2])) < 2e-3
    assert np.hypot(*((fp[2] + fp[3]) / 2 - h["door"][:2])) == pytest.approx(0.15 * h["scale"], abs=2e-3)
    door = next(r for r in L.roads if r["id"] == "door_h000")
    assert abs(door["points"][-1][1] - 200.0) < 1e-6 and abs(door["points"][-1][0] - h["door"][0]) < 2e-3
    # the old front-middle door is now caught
    scene = _scene_of(L)
    scene["houses"][0] = dict(h, door=[*((fp[2] + fp[3]) / 2).tolist(), h["door"][2]])
    assert dm.validate(scene, T, _OneState("X"), kit, cfg)["door_not_on_front"] == 1


def test_house_site_is_levelled_and_the_model_anchored_on_it():
    """R2-QA (user): the cells under the footprint (steps included) are levelled, the model stands on that level,
    the band around eases back to the slope and nothing outside it changes."""
    cfg, T, kit, L = _slope_layout()
    S = _OneState("X")
    pre = dm.validate(_scene_of(L), T, S, kit, cfg)  # R1 seating: the lowest point, steps buried uphill
    assert pre["house_steps_buried"] == 1 and pre["house_site_not_level"] == 1
    L.grade_sites()
    D, h = T.drawn, L.houses[0]
    dense = D.poly_points(np.array(h["footprint"]))
    zd = D.z(dense[:, 0], dense[:, 1])
    assert np.ptp(zd) < 1e-4 and abs(zd.max() - h["z"]) <= 1e-3 and h["z"] <= zd.min()
    assert abs(h["door"][2] - h["z"]) <= 2e-3  # (z floored, door rounded to mm)
    assert 0 < h["site"]["cut_max_m"] <= 1.0 and 0 < h["site"]["fill_max_m"] <= 1.0
    changed = np.abs(D.heights.astype(float) - D.heights_natural.astype(float)) > 1e-6
    pad = dm.cell_vertices(D.cells(dm.site_polygon(h["footprint"], cfg["site_grading"]["site_margin_m"])))
    pv = np.array(sorted(pad))
    ci, cj = np.nonzero(changed)
    d = np.sqrt(((ci[:, None] - pv[None, :, 0]) ** 2 + (cj[:, None] - pv[None, :, 1]) ** 2).min(axis=1)) * 4.0
    assert d.max() <= cfg["site_grading"]["blend_max_m"] + 1e-6  # only the pad and its band
    g1, g2 = dm.tri_slopes(D.heights, 4.0)
    assert max(g1.max(), g2.max()) <= cfg["site_grading"]["max_blend_slope_deg"]  # no fold at the band's edge
    v = dm.validate(_scene_of(L), T, S, kit, cfg)
    assert sum(v.values()) == 0, {k: x for k, x in v.items() if x}


def test_grading_never_touches_fields_and_a_steep_site_moves_or_goes():
    cfg, T, kit, L = _slope_layout()
    S = _OneState("X")
    h = L.houses[0]
    # a field just past the band: its grid points must stay natural
    c = np.array([h["x"] + 30.0, h["y"]])
    L.fields.append({"id": "f000", "type": "dry", "polygon": dm.obb_corners(c[0], c[1], 0.0, 6.0, 6.0, 6.0).tolist(),
                     "z": 0.0, "area_m2": 144.0, "access_m": 5.0, "road": "main", "tier": 1})
    L.grade_sites()
    D = T.drawn
    fv = np.array(sorted(dm.cell_vertices(D.cells(np.array(L.fields[0]["polygon"])))))
    assert np.array_equal(D.heights[fv[:, 0], fv[:, 1]], D.heights_natural[fv[:, 0], fv[:, 1]])
    assert dm.validate(_scene_of(L), T, S, kit, cfg)["grading_on_protected"] == 0
    # injected: grading on the field is caught
    D.heights[fv[0, 0], fv[0, 1]] += 0.3
    assert dm.validate(_scene_of(L), T, S, kit, cfg)["grading_on_protected"] == 1
    # a cut / fill limit no spot on this slope meets: the house moves along its road, then is dropped
    cfg2, T2, kit2, L2 = _slope_layout(max_cut_fill_m=0.05)
    L2.grade_sites()
    assert L2.houses == [] and [m["action"] for m in L2.site_moves][-1] == "dropped"
    assert not any(r["id"] == "door_h000" for r in L2.roads)


def test_field_surface_is_checked_on_the_drawn_triangles_every_half_metre():
    """R2-QA (review): a paddy whose drawn surface has a 6+ degree triangle, or a dry field over 10 degrees, breaks
    its kind even when the DEM samples pass; a re-fitted field records what changed."""
    D = _FakeDrawn()
    fr = dm.load_states()["field_rules"]
    poly = dm.obb_corners(100.0, 100.0, 0.0, 8.0, 8.0, 8.0)
    assert not dm.field_surface_faults(D, poly, "paddy", fr)["bad"]
    D.heights[25, 25] = 0.4  # one raised grid point inside: up to 8.0 degree triangles around it
    r = dm.field_surface_faults(D, poly, "paddy", fr)
    assert r["bad"] and r["slope_max_deg"] > 6.0
    assert not dm.field_surface_faults(D, poly, "dry", fr)["bad"]
    D.heights[25, 25] = 0.8  # up to 15.8 degrees
    assert dm.field_surface_faults(D, poly, "dry", fr)["bad"]


def test_local_scenes_have_level_sites_honest_berthing_and_refitted_fields():
    """R2-QA on the built scenes: the reviewed houses stand on level sites (no step below the drawn ground), every
    long straw house's door path starts at its real door, the six reviewed fields pass the drawn check, the graded
    terrain is saved beside the natural one, and the Beopseongpo berth is held (no approved quay / boat model)."""
    d = _built()
    cfg = dm.load_states()
    fr = cfg["field_rules"]
    reviewed = {"jeolla_beopseongpo": (["h001", "h003"], ["f161"]),
                "gyeonggi_anseong": (["h014", "h019", "h030"], ["f162"]),
                "gangwon_jeongseon": ([], ["f052", "f056", "f222", "f223"])}
    straw_long = 0
    for sid, (houses, fields) in reviewed.items():
        sc = json.loads((d / f"{sid}.json").read_text(encoding="utf-8"))
        t = np.load(d / sc["terrain"]["file"])
        assert "heights_natural" in t.files
        D = _FakeDrawn()
        D.heights, D.water, D.stream = t["heights"], t["water"], t["stream"]
        by_id = {h["id"]: h for h in sc["houses"]}
        for hid in houses:
            h = by_id[hid]
            dense = D.poly_points(np.array(h["footprint"]))
            zd = D.z(dense[:, 0], dense[:, 1])
            assert np.ptp(zd) < 1e-4 and zd.max() - h["z"] <= 2e-3, (sid, hid)
        for h in sc["houses"]:
            if h["model"] == "house_straw_long":
                straw_long += 1
                fp = np.array(h["footprint"])
                # R3: local X +1.26 on the plinth front (local Z 2.94, footprint front 3.57), rotated and scaled
                want = dm.door_point(fp, 1.26 * h["scale"], (3.57 - 2.94) * h["scale"])
                assert np.hypot(*(want - h["door"][:2])) < 3e-3
                door = next(r for r in sc["roads"] if r["id"] == f"door_{h['id']}")
                assert np.hypot(*(np.array(door["points"][0][:2]) - h["door"][:2])) < 2e-3
        fd = {f["id"]: f for f in sc["fields"]}
        rep = {r["id"]: r for r in sc["qa_repairs"]}
        for fid in fields:
            assert rep[fid]["reason"] == "drawn_surface" and rep[fid]["before"]["bad"]
            if rep[fid]["action"] == "adjusted":
                assert not dm.field_surface_faults(D, np.array(fd[fid]["polygon"]), fd[fid]["type"], fr)["bad"]
        assert sc["grading"]["changed_points"] > 0 and sc["validation"]["grading_on_protected"] == 0
        if sid == "jeolla_beopseongpo":
            land = next(f for f in sc["facilities"] if f["type"] == "landing")
            assert land["berthing"]["status"] == "not_placed" and "pier_or_quay" in land["berthing"]["missing_kit_models"]
    assert straw_long >= 1


# ----------------------------------------------------------------------------- R3: facility grading
_STRAW_LONG = {"half_width_m": 5.9017, "half_depth_back_m": 3.4017, "half_depth_front_m": 3.57, "porch_m": 3.57,
               "approach_h_m": 0.36, "kind": "house"}


def test_long_straw_door_path_reaches_the_plinth_front_at_any_turn():
    """R3 (review): the long straw house's footprint front (local Z 3.57, the eaves) lies 0.63 model metres in
    front of its stone plinth (2.94), so the R2-QA path stopped 0.48 m short of the plinth (scale 9.0 / 11.8). The
    path now starts on the plinth front at local X +1.26, rotated and scaled with the house, and runs straight out
    through the front edge to the road; the yard rules (length, slope) still measure from the front edge."""
    cfg = json.loads(json.dumps(dm.load_states()))
    assert cfg["house_rules"]["door_front_local_z_m"]["house_straw_long"] == 2.94
    for road_pts in ([[0.0, 200.0], [400.0, 200.0]], [[60.0, 60.0], [340.0, 230.0]], [[200.0, 20.0], [200.0, 380.0]]):
        T = _SlopeTerrain()
        kit = {"models": {"house_straw_long": dict(_STRAW_LONG)}}
        L = dm.Layout({"state": "X", "id": "slope"}, cfg, T, _OneState("X"), kit, 1)
        L.roads.append(dm.make_road("main", "main", np.array(road_pts), T, cfg["roads"], smooth=False))
        k = len(dm.road_xy(L.roads[0])) // 2
        assert L.try_house("house_straw_long", "dwelling", L.roads[0], k, 1, 3.0)
        h = L.houses[0]
        fp = np.array(h["footprint"])
        s = h["scale"]
        assert s == pytest.approx(9.0 / 11.8034, abs=1e-4)
        plinth = dm.door_point(fp, 1.26 * s, (3.57 - 2.94) * s)
        assert np.hypot(*(plinth - h["door"][:2])) < 2e-3
        edge = dm.door_point(fp, 1.26 * s)
        assert np.hypot(*(edge - plinth)) == pytest.approx(0.4805, abs=2e-3)  # the R2-QA gap, now drawn
        door = next(r for r in L.roads if r["id"] == "door_h000")
        p0 = np.array(door["points"][0][:2])
        assert np.hypot(*(p0 - plinth)) < 2e-3
        assert any(np.hypot(*(np.array(q[:2]) - edge)) < 2e-3 for q in door["points"])  # the bend at the front edge
        assert h["door_path_m"] == pytest.approx(float(np.hypot(*(edge - np.array(h["road_point"])))), abs=2e-3)
        L.grade_sites()
        v = dm.validate(_scene_of(L), T, _OneState("X"), kit, cfg)
        assert sum(v.values()) == 0, {a: b for a, b in v.items() if b}
        # the R2-QA path (from the front edge) is caught: door off the plinth and a gap to it
        sc = _scene_of(L)
        sc["houses"][0] = dict(h, door=[*edge.tolist(), h["door"][2]])
        sc["roads"] = [dict(r, points=r["points"][1:]) if r["id"] == "door_h000" else r for r in sc["roads"]]
        v = dm.validate(sc, T, _OneState("X"), kit, cfg)
        assert v["door_not_on_front"] == 1


def _facility_spec(x, y, **kw):
    return dict({"id": "fac000", "type": "store", "label": "창고(시험)", "x": x, "y": y, "yaw_deg": 0.0,
                 "width_m": 2.0, "depth_m": 2.0}, **kw)


def test_a_general_facility_on_an_8_percent_slope_gets_a_level_floor_and_landing():
    """R3 (review): a 2 x 2 m building facility inside one 4 m drawn triangle on an 8 % slope kept 16 cm of
    height difference (only houses were graded). It now gets the house contract: its floor and the entrance landing
    in front of its door are levelled, the facility is anchored on that level, the band eases back to the slope;
    the market yard (ground only), a field and a stream keep the old ground."""
    cfg, T, kit, L = _slope_layout()
    S = _OneState("X")
    D = T.drawn
    # a 2 x 2 m floor inside one 4 m cell (x 300..304, y 120..124), door to the north-east (+y)
    assert L.add_building_facility(_facility_spec(301.2, 121.2))
    fac = L.facilities[-1]
    cells = D.cells(np.array(fac["footprint"]))
    assert cells == {(30, 75)}  # one cell: its two triangles lie in one plane on this slope
    dense = D.poly_points(np.array(fac["footprint"]), 0.25, 0.25)
    assert np.ptp(D.z(dense[:, 0], dense[:, 1])) == pytest.approx(0.16, abs=1e-3)
    pre = dm.validate(_scene_of(L), T, S, kit, cfg)
    assert pre["facility_site_not_level"] == 1 and pre["facility_buried"] == 1
    # ground-only yard (like the market square), a field and a stream line nearby: never changed
    L.facilities.append({"id": "yard", "type": "market_square", "label": "마당", "status": "ground_only",
                         "polygon": dm.obb_corners(301.0, 150.0, 0.0, 6.0, 6.0, 6.0).tolist(), "z": 0.0})
    L.fields.append({"id": "f000", "type": "dry", "polygon": dm.obb_corners(330.0, 190.0, 0.0, 6.0, 6.0, 6.0).tolist(),
                     "z": 0.0, "area_m2": 144.0, "access_m": 2.0, "road": "main", "tier": 1})
    D.stream[:40, 70] = True  # x = 280 m, ending before the road
    L.grade_sites()
    fac = next(f for f in L.facilities if f["id"] == "fac000")
    land = dm.entrance_landing(np.array(fac["footprint"]), np.array(fac["door"][:2]), 1.2, 0.5)
    for poly in (np.array(fac["footprint"]), land):
        q = D.poly_points(poly, 0.25, 0.25)
        zz = D.z(q[:, 0], q[:, 1])
        assert np.ptp(zz) < 1e-4 and abs(zz.max() - fac["z"]) <= 1e-3 and fac["z"] <= zz.min()
    assert abs(fac["door"][2] - fac["z"]) <= 2e-3 and fac["site"]["pad_points"] >= 4
    keep = set()
    for poly in (L.facilities[1]["polygon"], L.fields[0]["polygon"]):
        keep |= dm.cell_vertices(D.cells(np.array(poly)))
    keep |= {(i, j) for i in range(41) for j in (69, 70, 71)}  # the stream and its banks
    kv = np.array(sorted(keep))
    assert np.array_equal(D.heights[kv[:, 0], kv[:, 1]], D.heights_natural[kv[:, 0], kv[:, 1]])
    assert L.grading["facility_sites"] == 1 and L.grading["house_sites"] == 1
    v = dm.validate(_scene_of(L), T, S, kit, cfg)
    assert sum(v.values()) == 0, {a: b for a, b in v.items() if b}


def test_a_facility_site_too_steep_for_the_limits_moves_or_goes():
    cfg, T, kit, L = _slope_layout(max_cut_fill_m=0.05)
    L.houses.clear()
    L.roads = [r for r in L.roads if r["class"] != "door"]
    assert L.add_building_facility(_facility_spec(301.2, 121.2))
    L.grade_sites()
    assert [f for f in L.facilities if f.get("footprint")] == []
    assert L.site_moves[-1]["action"] == "dropped" and L.site_moves[-1]["kind"] == "facility"
    # within the limits but its pad would level the edge of a ground-only yard (kept on the old ground): it moves
    # around its spot (same yaw, no rng) off the yard's grid points
    cfg, T, kit, L = _slope_layout()
    L.facilities.append({"id": "yard", "type": "market_square", "label": "마당", "status": "ground_only",
                         "polygon": dm.obb_corners(301.0, 111.0, 0.0, 6.0, 6.0, 6.0).tolist(), "z": 0.0})
    assert L.add_building_facility(_facility_spec(301.2, 121.2))
    L.grade_sites()
    fac = next(f for f in L.facilities if f.get("footprint"))
    assert fac["yaw_deg"] == 0.0 and (fac["x"], fac["y"]) != (301.2, 121.2)
    assert L.site_moves[-1]["action"] == "moved" and L.site_moves[-1]["reason"] == "site_on_shore_stream_or_facility"
    yv = np.array(sorted(dm.cell_vertices(T.drawn.cells(np.array(L.facilities[0]["polygon"])))))
    assert np.array_equal(T.drawn.heights[yv[:, 0], yv[:, 1]], T.drawn.heights_natural[yv[:, 0], yv[:, 1]])
    v = dm.validate(_scene_of(L), T, _OneState("X"), kit, cfg)
    assert sum(v.values()) == 0, {a: b for a, b in v.items() if b}


def test_the_transition_stays_inside_band_plus_one_cell_on_the_drawn_triangles():
    """R3 (review): a changed grid point moves the drawn surface over every triangle around it, so the drawn change
    reaches past the band (R2-QA: 6.59 cm at 13.4 m outside a 12 m band). The contract is now explicit: grid points
    change only within the band (blend_m of a pad grid point), the drawn surface at most one cell diagonal
    (step * sqrt 2 = 5.66 m) beyond, and nothing past that, checked on the drawn surface every 0.5 m."""
    cfg, T, kit, L = _slope_layout()
    L.grade_sites()
    ext = L.grading["extent"]
    assert ext["interp_margin_m"] == pytest.approx(4.0 * math.sqrt(2.0), abs=1e-3)
    assert ext["changed_grid_points"] > 0 and ext["grid_points_outside_band"] == 0
    assert ext["beyond_margin_samples"] == 0 and ext["max_change_beyond_margin_m"] == 0.0
    assert 0.0 < ext["max_reach_past_band_m"] <= ext["interp_margin_m"] + 1e-6
    assert ext["max_reach_from_pad_m"] <= 12.0 + ext["interp_margin_m"] + 1e-6
    v = dm.validate(_scene_of(L), T, _OneState("X"), kit, cfg)
    assert v["grading_outside_sites"] == 0 and v["grading_drawn_beyond_margin"] == 0
    # injected: a grid point changed 9 cells past the band edge is caught on the grid and on the drawn surface
    D = T.drawn
    pv = np.array(sorted(L.site_groups[0]["verts"]))
    i, j = int(pv[:, 0].max()) + 3 + 9, int(pv[:, 1].mean())
    D.heights[i, j] += 0.05
    v = dm.validate(_scene_of(L), T, _OneState("X"), kit, cfg)
    assert v["grading_outside_sites"] == 1 and v["grading_drawn_beyond_margin"] > 0
