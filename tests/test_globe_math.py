"""M4-1 globe camera, picking and LOD — NumPy only (no GL, no Qt)."""

from __future__ import annotations

import numpy as np
import pytest

from game.geo.fixtures import write_synthetic_geo
from game.geo.schema import dense_id_map, load_geo, pixel_of_latlon
from game.renderer.globe.camera import (
    CameraSnapshot,
    OrbitCamera,
    latlon_at_ndc,
    latlon_of_unit,
    mvp_matrix,
    project_latlon,
    unit_of_latlon,
    wrap_deg,
)
from game.renderer.globe.lod import LabelIndex, LodTracker
from game.renderer.globe.mesh import uv_sphere
from game.renderer.globe.picking import dense_at_latlon, pick, region_of_dense
from game.themes.style import DEFAULT_STYLE, LodRules


@pytest.fixture(scope="module")
def synth(tmp_path_factory):
    d = tmp_path_factory.mktemp("geo")
    write_synthetic_geo(d)
    geo, uid_map = load_geo(d)
    return geo, dense_id_map(uid_map, geo)


def test_axes_and_round_trip():
    assert np.allclose(unit_of_latlon(90, 0), [0, 1, 0], atol=1e-12)
    assert np.allclose(unit_of_latlon(0, 0), [0, 0, 1])
    assert np.allclose(unit_of_latlon(0, 90), [1, 0, 0])
    rng = np.random.default_rng(1)
    for lat, lon in zip(rng.uniform(-89, 89, 50), rng.uniform(-180, 180, 50)):
        la, lo = latlon_of_unit(unit_of_latlon(lat, lon))
        assert la == pytest.approx(lat, abs=1e-9) and wrap_deg(lo - lon) == pytest.approx(0, abs=1e-9)


def test_centre_ray_hits_the_point_under_the_camera_and_projects_back():
    for yaw, pitch, dist in ((10, 30, 2.2), (-170, -60, 0.3), (179.9, 0, 0.12)):
        s = CameraSnapshot(yaw, pitch, dist)
        lat, lon = latlon_at_ndc(s, 0.0, 0.0, 16 / 9)
        assert lat == pytest.approx(pitch, abs=1e-6) and wrap_deg(lon - yaw) == pytest.approx(0, abs=1e-6)
        # project some visible points and cast rays back through them
        for dlat, dlon in ((3, 4), (-5, 2), (1, -6)):
            pl, po = pitch + dlat * min(dist, 1), yaw + dlon * min(dist, 1)
            x, y, vis = project_latlon(s, np.array([pl]), np.array([po]), 16 / 9)
            assert vis[0]
            back = latlon_at_ndc(s, float(x[0]), float(y[0]), 16 / 9)
            assert back[0] == pytest.approx(pl, abs=1e-6) and wrap_deg(back[1] - po) == pytest.approx(0, abs=1e-6)


def test_off_globe_and_back_side():
    s = CameraSnapshot(0, 0, 2.2)
    assert latlon_at_ndc(s, 0.99, 0.99, 1.0) is None
    x, y, vis = project_latlon(s, np.array([0.0]), np.array([180.0]), 1.0)
    assert not vis[0]
    assert np.isfinite(mvp_matrix(s, 1.0)).all()


@pytest.mark.parametrize("ndc", [(0.3, -0.2), (-0.5, 0.4), (0.05, 0.05), (0.8, 0.0)])
def test_wheel_zoom_keeps_the_point_under_the_cursor(ndc):
    cam = OrbitCamera(yaw_deg=40, pitch_deg=20, distance=1.5)
    aspect = 1.6
    before = latlon_at_ndc(cam.snapshot(), *ndc, aspect)
    if before is None:
        pytest.skip("cursor off the globe")
    for steps in (1, 3, 2, -2):
        cam.zoom_at(steps, *ndc, aspect)
        after = latlon_at_ndc(cam.snapshot(), *ndc, aspect)
        assert after is not None
        assert after[0] == pytest.approx(before[0], abs=0.05)
        assert wrap_deg(after[1] - before[1]) == pytest.approx(0, abs=0.05)


def test_zoom_off_globe_uses_the_centre_and_limits():
    cam = OrbitCamera(yaw_deg=0, pitch_deg=0, distance=2.2)
    cam.zoom_at(2, 0.99, 0.99, 1.0)
    assert (cam.yaw_deg, cam.pitch_deg) == (0, 0) and cam.distance < 2.2
    for _ in range(200):
        cam.zoom_at(5, 0, 0, 1)
    assert cam.distance == pytest.approx(0.12)
    for _ in range(200):
        cam.zoom_at(-5, 0, 0, 1)
    assert cam.distance == pytest.approx(6.0)
    cam.rotate_by(0, 1e6, 600)
    assert cam.pitch_deg == 85.0


def test_picking_matches_the_map_contract_and_the_dateline(synth):
    geo, dense = synth
    h, w = dense.shape
    rng = np.random.default_rng(7)
    lats, lons = rng.uniform(-89, 89, 300), rng.uniform(-180, 180, 300)
    x, y = pixel_of_latlon(lats, lons, w, h)
    for la, lo, px, py in zip(lats, lons, x, y):
        assert dense_at_latlon(la, lo, dense) == dense[py, px]
    # +-180 is one meridian: both sides pick the same column
    assert dense_at_latlon(10, 180.0, dense) == dense_at_latlon(10, -180.0, dense)
    s = CameraSnapshot(yaw_deg=180.0, pitch_deg=0.0, distance=2.0)
    d = pick(s, 0.0, 0.0, 1.0, dense)
    assert d == dense_at_latlon(0.0, 180.0, dense)
    assert pick(s, 0.99, 0.99, 1.0, dense) == -1
    pri = np.arange(geo.n_provinces, dtype=np.int32)
    assert region_of_dense(d, pri) == d and region_of_dense(-1, pri) == -1


def test_lod_hysteresis():
    rules = LodRules()
    tr = LodTracker(rules)
    assert tr.update(3.0) == 0
    e0 = rules.enter[0]
    lvl = tr.update(e0 * 0.97)
    assert lvl == 1
    for d in (e0 * 1.05, e0 * 0.95, e0 * 1.10, e0 * 0.96):  # inside the band: no flicker
        assert tr.update(d) == 1
    assert tr.update(e0 * (1 + rules.hysteresis) * 1.01) == 0
    assert tr.update(0.05) == 3
    assert LodTracker(rules).level_without_memory(0.3) == 2


def test_label_candidates(synth):
    geo, _ = synth
    idx = LabelIndex(geo)
    rules = DEFAULT_STYLE.lod
    pri = np.arange(geo.n_provinces, dtype=np.int32)
    owner = (np.arange(geo.n_provinces) % 3).astype(np.int32)
    lv0 = idx.candidates(0, rules, pri, owner, {0: "A", 1: "B", 2: "C"})
    assert {lb.kind for lb in lv0} == {"country"} and len(lv0) == 3
    lv1 = idx.candidates(1, rules, pri, owner, {})
    assert {lb.kind for lb in lv1} == {"country", "state"} and lv1[0].kind == "country"
    lv2 = idx.candidates(2, rules, pri, owner, {})
    assert sum(lb.kind == "province" for lb in lv2) == int((geo.province_kind == 0).sum())
    assert all(-90 <= lb.lat <= 90 and -180 <= lb.lon <= 180 for lb in lv2)
    # unbound map: no country labels, nothing crashes
    assert idx.candidates(0, rules, np.zeros(0, np.int32), np.zeros(0, np.int32), {}) == []


def test_sphere_mesh():
    v, i = uv_sphere(8, 16)
    assert v.shape == (9 * 17, 3) and i.shape == (8 * 16 * 6,)
    assert np.allclose(np.linalg.norm(v, axis=1), 1.0, atol=1e-6)
    assert i.max() < v.shape[0]
